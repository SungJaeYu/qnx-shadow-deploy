"""Exercise subsequent transactions and recovery with real host workers."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import deployment_hook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from live_range_example import monotonic_ns

BUILD = deployment_hook.BUILD
FSYNC_FIXTURE = (Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 and Path(sys.argv[1]).is_file()
                 else None)


class RollingService(unittest.TestCase):
    manifest = deployment_hook.DeploymentHook.manifest
    hook = deployment_hook.DeploymentHook.hook
    wait_for = deployment_hook.DeploymentHook.wait_for
    stop = staticmethod(deployment_hook.DeploymentHook.stop)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="shr-", dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.endpoint = self.root / "control"
        self.log = self.root / "broker.log"
        self.store = self.root / "state"
        self.config = self.root / "service.conf"
        self.config.write_text(f"deployment=durable\nstate_directory={self.store}\n")
        self.template = dict(line.split("=", 1) for line in
                             (BUILD / "candidate.manifest").read_text().splitlines())
        self.template.update(executable=str(BUILD / "shadow-candidate"), replay_samples="4")

    def command(self, *options):
        return [str(BUILD / "shadow-demo"), "--worker", str(BUILD / "shadow-worker"),
                "--config", str(self.config), "--control-socket", str(self.endpoint),
                *([] if "--until-stopped" in options else ["--samples", "240"]), "--period-ms", "100", "--deadline-ms", "75",
                "--qualify", "2", "--probation", "10", *options]

    def start(self, *options, control_stdin=False, env=None):
        with self.log.open("w") as log:
            process = subprocess.Popen(self.command(*options),
                                       stdin=subprocess.PIPE if control_stdin else subprocess.DEVNULL,
                                       stdout=log, env=env)
        if process.stdin:
            self.addCleanup(process.stdin.close)
        self.addCleanup(self.stop, process)
        self.wait_for(lambda row: row.get("sequence") == 8)
        return process

    def result(self, manifest, expected_code):
        process = self.hook(manifest)
        stdout, _ = process.communicate(timeout=8)
        self.assertEqual(process.returncode, expected_code, stdout)
        return json.loads(stdout)

    def current_result(self):
        response = subprocess.check_output([str(BUILD / "shadowctl"), "--socket",
                                            str(self.endpoint), "current"], text=True)
        return json.loads(response)

    def current(self):
        return self.current_result()["incumbent"]

    def inject_fsync(self, mode):
        if FSYNC_FIXTURE is None:
            self.skipTest("directory fsync fixture required")
        loader = "DYLD_INSERT_LIBRARIES" if sys.platform == "darwin" else "LD_PRELOAD"
        env = dict(os.environ)
        injected = str(FSYNC_FIXTURE)
        if env.get(loader):
            injected += ":" + env[loader]
        env[loader] = injected
        # The fixture intentionally precedes other interceptors in this child.
        options = env.get("ASAN_OPTIONS", "")
        env["ASAN_OPTIONS"] = (options + ":" if options else "") + "verify_asan_link_order=0"
        self.arm = self.root / "arm"
        self.ready = self.root / "sync-done"
        self.release = self.root / "release"
        env.update(SHADOW_TEST_STATE_DIR=str(self.store), SHADOW_TEST_FSYNC_ARM=str(self.arm),
                   SHADOW_TEST_FSYNC_READY=str(self.ready), SHADOW_TEST_FSYNC_RELEASE=str(self.release),
                   SHADOW_TEST_FSYNC_MODE=mode)
        self.addCleanup(self.release.touch)
        return env

    def wait_for_sync(self):
        deadline = time.monotonic() + 4
        while not self.ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.ready.exists(), "broker did not reach the state I/O fixture")

    def wait_for_objects(self, expected):
        deadline = time.monotonic() + 2
        while True:
            observed = {path.name for path in self.store.glob("object-*")}
            if observed == expected or time.monotonic() >= deadline:
                self.assertEqual(observed, expected)
                return
            time.sleep(0.01)

    def test_resident_rolling_commit_and_shutdown(self):
        self.config.write_text("deployment=continuous\n")
        process = self.start("--until-stopped")
        selected = self.result(self.manifest("resident", artifact="resident-v2"), 0)
        self.assertEqual(self.current(), selected["incumbent"])
        self.stop(process)
        self.assertEqual(process.returncode, 130)
        self.assertFalse(self.endpoint.exists())
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(rows[0]["run_until_stopped"])
        self.assertIsNone(rows[-1]["requested_inputs"])
        self.assertIsNone(rows[-1]["unprocessed_inputs"])
        self.assertEqual(rows[-1]["selected_outputs"], rows[-1]["acquired_inputs"])

    def test_legacy_socket_uses_no_sidecar_and_refuses_rolling_contender(self):
        self.config.write_text("deployment=single\n")
        self.start()
        lease = Path(str(self.endpoint) + ".lock")
        self.assertFalse(lease.exists())
        self.config.write_text("deployment=continuous\n")
        contender = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(contender.returncode, 2)
        self.assertIn("cannot bind control socket", contender.stderr)
        ordinary = self.result(self.manifest("legacy", protocol=1), 2)
        self.assertNotIn("incumbent", ordinary)

    def test_restart_preserves_socket_with_different_recorded_identity(self):
        self.config.write_text("deployment=continuous\n")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
            foreign.bind(str(self.endpoint))
        original = self.endpoint.lstat()
        lease = Path(str(self.endpoint) + ".lock")
        lease.write_bytes(struct.pack("=QQ", original.st_dev, original.st_ino ^ 1))

        refused = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("cannot bind control socket", refused.stderr)
        self.assertEqual(self.endpoint.lstat().st_ino, original.st_ino)

    def test_restart_preserves_listener_with_matching_recorded_identity(self):
        self.config.write_text("deployment=continuous\n")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
            foreign.bind(str(self.endpoint))
            foreign.listen()
            original = self.endpoint.lstat()
            lease = Path(str(self.endpoint) + ".lock")
            lease.write_bytes(struct.pack("=QQ", original.st_dev, original.st_ino))

            refused = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
            self.assertEqual(refused.returncode, 2)
            self.assertIn("cannot bind control socket", refused.stderr)
            self.assertEqual(self.endpoint.lstat().st_ino, original.st_ino)

    def test_restart_preserves_non_socket_even_with_matching_recorded_identity(self):
        self.config.write_text("deployment=continuous\n")
        self.endpoint.write_text("preserve this file\n")
        original = self.endpoint.lstat()
        lease = Path(str(self.endpoint) + ".lock")
        lease.write_bytes(struct.pack("=QQ", original.st_dev, original.st_ino))

        refused = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("cannot bind control socket", refused.stderr)
        self.assertEqual(self.endpoint.lstat().st_ino, original.st_ino)
        self.assertEqual(self.endpoint.read_text(), "preserve this file\n")

    def test_unsupported_parent_barrier_refuses_initialization(self):
        env = self.inject_fsync("unsupported")
        env["SHADOW_TEST_STATE_DIR"] = str(self.root)
        self.arm.touch()
        rejected = subprocess.run(self.command("--initialize-state"), env=env,
                                  capture_output=True, text=True, timeout=3)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("state_fsync_failed", rejected.stderr)
        self.assertEqual(rejected.stdout, "")
        self.assertFalse((self.store / "current").exists())
        self.assertFalse(self.endpoint.exists())

    def test_after_rename_fsync_failure_stops_and_reconciles_actual_pointer(self):
        env = self.inject_fsync("fail")
        process = self.start("--initialize-state", env=env)
        original = self.current()
        with self.hook(self.manifest("next", artifact="v2")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            stdout, _ = pending.communicate(timeout=4)
            result = json.loads(stdout)
            self.assertEqual(pending.returncode, 6, stdout)
            self.assertEqual(result["outcome"], "indeterminate")
            self.assertEqual(result["reason"], "state_fsync_failed")
            self.assertEqual(result["incumbent"], original)
            staged = result["staged_artifact"]
        self.assertEqual(process.wait(timeout=2), 3)
        self.assertEqual({path.name for path in self.store.glob("object-*")},
                         {original["object"], staged["object"]})
        self.start()
        self.assertEqual(self.current(), staged)
        self.assertEqual({path.name for path in self.store.glob("object-*")}, {staged["object"]})

    def test_post_authorization_cancel_is_refused(self):
        env = self.inject_fsync("pause")
        process = self.start("--initialize-state", "--control-stdin", control_stdin=True, env=env)
        original = self.current()
        with self.hook(self.manifest("next", artifact="v2")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            self.wait_for_sync()
            self.assertEqual(self.current(), original)
            process.stdin.write(b"cancel\n")
            process.stdin.flush()
            self.wait_for(lambda row: row.get("reason") == "durable_commit_already_authorized")
            self.release.touch()
            stdout, _ = pending.communicate(timeout=4)
            self.assertEqual(pending.returncode, 0, stdout)
            self.assertEqual(json.loads(stdout)["incumbent"]["label"], "v2")

    def test_kill_after_durable_pointer_before_terminal_reply(self):
        env = self.inject_fsync("pause")
        process = self.start("--initialize-state", env=env)
        with self.hook(self.manifest("next", artifact="v2")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            self.wait_for_sync()
            process.kill()
            process.wait(timeout=2)
            stdout, _ = pending.communicate(timeout=3)
            self.assertEqual(pending.returncode, 5, stdout)
            self.assertEqual(json.loads(stdout)["outcome"], "unknown")
        self.start()
        self.assertEqual(self.current()["label"], "v2")

    def test_stalled_object_cleanup_does_not_hide_committed_result(self):
        env = self.inject_fsync("unlink")
        self.start("--initialize-state", env=env)
        original = self.current()
        with self.hook(self.manifest("next", artifact="v2")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            self.wait_for_sync()
            stdout, _ = pending.communicate(timeout=2)
            self.assertEqual(pending.returncode, 0, stdout)
            committed = json.loads(stdout)["incumbent"]
        self.assertEqual(self.current(), committed)
        handoff = self.wait_for(lambda row: row.get("output_artifact") == committed and row.get("source") == "baseline")
        for sequence in range(handoff["sequence"] + 1, handoff["sequence"] + 4):
            row = self.wait_for(lambda row: row.get("sequence") == sequence)
            self.assertEqual(row["output_artifact"], committed)
            self.assertFalse(row["publication_miss"])
            self.assertIsNotNone(row["output"])
        later = self.manifest("later", artifact="v3")
        refused = self.result(later, 4)
        self.assertEqual(refused["reason"], "deployment_cleanup_pending")
        self.assertTrue((self.store / original["object"]).exists())
        self.release.touch()
        self.wait_for_objects({committed["object"]})
        self.assertEqual(self.result(later, 0)["incumbent"]["label"], "v3")

    def test_stalled_object_cleanup_does_not_hide_rolled_back_result(self):
        env = self.inject_fsync("unlink")
        process = self.start("--initialize-state", "--control-stdin", control_stdin=True, env=env)
        original = self.current()
        proposed = self.manifest("cancel", artifact="cancelled")
        with self.hook(proposed) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            process.stdin.write(b"cancel\n")
            process.stdin.flush()
            self.wait_for_sync()
            stdout, _ = pending.communicate(timeout=2)
            self.assertEqual(pending.returncode, 3, stdout)
            self.assertEqual(json.loads(stdout)["incumbent"], original)
        stopped = self.wait_for(lambda row: row.get("event") == "candidate_cancelled")
        self.assertEqual(stopped["output_artifact"], original)
        self.assertEqual(self.result(proposed, 4)["reason"], "deployment_cleanup_pending")
        self.release.touch()

    def test_blocked_publication_has_a_bounded_broker_outcome(self):
        env = self.inject_fsync("pause")
        process = self.start("--initialize-state", env=env)
        with self.hook(self.manifest("next", artifact="v2"), timeout_ms=10000) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.arm.touch()
            self.wait_for_sync()
            stdout, _ = pending.communicate(timeout=8)
            result = json.loads(stdout)
            self.assertEqual(pending.returncode, 6, stdout)
            self.assertEqual(result["outcome"], "indeterminate")
            self.assertEqual(result["reason"], "state_pointer_publication_timeout")
            self.release.touch()
        self.assertEqual(process.wait(timeout=2), 3)

    def test_continuous_deployment_uses_active_worker_and_resets_on_restart(self):
        self.config.write_text("deployment=continuous\n")
        process = self.start()
        first = self.manifest("first", artifact="v2")
        later = self.manifest("later", artifact="v3")
        self.assertEqual(self.result(first, 0)["incumbent"]["label"], "v2")
        self.assertEqual(self.result(later, 0)["incumbent"]["label"], "v3")
        self.assertEqual(self.current()["label"], "v3")
        self.stop(process)
        self.start()
        self.assertEqual(self.current()["label"], "baseline")

    def test_cancel_after_first_commit_keeps_incumbent(self):
        process = self.start("--initialize-state", "--control-stdin", control_stdin=True)
        incumbent = self.result(self.manifest("first", artifact="v2"), 0)["incumbent"]
        with self.hook(self.manifest("cancel", artifact="v3")) as pending:
            self.wait_for(lambda row: row.get("generation") == 2 and row.get("event") == "candidate_promoted")
            process.stdin.write(b"cancel\n")
            process.stdin.flush()
            stdout, _ = pending.communicate(timeout=3)
            self.assertEqual(pending.returncode, 3, stdout)
            result = json.loads(stdout)
            self.assertEqual(result["reason"], "operator_cancelled")
            self.assertEqual(result["incumbent"], incumbent)
        self.assertEqual(self.current(), incumbent)

    @unittest.skipIf(os.geteuid() == 0, "filesystem permission error needs an unprivileged user")
    def test_pointer_preparation_failure_rolls_back_and_keeps_committed_state(self):
        self.start("--initialize-state")
        incumbent = self.current()
        with self.hook(self.manifest("write-failure")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_promoted")
            self.store.chmod(0o500)
            try:
                stdout, _ = pending.communicate(timeout=4)
                self.assertEqual(pending.returncode, 3, stdout)
                result = json.loads(stdout)
                self.assertEqual(result["reason"], "state_pointer_create_failed")
                self.assertEqual(result["incumbent"], incumbent)
            finally:
                self.store.chmod(0o700)
        self.assertEqual(self.current(), incumbent)
        self.assertEqual(self.result(self.manifest("retry"), 0)["incumbent"]["generation"], 2)

    def test_missing_or_malformed_pointer_and_reinitialization_fail_closed(self):
        def rejected(options, error):
            result = subprocess.run(self.command(*options), capture_output=True, text=True, timeout=2)
            self.assertEqual(result.returncode, 2)
            self.assertIn(error, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse(self.endpoint.exists())

        self.store.mkdir(mode=0o700)
        rejected((), "state_current_open_failed")
        rejected(("--initialize-state",), "state_initialization_requires_new_directory")
        (self.store / "current").write_text("shadow-state-1\n")
        rejected((), "state_invalid_descriptor")

    def test_plausible_descriptor_corruption_refuses_restart(self):
        process = self.start("--initialize-state")
        self.stop(process)
        pointer = self.store / "current"
        # A valid-looking artifact label change must still fail integrity checks.
        descriptor = pointer.read_bytes()
        updated = descriptor.replace(b"\nbaseline\n", b"\nchanged-label\n", 1)
        self.assertNotEqual(descriptor, updated)
        pointer.write_bytes(updated)
        rejected = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("state_descriptor_integrity_failed", rejected.stderr)
        self.assertEqual(rejected.stdout, "")

    def test_crash_before_rename_recovers_incumbent(self):
        process = self.start("--initialize-state", "--period-ms", "180", "--deadline-ms", "120")
        baseline = self.current()
        with self.hook(self.manifest("interrupted", artifact="interrupted")) as pending:
            self.wait_for(lambda row: row.get("event") == "candidate_finalizing")
            process.kill()
            process.wait(timeout=2)
            stdout, _ = pending.communicate(timeout=3)
            self.assertEqual(json.loads(stdout)["outcome"], "unknown")
        self.start()
        self.assertEqual(self.current(), baseline)
        self.assertEqual({path.name for path in self.store.glob("object-*")}, {baseline["object"]})
        self.assertFalse(list(self.store.glob("pointer-*")))

    def test_dedicated_authority_reports_one_object_per_sequence(self):
        authority_reader, authority_writer = os.pipe()
        with os.fdopen(authority_reader) as authority:
            try:
                process = subprocess.Popen(self.command("--initialize-state", "--output-fd", str(authority_writer)),
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
                                           pass_fds=(authority_writer,))
            finally:
                os.close(authority_writer)
            observed = []
            self.log.touch()

            def read_authority():
                for line in authority:
                    observed.append((monotonic_ns(), json.loads(line)))

            def read_telemetry():
                with process.stdout, self.log.open("w", buffering=1) as telemetry:
                    for line in process.stdout:
                        telemetry.write(line)

            threads = [threading.Thread(target=reader) for reader in (read_authority, read_telemetry)]
            for thread in threads:
                thread.start()
            try:
                self.wait_for(lambda row: row.get("sequence") == 8)
                incumbent = self.result(self.manifest("next", artifact="v2"), 0)["incumbent"]
                self.wait_for(lambda row: row.get("source") == "baseline" and row.get("output_artifact") == incumbent)
            finally:
                self.stop(process)
                for thread in threads:
                    thread.join(timeout=2)
            self.assertTrue(observed)
            self.assertEqual([row["sequence"] for _, row in observed], list(range(1, len(observed) + 1)))
            self.assertEqual(len({row["producer_run_id"] for _, row in observed}), 1)
            for received_ns, row in observed:
                delta_ns = received_ns - row["deadline_ns"]
                self.assertTrue(-75_000_000 <= delta_ns <= 0,
                                f"sequence {row['sequence']}: receipt minus deadline = {delta_ns} ns")
            self.assertTrue(any(row["source"] == "candidate" and row["output_artifact"] == incumbent
                                for _, row in observed))
            self.assertEqual(observed[-1][1]["output_artifact"], incumbent)
            self.assertEqual(observed[-1][1]["source"], "baseline")

    def test_recovered_worker_uses_recorded_mode_and_fault_argument(self):
        process = self.start("--initialize-state")
        # An in-band bad estimate proves both persisted arguments at a fixed input
        # boundary without depending on the ordering of peer exit and pipe closure.
        delayed_failure = self.manifest("delayed", artifact="delayed",
                                        mode="nan", fault_after=30)
        incumbent = self.result(delayed_failure, 0)["incumbent"]
        self.stop(process)
        restarted = self.start()
        self.assertEqual(self.current(), incumbent)
        before_fault = self.wait_for(lambda row: row.get("sequence") == 29)
        self.assertEqual(before_fault["output_artifact"], incumbent)
        self.assertIsNotNone(before_fault["output"])
        stop = self.wait_for(lambda row: row.get("event") == "output_stopped")
        self.assertEqual(stop["sequence"], 30)
        self.assertEqual(stop["reason"], "baseline_non_finite_output")
        self.assertIsNone(stop["output"])
        self.assertEqual(restarted.wait(timeout=2), 3)

    def test_rolling_rollback_retry_and_recovery(self):
        executable = self.root / "incoming"
        shutil.copy2(BUILD / "shadow-candidate", executable)
        v2 = self.manifest("v2", artifact="same-label", executable=str(executable))
        v3 = self.manifest("v3", artifact="same-label", executable=str(executable))
        process = self.start("--initialize-state")
        before = self.current()
        self.assertEqual(before["generation"], 0)
        self.assertEqual(self.current_result()["generation"], 0)
        second = self.result(v2, 0)["incumbent"]
        self.assertEqual(second["generation"], 1)
        second_digest = hashlib.sha256((self.store / second["object"]).read_bytes()).hexdigest()
        self.assertEqual(second_digest, hashlib.sha256(executable.read_bytes()).hexdigest())
        promoted = self.wait_for(lambda row: row.get("event") == "candidate_committed")
        incumbent = self.wait_for(lambda row: row.get("sequence", 0) > promoted["sequence"])
        self.assertEqual(promoted["candidate_pid"], incumbent["baseline_pid"])
        crash = self.manifest("crash", artifact="crash", mode="crash",
                              fault_after=incumbent["sequence"] + 8)
        rolled_back = self.result(crash, 3)
        self.assertEqual(rolled_back["incumbent"], second)
        failure = self.wait_for(lambda row: row.get("event") == "candidate_rolled_back")
        self.assertEqual(failure["output_artifact"], second)
        self.wait_for_objects({second["object"]})
        shutil.copy2(BUILD / "shadow-worker", executable)
        third = self.result(v3, 0)["incumbent"]
        self.assertEqual(third["generation"], 3)
        self.assertNotEqual(second["object"], third["object"])
        third_digest = hashlib.sha256((self.store / third["object"]).read_bytes()).hexdigest()
        self.assertEqual(third_digest, hashlib.sha256(executable.read_bytes()).hexdigest())
        self.assertNotEqual(second_digest, third_digest)
        self.wait_for_objects({third["object"]})
        self.assertEqual(self.current(), third)
        contender = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(contender.returncode, 2)
        self.assertIn("state_lock_busy", contender.stderr)
        process.kill()
        process.wait(timeout=2)
        executable.unlink()
        v3.write_text("invalid\n")
        process = self.start("--worker", str(self.root / "missing-initial-worker"))
        self.assertEqual(self.current(), third)
        self.stop(process)
        artifact = self.store / third["object"]
        artifact.chmod(0o700)
        artifact.write_bytes(b"broken")
        corruption = subprocess.run(self.command(), capture_output=True, text=True, timeout=2)
        self.assertEqual(corruption.returncode, 2)
        self.assertIn("state_object_integrity_failed", corruption.stderr)


if __name__ == "__main__":
    unittest.main()
