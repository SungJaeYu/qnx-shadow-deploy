#!/bin/sh
set -eu
case "$0" in */*) script_dir=${0%/*} ;; *) script_dir=. ;; esac
kit=$(CDPATH= cd -P "$script_dir/.." && pwd -P)
assets="$kit/share/shadowdeploy/ego_motion"
case "$#" in
    1) trace="$assets/reference.csv"; result=$1 ;;
    2) trace=$1; result=$2 ;;
    *) echo "Usage: sh compare.sh [TRACE.csv] NEW_CAPTURE_DIRECTORY" >&2; exit 2 ;;
esac

IFS= read -r expected <"$assets/bundle-platform.txt" ||
    { echo "Missing bundle platform metadata. Reinstall the complete CMake kit." >&2; exit 2; }
broker="$kit/bin/shadow-application"
if ! actual=$("$broker" --trial-platform); then
    echo "Broker preflight failed: $broker. Use the $expected bundle on a matching OS and architecture." >&2
    echo "Install the matching SDK runtime libraries and check dependencies with target ldd if available." >&2
    exit 2
fi
[ "$actual" = "$expected" ] ||
    { echo "Bundle platform mismatch: expected $expected, broker reports $actual. Reinstall a matching kit." >&2; exit 2; }
command -v sh >/dev/null 2>&1 || { echo "Install missing target utility: sh" >&2; exit 2; }
SHADOW_TRIAL_CHECK_WORKERS=1 sh "$kit/share/shadowdeploy/run_comparison.sh" "$broker" \
    "$kit/bin/shadow-receive-authority" "$assets/profile.conf" \
    "$kit/bin/motion-incumbent" "$kit/bin/motion.manifest" "$trace" "$result"
printf 'Capture saved: %s\n' "$result"
printf 'Copy the capture and host/ tools to the analysis host. Run python3 host/comparison_report.py "CAPTURE_DIRECTORY"\n'
