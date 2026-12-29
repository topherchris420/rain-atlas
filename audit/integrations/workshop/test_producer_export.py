"""Pinned EAIV producer-format smoke; hypothetical inputs only."""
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
