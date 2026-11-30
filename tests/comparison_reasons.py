"""Exercise the offline comparison report with deterministic, labelled synthetic evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PERIOD_NS = 50_000_000
DEADLINE_NS = 30_000_000
ORIGIN_NS = 8_000_000_000_000_000
INCUMBENT = {"label": "baseline", "generation": 0, "object": "baseline"}
CANDIDATE = {"label": "candidate-v2", "generation": 1, "object": "candidate-v2"}
MODEL_DIGEST = "a" * 64


def capture(directory, case):
    directory.mkdir()
    planned = 6
    acquired = {"stale": 3, "incumbent-residual": 4}.get(case, planned)
    interruption = case == "interrupted"
    model_replay = case in ("model-replay", "unmatched-model-replay")
    verdict = ("insufficient_evidence" if case in ("warming", "partial") else
               "rejected" if model_replay or case in ("residual", "late-before-residual", "dropped", "timing") else
               "incomplete" if case in ("stale", "broker-output", "interrupted", "incumbent-residual") else "eligible")
    metadata = {
        "type": "meta", "schema": 3, "backend": "synthetic-test-fixture", "application": "scalar-v1",
        "quantity": "enclosure_temperature", "unit": "degC", "contract_id": "enclosure-temp-v1",
        "deployment": "observe", "input_source": "application-pipe", "incumbent": INCUMBENT,
        "producer_run_id": "synthetic-run", "requested_inputs": planned, "period_ms": 50,
        "deadline_ms": 30, "ipc_budget_ms": 22.5, "residual_allowance": 0.5, "residual_excess_samples": 3,
    }
    rows, receipts = [metadata], []
    for seq in range(1, acquired + 1):
        offset = (seq - 1) * PERIOD_NS
        acquisition = ORIGIN_NS + offset
        baseline = {"value": 22.0, "rate_per_s": 0}
        candidate = {"value": 22.0, "rate_per_s": 0, "latency_ms": 0.2}
        event = "candidate_eligible" if verdict == "eligible" and seq == 5 else ""
        reason, check, baseline_check = ("qualification_passed" if event else ""), "ok", "ok"
        phase = "shadowing"
        if case in ("residual", "late-before-residual", "dropped") and 2 <= seq <= 4:
            candidate["value"] = 22.75
            if seq == 4:
                check = reason = "measurement_residual_exceeded"
        if case == "timing" and seq == 4:
            candidate = {"latency_ms": 22.51}
            check = reason = "deadline_exceeded"
        if model_replay:
            candidate, check = None, "not_running"
            if seq == 4:
                reason = "replay_application_output_rejected"
                rows.append({"type": "deployment", "event": "preparation_failed", "after_sequence": seq - 1,
                             "generation": 1 if case == "model-replay" else 2, "reason": reason,
                             "artifact": MODEL_DIGEST})
        if case in ("warming", "partial") and (case == "warming" or seq >= 3):
            candidate, check = None, "not_running"
        if reason and not event:
            event, phase = "candidate_rejected", "rejected"
        if case == "broker-output" and seq == acquired:
            reason, event, phase = "output_reader_disconnected", "output_stopped", "failed"
        if case == "incumbent-residual" and seq >= 2:
            baseline["value"] = 22.75
            if seq == acquired:
                baseline_check = "measurement_residual_exceeded"
                reason, event, phase = "baseline_" + baseline_check, "output_stopped", "failed"
        selected = case != "incumbent-residual" or seq != acquired
        written = selected and not (case == "broker-output" and seq == acquired)
        row = {
            "type": "sample", "sequence": seq, "acquired_ns": acquisition,
            "acquired_offset_ns": offset, "decision_offset_ns": offset + 100_000,
            "decision_latency_ms": 0.1, "publication_miss": False, "output_delivered": written,
            "output_delivery_error": reason if not written and selected else None, "source": "baseline" if written else "none",
            "output": baseline if selected else None, "output_artifact": INCUMBENT if selected else None,
            "staged_artifact": None if model_replay else CANDIDATE, "baseline_check": baseline_check,
            "input": 22.0, "baseline": baseline, "candidate": candidate, "candidate_check": check,
            "generation": 1, "phase": phase, "event": event, "reason": reason,
        }
        if not (case == "dropped" and seq == 3):
            rows.append(row)
        receipt_time = acquisition + DEADLINE_NS + 100_000 if case in ("late", "late-before-residual") and seq == 3 else acquisition + 200_000
        if written and not (case in ("missing", "truncated-missing") and seq == 2):
            record = {
                "type": "authoritative_output", "schema": 2, "sequence": seq,
                "producer_run_id": "synthetic-run", "source": "baseline", "contract_id": "enclosure-temp-v1",
                "output_artifact": "baseline", "output_generation": 0, "unit": "degC",
                "deadline_ns": acquisition + DEADLINE_NS, **baseline,
            }
            receipts.append(f"{receipt_time} {json.dumps(record)}\n")
    delivered = acquired - (case in ("broker-output", "incumbent-residual"))
    selected_count = acquired - (case == "incumbent-residual")
    rows.append({
        "type": "summary", "phase": "failed" if case in ("stale", "broker-output") else phase,
        "acquired_inputs": acquired, "selected_outputs": selected_count, "delivered_outputs": delivered,
        "last_selected_sequence": selected_count, "last_delivered_sequence": delivered, "comparison_verdict": verdict,
        "timing_origin_ns": ORIGIN_NS, "skipped_nominal_slots": 0, "interrupted": interruption,
        "telemetry_records_dropped": int(case == "dropped"),
        "output_delivery_error": "output_reader_disconnected" if case == "broker-output" else None,
        "input_error": "application_input_stale" if case == "stale" else None,
    })
    if case == "truncated-missing":
        rows.pop()
    (directory / "telemetry.jsonl").write_text("".join(f"{json.dumps(row)}\n" for row in rows))
    if case != "unavailable":
        (directory / "authority.receipts").write_text("".join(receipts))
    (directory / "source-timestamps.ns").write_text(
        "".join(f"{17_750_000_000_000_000_000 + seq}\n" for seq in range(1, planned + 1)))


def cli_report(directory, *args):
    return subprocess.run([sys.executable, ROOT / "tools/comparison_report.py", directory, *args],
                          text=True, capture_output=True, timeout=10)


class ComparisonReasons(unittest.TestCase):
    def report(self, case, expected_status, category=None, sequence=None, reason=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / case
            capture(path, case)
            result = cli_report(path, "--json")
            self.assertEqual(result.returncode, expected_status, result.stderr)
            report = json.loads(result.stdout)
            human = cli_report(path)
            self.assertEqual(human.returncode, expected_status, human.stderr)
            self.assertEqual(human.stdout.splitlines(), report["lines"])
            failure = report["first_failure"]
            if category:
                self.assertEqual((failure["category"], failure["sequence"], failure["reason"]),
                                 (category, sequence, reason))
                if sequence:
                    self.assertEqual(failure["recording_source_ns_text"], str(17_750_000_000_000_000_000 + sequence))
            else:
                self.assertIsNone(failure)
            return report

    def test_scalar_residual_and_dropped_streak(self):
        for case, code, streak in (("residual", 1, 3), ("dropped", 2, None)):
            report = self.report(case, code, "semantic", 4, "measurement_residual_exceeded")
            rule = report["first_failure"]["rule"]
            self.assertEqual((rule["reference"], rule["measured"], rule["observed"], rule["absolute_residual"],
                              rule["limit"], rule["unit"], rule["consecutive"], rule["required"]),
                             ("measurement", 22.0, 22.75, 0.75, 0.5, "degC", streak, 3))
            self.assertEqual(report["first_failure"]["receipt"]["record"]["value"], 22.0)

        incumbent = self.report("incumbent-residual", 2, "semantic", 4, "baseline_measurement_residual_exceeded")
        self.assertEqual(incumbent["first_failure"]["generation"], 0)
        self.assertEqual(incumbent["first_failure"]["rule"]["consecutive"], 3)
        self.assertEqual(incumbent["first_failure"]["receipt"]["status"], "no_output")

    def test_distinct_faults_and_the_first_affected_sequence(self):
        self.report("clean", 0)
        self.report("timing", 1, "candidate_timing", 4, "deadline_exceeded")
        missing = self.report("missing", 2, "output_delivery", 2, "receiver_receipt_missing")
        self.assertEqual(missing["first_failure"]["generation"], 0)
        self.assertEqual(missing["independent_missing_receipts"], 1)
        self.report("truncated-missing", 2, "output_delivery", 2, "receiver_receipt_missing")
        late = self.report("late", 2, "output_delivery", 3, "receiver_receipt_late")["first_failure"]["receipt"]
        self.assertEqual(late["status"], "late")
        self.assertEqual((late["elapsed_ms"], late["limit_ms"], late["record"]["output_generation"]), (30.1, 30, 0))
        self.report("late-before-residual", 2, "output_delivery", 3, "receiver_receipt_late")
        self.report("broker-output", 2, "output_delivery", 6, "output_reader_disconnected")
        stale = self.report("stale", 2, "input", 4, "application_input_stale")
        self.assertEqual(stale["input_error"], "application_input_stale")
        self.assertIn("Recording source time 17750000000000000004 ns.", stale["lines"])
        self.assertEqual(stale["independent_missing_receipts"], 0)
        self.assertEqual(stale["receiver_status"], "pass")
        interrupted = self.report("interrupted", 2, "missing_evidence", None, "comparison_evidence_incomplete")
        self.assertTrue(interrupted["interrupted"])
        self.assertIn("Broker received a stop signal.", interrupted["lines"])
        self.report("warming", 2, "missing_candidate_observation", None, "candidate_observation_unavailable")
        self.report("partial", 2, "missing_candidate_observation", None, "qualification_incomplete")
        unknown = self.report("unavailable", 2, "output_delivery", None, "receipt_evidence_unavailable")
        self.assertIsNone(unknown["independent_missing_receipts"])
        self.assertIsNone(unknown["late_receipts"])

    def test_model_artifact_from_matching_preparation_failure(self):
        report = self.report("model-replay", 1, "semantic", 4, "replay_application_output_rejected")
        self.assertEqual(report["first_failure"]["artifact"], {"label": MODEL_DIGEST, "generation": 1})
        self.assertIn(f"Artifact {MODEL_DIGEST}. Selected source baseline.", report["lines"])
        self.assertIn("Rule measurement or threshold unavailable.", report["first_failure"]["details"])
        self.assertEqual(report["incumbent_receipts"], 6)
        unmatched = self.report("unmatched-model-replay", 1, "semantic", 4, "replay_application_output_rejected")
        self.assertIsNone(unmatched["first_failure"]["artifact"])


if __name__ == "__main__":
    unittest.main()
