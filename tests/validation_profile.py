"""Run with Python and PyYAML on the host."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit(77)  # The host YAML authoring tool is optional.

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from compile_validation_profile import compile_profile


class ValidationProfile(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "rules.yaml"
        self.doc = yaml.safe_load((ROOT / "examples/scalar_replay/validation.yaml").read_text())
        self.doc["base_profile"] = str(ROOT / "examples/scalar_replay/profile.conf")

    def compile(self):
        self.path.write_text(yaml.safe_dump(self.doc))
        return compile_profile(self.path)

    def test_scalar_name_and_window(self):
        self.assertIn("validation.pressure_tracking=f64le 0 input f64le 0 0.5 10 3 reject_candidate kPa", self.compile())
        rule = self.doc["validation"]["rules"][0]
        for section, field, value in (("compare", "actual", "candidate.typo"),
                                      ("violation", "unit", "psi"),
                                      ("trigger", "min_violations", 11)):
            with self.subTest(section=section):
                saved = copy.copy(rule[section])
                rule[section][field] = value
                with self.assertRaises(ValueError):
                    self.compile()
                rule[section] = saved

    def test_custom_output_layout(self):
        self.doc["base_profile"] = str(ROOT / "examples/interlock/profile.conf")
        self.doc["fields"] = {
            "input": {"latch": {"type": "u8", "offset": 1, "unit": "code"}},
            "output": {"status": {"type": "u8", "offset": 0, "unit": "code"}},
        }
        rule = self.doc["validation"]["rules"].pop()
        self.doc["validation"]["rules"] = [rule]
        rule["compare"].update(actual="candidate.status", reference="baseline.status")
        rule["violation"].update(above=0, unit="code")
        self.assertIn("u8 0 baseline u8 0 0 1 1 hold_promotion code", self.compile())
        rule["action"] = "record_only"
        self.assertIn("record_only code", self.compile())
        rule["compare"]["reference"] = "input.latch"
        self.assertIn("u8 0 input u8 1", self.compile())


if __name__ == "__main__":
    unittest.main()
