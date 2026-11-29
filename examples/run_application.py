#!/usr/bin/env python3
"""Run the native application examples and verify the dedicated authority pipe."""
import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parent
sys.path.insert(0, str(EXAMPLES.parent / "tools"))
from live_range_example import monotonic_ns
from verify_output_receipts import assess_receipts


def read_rows(stream, rows, progress=None, receipt=False):
    with stream:
        for line in stream:
            received_ns = monotonic_ns() if receipt else None
            row = json.loads(line)
            rows.append((received_ns, row) if receipt else row)
            if progress and (row["type"] == "meta" or row.get("sequence") == 4):
                progress.put(row["type"])


def run(build, profile, directory, manifest=None, durable=None, initialize=False, expected_status=0, recording=None):
    config = (EXAMPLES / profile / "profile.conf").read_text()
    if durable:
        config = config.replace("deployment=continuous", f"deployment=durable\nstate_directory={durable}")
    config_path = directory / "service.conf"
    config_path.write_text(config)
    endpoint = directory / "control"
    broker, worker = (("shadow-demo", "shadow-scalar-worker") if profile == "temperature"
                      else ("shadow-interlock", "shadow-interlock-worker"))
    input_read, input_write = os.pipe()
    output_read, output_write = os.pipe()
    count = 24 if manifest else 7
    with subprocess.Popen(
        [str(build / broker), "--worker", str(build / worker), "--config", str(config_path),
         "--control-socket", str(endpoint), "--application-fd", str(input_read),
         "--output-fd", str(output_write), "--samples", str(count),
         *(["--initialize-state"] if initialize else [])],
        pass_fds=(input_read, output_write), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as service:
        os.close(input_read)
        os.close(output_write)
        telemetry, receipts = [], []
        progress = queue.Queue()
        readers = [
            threading.Thread(target=read_rows, args=(service.stdout, telemetry, progress)),
            threading.Thread(target=read_rows, args=(os.fdopen(output_read), receipts, None, True)),
        ]
        for reader in readers:
            reader.start()
        try:
            assert progress.get(timeout=4) == "meta"
            with subprocess.Popen(
                [str(build / "shadow-example-producer"), profile, str(input_write), str(count), "80"],
                pass_fds=(input_write,),
            ) as producer:
                os.close(input_write)
                input_write = None
                result = None
                if manifest:
                    try:
                        assert progress.get(timeout=4) == "sample"
                    except queue.Empty as error:
                        status = service.poll()
                        diagnostic = service.stderr.read() if status is not None else ""
                        raise RuntimeError(f"broker stopped before replay history: {status} {diagnostic}") from error
                    control = subprocess.run(
                        [str(build / "shadowctl"), "--socket", str(endpoint), "deploy", str(manifest),
                         "--wait", "--timeout-ms", "4000"], capture_output=True, text=True, timeout=5,
                    )
                    assert control.returncode == expected_status, (control.returncode, control.stdout, control.stderr)
                    result = json.loads(control.stdout)
                assert producer.wait(timeout=5) == 0
            status = service.wait(timeout=5)
            assert status == 0, (status, service.stderr.read())
        finally:
            if input_write is not None:
                os.close(input_write)
            if service.poll() is None:
                service.kill()
                service.wait(timeout=4)
            for reader in readers:
                reader.join(timeout=4)

    if recording:
        recording.write_text("".join(json.dumps(row) + "\n" for row in telemetry))
    assessment = assess_receipts(telemetry, receipts)
    assert assessment["status"] == "pass", assessment
    authority = [row for _, row in receipts]
    assert telemetry[0]["schema"] == 3
    assert telemetry[-1]["delivered_outputs"] == count
    assert telemetry[-1]["input_error"] is None
    assert telemetry[-1]["decision_deadline_misses"] == 0
    assert [row["sequence"] for row in authority] == list(range(1, count + 1))
    run_id = telemetry[0]["producer_run_id"]
    for row in authority:
        assert row["type"] == "authoritative_output" and row["schema"] == 2
        assert row["producer_run_id"] == run_id
        assert row["contract_id"] == telemetry[0]["contract_id"]
        assert "position_m" not in row
        assert row["output_generation"] == (0 if row["output_artifact"] == "baseline" else 1)
        if profile == "temperature":
            assert row["unit"] == telemetry[0]["unit"] == "degC"
            assert 21.99 <= row["value"] <= 22.5 and abs(row["rate_per_s"]) <= 2
        else:
            # Enumerated truth from both contacts. All other combinations are OPEN.
            sequence = row["sequence"]
            expected = b"\x2a" if sequence % 4 == 3 and not 5 <= sequence <= 13 else b"\x19"
            assert bytes.fromhex(row["payload_hex"]) == expected
    print(f"{profile}: {len(authority)} authority records, final artifact {authority[-1]['output_artifact']}, "
          f"sample output {authority[-1].get('payload_hex', authority[-1].get('value'))}"
          f"{' degC' if profile == 'temperature' else ' (enum byte, hex)'}"
          f"{', deploy ' + result['outcome'] + ' (' + result['reason'] + ')' if result else ''}")
    return authority, result


def manifest_copy(build, profile, directory, **changes):
    original = (build / f"{profile}.manifest").read_text()
    fields = dict(line.split("=", 1) for line in original.splitlines())
    fields["executable"] = str(build / fields["executable"])
    fields.update(changes)
    manifest = directory / "candidate.manifest"
    manifest.write_text("".join(f"{key}={value}\n" for key, value in fields.items()))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["temperature", "interlock"])
    parser.add_argument("--build-dir", type=Path, default=Path("build"))
    parser.add_argument("--recording", type=Path, help="save broker telemetry as JSON Lines")
    parser.add_argument("--check", action="store_true", help="also exercise incompatible contracts and restart")
    args = parser.parse_args()
    profile = args.profile
    build = args.build_dir.resolve()
    with tempfile.TemporaryDirectory(prefix="shadow-app-", dir="/tmp") as temp:
        directory = Path(temp)
        durable = directory / "state" if profile == "temperature" else None
        authority, result = run(build, profile, directory, build / f"{profile}.manifest", durable, bool(durable), recording=args.recording)
        assert result["outcome"] == "committed"
        assert authority[0]["output_artifact"] == "baseline"
        assert authority[-1]["output_artifact"] == f"{profile}-candidate"
        if profile == "temperature":
            if args.check:
                restarted, _ = run(build, profile, directory, durable=durable)
                assert {row["output_artifact"] for row in restarted} == {"temperature-candidate"}
        else:
            bad = manifest_copy(build, profile, directory, fault_after="13")
            authority, result = run(build, profile, directory, bad, expected_status=3)
            assert result["outcome"] == "rolled_back" and result["reason"] == "application_output_rejected"
            assert any(row["output_artifact"] == "interlock-candidate" for row in authority)
            assert authority[-1]["output_artifact"] == "baseline"
        if args.check:
            for changes, reason in [
                ({"contract": "other-application-v1"}, "manifest_contract_mismatch"),
                ({"executable": str(build / "shadow-worker")}, "Worker handshake failed"),
            ]:
                bad = manifest_copy(build, profile, directory, **changes)
                authority, result = run(build, profile, directory, bad, expected_status=2)
                assert result["outcome"] == "rejected" and result["reason"] == reason
                assert {row["output_artifact"] for row in authority} == {"baseline"}


if __name__ == "__main__":
    main()
