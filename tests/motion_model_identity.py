"""Check embedded bytes and reject incompatible model weights and launch identity."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    model, worker, manifest, broker, incumbent, profile, tool = map(Path, sys.argv[1:])
    raw = model.read_bytes()
    expected = hashlib.sha256(raw).hexdigest()
    manifest_body = manifest.read_text(encoding="ascii")
    fields = dict(line.split("=", 1) for line in manifest_body.splitlines())
    assert fields["artifact"] == fields["arg_0"] == expected
    assert subprocess.check_output([worker, "--model-info"], timeout=5) == raw
    benchmark = json.loads(subprocess.check_output([worker, "--benchmark"], timeout=5))
    assert benchmark["model_sha256"] == expected and benchmark["iterations"] > 0
    preflight = [broker, "--check-comparison-workers", profile, incumbent]
    subprocess.run([*preflight, manifest], check=True, timeout=5)
    with tempfile.TemporaryDirectory() as directory:
        malformed = Path(directory) / "bad.json"
        malformed.write_text(json.dumps(dict(json.loads(raw), format=2)), encoding="ascii")
        header = Path(directory) / "model.hpp"
        result = subprocess.run([sys.executable, tool, "embed", malformed, header], capture_output=True, timeout=5)
        assert result.returncode == 2 and b"incompatible model format" in result.stderr and not header.exists()
        mismatch = Path(directory) / "mismatch.manifest"
        fields["executable"] = str(worker.resolve())
        fields["arg_0"] = hashlib.sha256(b"different model").hexdigest()
        mismatch.write_text("".join(f"{key}={value}\n" for key, value in fields.items()), encoding="ascii")
        result = subprocess.run([*preflight, mismatch], capture_output=True, timeout=5)
        assert result.returncode == 2 and b"incompatible contract or model identity" in result.stderr


if __name__ == "__main__":
    main()
