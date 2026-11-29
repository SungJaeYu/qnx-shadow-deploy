#!/bin/bash
set -euo pipefail
mode=$1
shift
p=artifacts/pi-images
layout=tools/pi4/layout
out="${SHADOW_PI4_BUILD_ROOT:-$p/build}/$mode"
mkdir -p "$out"
if [ "$1" != "--preflight" ]; then
    compile_flags=(-O2)
    if [ "$mode" = "debug" ]; then compile_flags=(-Og -g3); fi
    qcc -Vgcc_ntoaarch64le -Wall -Wextra -Werror "${compile_flags[@]}"         "$layout/shadow-range-run.c" -o "$out/shadow-range-run"
fi
python3 "$layout/render-image.py" "$mode" "$@"
mkifs -v -o "$out" -r/opt/pi4-bsp/prebuilt "$out/rpi4.build" "$out/ifs-rpi4.bin" > "$out/mkifs.log" 2>&1
dumpifs -v "$out/ifs-rpi4.bin" > "$out/dumpifs.txt"
mkfatfsimg "$out/fat.build" "$out/boot.fat" > "$out/mkfatfsimg.log" 2>&1
