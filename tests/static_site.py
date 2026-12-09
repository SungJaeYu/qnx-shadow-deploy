#!/usr/bin/env python3
"""Check the static Workbench build against the committed evidence."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class StaticSite(unittest.TestCase):
    def test_build_lists_verified_recordings_with_relative_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "site"
            subprocess.run([sys.executable, str(ROOT / "tools/build_static_site.py"), str(out)], check=True)
            html = (out / "index.html").read_text()
            self.assertIn('data-static-catalog="recordings/catalog.json"', html)
            self.assertNotIn('src="/', html)
            self.assertNotIn('href="/', html)
            catalog = json.loads((out / "recordings/catalog.json").read_text())
            self.assertEqual([item["id"] for item in catalog], ["rejection", "rollback"])
            for item in catalog:
                self.assertTrue((out / item["file"]).is_file(), item["file"])
                if "report" in item:
                    self.assertTrue((out / item["report"]).is_file(), item["report"])
            self.assertIn("12/12 incumbent outputs on time", catalog[0]["receiver"])
            self.assertIn("100/100 outputs received", catalog[1]["receiver"])

    def test_existing_output_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run([sys.executable, str(ROOT / "tools/build_static_site.py"), temp],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already exists", result.stderr)


if __name__ == "__main__":
    unittest.main()
