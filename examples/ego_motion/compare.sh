#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    echo "Usage: sh compare.sh TRACE.csv NEW_CAPTURE_DIRECTORY" >&2
    exit 2
fi
kit=$(cd "$(dirname "$0")/.." && pwd -P)
exec sh "$kit/share/shadowdeploy/run_comparison.sh" "$kit/bin/shadow-application" \
    "$kit/bin/shadow-receive-authority" "$kit/share/shadowdeploy/ego_motion/profile.conf" \
    "$kit/bin/motion-incumbent" "$kit/bin/motion.manifest" "$1" "$2"
