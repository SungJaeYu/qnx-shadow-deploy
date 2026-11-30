#!/bin/sh
# All paths may be outside the checkout. The target only needs POSIX shell and native binaries.
set -eu
if [ "$#" -ne 7 ]; then
    echo "Usage: sh run_comparison.sh BROKER RECEIVER PROFILE INCUMBENT CANDIDATE_MANIFEST TRACE.csv NEW_RESULT_DIR" >&2
    exit 2
fi
broker=$1 receiver=$2 profile=$3 incumbent=$4 manifest=$5 trace=$6 result=$7
case "$broker" in */*) ;; *) broker=./$broker ;; esac
case "$receiver" in */*) ;; *) receiver=./$receiver ;; esac
case "$incumbent" in */*) ;; *) incumbent=./$incumbent ;; esac
for exe in "$broker" "$receiver" "$incumbent"; do
    [ -f "$exe" ] && [ -x "$exe" ] || { echo "Missing executable: $exe" >&2; exit 2; }
done
for file in "$profile" "$manifest" "$trace"; do
    [ -f "$file" ] && [ -r "$file" ] || { echo "Missing input file: $file" >&2; exit 2; }
done
for utility in awk mktemp mkfifo cat sleep; do
    command -v "$utility" >/dev/null 2>&1 || { echo "Install missing target utility: $utility" >&2; exit 2; }
done
count=$("$broker" --inspect-trace "$profile" "$trace")
stage=$("$broker" --inspect-candidate "$profile" "$manifest")
[ "$stage" -lt "$count" ] ||
    { echo "Trace has $count samples. Supply more than the $stage replay samples in $manifest." >&2; exit 2; }
mkdir "$result"
# Preserve original timestamps independently of target-local acquisition deadlines.
awk -F, 'NR>1 { print $1 }' "$trace" >"$result/source-timestamps.ns"
rt=$(mktemp -d "$result/.pipes.XXXXXX")
children=''
cleanup() {
    trap - EXIT HUP INT TERM
    for child in $children; do kill "$child" 2>/dev/null || :; done
    for child in $children; do wait "$child" 2>/dev/null || :; done
    rm -f "$rt/input" "$rt/output" "$rt/telemetry" "$rt/reader-ready" "$rt/ready"
    rmdir "$rt"
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
mkfifo "$rt/input" "$rt/output" "$rt/telemetry" "$rt/reader-ready"
"$broker" --replay-trace "$profile" "$trace" "$rt/ready" >"$rt/input" 2>"$result/producer.log" &
producer=$!; children="$producer"
"$receiver" --ready-fd 3 <"$rt/output" 3>"$rt/reader-ready" >"$result/authority.receipts" &
reader=$!; children="$children $reader"
(
    IFS= read -r meta || exit 1
    printf '%s\n' "$meta"
    IFS= read -r ready <"$rt/reader-ready" || exit 1
    : >"$rt/ready"
    exec cat
) <"$rt/telemetry" >"$result/telemetry.jsonl" &
recorder=$!; children="$children $recorder"
"$broker" --config "$profile" --worker "$incumbent" --candidate-manifest "$manifest" --stage-at "$stage" \
    --samples "$count" --application-fd 3 --output-fd 4 3<"$rt/input" 4>"$rt/output" >"$rt/telemetry" 2>"$result/broker.log" &
service=$!; children="$children $service"
if wait "$service"; then :; else
    status=$?
    children="$producer $reader $recorder"
    if [ -f "$rt/ready" ]; then
        # Let both consumers drain through EOF within a single shared window.
        # Keep only outstanding children in the cleanup list as they finish.
        for remaining in 2 1 0; do
            if [ -n "$reader" ] && ! kill -0 "$reader" 2>/dev/null; then
                wait "$reader" || :
                reader=''
            fi
            if [ -n "$recorder" ] && ! kill -0 "$recorder" 2>/dev/null; then
                wait "$recorder" || :
                recorder=''
            fi
            children="$producer $reader $recorder"
            [ -n "$reader$recorder" ] && [ "$remaining" -gt 0 ] || break
            sleep 1
        done
        if [ -n "$reader$recorder" ]; then
            echo "Timed out draining comparison evidence after broker failure." >&2
            for child in $reader $recorder; do kill -KILL "$child" 2>/dev/null || :; done
            for child in $reader $recorder; do wait "$child" 2>/dev/null || :; done
            children="$producer"
        fi
    fi
    cat "$result/producer.log" "$result/broker.log" >&2
    echo "Broker failed ($status). Capture: $result" >&2
    exit "$status"
fi
children="$producer $reader $recorder"
wait "$producer"
children="$reader $recorder"
wait "$reader"
children="$recorder"
wait "$recorder"
children=''
printf '%s\n' "$result/telemetry.jsonl" "$result/authority.receipts"
