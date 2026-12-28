"""Offline, limited inventory of one pytest-style JUnit XML file."""
import argparse
import hashlib
import json
import sys
from xml.parsers import expat

MAX_BYTES = 1024 * 1024
MAX_CASES = 10000
MAX_SUITES = 1000
MAX_DEPTH = 64

def inventory(raw):
	if len(raw) > MAX_BYTES:
		raise ValueError("input exceeds 1 MiB")
	stack, suites, cases = [], [], []
	def forbidden(*args): raise ValueError("DTD, entities and namespaces are not supported")
	def start(tag, attrs):
		if len(stack) >= MAX_DEPTH or "}" in tag or any("}" in key for key in attrs): raise ValueError("namespace or depth")
		if not stack and tag != "testsuites": raise ValueError("expected testsuites root")
		elif stack == ["testsuites"]:
			if tag != "testsuite": raise ValueError("unexpected root child")
			if len(suites) >= MAX_SUITES: raise ValueError("too many suites")
			suites.append({"attributes": attrs, "other_children": []})
		elif stack == ["testsuites", "testsuite"] and tag == "testcase":
			if len(cases) >= MAX_CASES: raise ValueError("too many cases")
			cases.append({"suite_index": len(suites) - 1, "attributes": attrs, "children": [], "child_details": []})
		elif stack and tag in ("testsuites", "testsuite", "testcase"): raise ValueError("unexpected nesting")
		elif stack == ["testsuites", "testsuite"]: suites[-1]["other_children"].append(tag)
		elif stack == ["testsuites", "testsuite", "testcase"]: cases[-1]["children"].append(tag); cases[-1]["child_details"].append({"name": tag, "attributes": attrs})
		stack.append(tag)
	def end(tag): stack.pop()
	parser = expat.ParserCreate(namespace_separator="}")
	parser.StartNamespaceDeclHandler = forbidden
	parser.StartDoctypeDeclHandler = forbidden
	parser.EntityDeclHandler = forbidden
	parser.ExternalEntityRefHandler = forbidden
	parser.StartElementHandler = start
	parser.EndElementHandler = end
	parser.Parse(raw, True)
	if not suites: raise ValueError("no testsuite")
	return {"sha256": hashlib.sha256(raw).hexdigest(), "suites": suites, "cases": cases}

def main(argv=None):
	parser = argparse.ArgumentParser(description="Offline unverified XML inventory")
	parser.add_argument("input")
	parser.add_argument("output", help="new JSON file; must not exist")
	args = parser.parse_args(argv)
	try:
		with open(args.input, "rb") as source: raw = source.read(MAX_BYTES + 1)
		result = inventory(raw)
		result["notice"] = "Unverified inventory only; no outcome or provenance is established. Child bodies and nested details are omitted; attributes may be sensitive."
		document = json.dumps(result, indent=2, ensure_ascii=True) + "\n"
		with open(args.output, "x", encoding="utf-8") as output: output.write(document)
	except (OSError, ValueError, expat.ExpatError) as exc:
		print(f"inventory: {exc}", file=sys.stderr)
		return 2
	return 0

if __name__ == "__main__": sys.exit(main())
