"""Exercise subsequent transactions and recovery with real host workers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import deployment_hook

BUILD = deployment_hook.BUILD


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
                "--samples", "240", "--period-ms", "100", "--deadline-ms", "75",
                "--qualify", "2", "--probation", "10", *options]

    def start(self, *options, control_stdin=False):
        with self.log.open("w") as log:
            process = subprocess.Popen(self.command(*options),
                                       stdin=subprocess.PIPE if control_stdin else subprocess.DEVNULL, stdout=log)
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

    def current(self):
        response = subprocess.check_output([str(BUILD / "shadowctl"), "--socket",
                                            str(self.endpoint), "current"], text=True)
        return json.loads(response)["incumbent"]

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
                    observed.append((time.monotonic_ns(), json.loads(line)))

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
            self.assertTrue(all(received_ns < row["deadline_ns"] for received_ns, row in observed))
            self.assertTrue(any(row["source"] == "candidate" and row["output_artifact"] == incumbent
                                for _, row in observed))
            self.assertEqual(observed[-1][1]["output_artifact"], incumbent)
            self.assertEqual(observed[-1][1]["source"], "baseline")

    def test_recovered_worker_uses_recorded_mode_and_fault_argument(self):
        process = self.start("--initialize-state")
        delayed_failure = self.manifest("delayed", artifact="delayed",
                                        mode="crash", fault_after=30)
        incumbent = self.result(delayed_failure, 0)["incumbent"]
        self.stop(process)
        restarted = self.start()
        self.assertEqual(self.current(), incumbent)
        stop = self.wait_for(lambda row: row.get("event") == "output_stopped")
        self.assertEqual(stop["sequence"], 30)
        self.assertEqual(stop["reason"], "baseline_worker_disconnected")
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
        second = self.result(v2, 0)["incumbent"]
        self.assertEqual(second["generation"], 1)
        promoted = self.wait_for(lambda row: row.get("event") == "candidate_committed")
        incumbent = self.wait_for(lambda row: row.get("sequence", 0) > promoted["sequence"])
        self.assertEqual(promoted["candidate_pid"], incumbent["baseline_pid"])
        crash = self.manifest("crash", artifact="crash", mode="crash",
                              fault_after=incumbent["sequence"] + 8)
        rolled_back = self.result(crash, 3)
        self.assertEqual(rolled_back["incumbent"], second)
        failure = self.wait_for(lambda row: row.get("event") == "candidate_rolled_back")
        self.assertEqual(failure["output_artifact"], second)
        shutil.copy2(BUILD / "shadow-worker", executable)
        third = self.result(v3, 0)["incumbent"]
        self.assertEqual(third["generation"], 3)
        self.assertNotEqual(second["object"], third["object"])
        self.assertNotEqual((self.store / second["object"]).read_bytes(),
                            (self.store / third["object"]).read_bytes())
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
