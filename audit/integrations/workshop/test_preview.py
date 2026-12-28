import unittest
import preview

class PreviewTests(unittest.TestCase):
    def test_escaping_and_boundaries(self):
        evil = "</pre><img src=x onerror=alert(1)>"
        report = {
            "witness": {
                "atlas_counts": {"regression": 1},
                "atlas_cases": [{"case_id": evil}],
                "eaiv": {"passed": False, "compatibility": {"level": "comparable"}, "issues": [evil]},
            },
            "skeptic": [evil], "inventor": [evil],
            "sha256": {"atlas_paired": "abc", "eaiv_comparison": "def"},
        }
        doc = preview.render(report)
        self.assertNotIn(evil, doc)
        self.assertEqual(doc.count("&lt;/pre&gt;&lt;img"), 4)
        self.assertIn("default-src 'none'", doc)
        self.assertNotIn("<script", doc.lower())
        self.assertNotIn("<form", doc.lower())
        self.assertIn("Build relationship unverified", doc)
        self.assertIn("not agents", doc)
        self.assertNotIn("Synthetic demo label.", doc)
        self.assertIn("Synthetic demo label.", preview.render(report, True))
        self.assertIn("this is not verified", preview.render(report, True))

class PreviewCLITests(unittest.TestCase):
    def test_demo_and_no_overwrite(self):
        import pathlib, subprocess, sys, tempfile
        root = pathlib.Path(__file__).parent
        with tempfile.TemporaryDirectory() as tmp:
            output = pathlib.Path(tmp) / "preview.html"
            cmd = [
                sys.executable, str(root / "preview.py"), "--synthetic-demo",
                str(root / "fixtures" / "atlas-synthetic-paired.csv"),
                str(root / "fixtures" / "eaiv-synthetic-comparison.json"), str(output),
            ]
            first = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            original = output.read_text(encoding="utf-8")
            self.assertIn("Synthetic demo label.", original)
            second = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), original)
