import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from audit.integrations.workshop import pytest_inventory as inv

class InventoryTests(unittest.TestCase):
	def test_inventory(self):
		raw = b'<testsuites><testsuite name="s"><properties/><testcase name="one" time="1.00"><failure message="secret">private</failure></testcase></testsuite><testsuite><testcase name="two"/></testsuite></testsuites>'
		data = inv.inventory(raw, include_child_attributes=True)
		self.assertEqual(data["sha256"], hashlib.sha256(raw).hexdigest())
		self.assertEqual(data["suites"][0]["attributes"], {"name": "s"})
		self.assertEqual(data["suites"][0]["other_children"], ["properties"])
		self.assertEqual(data["cases"][0]["attributes"], {"name": "one", "time": "1.00"})
		self.assertEqual(data["cases"][0]["children"], ["failure"])
		self.assertEqual([c["suite_index"] for c in data["cases"]], [0, 1])
		self.assertNotIn("private", json.dumps(data))
		self.assertEqual(data["cases"][0]["child_details"][0]["attributes"], {"message": "secret"})

	def test_rejections(self):
		bad = [
			b'<!DOCTYPE testsuites SYSTEM "file:///secret"><testsuites><testsuite/></testsuites>',
			b'<testsuites xmlns:p="urn:x"><testsuite/></testsuites>',
			b'<testsuite/>', b'<testsuites/>',
			b'<testsuites><testsuite><x><testcase/></x></testsuite></testsuites>',
			b'<testsuites><testsuite></testsuites>',
		]
		for raw in bad:
			self.assertRaises((ValueError, inv.expat.ExpatError), inv.inventory, raw)

	def test_limits(self):
		self.assertRaises(ValueError, inv.inventory, b"x" * (inv.MAX_BYTES + 1))
		cases = b'<testsuites><testsuite>' + b'<testcase/>' * inv.MAX_CASES + b'</testsuite></testsuites>'
		self.assertEqual(len(inv.inventory(cases)["cases"]), inv.MAX_CASES)
		self.assertRaises(ValueError, inv.inventory, cases.replace(b'</testsuite>', b'<testcase/></testsuite>'))
		suites = b'<testsuites>' + b'<testsuite/>' * inv.MAX_SUITES + b'</testsuites>'
		self.assertEqual(len(inv.inventory(suites)["suites"]), inv.MAX_SUITES)
		self.assertRaises(ValueError, inv.inventory, suites.replace(b'</testsuites>', b'<testsuite/></testsuites>'))
		deep = lambda n: b'<testsuites><testsuite>' + b'<x>' * n + b'</x>' * n + b'</testsuite></testsuites>'
		inv.inventory(deep(inv.MAX_DEPTH - 2))
		self.assertRaises(ValueError, inv.inventory, deep(inv.MAX_DEPTH - 1))
		base = b'<testsuites><testsuite/></testsuites>'
		self.assertEqual(len(inv.inventory(base + b' ' * (inv.MAX_BYTES - len(base)))["suites"]), 1)

	def test_cli(self):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			source = root / "input.xml"
			output = root / "inventory.json"
			source.write_bytes(b'<testsuites><testsuite><testcase name="one"><failure message="child-sentinel-xyz"/></testcase></testsuite></testsuites>')
			command = [sys.executable, str(Path(inv.__file__)), str(source), str(output)]
			first = subprocess.run(command, capture_output=True, text=True)
			self.assertEqual(first.returncode, 0, first.stderr)
			data = json.loads(output.read_text(encoding="utf-8"))
			self.assertEqual(data["cases"][0]["attributes"]["name"], "one")
			self.assertIn("Unverified", data["notice"])
			self.assertFalse(data["child_attributes_included"])
			self.assertNotIn("child-sentinel-xyz", json.dumps(data))
			opt = root / "included.json"
			included_run = subprocess.run(command[:-1] + ["--include-child-attributes", str(opt)], capture_output=True, text=True)
			self.assertEqual(included_run.returncode, 0, included_run.stderr)
			included = json.loads(opt.read_text(encoding="utf-8"))
			self.assertTrue(included["child_attributes_included"])
			self.assertEqual(included["cases"][0]["child_details"][0]["attributes"]["message"], "child-sentinel-xyz")
			before = output.read_bytes()
			second = subprocess.run(command, capture_output=True, text=True)
			self.assertNotEqual(second.returncode, 0)
			self.assertEqual(output.read_bytes(), before)
			output.unlink()
			source.write_bytes(b'<testsuites>')
			bad = subprocess.run(command, capture_output=True, text=True)
			self.assertNotEqual(bad.returncode, 0)
			self.assertFalse(output.exists())

	def test_mixed_pytest_children(self):
		raw = b'<testsuites><testsuite><testcase/><testcase><failure>private</failure></testcase><testcase><skipped>reason</skipped></testcase></testsuite></testsuites>'
		data = inv.inventory(raw)
		self.assertEqual([c["children"] for c in data["cases"]], [[], ["failure"], ["skipped"]])
		self.assertNotIn("reason", json.dumps(data))
		self.assertNotIn("private", json.dumps(data))

	def test_direct_child_details(self):
		raw = (b'<testsuites><testsuite><testcase name="x">'
		       b'<failure message="bad &lt;tag&gt;" type="AssertionError">private<nested hidden="x"/></failure>'
		       b'<failure message="again"/><skipped/></testcase><testcase/></testsuite></testsuites>')
		data = inv.inventory(raw, include_child_attributes=True)
		first, second = data["cases"]
		self.assertEqual(first["children"], ["failure", "failure", "skipped"])
		details = first["child_details"]
		self.assertEqual([item["name"] for item in details], first["children"])
		self.assertEqual(details[0]["attributes"], {"message": "bad <tag>", "type": "AssertionError"})
		self.assertEqual([d["attributes"] for d in details[1:]], [{"message": "again"}, {}])
		self.assertEqual(second["child_details"], [])
		self.assertNotIn("private", json.dumps(data))
		self.assertNotIn("hidden", json.dumps(data))
		self.assertTrue(data["child_attributes_included"])
		default = inv.inventory(raw)
		self.assertFalse(default["child_attributes_included"])
		self.assertEqual(default["cases"][0]["child_details"], [{"name": n} for n in first["children"]])
		self.assertNotIn("again", json.dumps(default))
