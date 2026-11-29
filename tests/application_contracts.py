#!/usr/bin/env python3
"""Host end-to-end contract and authority checks."""
import subprocess
import sys
from pathlib import Path

build = Path(sys.argv[1]).resolve()
source = Path(__file__).resolve().parents[1]
for profile in ("temperature", "interlock"):
    subprocess.run(
        [sys.executable, str(source / "examples" / "run_application.py"), profile,
         "--build-dir", str(build), "--check"],
        check=True,
    )
