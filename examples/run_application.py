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


def run(build, profile, directory, manifest=None, durable=None, initialize=False, expected_status=0,
        recording=None, failure_sample=0, worker_args=(), timing=None):
    config = (EXAMPLES / profile / "profile.conf").read_text()
    if durable:
        config = config.replace("deployment=continuous", f"deployment=durable\nstate_directory={durable}")
    period_ms = timing[0] if timing else 80
    timing_args = ["--period-ms", str(timing[0]), "--deadline-ms", str(timing[1])] if timing else []
    if worker_args:
        config += f"worker_argc={len(worker_args)}\n"
        config += "".join(f"worker_arg_{i}={arg}\n" for i, arg in enumerate(worker_args))
    config_path = directory / "service.conf"
    config_path.write_text(config)
    endpoint = directory / "control"
    broker, worker = (("shadow-demo", "shadow-scalar-worker") if profile == "temperature"
                      else ("shadow-interlock", "shadow-interlock-worker"))
    input_read, input_write = os.pipe()
    output_read, output_write = os.pipe()
    count = failure_sample or (24 if manifest else 7)
    # The functional test profile uses a longer period than the public example.
    producer_timeout = max(5, (count - 1) * period_ms / 1000 + 3) if timing else 5
    with tempfile.TemporaryFile(mode="w+") as broker_log, tempfile.TemporaryFile(mode="w+") as producer_log, subprocess.Popen(
        [str(build / broker), "--worker", str(build / worker), "--config", str(config_path),
         "--control-socket", str(endpoint), "--application-fd", str(input_read),
         "--output-fd", str(output_write), "--samples", str(count), *timing_args,
         *(["--initialize-state"] if initialize else []),
         *(["--phase-timing"] if timing else [])],
        pass_fds=(input_read, output_write), stdout=subprocess.PIPE, stderr=broker_log, text=True,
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
        producer = None
        producer_status = None
        failed = False
        try:
            assert progress.get(timeout=4) == "meta"
            producer = subprocess.Popen(
                [str(build / "shadow-example-producer"), profile, str(input_write), str(count), str(period_ms)],
                pass_fds=(input_write,), stderr=producer_log,
                env=dict(os.environ, SHADOW_APPLICATION_PRODUCER_TIMING="1") if timing else None,
            )
            os.close(input_write)
            input_write = None
            result = None
            if manifest:
                try:
                    assert progress.get(timeout=4) == "sample"
                except queue.Empty as error:
                    status = service.poll()
                    raise RuntimeError(f"broker stopped before replay history: {status}") from error
                control = subprocess.run(
                    [str(build / "shadowctl"), "--socket", str(endpoint), "deploy", str(manifest),
                     "--wait", "--timeout-ms", "4000"], capture_output=True, text=True, timeout=5,
                )
                assert control.returncode == expected_status, (control.returncode, control.stdout, control.stderr)
                result = json.loads(control.stdout)
            producer_status = producer.wait(timeout=producer_timeout)
            assert producer_status == 0
            status = service.wait(timeout=5)
            assert status == (3 if failure_sample else 0), status
        except BaseException:
            failed = True
            raise
        finally:
            if input_write is not None:
                os.close(input_write)
            try:
                if producer is not None:
                    if producer_status is None:
                        producer_status = producer.poll()
                    if producer_status is None:
                        producer.kill()
                        producer.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired) as error:
                if not failed:
                    raise
                print(f"Producer cleanup failed: {error}", file=sys.stderr)
            finally:
                broker_status = service.poll()
                if broker_status is None:
                    service.kill()
                    service.wait(timeout=4)
                for reader in readers:
                    reader.join(timeout=4)
                if failed:
                    last = next((row for row in reversed(telemetry) if row.get("type") == "sample"), {})
                    terminal = next((row for row in reversed(telemetry) if row.get("type") == "summary"), {})
                    print(
                        f"Application example failed: producer exit={producer_status}, "
                        f"broker exit before cleanup={broker_status}, receipts={len(receipts)}, "
                        f"last sequence={last.get('sequence')}, reason={last.get('reason')}, "
                        f"phase={terminal.get('phase')}, input_error={terminal.get('input_error')}, "
                        f"output_error={terminal.get('output_delivery_error')}", file=sys.stderr
                    )
                    producer_log.seek(0)
                    for line in producer_log.readlines()[-6:]:
                        print(line.rstrip(), file=sys.stderr)
                    broker_log.seek(0)
                    diagnostics = [line for line in broker_log if '"type":"phase_timing"' not in line]
                    for line in diagnostics[-4:]:
                        print(line.rstrip(), file=sys.stderr)

    if recording:
        recording.write_text("".join(json.dumps(row) + "\n" for row in telemetry))
    assessment = assess_receipts(telemetry, receipts)
    assert assessment["status"] == ("fail" if failure_sample else "pass"), assessment
    expected_outputs = count - bool(failure_sample)
    assert assessment["identity_matches"] == expected_outputs and assessment["late_receipts"] == 0, assessment
    if failure_sample:
        assert any(row.get("sequence") == failure_sample and row.get("event") == "output_stopped" and
                   row.get("reason") == "baseline_application_output_rejected" for row in telemetry)
    authority = [row for _, row in receipts]
    assert telemetry[0]["schema"] == 3
    assert telemetry[-1]["delivered_outputs"] == expected_outputs
    assert telemetry[-1]["input_error"] is None
    assert telemetry[-1]["decision_deadline_misses"] == 0
    if timing:
        assert (telemetry[0]["period_ms"], telemetry[0]["deadline_ms"]) == timing
        assert telemetry[0]["ipc_budget_ms"] == 0.75 * timing[1]
    assert [row["sequence"] for row in authority] == list(range(1, expected_outputs + 1))
    run_id = telemetry[0]["producer_run_id"]
    input_times = {row["sequence"]: row["acquired_ns"] for row in telemetry if row["type"] == "sample"}
    for row in authority:
        assert row["type"] == "authoritative_output" and row["schema"] == 2
        assert row["producer_run_id"] == run_id
        assert row["contract_id"] == telemetry[0]["contract_id"]
        assert "position_m" not in row
        assert row["output_generation"] == (0 if row["output_artifact"] == "baseline" else 1)
        if profile == "temperature":
            assert row["unit"] == telemetry[0]["unit"] == "degC"
            elapsed_s = (input_times[row["sequence"]] - input_times[1]) / 1e9
            assert 21.99 <= row["value"] <= 22.01 + 0.2 * elapsed_s and abs(row["rate_per_s"]) <= 2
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


