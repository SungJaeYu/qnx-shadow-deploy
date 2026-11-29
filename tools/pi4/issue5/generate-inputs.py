#!/usr/bin/env python3
"""Generate the fixed synthetic Issue #5 triangular range traces in millimeters."""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    for samples in (640, 10000):
        with (args.output_dir / f"input-{samples}.mm").open("w") as stream:
            for index in range(samples):
                phase = index % 500
                stream.write(f"{1000 + min(phase, 500 - phase)}\n")


if __name__ == "__main__":
    main()
