import hashlib
import json
import unittest
from rain_atlas.review import actions
from rain_atlas.review.paired import movements
import workshop

EAIV = json.dumps({
    "baseline": "synthetic-before", "current": "synthetic-after",
    "compatibility": {"level": "caveated", "issues": ["synthetic"]},
    "passed": False, "issues": [], "changes": [],
}).encode()

class WorkshopTests(unittest.TestCase):
    def setUp(self):
        key, before, _ = actions.examples()
        _, self.raw = movements(key, before, actions.sample_update())

    def test_demo_report(self):
        report = workshop.workshop(self.raw, EAIV)
        self.assertEqual(report["witness"]["atlas_counts"], {"regression": 2, "fixed": 2, "persistent": 2, "stable": 6})
        self.assertEqual(report["sha256"]["atlas_paired"], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(report["sha256"]["eaiv_comparison"], hashlib.sha256(EAIV).hexdigest())
        self.assertIn("unverified", report["binding"])
        self.assertIn("do not authenticate", report["integrity"])

    def test_rejects_invalid_inputs(self):
        self.assertRaises(ValueError, workshop.atlas_rows, b"wrong\n")
        self.assertRaises(ValueError, workshop.atlas_rows, self.raw + self.raw.splitlines(keepends=True)[1])
        self.assertRaises(ValueError, workshop.eaiv_summary, b"{}")
        self.assertRaises(ValueError, workshop.eaiv_summary, EAIV.replace(b"caveated", b"unknown"))
        self.assertRaisesRegex(ValueError, "empty ATLAS", workshop.atlas_rows, self.raw.splitlines(keepends=True)[0])
        self.assertRaisesRegex(ValueError, "duplicate JSON", workshop.eaiv_summary, b'{"x":1,"x":2}')
        self.assertRaisesRegex(ValueError, "non-finite", workshop.eaiv_summary, b'{"x":NaN}')
        self.assertRaisesRegex(ValueError, "out of range", workshop.eaiv_summary, EAIV.replace(b'"changes": []', b'"changes": [{"current": 1e999}]'))
        self.assertRaisesRegex(ValueError, "out of range", workshop.eaiv_summary, EAIV.replace(b'"changes": []', b'"changes": [{"current": 1e-999}]'))
        self.assertRaisesRegex(ValueError, "out of range", workshop.eaiv_summary, EAIV.replace(b'"changes": []', b'"changes": [{"current": -1e-999}]'))
        data, _ = workshop.eaiv_summary(EAIV.replace(b'"changes": []', b'"changes": [{"current": 1e-300, "baseline": 0e-999}]'))
        self.assertEqual(data["changes"][0]["current"], 1e-300)
        self.assertEqual(data["changes"][0]["baseline"], 0.0)


    def test_parse_errors_name_input(self):
        for raw in (b"wrong\n", b"\xff"):
            with self.assertRaisesRegex(ValueError, "ATLAS paired CSV"):
                workshop.workshop(raw, EAIV)
        for raw in (b"not JSON", b"\xff"):
            with self.assertRaisesRegex(ValueError, "EAIV comparison JSON"):
                workshop.workshop(self.raw, raw)


import pathlib
import subprocess
import sys
import tempfile

class WorkshopCLITests(unittest.TestCase):
	def test_cli_success_and_failure(self):
		key, before, _ = actions.examples()
		_, raw = movements(key, before, actions.sample_update())
		with tempfile.TemporaryDirectory() as tmp:
			paired = pathlib.Path(tmp) / "changes.csv"
			comparison = pathlib.Path(tmp) / "comparison.json"
			paired.write_bytes(raw)
			comparison.write_bytes(EAIV)
			cmd = [sys.executable, str(pathlib.Path(workshop.__file__)), str(paired), str(comparison)]
			result = subprocess.run(cmd, capture_output=True, text=True, check=False)
			self.assertEqual(result.returncode, 0, result.stderr)
			self.assertIn("unverified", json.loads(result.stdout)["binding"])
			comparison.write_bytes(b"x" * (workshop.LIMIT + 1))
			result = subprocess.run(cmd, capture_output=True, text=True)
			self.assertEqual(result.returncode, 2)
			self.assertEqual(result.stdout, "")
			self.assertIn("exceeds", result.stderr)
			comparison.write_bytes(b"not JSON")
			result = subprocess.run(cmd, capture_output=True, text=True)
			self.assertEqual(result.returncode, 2)
			self.assertEqual(result.stdout, "")
			self.assertIn("EAIV comparison JSON", result.stderr)
			self.assertNotIn(str(comparison), result.stderr)


class EAIVFixtureTests(unittest.TestCase):
    def test_generated_synthetic_comparison(self):
        key, before, _ = actions.examples()
        _, raw = movements(key, before, actions.sample_update())
        fixture = (pathlib.Path(__file__).parent / "fixtures" / "eaiv-synthetic-comparison.json").read_bytes()
        report = workshop.workshop(raw, fixture)
        eaiv = report["witness"]["eaiv"]
        self.assertFalse(eaiv["passed"])
        self.assertEqual(eaiv["changes"][0]["status"], "regressed")
        self.assertEqual(eaiv["changes"][0]["provenance"], "simulated")
        self.assertEqual(eaiv["changes"][0]["change_pct"], 20.0)
        self.assertEqual(report["sha256"]["eaiv_comparison"], hashlib.sha256(fixture).hexdigest())
        self.assertIn("unverified", report["binding"])