def exercise(build, profile, *, check=False, recording=None, timing=None):
    with tempfile.TemporaryDirectory(prefix="shadow-app-", dir="/tmp") as temp:
        directory = Path(temp)
        durable = directory / "state" if profile == "temperature" else None
        authority, result = run(build, profile, directory, build / f"{profile}.manifest",
                                durable, bool(durable), recording=recording, timing=timing)
        assert result["outcome"] == "committed"
        assert authority[0]["output_artifact"] == "baseline"
        assert authority[-1]["output_artifact"] == f"{profile}-candidate"
        if profile == "temperature":
            if check:
                restarted, _ = run(build, profile, directory, durable=durable, timing=timing)
                assert {row["output_artifact"] for row in restarted} == {"temperature-candidate"}
        else:
            bad = manifest_copy(build, profile, directory, argc="1", arg_0="13")
            authority, result = run(build, profile, directory, bad, expected_status=3, timing=timing)
            assert result["outcome"] == "rolled_back" and result["reason"] == "application_output_rejected"
            assert any(row["output_artifact"] == "interlock-candidate" for row in authority)
            assert authority[-1]["output_artifact"] == "baseline"
            if check:
                state = directory / "args-state"
                # Both the empty argument and the argument containing whitespace
                # and an equals sign must survive initial deploy and state recovery.
                recipe = manifest_copy(build, profile, directory, argc="3", arg_0="27",
                                       arg_1="  recipe=qa  ", arg_2="")
                _, committed = run(build, profile, directory, recipe, state, True, timing=timing)
                assert committed["outcome"] == "committed"
                restarted, _ = run(build, profile, directory, durable=state, failure_sample=27,
                                   worker_args=("99",), timing=timing)
                assert {row["output_artifact"] for row in restarted} == {"interlock-candidate"}
                initial, _ = run(build, profile, directory, failure_sample=4, worker_args=("4",), timing=timing)
                assert {row["output_artifact"] for row in initial} == {"baseline"}
        if check:
            for changes, reason in [
                ({"contract": "other-application-v1"}, "manifest_contract_mismatch"),
                ({"output_size": "64"}, "manifest_application_schema_mismatch"),
                ({"argc": "1"}, "manifest_worker_arguments_invalid"),
                ({"argc": "1", "arg_0": "\x01"}, "manifest_worker_arguments_invalid"),
                ({"executable": str(build / "shadow-worker")}, "Worker handshake failed"),
            ]:
                bad = manifest_copy(build, profile, directory, **changes)
                authority, result = run(build, profile, directory, bad, expected_status=2, timing=timing)
                assert result["outcome"] == "rejected" and result["reason"] == reason
                assert {row["output_artifact"] for row in authority} == {"baseline"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["temperature", "interlock"])
    parser.add_argument("--build-dir", type=Path, default=Path("build"))
    parser.add_argument("--recording", type=Path, help="save broker telemetry as JSON Lines")
    parser.add_argument("--check", action="store_true", help="also exercise incompatible contracts and restart")
    args = parser.parse_args()
    exercise(args.build_dir.resolve(), args.profile, check=args.check, recording=args.recording)


if __name__ == "__main__":
    main()
