#!/bin/sh
# Run one qualification case with local native binaries and named pipes.
set -eu

if [ "$#" -ne 5 ]; then
    echo "Usage: $0 CASE BIN_DIR NEW_OUTPUT_DIR SOURCE_SHA ENVIRONMENT_FILE" >&2
    exit 2
fi
for utility in cat cksum cp dd dirname grep mkdir mkfifo mktemp mv rm rmdir sed sleep uname; do
    if ! command -v "$utility" >/dev/null 2>&1; then
        printf 'Missing qualification command: %s. Add it to PATH before starting the collector.\n' "$utility" >&2
        exit 2
    fi
done
scenario=$1
bin=$(cd "$2" && pwd -P)
source_sha=$4
environment=$5
case $source_sha in ''|*[!0-9a-f]*) exit 2 ;; esac
[ "${#source_sha}" -eq 40 ] && [ -s "$environment" ] || exit 2
profiles=$(cd "$(dirname "$0")/../../examples" && pwd -P)
period=50 deadline=30 count=65 qualify=5 probation=8 stage=12
profile=range second= receiver_cap=0 invalid_at=0 load=0
case $scenario in
    range) ;;
    temperature) profile=temperature ;;
    interlock) profile=interlock ;;
    rolling|crash-restart) profile=temperature; second=rolling; count=100 ;;
    rollback) profile=interlock; second=rollback; qualify=3; probation=10 ;;
    incompatible) profile=interlock; count=40 ;;
    malformed) invalid_at=21; stage=0; count=40 ;;
    delay) ;;
    reader-loss) receiver_cap=20; stage=0 ;;
    saturation) count=512; stage=0 ;;
    budget) profile=temperature; count=100; period=20; deadline=10 ;;
    loaded) profile=temperature; count=100; period=20; deadline=10; load=1 ;;
    loaded-nominal) profile=temperature; count=100; load=1 ;;
    *) echo "Unknown case: $scenario" >&2; exit 2 ;;
esac

case $profile in
    range) broker=shadow-demo; worker=shadow-worker; manifest=candidate; fd=--live-range-fd ;;
    temperature) broker=shadow-demo; worker=shadow-scalar-worker; manifest=temperature; fd=--application-fd ;;
    interlock) broker=shadow-interlock; worker=shadow-interlock-worker; manifest=interlock; fd=--application-fd ;;
esac
mkdir "$3"
out=$(cd "$3" && pwd -P)
cp "$environment" "$out/environment.txt"
uname -a >"$out/uname.txt"
printf '%s\n' "$source_sha" >"$out/source.sha"
cksum "$0" >"$out/collector.cksum"
printf 'case=%s\nprofile=%s\nperiod_ms=%s\ndeadline_ms=%s\nsamples=%s\nqualify=%s\nprobation=%s\nstage_after=%s\nload_processes=%s\nlaunch=standard\n' \
    "$scenario" "$profile" "$period" "$deadline" "$count" "$qualify" "$probation" "$stage" "$load" >"$out/plan"
printf 'source_tree=%s\n' "${SHADOW_QUAL_SOURCE_TREE:-declared-clean}" >>"$out/plan"
if [ -s "$bin/../source.sha" ]; then
    [ "$(cat "$bin/../source.sha")" = "$source_sha" ] || exit 2
    cp "$bin/../build-info.txt" "$out/build-info.txt"
    cp "$bin/../SHA256SUMS" "$out/kit.sha256"
fi
if [ "$profile" = range ]; then
    printf 'deployment=continuous\n' >"$out/profile.conf"
else
    sed '/^deployment=/d' "$profiles/$profile/profile.conf" >"$out/profile.conf"
    if [ "$second" = rolling ]; then
        printf 'deployment=durable\nstate_directory=%s/state\n' "$out" >>"$out/profile.conf"
    else
        printf 'deployment=continuous\n' >>"$out/profile.conf"
    fi
fi

make_manifest() {
    executable=$(sed -n 's|^executable=\./||p' "$bin/$manifest.manifest")
    [ -n "$executable" ] && [ -x "$bin/$executable" ]
    executable=$bin/$executable
    if [ "$2" = temperature-v3 ]; then
        cp "$executable" "$out/v3-worker"
        executable=$out/v3-worker
    fi
    cksum "$executable" >>"$out/inputs.cksum"
    sed '/^executable=/d; /^replay_samples=/d; /^artifact=/d' "$bin/$manifest.manifest" >"$1"
    printf 'executable=%s\nreplay_samples=4\nartifact=%s\n' "$executable" "$2" >>"$1"
}
cksum "$bin/$broker" "$bin/$worker" "$bin/shadow-example-producer" "$bin/shadow-receive-authority" \
    "$bin/shadowctl" "$out/profile.conf" >"$out/inputs.cksum"
if [ "$stage" -ne 0 ]; then
    make_manifest "$out/v2.manifest" "$profile-v2"
fi
if [ -n "$second" ]; then
    make_manifest "$out/v3.manifest" "$profile-v3"
