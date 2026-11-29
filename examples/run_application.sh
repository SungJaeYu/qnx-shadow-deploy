#!/bin/sh
# Run one continuous deployment using native binaries and POSIX pipes.
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: $0 temperature|interlock BIN_DIR NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
profile=$1
binary_dir=$(cd "$2" && pwd -P)
example_dir=$(cd "$(dirname "$0")" && pwd -P)
case "$profile" in
    temperature) broker=shadow-demo; worker=shadow-scalar-worker ;;
    interlock) broker=shadow-interlock; worker=shadow-interlock-worker ;;
    *) echo "Unknown application: $profile" >&2; exit 2 ;;
esac

mkdir "$3"
output_dir=$(cd "$3" && pwd -P)
pipes=$(mktemp -d "$output_dir/.shadow-app.XXXXXX")
children=
cleanup() {
    trap - EXIT
    if [ -n "$children" ]; then
        kill $children 2>/dev/null || :
        for child in $children; do wait "$child" 2>/dev/null || :; done
    fi
    rm -f "$pipes/input" "$pipes/output" "$pipes/telemetry" "$pipes/start" "$pipes/receiver-ready" "$pipes/control" "$pipes/control.lock"
    rmdir "$pipes"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
socket_path=$pipes/control
if [ "${#socket_path}" -ge 100 ]; then
    echo "Output directory is too long for a local AF_UNIX control socket" >&2
    exit 2
fi
mkfifo "$pipes/input" "$pipes/output" "$pipes/telemetry" "$pipes/start" "$pipes/receiver-ready"

"$binary_dir/shadow-receive-authority" --ready-fd 3 <"$pipes/output" \
    3>"$pipes/receiver-ready" >"$output_dir/authority.receipts" &
authority_pid=$!
children="$authority_pid"
(
    IFS= read -r meta
    printf '%s\n' "$meta"
    IFS= read -r receiver_ready <"$pipes/receiver-ready"
    printf 'start\n' >"$pipes/start"
    cat
) <"$pipes/telemetry" >"$output_dir/telemetry.jsonl" &
telemetry_pid=$!
children="$children $telemetry_pid"
"$binary_dir/$broker" --config "$example_dir/$profile/profile.conf" --worker "$binary_dir/$worker" \
    --application-fd 3 --output-fd 4 --control-socket "$socket_path" --samples 24 \
    --candidate-manifest "$binary_dir/$profile.manifest" --stage-at 4 \
    3<"$pipes/input" 4>"$pipes/output" >"$pipes/telemetry" &
broker_pid=$!
children="$children $broker_pid"
(
    IFS= read -r start <"$pipes/start"
    exec "$binary_dir/shadow-example-producer" "$profile" 1 24 80
) >"$pipes/input" &
producer_pid=$!
children="$children $producer_pid"

wait "$broker_pid"
children="$authority_pid $telemetry_pid $producer_pid"
wait "$producer_pid"
children="$authority_pid $telemetry_pid"
wait "$telemetry_pid"
children="$authority_pid"
wait "$authority_pid"
children=
summary=$(tail -n 1 "$output_dir/telemetry.jsonl")
receipt=$(tail -n 1 "$output_dir/authority.receipts")
if ! grep -Eq '"event":"candidate_committed"' "$output_dir/telemetry.jsonl" ||
   ! printf '%s\n' "$summary" | grep -Eq '"type":"summary".*"delivered_outputs":24,.*"incumbent":\{"generation":1,"label":"'"$profile"'-candidate"' ||
   ! printf '%s\n' "$receipt" | grep -Eq '^[0-9]+ \{"type":"authoritative_output".*"sequence":24,"source":"baseline".*"output_artifact":"'"$profile"'-candidate","output_generation":1\}$'; then
    echo "Deployment did not commit $profile-candidate and finish with its authority" >&2
    exit 1
fi
printf '%s\n' "$output_dir/authority.receipts" "$output_dir/telemetry.jsonl"
