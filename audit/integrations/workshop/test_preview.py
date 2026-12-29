import json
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
        self.assertEqual(doc.count("&lt;/pre&gt;&lt;img"), 5)
        self.assertIn("&lt;/pre&gt;&lt;img", preview.eaiv_issues(report["witness"]["eaiv"]))
        self.assertIn("default-src 'none'", doc)
        self.assertNotIn("<script", doc.lower())
        self.assertNotIn("<form", doc.lower())
        self.assertIn("Build relationship unverified", doc)
        self.assertIn("not agents", doc)
        self.assertNotIn("Synthetic demo label.", doc)
        self.assertIn("Synthetic demo label.", preview.render(report, True))
        self.assertIn("this is not verified", preview.render(report, True))

    def test_review_queue(self):
        rows = [{"case_id": f"case-{i}", "change": "regression"} for i in range(12)]
        rows[0]["case_id"] = "<img>"
        rows[0].update({"expected_action": "expected", "expected_evidence": "<script>", "previous_action": "before", "previous_evidence": "old", "candidate_action": "after", "candidate_evidence": "new", "omitted": "private"})
        changes = [{"status": "regressed", "metric": "<script>", "baseline": 10, "current": 12}, None, {"status": "improved"}]
        changes[0].update({"absolute_change": 2, "change_pct": None, "percentage_defined": False, "direction": -1})
        queue = preview.review_queue({"atlas_cases": rows, "eaiv": {"changes": changes}})
        self.assertIn("&quot;percentage_defined&quot;: false", queue)
        self.assertIn("<h4>EAIV metric</h4>", queue)
        self.assertIn("&quot;change_pct&quot;: null", queue)
        self.assertIn("&quot;absolute_change&quot;: 2", queue)
        self.assertIn("&quot;direction&quot;: -1", queue)
        self.assertIn("Showing 10 of 12", queue)
        self.assertNotIn("case-10", queue)
        self.assertIn("2 other EAIV entries", queue)
        self.assertIn("&lt;img&gt;", queue)
        self.assertIn("&lt;script&gt;", queue)
        self.assertNotIn("<script>", queue)
        self.assertIn("&quot;current&quot;: 12", queue)
        for field in ("expected_action", "expected_evidence", "previous_action", "previous_evidence", "candidate_action", "candidate_evidence"):
            self.assertIn(f"&quot;{field}&quot;", queue)
        self.assertIn("&quot;candidate_action&quot;: &quot;after&quot;", queue)
        self.assertNotIn("private", queue)

    def test_queue_pages(self):
        rows = [{"case_id": f"case-{i:02}", "change": "regression"} for i in range(21)]
        changes = [{"status": "regressed", "metric": f"m-{i:02}"} for i in range(12)]
        witness = {"atlas_cases": rows, "eaiv": {"changes": changes}}
        first = preview.review_queue(witness)
        second = preview.review_queue(witness, 2)
        third = preview.review_queue(witness, 3)
        self.assertIn("Queue page 2 of 3", second)
        self.assertIn("Showing 10 of 21", second)
        self.assertIn("Showing 2 of 12", second)
        for token in ("case-10", "case-19", "m-10", "m-11"):
            self.assertIn(token, second)
        for token in ("case-09", "case-20", "m-09"):
            self.assertNotIn(token, second)
        self.assertIn("case-09", first)
        self.assertIn("case-20", third)
        self.assertIn("Showing 0 of 12", third)
        for page in (0, -1, 4, True, 1.5, "2"):
            with self.assertRaises(ValueError):
                preview.review_queue(witness, page)

    def test_case_comparison_preserves_missing_empty_and_escapes(self):
        row = {"case_id": "<case>", "expected_action": "review", "previous_action": "", "candidate_action": None, "expected_evidence": "<script>"}
        view = preview.case_comparison(row)
        self.assertIn("Case &quot;&lt;case&gt;&quot;", view)
        self.assertIn('<th scope="col">Expected</th><th scope="col">Previous</th><th scope="col">Candidate</th>', view)
        self.assertIn('<th scope="row">Action</th><td>&quot;review&quot;</td><td>&quot;&quot;</td><td>null<small>Exact vs expected: different; vs previous: different</small></td>', view)
        self.assertIn('&quot;&lt;script&gt;&quot;', view)
        self.assertNotIn("<script>", view)
        self.assertIn('<th scope="row">Finding</th><td>(not present)</td><td>(not present)</td><td>(not present)<small>', view)
        self.assertIn('Exact vs expected: not comparable; vs previous: not comparable</small></td>', view)

        self.assertIn('role="region" aria-label="Case comparison" tabindex="0"', view)

    def test_metric_comparison_preserves_source_values(self):
        row = {"baseline": 0, "current": None, "percentage_defined": False, "unit": "<script>", "provenance": {"source": "<img>"}}
        view = preview.metric_comparison(row)
        self.assertIn('Baseline</th><td>0</td>', view)
        self.assertIn('Current</th><td>null</td>', view)
        self.assertIn('Percent change</th><td>(not present)</td>', view)
        self.assertIn('Percentage defined</th><td>false</td>', view)
        self.assertIn("&lt;script&gt;", view)
        self.assertIn("&lt;img&gt;", view)
        self.assertNotIn("<script>", view)
        self.assertIn("not recomputed or verified", view)

    def test_exact_comparisons(self):
        row = {"expected_action": "x", "previous_action": "y", "candidate_action": "x"}
        self.assertIn("Exact vs expected: same; vs previous: different", preview.case_comparison(row))
        self.assertIn("not comparable</small></td>", preview.case_comparison({}))
        row = {"expected_action": True, "candidate_action": 1}
        self.assertEqual(preview.exact_comparison(row, "action", "expected"), "different")

    def test_queue_includes_persistent_not_fixed(self):
        rows = [{"case_id": "new", "change": "regression"}, {"case_id": "ongoing", "change": "persistent"}, {"case_id": "fixed", "change": "fixed"}, {"case_id": "stable", "change": "stable"}]
        view = preview.review_queue({"atlas_cases": rows, "eaiv": {"changes": []}})
        self.assertIn("Case &quot;new&quot;", view)
        self.assertIn("Source change: regression", view)
        self.assertIn("Case &quot;ongoing&quot;", view)
        self.assertIn("Source change: persistent", view)
        self.assertNotIn("Case &quot;fixed&quot;", view)
        self.assertNotIn("Case &quot;stable&quot;", view)

        self.assertIn("Showing 2 of 2", view)
        self.assertIn("ATLAS: regression or persistent; EAIV: regressed", view)
        self.assertIn("Source change: &lt;script&gt;", preview.case_comparison({"change": "<script>"}))

    def test_eaiv_status_counts(self):
        labels = ("improved", "regressed", "unchanged", "informational", "added", "removed")
        changes = [{"status": label} for label in labels] + [{}, None, {"status": []}, {"status": "future"}]
        counts = preview.eaiv_status_counts(changes)
        self.assertEqual(list(counts.values()), [1, 1, 1, 1, 1, 1, 4])
        self.assertEqual(sum(preview.eaiv_status_counts([]).values()), 0)
        view = preview.review_queue({"atlas_cases": [], "eaiv": {"changes": changes}})
        self.assertIn("EAIV labels across all changes (unverified)", view)
        self.assertIn("removed: 1", view)
        self.assertIn("other / missing / non-object: 4", view)
        self.assertIn("Other includes unknown or missing status", view)

    def test_escaped_unicode_review_values(self):
        value = "id\u202eabc"
        case = preview.case_comparison({"case_id": value, "candidate_action": value})
        metric = preview.metric_comparison({"metric": value})
        for view in (case, metric):
            self.assertNotIn("\u202e", view)
            self.assertIn("\\u202e", view)
        literal = preview.case_comparison({"case_id": r"id\u202eabc"})
        self.assertIn(r"id\\u202eabc", literal)

    def test_display_json_round_trip(self):
        source = {"é": ["café", "\u202e", "\u2028", "\ud800", r"\u202e", "\n"]}
        encoded = preview.display_json(source)
        self.assertIn("café", encoded)
        for code in ("\u202e", "\u2028", "\ud800", "\n"):
            self.assertNotIn(code, encoded)
        self.assertEqual(json.loads(encoded), source)

    def test_unicode_in_rendered_sources(self):
        value = "a\u202eb"
        row = {"case_id": value, "change": "regression", "candidate_action": value}
        eaiv = {"passed": False, "compatibility": {"level": "comparable"}, "changes": [{"status": "regressed", "metric": value}]}
        witness = {"atlas_counts": {}, "atlas_cases": [row], "eaiv": eaiv}
        report = {"witness": witness, "skeptic": [], "inventor": [], "sha256": {"atlas_paired": "a", "eaiv_comparison": "b"}}
        doc = preview.render(report)
        self.assertNotIn("\u202e", doc)
        self.assertEqual(doc.count(r"\u202e"), 13)

    def test_pytest_child_summary(self):
        children = [[], ["failure", "failure", "skipped", "system-out"], ["error"], ["skipped"]]
        data = {"cases": [{"children": tags} for tags in children]}
        view = preview.pytest_child_summary(data)
        for label, count in (("failure", 1), ("error", 1), ("skipped", 2), ("other", 1), ("no children", 1)):
            self.assertIn(f"{label}: {count}", view)
        self.assertIn("4 cases (unverified)", view)
        self.assertIn("Counts overlap; no children is not a pass", view)
        empty = preview.pytest_child_summary({"cases": []})
        self.assertEqual(empty.count(": 0"), 5)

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
            self.assertIn("Reported issues / review queue", original)
            second = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), original)
            invalid = output.with_name("invalid.html")
            result = subprocess.run(cmd[:-1] + [str(invalid), "--queue-page", "2"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("queue page must be between", result.stderr)
            self.assertFalse(invalid.exists())
            bad = pathlib.Path(tmp) / "bad.json"
            bad.write_bytes(b'{"baseline":"b","current":"c","compatibility":{"level":"comparable","issues":[]},"passed":false,"issues":[],"changes":[{"current":1e999}]}')
            bad_output = output.with_name("bad.html")
            result = subprocess.run(cmd[:-2] + [str(bad), str(bad_output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("out of range", result.stderr)
            self.assertFalse(bad_output.exists())
            xml = pathlib.Path(tmp) / "pytest.xml"
            xml.write_bytes(b'<testsuites><testsuite><testcase name="&lt;script&gt;"><failure message="&lt;img&gt;">secret</failure></testcase></testsuite></testsuites>')
            self.assertNotIn("Pytest XML inventory", original)
            xml_out = pathlib.Path(tmp) / "with-xml.html"
            result = subprocess.run(cmd[:-1] + ["--pytest-xml", str(xml), str(xml_out)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            page = xml_out.read_text(encoding="utf-8")
            self.assertIn("Pytest XML inventory / unverified", page)
            self.assertIn("1 case (unverified)", page)
            self.assertIn("failure: 1", page)
            self.assertIn("Direct testcase child attributes in this inventory: omitted.", page)

            self.assertIn("&lt;script&gt;", page)
            self.assertNotIn("&lt;img&gt;", page)
            self.assertNotIn("<img>", page)

            self.assertNotIn("<script>", page)
            self.assertNotIn("secret", page)
            opt_out = pathlib.Path(tmp) / "with-attrs.html"
            result = subprocess.run(cmd[:-1] + ["--pytest-xml", str(xml), "--include-pytest-child-attributes", str(opt_out)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            opt_page = opt_out.read_text(encoding="utf-8")
            self.assertIn("Direct testcase child attributes in this inventory: included by opt-in.", opt_page)
            self.assertIn("&lt;img&gt;", opt_page)
            self.assertNotIn("<img>", opt_page)
            invalid_xml_out = pathlib.Path(tmp) / "invalid-xml.html"
            missing = subprocess.run(cmd[:-1] + ["--include-pytest-child-attributes", str(invalid_xml_out)], capture_output=True, text=True)
            self.assertEqual(missing.returncode, 2, missing.stderr)
            self.assertFalse(invalid_xml_out.exists())
            for raw in (b"<!DOCTYPE testsuites><testsuites/>", b"<testsuites>"):
                xml.write_bytes(raw)
                result = subprocess.run(cmd[:-1] + ["--pytest-xml", str(xml), str(invalid_xml_out)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(invalid_xml_out.exists())


class DemoTests(unittest.TestCase):
    def test_bundled_demo_no_overwrite(self):
        import os, pathlib, subprocess, sys, tempfile
        root = pathlib.Path(__file__).resolve().parent
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "demo.html"
            cmd = [sys.executable, "-S", str(root / "demo.py"), str(out)]
            first = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            page = out.read_text(encoding="utf-8")
            self.assertIn("Synthetic demo label.", page)
            self.assertIn("Reported issues / review queue", page)
            second = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(out.read_text(encoding="utf-8"), page)
class DigestTests(unittest.TestCase):
    def test_expected_digest(self):
        import hashlib
        raw = b"example"
        digest = hashlib.sha256(raw).hexdigest()
        preview.check_expected_digest(raw, None, "input")
        preview.check_expected_digest(raw, digest.upper(), "input")
        for bad in ("", "0" * 63, "g" * 64, "0" * 65, "0" * 64):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                preview.check_expected_digest(raw, bad, "input")

    def test_digest_cli(self):
        import hashlib, pathlib, subprocess, sys, tempfile
        root = pathlib.Path(__file__).parent
        paired = root / "fixtures" / "atlas-synthetic-paired.csv"
        comparison = root / "fixtures" / "eaiv-synthetic-comparison.json"
        digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "report.html"
            xml = pathlib.Path(tmp) / "pytest.xml"
            xml.write_bytes(b"<testsuites><testsuite/></testsuites>")
            base = [sys.executable, str(root / "preview.py"),
                    str(paired), str(comparison), str(out)]
            opts = ["--pytest-xml", str(xml),
                    "--expect-paired-sha256", digest(paired).upper(),
                    "--expect-comparison-sha256", digest(comparison),
                    "--expect-pytest-sha256", digest(xml)]
            result = subprocess.run(base + opts, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            page = out.read_text(encoding="utf-8")
            self.assertIn("matched: ATLAS paired, EAIV comparison, pytest XML", page)
            self.assertIn("does not authenticate or establish a common build", page)
            again = subprocess.run(base + opts, capture_output=True, text=True)
            self.assertNotEqual(again.returncode, 0)
            self.assertEqual(out.read_text(encoding="utf-8"), page)
            out.unlink()
            plain = subprocess.run(base, capture_output=True, text=True)
            self.assertEqual(plain.returncode, 0, plain.stderr)
            self.assertIn("No SHA-256 expectations were supplied", out.read_text(encoding="utf-8"))
            out.unlink()
            partial = subprocess.run(base + ["--expect-paired-sha256", digest(paired)], capture_output=True, text=True)
            self.assertEqual(partial.returncode, 0, partial.stderr)
            partial_page = out.read_text(encoding="utf-8")
            self.assertIn("matched: ATLAS paired", partial_page)
            self.assertIn("Inputs not listed had no expected hash", partial_page)
            out.unlink()
            for flag in ("--expect-paired-sha256", "--expect-comparison-sha256",
                         "--expect-pytest-sha256"):
                result = subprocess.run(base + ["--pytest-xml", str(xml), flag, "0" * 64],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(out.exists())
            missing = subprocess.run(base + ["--expect-pytest-sha256", digest(xml)],
                                     capture_output=True, text=True)
            self.assertEqual(missing.returncode, 2, missing.stderr)
            self.assertIn("requires --pytest-xml", missing.stderr)
            self.assertFalse(out.exists())
            bad = subprocess.run(base + ["--expect-paired-sha256", "bad"],
                                 capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2, bad.stderr)
            self.assertFalse(out.exists())
class EmittedEAIVTests(unittest.TestCase):
	def test_mixed_synthetic_export(self):
		import pathlib, subprocess, sys, tempfile
		root = pathlib.Path(__file__).parent
		temp = tempfile.TemporaryDirectory()
		self.addCleanup(temp.cleanup)
		out = pathlib.Path(temp.name) / "preview.html"
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		comparison = root / "fixtures" / "eaiv-emitted-mixed-synthetic.json"
		cmd = [sys.executable, str(root / "preview.py"), "--synthetic-demo", str(paired), str(comparison), str(out)]
		result = subprocess.run(cmd, capture_output=True, text=True)
		self.assertEqual(result.returncode, 0, result.stderr)
		page = out.read_text(encoding="utf-8")
		for label in ("improved", "regressed", "unchanged", "informational", "added", "removed"):
			self.assertIn(f"{label}: 1", page)
		self.assertIn("Showing 1 of 1 selected records", page)
		data = json.loads(comparison.read_text(encoding="utf-8"))
		queue = preview.review_queue({"atlas_cases": [], "eaiv": data})
		self.assertIn("&quot;fps&quot;", queue)
		self.assertNotIn("&quot;new_ms&quot;", queue)
		self.assertIn("&quot;new_ms&quot;", page)
		self.assertIn("&quot;gone_ms&quot;", page)
		self.assertIn("<td>100.0</td>", queue)
		self.assertIn("<td>50.0</td>", queue)
		self.assertIn("<td>-50.0</td>", queue)
		issue_view = page.split("EAIV reported issues", 1)[1].split("Source streams", 1)[0]
		self.assertIn("missing-metric", issue_view)
		self.assertIn("no finite numeric candidate value", issue_view)


class ReportedIssueTests(unittest.TestCase):
    def test_bounded_and_escaped(self):
        issues = [{"message": "<script>x</script>"}] + [{"message": f"item-{n}"} for n in range(11)]
        html = preview.eaiv_issues({"issues": issues})
        self.assertIn("Showing 10 of 12", html)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("item-8", html)
        self.assertLess(html.index("item-0"), html.index("item-8"))
        self.assertNotIn("item-9", html)
        self.assertIn("unverified", html)
        self.assertIn("not a release verdict", html)

    def test_empty_missing_and_nonlist(self):
        self.assertIn("Showing 0 of 0", preview.eaiv_issues({"issues": []}))
        for data in ({}, {"issues": None}, {"issues": "no"}):
            html = preview.eaiv_issues(data)
            self.assertIn("not a list", html)
            self.assertNotIn("Showing 0 of 0", html)
class NavigationTests(unittest.TestCase):
	def test_section_links(self):
		import re
		report = {"witness": {"atlas_counts": {}, "atlas_cases": [], "eaiv": {"compatibility": {"level": "comparable"}, "passed": True, "changes": [], "issues": []}}, "skeptic": [], "inventor": [], "sha256": {}}
		for data in (None, {"cases": [], "child_attributes_included": False}):
			page = preview.render(report, pytest_data=data)
			nav = page.split('<nav aria-label="Report sections">', 1)[1].split('</nav>', 1)[0]
			links = re.findall(r'href="([^"]+)"', nav)
			expected = ["#overview", "#reported-issues", "#review-queue", "#source-streams"] + (["#pytest-inventory"] if data is not None else []) + ["#input-hashes"]
			self.assertEqual(links, expected)
			self.assertTrue(all(page.count('id="' + x[1:] + '"') == 1 for x in links))
			self.assertTrue(all('<h2 id="' + x[1:] + '" tabindex="-1">' in page for x in links))
			self.assertEqual('id="pytest-inventory"' in page, data is not None)
			self.assertLess(page.index("Build relationship unverified"), page.index("<nav "))

class IssueExcerptTests(unittest.TestCase):
	def test_length_boundary_and_escaping(self):
		import html, json
		exact = "x" * 2046
		short = preview.eaiv_issues({"issues": [exact]})
		self.assertIn(html.escape(json.dumps(exact), quote=True), short)
		self.assertNotIn("Excerpt truncated", short)
		long = "<tag>" + "x" * 2048 + "tail-sentinel"
		clipped = preview.eaiv_issues({"issues": [long]})
		prefix = html.escape(json.dumps(long)[:2048], quote=True)
		self.assertIn("<pre>" + prefix + "</pre>", clipped)
		self.assertIn("Excerpt truncated", clipped)
		self.assertNotIn("tail-sentinel", clipped)
		self.assertIn("&lt;tag&gt;", clipped)
		over = preview.eaiv_issues({"issues": ["x" * 2047]})
		self.assertIn("Excerpt truncated", over)
		report = {"witness": {"atlas_counts": {}, "atlas_cases": [], "eaiv": {"compatibility": {"level": "comparable"}, "passed": False, "changes": [], "issues": [long]}}, "skeptic": [], "inventor": [], "sha256": {}}
		page = preview.render(report)
		self.assertNotIn("tail-sentinel", page.split('id="reported-issues"', 1)[1].split('id="review-queue"', 1)[0])
		self.assertIn("tail-sentinel", page.split('id="source-streams"', 1)[1])

class NumericPrecisionTests(unittest.TestCase):
	def test_render_warns_about_float_rounding(self):
		import json
		eaiv = json.loads('{"compatibility":{"level":"comparable"},"passed":true,"changes":[],"issues":[{"numeric_marker":1.0000000000000001}]}')
		report = {"witness":{"atlas_counts":{},"atlas_cases":[],"eaiv":eaiv},"skeptic":[],"inventor":[],"sha256":{}}
		page = preview.render(report)
		self.assertIn("&quot;numeric_marker&quot;: 1.0", page)
		self.assertNotIn("1.0000000000000001", page)
		warning = "EAIV decimal and exponent numbers are parsed as binary floats and may be rounded; consult the original JSON for exact numeric text."
		self.assertIn(warning, page)
		self.assertLess(page.index(warning), page.index('id="reported-issues"'))
	def test_cli_warns_and_rounds_input(self):
		import pathlib, subprocess, sys, tempfile
		root = pathlib.Path(__file__).parent
		with tempfile.TemporaryDirectory() as tmp:
			source = pathlib.Path(tmp) / "precision.json"
			output = pathlib.Path(tmp) / "precision.html"
			source.write_text('{"baseline":"b","current":"c","compatibility":{"level":"comparable","issues":[]},"passed":true,"changes":[],"issues":[{"numeric_marker":1.0000000000000000001}]}', encoding="utf-8")
			cmd = [sys.executable, str(root / "preview.py"), "--synthetic-demo", str(root / "fixtures" / "atlas-synthetic-paired.csv"), str(source), str(output)]
			result = subprocess.run(cmd, capture_output=True, text=True)
			self.assertEqual(result.returncode, 0, result.stderr)
			page = output.read_text(encoding="utf-8")
			warning = "EAIV decimal and exponent numbers are parsed as binary floats and may be rounded; consult the original JSON for exact numeric text."
			self.assertIn(warning, page)
			self.assertLess(page.index(warning), page.index('id="reported-issues"'))
			self.assertIn("&quot;numeric_marker&quot;: 1.0", page)
			self.assertNotIn("1.0000000000000000001", page)
class PreviewIOPrivacyTests(unittest.TestCase):
	def test_io_errors_omit_paths(self):
		import pathlib, subprocess, sys, tempfile
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = root / "fixtures" / "eaiv-synthetic-comparison.json"
		with tempfile.TemporaryDirectory(prefix="SYNTHETIC_CANARY_") as tmp:
			directory = pathlib.Path(tmp)
			missing = directory / "SYNTHETIC_CANARY_missing.csv"
			output = directory / "out.html"
			existing = directory / "existing.html"
			existing.write_text("sentinel", encoding="utf-8")
			cases = [
				(missing, eaiv, output, [], "ATLAS paired input"),
				(paired, missing, output, [], "EAIV comparison input"),
				(paired, eaiv, output, ["--pytest-xml", str(missing)], "pytest XML input"),
				(paired, eaiv, directory / "missing-parent" / "out.html", [], "HTML output"),
				(paired, eaiv, existing, [], "HTML output"),
			]
			for index, (atlas, comparison, dest, extra, role) in enumerate(cases):
				with self.subTest(case=index):
					cmd = [sys.executable, str(root / "preview.py"), "--synthetic-demo", str(atlas), str(comparison), str(dest)] + extra
					result = subprocess.run(cmd, capture_output=True, text=True)
					self.assertEqual(result.returncode, 2)
					self.assertRegex(result.stderr, r"preview: I/O error \((FileNotFoundError|FileExistsError), errno \d+\)")
					self.assertIn(role, result.stderr)
					self.assertNotIn(str(directory), result.stdout + result.stderr)
					self.assertNotIn("SYNTHETIC_CANARY", result.stdout + result.stderr)
			self.assertFalse(output.exists())
			self.assertEqual(existing.read_text(encoding="utf-8"), "sentinel")
	def test_unrelated_oserror_uses_fallback(self):
		import contextlib, io, pathlib, tempfile
		from unittest.mock import patch
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = root / "fixtures" / "eaiv-synthetic-comparison.json"
		with tempfile.TemporaryDirectory() as tmp:
			xml = pathlib.Path(tmp) / "tests.xml"
			xml.write_text("<testsuites><testsuite><testcase/></testsuite></testsuites>", encoding="utf-8")
			for extra in ([], ["--pytest-xml", str(xml)]):
				stderr = io.StringIO()
				args = [str(paired), str(eaiv), str(pathlib.Path(tmp) / "unused.html")] + extra
				with patch.object(preview.workshop, "workshop", side_effect=OSError(5, "SYNTHETIC_CANARY")), contextlib.redirect_stderr(stderr):
					status = preview.main(args)
				self.assertEqual(status, 2)
				self.assertIn("during other operation", stderr.getvalue())
				self.assertNotIn("SYNTHETIC_CANARY", stderr.getvalue())
	def test_partial_output_failure_warns(self):
		import builtins, contextlib, io, pathlib, tempfile
		from unittest.mock import patch
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = root / "fixtures" / "eaiv-synthetic-comparison.json"
		real_open = builtins.open
		with tempfile.TemporaryDirectory() as tmp:
			out = pathlib.Path(tmp) / "partial.html"
			class BrokenWriter:
				def __enter__(self):
					self.stream = real_open(out, "x", encoding="utf-8")
					return self
				def write(self, value):
					self.stream.write("partial")
					raise OSError(28, "SYNTHETIC_CANARY")
				def __exit__(self, *args):
					self.stream.close()
			stderr = io.StringIO()
			with patch.object(preview, "open", return_value=BrokenWriter(), create=True), contextlib.redirect_stderr(stderr):
				status = preview.main([str(paired), str(eaiv), str(out)])
			self.assertEqual(status, 2)
			self.assertEqual(out.read_text(encoding="utf-8"), "partial")
			self.assertIn("during HTML output", stderr.getvalue())
			self.assertIn("If output creation began, it may be incomplete", stderr.getvalue())
			self.assertNotIn("SYNTHETIC_CANARY", stderr.getvalue())
			self.assertNotIn(str(out), stderr.getvalue())
	def test_output_close_failure_warns(self):
		import contextlib, io, pathlib
		from unittest.mock import MagicMock, patch
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = root / "fixtures" / "eaiv-synthetic-comparison.json"
		stderr = io.StringIO()
		manager = MagicMock()
		manager.__enter__.return_value = manager
		manager.__exit__.side_effect = OSError(28, "SYNTHETIC_CANARY")
		with patch.object(preview, "open", return_value=manager, create=True), contextlib.redirect_stderr(stderr):
			status = preview.main([str(paired), str(eaiv), "unused.html"])
		manager.write.assert_called_once()
		self.assertEqual(status, 2)
		self.assertIn("during HTML output", stderr.getvalue())
		self.assertIn("If output creation began, it may be incomplete", stderr.getvalue())
		self.assertNotIn("SYNTHETIC_CANARY", stderr.getvalue())
		self.assertNotIn("unused.html", stderr.getvalue())

class ReconciliationNoticeTests(unittest.TestCase):
	def test_source_fields_remain_separate(self):
		import pathlib, subprocess, sys, tempfile
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = json.loads((root / "fixtures" / "eaiv-synthetic-comparison.json").read_text(encoding="utf-8"))
		eaiv["passed"] = True
		eaiv["counts"]["regressed"] = 0
		with tempfile.TemporaryDirectory() as tmp:
			source = pathlib.Path(tmp) / "synthetic.json"
			out = pathlib.Path(tmp) / "result.html"
			source.write_text(json.dumps(eaiv), encoding="utf-8")
			result = subprocess.run([sys.executable, str(root / "preview.py"), str(paired), str(source), str(out)], capture_output=True, text=True)
			self.assertEqual(result.returncode, 0, result.stderr)
			page = out.read_text(encoding="utf-8")
			self.assertIn("EAIV reported pass: True", page)
			self.assertIn("regressed: 1", page)
			self.assertIn("&quot;regressed&quot;: 0", page)
			self.assertIn("Hold the release", page)
			self.assertIn("Source labels only, not verified or linked", page)
			self.assertIn("EAIV pass, source counts and change labels are not reconciled here", page)
			queue = page.split('id="review-queue"', 1)[1].split('id="source-streams"', 1)[0]
			self.assertIn("EAIV source-reported counts (unverified)", queue)
			self.assertIn("&quot;regressed&quot;: 0", queue)
			self.assertIn("regressed: 1", queue)

class SourceCountsExcerptTests(unittest.TestCase):
	def test_counts_excerpt(self):
		excerpt = preview.eaiv_counts_excerpt({"counts": {"regressed": 0, "tag": "<tag>"}})
		self.assertIn("EAIV source-reported counts (unverified)", excerpt)
		self.assertIn("&quot;regressed&quot;: 0", excerpt)
		self.assertIn("&lt;tag&gt;", excerpt)
		self.assertNotIn("<tag>", excerpt)
		self.assertIn("counts field absent", preview.eaiv_counts_excerpt({}))
		self.assertIn("<pre>null</pre>", preview.eaiv_counts_excerpt({"counts": None}))
		long = preview.eaiv_counts_excerpt({"counts": "a" * 2100 + "tail-sentinel"})
		self.assertIn("Excerpt truncated", long)
		self.assertNotIn("tail-sentinel", long)
		self.assertNotIn("Excerpt truncated", preview.eaiv_counts_excerpt({"counts": "a" * 2046}))
		self.assertIn("Excerpt truncated", preview.eaiv_counts_excerpt({"counts": "a" * 2047}))


class JSONFormattingTests(unittest.TestCase):
	def test_compacts_excessive_indentation_without_losing_data(self):
		ordinary = {"note": "<tag>", "items": [1, None]}
		self.assertEqual(preview.source_json(ordinary), json.dumps(ordinary, indent=2))
		nested = json.loads("[" * 100 + '"<tag>"' + "]" * 100)
		value = [nested] * 50
		compact = json.dumps(value, separators=(",", ":"))
		rendered = preview.source_json(value)
		self.assertEqual(rendered, compact)
		self.assertEqual(json.loads(rendered), value)
		import html, pathlib, workshop
		root = pathlib.Path(__file__).parent
		eaiv = json.loads((root / "fixtures" / "eaiv-synthetic-comparison.json").read_text(encoding="utf-8"))
		eaiv["counts"] = value
		raw = json.dumps(eaiv).encode("utf-8")
		paired = (root / "fixtures" / "atlas-synthetic-paired.csv").read_bytes()
		report = workshop.workshop(paired, raw)
		page = preview.render(report)
		self.assertIn(html.escape(json.dumps(eaiv, separators=(",", ":"))), page)
		self.assertLess(len(page), 150000)
		self.assertIn("&lt;tag&gt;", page)

	def test_recursion_during_render_creates_no_output(self):
		import contextlib, io, pathlib, tempfile
		from unittest.mock import patch
		root = pathlib.Path(__file__).parent
		paired = root / "fixtures" / "atlas-synthetic-paired.csv"
		eaiv = root / "fixtures" / "eaiv-synthetic-comparison.json"
		with tempfile.TemporaryDirectory() as tmp:
			out = pathlib.Path(tmp) / "preview.html"
			stderr = io.StringIO()
			with patch.object(preview, "source_json", side_effect=RecursionError("synthetic")), contextlib.redirect_stderr(stderr):
				status = preview.main([str(paired), str(eaiv), str(out)])
			self.assertEqual(status, 2)
			self.assertFalse(out.exists())
			self.assertIn("synthetic", stderr.getvalue())
class QueueNavigationTests(unittest.TestCase):
	def test_source_jump_links_on_empty_and_later_pages(self):
		empty = {"atlas_cases": [], "eaiv": {"changes": []}}
		many = {"atlas_cases": [{"change": "regression", "case_id": str(i)} for i in range(11)], "eaiv": {"changes": []}}
		for queue in (preview.review_queue(empty), preview.review_queue(many, 2)):
			self.assertIn('<nav aria-label="Queue sources">', queue)
			self.assertEqual(queue.count('href="#queue-atlas"'), 1)
			self.assertEqual(queue.count('href="#queue-eaiv"'), 1)
			self.assertEqual(queue.count('id="queue-atlas"'), 1)
			self.assertEqual(queue.count('id="queue-eaiv"'), 1)
			self.assertIn('<h3 id="queue-atlas" tabindex="-1">ATLAS cases</h3>', queue)
			self.assertIn('<h3 id="queue-eaiv" tabindex="-1">EAIV metrics</h3>', queue)
			self.assertLess(queue.index('id="queue-atlas"'), queue.index('id="queue-eaiv"'))
class QueueRangeTests(unittest.TestCase):
	def test_selected_positions_on_atlas_pages(self):
		cases = [(0, 1, "No selected records on this page"), (1, 1, "Selected positions 1-1 of 1"), (10, 1, "Selected positions 1-10 of 10"), (11, 2, "Selected positions 11-11 of 11"), (21, 2, "Selected positions 11-20 of 21"), (21, 3, "Selected positions 21-21 of 21")]
		for total, page, expected in cases:
			with self.subTest(total=total, page=page):
				rows = [{"case_id": str(i), "change": "regression"} for i in range(total)]
				queue = preview.review_queue({"atlas_cases": rows, "eaiv": {"changes": []}}, page)
				atlas = queue.split('id="queue-atlas"', 1)[1].split('id="queue-eaiv"', 1)[0]
				self.assertIn(expected, atlas)

	def test_sources_are_independently_sliced(self):
		atlas = [{"change": "regression"} for _ in range(11)]
		changes = [{"status": "improved"}, {"status": "regressed"}]
		witness = {"atlas_cases": atlas, "eaiv": {"changes": changes}}
		first = preview.review_queue(witness, 1).split('id="queue-eaiv"', 1)[1]
		second = preview.review_queue(witness, 2).split('id="queue-eaiv"', 1)[1]
		self.assertIn("Selected positions 1-1 of 1", first)
		self.assertIn("No selected records on this page", second)
		self.assertIn("Showing 0 of 1", second)

class QueuePageHintTests(unittest.TestCase):
	def test_hint_only_for_multi_page_queues(self):
		hint = "To view another page, rerun preview with --queue-page and a page number, writing to a new output file."
		for total in (0, 10):
			rows = [{"change": "regression"} for _ in range(total)]
			self.assertNotIn(hint, preview.review_queue({"atlas_cases": rows, "eaiv": {"changes": []}}))
		rows = [{"change": "regression"} for _ in range(11)]
		for page in (1, 2):
			self.assertIn(hint, preview.review_queue({"atlas_cases": rows, "eaiv": {"changes": []}}, page))
			changes = [{"status": "regressed"}] * 11
			self.assertIn(hint, preview.review_queue({"atlas_cases": [], "eaiv": {"changes": changes}}, page))
class RecordIndexTests(unittest.TestCase):
    def test_current_page_record_links(self):
        cases = [{"change": "regression", "case_id": "same"} for _ in range(11)]
        cases[10]["case_id"] = "<tag>" + "\u202e" + "x" * 120
        changes = [{"status": "regressed", "metric": None}, {"status": "regressed"}]
        witness = {"atlas_cases": cases, "eaiv": {"changes": changes}}
        first = preview.review_queue(witness, 1)
        second = preview.review_queue(witness, 2)
        self.assertIn('<nav id="queue-atlas-index" tabindex="-1" aria-label="ATLAS cases on this page">', first)
        for i in range(1, 11):
            self.assertIn(f'href="#queue-atlas-record-{i}"', first)
            self.assertIn(f'id="queue-atlas-record-{i}" tabindex="-1"', first)
        self.assertNotIn('queue-atlas-record-11', first)
        self.assertIn('href="#queue-atlas-record-11"', second)
        self.assertIn('id="queue-atlas-record-11" tabindex="-1"', second)
        self.assertNotIn('queue-atlas-record-1"', second)
        self.assertEqual(first.count('href="#queue-atlas-index"'), 10)
        self.assertEqual(second.count('href="#queue-atlas-index"'), 1)
        self.assertIn('href="#queue-eaiv-record-1"', first)
        self.assertIn('href="#queue-eaiv-record-2"', first)
        self.assertEqual(first.count('href="#queue-eaiv-index"'), 2)
        self.assertNotIn('queue-eaiv-index', second)
        self.assertIn('id="queue-eaiv-record-1" tabindex="-1"', first)
        self.assertIn("1: null", first)
        self.assertIn("2: (not present)", first)
        index = second.split('<nav id="queue-atlas-index"')[1].split('</nav>')[0]
        self.assertIn("&lt;tag&gt;", index)
        self.assertNotIn("\u202e", index)
        self.assertIn("...", index)
        self.assertLess(len(index), 400)
        self.assertEqual(first.count('<ul class="record-links" role="list">'), 2)

    def test_source_sections_return_to_queue(self):
        cases = [{"change": "regression"}] * 11
        changes = [{"status": "regressed"}]
        for witness, page in (({"atlas_cases": [], "eaiv": {"changes": []}}, 1), ({"atlas_cases": cases, "eaiv": {"changes": changes}}, 2)):
            doc = preview.review_queue(witness, page)
            self.assertEqual(doc.count('id="review-queue" tabindex="-1"'), 1)
            link = '<a href="#review-queue">Back to review queue</a>'
            self.assertEqual(doc.count(link), 2)
            atlas = doc.split('id="queue-atlas"', 1)[1].split('id="queue-eaiv"', 1)[0]
            eaiv = doc.split('id="queue-eaiv"', 1)[1]
            self.assertIn(link, atlas)
            self.assertIn(link, eaiv)

class SourcePositionTests(unittest.TestCase):
	def test_positions_follow_unfiltered_sources_across_pages(self):
		atlas = [r for _ in range(12) for r in ({"change": "fixed"}, {"change": "regression", "case_id": "same"})]
		changes = [None, {"status": "regressed", "metric": "same"}, {"status": "unchanged"}, {"status": "regressed", "metric": "same"}]
		witness = {"atlas_cases": atlas, "eaiv": {"changes": changes}}
		first = preview.review_queue(witness, 1)
		second = preview.review_queue(witness, 2)
		for doc, slug, position, label in (
			(first, "atlas", 1, "ATLAS data record 2"),
			(first, "atlas", 10, "ATLAS data record 20"),
			(second, "atlas", 11, "ATLAS data record 22"),
			(second, "atlas", 12, "ATLAS data record 24"),
			(first, "eaiv", 1, "EAIV changes array entry 2"),
			(first, "eaiv", 2, "EAIV changes array entry 4")):
			segment = doc.split(f'id="queue-{slug}-record-{position}"', 1)[1].split('<article', 1)[0]
			self.assertIn(label, segment)
		self.assertIn("not physical CSV lines", first)
		self.assertIn("snapshot", first)
		self.assertNotIn('id="queue-eaiv-record-', second)

class CopyListTests(unittest.TestCase):
    def test_page_scope_escaping_and_snapshot_positions(self):
        atlas = [{"change": "fixed", "case_id": "excluded"}] + [{"change": "regression", "case_id": "item-" + str(i)} for i in range(11)]
        changes = [None, {"status": "regressed", "metric": "</textarea>\u202e" + "x" * 100}, {"status": "unchanged", "metric": "hidden"}]
        witness = {"atlas_cases": atlas, "eaiv": {"changes": changes}}
        first = preview.review_queue(witness, 1)
        second = preview.review_queue(witness, 2)
        a1 = first.split('id="queue-atlas-copy" readonly>', 1)[1].split("</textarea>", 1)[0]
        a2 = second.split('id="queue-atlas-copy" readonly>', 1)[1].split("</textarea>", 1)[0]
        e1 = first.split('id="queue-eaiv-copy" readonly>', 1)[1].split("</textarea>", 1)[0]
        self.assertEqual(first.count("</textarea>"), 2)
        self.assertNotIn('id="queue-eaiv-copy"', second)
        self.assertIn("ATLAS data record 12", a2)
        self.assertIn("item-10", a2)
        self.assertNotIn("item-9", a2)
        self.assertNotIn("excluded", a1)
        self.assertNotIn("item-10", a1)
        self.assertIn("page 2", a2)
        self.assertIn("selected records only", a2)
        self.assertIn("not authenticated", a2)
        self.assertIn("EAIV changes array entry 2", e1)
        self.assertIn("&lt;/textarea&gt;", e1)
        self.assertIn("\\u202e", e1)
        self.assertNotIn("\u202e", e1)
        self.assertIn("(truncated)", e1)
        self.assertNotIn("hidden", e1)
        self.assertIn("snapshot-relative", a2)
        self.assertIn("not review completion", a2)
        self.assertIn("Selection: ATLAS regression or persistent.", a1)
        self.assertIn("Selection: EAIV regressed.", e1)
        self.assertIn("not physical lines", a1)
        self.assertIn("entries in the changes array", e1)