fi
case $scenario in
    rollback)
        sed '/^fault_after=/d; /^argc=/d' "$out/v3.manifest" >"$out/override"
        if grep '^argc=' "$out/v3.manifest" >/dev/null; then
            printf 'argc=1\narg_0=49\n' >>"$out/override"
        else
            printf 'fault_after=49\n' >>"$out/override"
        fi
        mv "$out/override" "$out/v3.manifest" ;;
    incompatible) sed '/^contract=/d' "$out/v2.manifest" >"$out/override"; printf 'contract=unrelated-v1\n' >>"$out/override"
        mv "$out/override" "$out/v2.manifest" ;;
    delay) sed '/^mode=/d; /^fault_after=/d' "$out/v2.manifest" >"$out/override"
        printf 'mode=delay\nfault_after=16\n' >>"$out/override"; mv "$out/override" "$out/v2.manifest" ;;
esac
for candidate in "$out"/*.manifest; do
    [ ! -f "$candidate" ] || cksum "$candidate" >>"$out/inputs.cksum"
done

# Keep local socket names short even when evidence is written to a long path.
if [ "$(uname -s)" = QNX ]; then socket_root=$out; else socket_root=${TMPDIR:-/tmp}; fi
pipes=$(mktemp -d "$socket_root/shadow-q.XXXXXX")
pids=
watchdog=
cleanup() {
    trap - 0
    for child in $pids $watchdog; do kill "$child" 2>/dev/null || :; done
    for child in $pids $watchdog; do wait "$child" 2>/dev/null || :; done
    rm -f "$pipes/input" "$pipes/output" "$pipes/telemetry" "$pipes/start" \
        "$pipes/drain" "$pipes/deploy" "$pipes/control" "$pipes/control.lock"
    rmdir "$pipes" || :
}
trap cleanup 0
trap 'exit 77' HUP INT TERM
if [ "${#pipes}" -ge 90 ]; then
    echo 'Temporary directory path is too long for the control socket' >&2
    exit 2
fi
parent=$$
(
    sleeper=
    trap 'kill "$sleeper" 2>/dev/null || :; exit 0' TERM
    watchdog_seconds=20
    if [ "$scenario" = saturation ]; then watchdog_seconds=40; fi
    sleep "$watchdog_seconds" & sleeper=$!
    wait "$sleeper"
    printf '%s\n' timeout >"$out/harness-error"
    kill -TERM "$parent"
) &
watchdog=$!

finish() {
    status=0
    wait "$1" || status=$?
    printf '%s\n' "$status" >"$2"
    remaining=
    for child in $pids; do
        [ "$child" = "$1" ] || remaining="$remaining $child"
    done
    pids=$remaining
}

run_broker() {
    run=$1
    samples=$2
    first_stage=$3
    second_stage=$4
    shift 4
    mkdir "$run"
    mkfifo "$pipes/input" "$pipes/output" "$pipes/telemetry" "$pipes/start" "$pipes/drain" "$pipes/deploy"
    printf '%s\n' "$samples" >"$run/requested"
    # The QNX shell treats an empty "$@" as unset under nounset.
    printf '%s\n' "$bin/$broker" --worker "$bin/$worker" --config "$out/profile.conf" \
        "$fd" 3 --output-fd 4 --control-socket "$pipes/control" --samples "$samples" \
        --period-ms "$period" --deadline-ms "$deadline" --qualify "$qualify" --probation "$probation" \
        --phase-timing ${1+"$@"} >"$run/broker.argv"
    if [ "$first_stage" -gt 0 ]; then
        (
            ctl_pid=
            cancel_control() {
                if [ -n "$ctl_pid" ]; then
                    kill -TERM "$ctl_pid" 2>/dev/null || :
                    wait "$ctl_pid" 2>/dev/null || :
                fi
                exit 77
            }
            trap cancel_control TERM HUP INT
            submit() {
                IFS= read -r marker || return 77
                "$bin/shadowctl" --socket "$pipes/control" deploy "$out/$1.manifest" --wait --timeout-ms 4000 \
                    >"$run/$1.result" 2>"$run/$1.stderr" &
                ctl_pid=$!
                code=0
                wait "$ctl_pid" || code=$?
                ctl_pid=
                printf '%s\n' "$code" >"$run/$1.status"
            }
            submit v2
            if [ "$second_stage" -gt 0 ]; then submit v3; fi
        ) <"$pipes/deploy" &
        control=$!
        pids="$pids $control"
    fi
    (
        if [ "$first_stage" -gt 0 ]; then exec 5>"$pipes/deploy"; fi
        # Wake the producer as soon as the broker begins its metadata row.
        first=$(dd bs=1 count=1 2>/dev/null) || exit 77
        [ "$first" = "{" ] || exit 77
        printf 'ready\n' >"$pipes/start"
        IFS= read -r rest || exit 77
        meta=$first$rest
        case $meta in '{"type":"meta",'*) ;; *) exit 77 ;; esac
        printf '%s\n' "$meta"
        if [ "$scenario" = saturation ]; then IFS= read -r release <"$pipes/drain"; fi
        if [ "$first_stage" -gt 0 ]; then
            committed=
            while IFS= read -r event; do
                case $event in
                    *'"event":"candidate_committed"'*) committed=$((${committed:-0} + 1)) ;;
                esac
                printf '%s\n' "$event"
                case $event in
                    '{"type":"sample","sequence":'"$first_stage,"*) printf 'stage\n' >&5 ;;
                    '{"type":"sample","sequence":'"$second_stage,"*) if [ -n "$committed" ]; then printf 'stage\n' >&5; fi ;;
                    '{"type":"sample","sequence":80,'*)
                        if [ "$scenario" = crash-restart ] && [ "${committed:-0}" -eq 2 ]; then
                            printf '%s\n' "$event" >"$run/crash-trigger"
                            kill -KILL "$(cat "$run/broker.pid")"
                        fi ;;
                esac
            done
        else
            exec cat
        fi
    ) <"$pipes/telemetry" >"$run/telemetry.jsonl" &
    telemetry=$!
    pids="$pids $telemetry"
    "$bin/shadow-receive-authority" --max-records "$receiver_cap" <"$pipes/output" >"$run/authority.receipts" &
    receiver=$!
    pids="$pids $receiver"
    "$bin/$broker" --worker "$bin/$worker" --config "$out/profile.conf" \
        "$fd" 3 --output-fd 4 --control-socket "$pipes/control" --samples "$samples" \
        --period-ms "$period" --deadline-ms "$deadline" --qualify "$qualify" --probation "$probation" \
        --phase-timing ${1+"$@"} 3<"$pipes/input" 4>"$pipes/output" >"$pipes/telemetry" 2>"$run/broker.stderr" &
    service=$!
    pids="$pids $service"
    printf '%s\n' "$service" >"$run/broker.pid"
    printf '%s\n' "$bin/shadow-example-producer" "$profile" "$pipes/input" "$samples" "$period" \
        "$run/producer.log" "$invalid_at" "$pipes/start" >"$run/producer.argv"
    "$bin/shadow-example-producer" "$profile" "$pipes/input" "$samples" "$period" \
        "$run/producer.log" "$invalid_at" "$pipes/start" &
    producer=$!
    pids="$pids $producer"
    if [ "$scenario" = saturation ]; then
        finish "$producer" "$run/producer.status"
        printf 'resume\n' >"$pipes/drain"
    fi
    finish "$service" "$run/broker.status"
    if [ "$scenario" != saturation ]; then
        # Release a producer still waiting for startup if the broker refused to start.
        if [ ! -s "$run/telemetry.jsonl" ]; then kill "$producer" 2>/dev/null || :; fi
        finish "$producer" "$run/producer.status"
    fi
    finish "$receiver" "$run/receiver.status"
    finish "$telemetry" "$run/telemetry.status"
    if [ "$first_stage" -gt 0 ]; then finish "$control" "$run/control.status"; fi
    rm -f "$pipes/input" "$pipes/output" "$pipes/telemetry" "$pipes/start" "$pipes/drain" "$pipes/deploy"
}

if [ "$load" -eq 1 ]; then
    (while :; do :; done) &
    stress=$!
    pids="$pids $stress"
    printf 'pid=%s\n' "$stress" >"$out/load-status"
    if kill -0 "$stress" 2>/dev/null; then printf 'alive_before_run=yes\n' >>"$out/load-status"; fi
fi
case $scenario in
    rolling|crash-restart)
        run_broker "$out/live" "$count" "$stage" 40 --initialize-state
        if [ -s "$out/live/crash-trigger" ]; then
            worker_pid=$(sed -n 's/.*"baseline_pid":\([0-9][0-9]*\),.*/\1/p' "$out/live/crash-trigger")
            still_present=unknown
            if [ -n "$worker_pid" ]; then
                still_present=yes
                for observation in initial after-one-second after-two-seconds; do
                    if ! kill -0 "$worker_pid" 2>/dev/null; then still_present=no; break; fi
                    [ "$observation" = after-two-seconds ] || sleep 1
                done
            fi
            printf 'worker_pid=%s\nworker_present=%s\n' "$worker_pid" "$still_present" >"$out/crash-recovery"
        fi
        if [ "$(cat "$out/live/broker.status")" -eq 0 ] || [ -s "$out/live/crash-trigger" ]; then
            mv "$out/v3-worker" "$out/v3-worker.original"
            mv "$out/v3.manifest" "$out/v3.original.manifest"
            printf 'unavailable original candidate\n' >"$out/v3.manifest"
            run_broker "$out/restart" 20 0 0
        fi
        ;;
    rollback) run_broker "$out/live" "$count" "$stage" 42 ;;
    *) run_broker "$out/live" "$count" "$stage" 0 ;;
esac
if [ "$load" -eq 1 ] && kill -0 "$stress" 2>/dev/null; then
    printf 'alive_after_run=yes\n' >>"$out/load-status"
fi
printf '%s\n' captured >"$out/harness-status"
