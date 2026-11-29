#!/usr/bin/env python3
"""Host end-to-end contract and authority checks with an explicit CI budget."""
import sys
from pathlib import Path

build = Path(sys.argv[1]).resolve()
source = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(source / "examples"))
from run_application import exercise

# Check functional contract behavior on shared CI hardware with an explicit
# 93.75 ms IPC cutoff. Qualification runs measure the production profiles.
for profile in ("temperature", "interlock"):
    exercise(build, profile, check=True, timing=(140, 125))
