import tempfile
import unittest
from pathlib import Path

import launcher

FIXTURES = Path(__file__).parent / "fixtures"

class LauncherTests(unittest.TestCase):
    def test_bom_inputs_unicode_paths_and_no_overwrite(self):
        a = str(FIXTURES / "atlas-synthetic-paired.csv")
        e = str(FIXTURES / "eaiv-synthetic-comparison.json")
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "case café"
            folder.mkdir()
            atlas = folder / "atlas input.csv"
            eaiv = folder / "eaiv input.json"
            atlas.write_bytes(b"\xef\xbb\xbf" + Path(a).read_bytes())
            eaiv.write_bytes(b"\xef\xbb\xbf" + Path(e).read_bytes())
            a, e = str(atlas), str(eaiv)
            out = str(folder / "review.html")
            ok, msg = launcher.generate(a, e, out, "1", "", True)
            self.assertTrue(ok, msg)
            html = Path(out).read_text(encoding="utf-8")
            self.assertIn("Synthetic demo label", html)
            self.assertIn("ticket-05", html)
            self.assertIn("tinym", html)
            ok, msg = launcher.generate(a, e, out, "1", "", False)
            self.assertFalse(ok)
            self.assertIn("HTML output", msg)
            self.assertIn("already exists", msg)
            self.assertNotIn("may be incomplete", msg)
            self.assertEqual(Path(out).read_text(encoding="utf-8"), html)

    def test_validation(self):
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / "x.html")
            for page in ("0", "x", "9" * 10000):
                ok, msg = launcher.generate("a", "b", out, page, "", False)
                self.assertFalse(ok)
                self.assertIn("page", msg.lower())
                self.assertFalse(Path(out).exists())
            ok, msg = launcher.generate("", "b", out, "1", "", False)
            self.assertFalse(ok)
            self.assertIn("choose", msg.lower())
            self.assertFalse(Path(out).exists())
            ok, msg = launcher.generate("missing", "b", out, "1", "", False)
            self.assertFalse(ok)
            self.assertIn("ATLAS paired input", msg)
            self.assertFalse(Path(out).exists())

    def test_optional_xml(self):
        a = str(FIXTURES / "atlas-synthetic-paired.csv")
        e = str(FIXTURES / "eaiv-synthetic-comparison.json")
        with tempfile.TemporaryDirectory() as d:
            xml = Path(d) / "tests.xml"
            xml.write_text('<testsuites><testsuite><testcase name="example"/></testsuite></testsuites>', encoding="utf-8")
            out = Path(d) / "with.html"
            ok, msg = launcher.generate(a, e, str(out), "1", str(xml), False)
            self.assertTrue(ok, msg)
            self.assertIn("Pytest XML inventory", out.read_text(encoding="utf-8"))
            xml.write_text("<", encoding="utf-8")
            out = Path(d) / "bad.html"
            ok, msg = launcher.generate(a, e, str(out), "1", str(xml), False)
            self.assertFalse(ok)
            self.assertTrue(msg)
            self.assertFalse(out.exists())

    def test_expected_digests(self):
        import hashlib
        a = str(FIXTURES / "atlas-synthetic-paired.csv")
        e = str(FIXTURES / "eaiv-synthetic-comparison.json")
        ah = hashlib.sha256(Path(a).read_bytes()).hexdigest()
        eh = hashlib.sha256(Path(e).read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            xml = Path(d) / "tests.xml"
            xml.write_text("<testsuites><testsuite><testcase name='x'/></testsuite></testsuites>", encoding="utf-8")
            xh = hashlib.sha256(xml.read_bytes()).hexdigest()
            out = Path(d) / "checked.html"
            ok, msg = launcher.generate(a, e, str(out), "1", str(xml), False, ah, eh, xh)
            self.assertTrue(ok, msg)
            self.assertTrue(out.exists())
            out = Path(d) / "rejected.html"
            bad = "0" * 64
            for hashes in ((bad, eh, xh), (ah, bad, xh), (ah, eh, bad), ("bad", eh, xh)):
                ok, msg = launcher.generate(a, e, str(out), "1", str(xml), False, *hashes)
                self.assertFalse(ok, hashes)
                self.assertTrue(msg)
                self.assertFalse(out.exists())
            ok, msg = launcher.generate(a, e, str(out), "1", "", False, "", "", xh)
            self.assertFalse(ok)
            self.assertTrue(msg)
            self.assertFalse(out.exists())

    def test_bundled_demo_is_independent_and_never_overwrites(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "review demo café.html"
            previous = os.getcwd()
            try:
                os.chdir(d)
                ok, msg = launcher.generate_demo(str(out))
            finally:
                os.chdir(previous)
            self.assertTrue(ok, msg)
            html = out.read_text(encoding="utf-8")
            self.assertIn("Synthetic demo label", html)
            self.assertIn("ticket-05", html)
            self.assertIn("tinyml", html)
            ok, msg = launcher.generate_demo(str(out))
            self.assertFalse(ok)
            self.assertIn("already exists", msg)
            self.assertEqual(out.read_text(encoding="utf-8"), html)
            ok, msg = launcher.generate_demo("")
            self.assertFalse(ok)
            self.assertTrue(msg)
