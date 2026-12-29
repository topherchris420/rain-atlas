"""Synthetic producer-format smoke tests; no shared-build claim."""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest


class ProducerExportTests(unittest.TestCase):
    def test_eaiv_export_in_preview(self):
        root = pathlib.Path(__file__).parent
        with tempfile.TemporaryDirectory() as tmp:
            output = pathlib.Path(tmp) / "preview.html"
            cmd = [
                sys.executable, str(root / "preview.py"), "--synthetic-demo",
                str(root / "fixtures" / "atlas-synthetic-paired.csv"),
                str(root / "fixtures" / "eaiv-export-e378223.json"), str(output),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = output.read_text(encoding="utf-8")
            marker = 'id="queue-eaiv-record-1"'
            self.assertEqual(doc.count(marker), 1)
            record = doc.split(marker, 1)[1].split("</article>", 1)[0]
            rows = (
                ("Suite", "&quot;tinyml&quot;"),
                ("Metric", "&quot;mean_ms&quot;"),
                ("Baseline", "10.0"),
                ("Current", "12.0"),
                ("Unit", "&quot;ms&quot;"),
                ("Percent change", "20.0"),
                ("Status", "&quot;regressed&quot;"),
                ("Provenance", "&quot;simulated&quot;"),
            )
            for label, value in rows:
                self.assertIn(f'<th scope="row">{label}</th><td>{value}</td>', record)
            self.assertNotIn('id="queue-eaiv-record-2"', doc)

    def test_atlas_demo_export_in_preview(self):
        root = pathlib.Path(__file__).resolve().parent
        repo = root.parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            pair = pathlib.Path(tmp) / "pair"
            output = pathlib.Path(tmp) / "preview.html"
            producer = subprocess.run(
                [sys.executable, "-m", "rain_atlas.cli", "review", "pair", "--demo", "--out", str(pair)],
                cwd=repo, capture_output=True, text=True,
                env={**os.environ, "PYTHONPATH": str(repo / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")})
            self.assertEqual(producer.returncode, 1, producer.stderr)
            self.assertIn('"status": "HOLD"', producer.stdout)
            changes = pair / "private" / "changes.csv"
            self.assertTrue(changes.is_file())
            cmd = [sys.executable, str(root / "preview.py"), "--synthetic-demo",
                   str(changes), str(root / "fixtures" / "eaiv-export-e378223.json"), str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = output.read_text(encoding="utf-8")
            self.assertEqual(doc.count('id="queue-atlas-record-'), 4)
            first = doc.split('id="queue-atlas-record-1"', 1)[1].split("</article>", 1)[0]
            self.assertIn("ticket-05", first)
            self.assertIn("Source change: regression", first)
            second = doc.split('id="queue-atlas-record-2"', 1)[1].split("</article>", 1)[0]
            self.assertIn("ticket-06", second)
            self.assertIn("Source change: persistent", second)
        for index, ticket in enumerate(("ticket-05", "ticket-06", "ticket-07", "ticket-09"), 1):
            record = doc.split(f'id="queue-atlas-record-{index}"', 1)[1].split("</article>", 1)[0]
            self.assertIn(ticket, record)
            self.assertIn(f"ATLAS data record {(5, 6, 7, 9)[index - 1]}", record)
    def test_eaiv_multi_status_export_in_preview(self):
        root = pathlib.Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            output = pathlib.Path(tmp) / "preview.html"
            cmd = [sys.executable, str(root / "preview.py"), "--synthetic-demo",
                   str(root / "fixtures" / "atlas-synthetic-paired.csv"),
                   str(root / "fixtures" / "eaiv-statuses-e378223.json"), str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = output.read_text(encoding="utf-8")
            self.assertEqual(doc.count('id="queue-eaiv-record-1"'), 1)
            self.assertNotIn('id="queue-eaiv-record-2"', doc)
            record = doc.split('id="queue-eaiv-record-1"', 1)[1].split("</article>", 1)[0]
            self.assertIn("EAIV changes array entry 2", record)
            rows = (("Metric", "&quot;fps&quot;"), ("Baseline", "100.0"),
                    ("Current", "50.0"), ("Percent change", "-50.0"),
                    ("Status", "&quot;regressed&quot;"), ("Provenance", "&quot;simulated&quot;"))
            for label, value in rows:
                self.assertIn(f'<th scope="row">{label}</th><td>{value}</td>', record)
            self.assertIn("EAIV labels across all changes (unverified): improved: 1; "
                          "regressed: 1; unchanged: 0; informational: 1; added: 1; "
                          "removed: 1; other / missing / non-object: 0.", doc)
            issues = doc.split('id="reported-issues"', 1)[1].split('id="review-queue"', 1)[0]
            self.assertIn("missing-metric", issues)
            self.assertIn("tinyml.gone_ms has no finite numeric candidate value.", issues)
