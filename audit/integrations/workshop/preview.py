"""Static local review preview; no gate or network integration."""
import argparse
import csv
import html
import json
import sys
import unicodedata
import workshop
import pytest_inventory

def esc(value):
    return html.escape(str(value), quote=True)

def display_json(value):
    encoded = json.dumps(value, ensure_ascii=False)
    return "".join(json.dumps(c, ensure_ascii=True)[1:-1] if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") else c for c in encoded)

def items(values):
    return "<ul>" + "".join("<li>" + esc(v) + "</li>" for v in values) + "</ul>"

def exact_comparison(row, field, baseline):
    left, right = baseline + "_" + field, "candidate_" + field
    if left not in row or right not in row:
        return "not comparable"
    return "same" if json.dumps(row[left], sort_keys=True) == json.dumps(row[right], sort_keys=True) else "different"

def case_comparison(row):
    out = ['<article class="case"><h4>Case ' + esc(display_json(row["case_id"]) if "case_id" in row else "(not present)") + '</h4><p>Source change: ' + esc(row.get("change", "(not present)")) + '</p><p class="scroll-hint">Scroll horizontally to compare all columns.</p><div class="table-scroll" role="region" aria-label="Case comparison" tabindex="0"><table><caption>JSON values; (not present) means no field. Exact comparisons use serialized values with sorted object keys, not review verdicts</caption><thead><tr><th scope="col">Field</th>']
    for col in ("Expected", "Previous", "Candidate"):
        out.append('<th scope="col">' + col + '</th>')
    out.append('</tr></thead><tbody>')
    for field in ("action", "evidence", "finding"):
        out.append('<tr><th scope="row">' + field.title() + '</th>')
        for prefix in ("expected", "previous", "candidate"):
            key = prefix + "_" + field
            value = display_json(row[key]) if key in row else "(not present)"
            out.append('<td>' + esc(value))
            if prefix == "candidate":
                out.append('<small>Exact vs expected: ' + exact_comparison(row, field, "expected") + '; vs previous: ' + exact_comparison(row, field, "previous") + '</small>')
            out.append('</td>')
        out.append('</tr>')
    out.append('</tbody></table></div></article>')
    return "".join(out)

def metric_comparison(row):
    fields = (("Suite", "suite"), ("Metric", "metric"), ("Baseline", "baseline"), ("Current", "current"), ("Unit", "unit"), ("Absolute change", "absolute_change"), ("Percent change", "change_pct"), ("Percentage defined", "percentage_defined"), ("Direction", "direction"), ("Status", "status"), ("Provenance", "provenance"))
    out = ['<article class="case"><h4>EAIV metric</h4><table><caption>Source-reported values, not recomputed or verified. JSON values; (not present) means no field.</caption><tbody>']
    for label, key in fields:
        value = display_json(row[key]) if key in row else "(not present)"
        out.append('<tr><th scope="row">' + label + '</th><td>' + esc(value) + '</td></tr>')
    return "".join(out) + "</tbody></table></article>"

def eaiv_status_counts(changes):
    labels = ("improved", "regressed", "unchanged", "informational", "added", "removed")
    counts = dict.fromkeys(labels, 0)
    other = 0
    for row in changes:
        label = row.get("status") if isinstance(row, dict) else None
        if isinstance(label, str) and label in counts:
            counts[label] += 1
        else:
            other += 1
    counts["other / missing / non-object"] = other
    return counts

def source_json(value):
    """Use compact JSON when indentation expands the representation excessively."""
    compact = json.dumps(value, separators=(",", ":"))
    budget = 4 * len(compact)
    chunks = []
    size = 0
    for chunk in json.JSONEncoder(indent=2).iterencode(value):
        size += len(chunk)
        if size > budget:
            return compact
        chunks.append(chunk)
    return "".join(chunks)


def eaiv_counts_excerpt(data):
    if "counts" not in data:
        return '<p>EAIV source-reported counts (unverified): counts field absent.</p>'
    serialized = source_json(data["counts"])
    out = '<details><summary>EAIV source-reported counts (unverified)</summary><pre>'
    out += esc(serialized[:2048]) + '</pre>'
    if len(serialized) > 2048:
        out += '<p>Excerpt truncated at 2,048 serialized characters; inspect the full EAIV source.</p>'
    return out + '</details>'

def review_queue(witness, page=1):
    atlas = [(n, r) for n, r in enumerate(witness["atlas_cases"], 1) if r.get("change") in ("regression", "persistent")]
    changes = witness["eaiv"].get("changes", [])
    eaiv = [(n, r) for n, r in enumerate(changes, 1) if isinstance(r, dict) and r.get("status") == "regressed"]
    pages = max(1, (max(len(atlas), len(eaiv)) + 9) // 10)
    if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= pages:
        raise ValueError(f"queue page must be between 1 and {pages}")
    start = (page - 1) * 10
    out = ['<h2 id="review-queue" tabindex="-1">Reported issues / review queue</h2>', '<p>ATLAS: regression or persistent; EAIV: regressed. Source labels only, not verified or linked across sources. Up to 10 per source per page, in source order. Omitted fields and other records remain in the source streams below.</p>']
    out.append('<p>EAIV labels across all changes (unverified): ' + '; '.join(f'{esc(k)}: {v}' for k, v in eaiv_status_counts(changes).items()) + '.</p>')
    out.append(eaiv_counts_excerpt(witness["eaiv"]))
    out.append('<p>Other includes unknown or missing status and non-object entries. See the full EAIV source below.</p>')
    out.append('<p>Positions are 1-based and snapshot-relative: ATLAS data records count parsed CSV records, not physical CSV lines; EAIV entries count the changes array. Positions are not authenticated IDs or cross-source links.</p>')
    out.append(f'<p>Queue page {page} of {pages}; sources are paged independently, not linked or ranked.</p>')
    if pages > 1:
        out.append('<p>To view another page, rerun preview with --queue-page and a page number, writing to a new output file.</p>')

    out.append('<nav aria-label="Queue sources"><a href="#queue-atlas">ATLAS cases on this page</a> <a href="#queue-eaiv">EAIV metrics on this page</a></nav>')
    for name, rows, fields in (("ATLAS cases", atlas, ("case_id", "change", "expected_action", "expected_evidence", "previous_action", "previous_evidence", "candidate_action", "candidate_evidence", "previous_finding", "candidate_finding")), ("EAIV metrics", eaiv, ("suite", "metric", "baseline", "current", "unit", "absolute_change", "change_pct", "percentage_defined", "direction", "status", "provenance"))):
        out.append('<section><h3 id="queue-' + ("atlas" if name == "ATLAS cases" else "eaiv") + '" tabindex="-1">' + name + '</h3><p>Showing ' + str(len(rows[start:start + 10])) + ' of ' + str(len(rows)) + ' selected records</p>')
        out.append('<p><a href="#review-queue">Back to review queue</a></p>')
        count = len(rows[start:start + 10])
        position = f"Selected positions {start + 1}-{start + count} of {len(rows)} (source order)." if count else "No selected records on this page."
        out.append('<p>' + position + '</p>')
        slug = "atlas" if name == "ATLAS cases" else "eaiv"
        current = rows[start:start + 10]
        if current:
            out.append(f'<nav id="queue-{slug}-index" tabindex="-1" aria-label="{name} on this page">')
            out.append('<p>Jump to a record on this page:</p><ul class="record-links" role="list">')
            key = "case_id" if slug == "atlas" else "metric"
            copy_lines = [
                f"{name}: selected records only, queue page {page} of {pages}.",
            "Selection: ATLAS regression or persistent." if slug == "atlas" else "Selection: EAIV regressed.",
            "ATLAS data record positions count parsed CSV records, not physical lines." if slug == "atlas" else "EAIV positions count entries in the changes array.",
                "Unverified; snapshot-relative positions are not authenticated. Identify the input snapshot separately. Labels may be truncated; this is not review completion, approval or source linkage.",
            ]
            for i, (source_pos, row) in enumerate(current, start + 1):
                label = display_json(row[key]) if key in row else "(not present)"
                label = label if len(label) <= 80 else label[:80] + "... (truncated)"
                position_label = "ATLAS data record" if slug == "atlas" else "EAIV changes array entry"
                copy_lines.append(f"{position_label} {source_pos}, {key}: {label}")
                out.append(f'<li><a href="#queue-{slug}-record-{i}">{i}: {esc(label)}</a></li>')
            out.append('</ul></nav>')
            out.append(f'<details class="copy-list"><summary>Copy {name} list on this page</summary>')
            out.append('<p>May be sensitive. Select all in the read-only field and copy manually; it sends nothing.</p>')
            out.append(f'<label for="queue-{slug}-copy">Current-page {name} list</label><textarea id="queue-{slug}-copy" readonly>' + esc("\n".join(copy_lines)) + '</textarea></details>')
        for i, (source_pos, row) in enumerate(current, start + 1):
            out.append(f'<div id="queue-{slug}-record-{i}" tabindex="-1">')
            out.append('<p>' + ("ATLAS data record " if slug == "atlas" else "EAIV changes array entry ") + str(source_pos) + '</p>')

            if name == "ATLAS cases":
                out.append(case_comparison(row))
            summary = {k: row[k] for k in fields if k in row}
            if name == "ATLAS cases":
                out.append('<details><summary>Selected source fields</summary><pre>' + esc(source_json(summary)) + '</pre></details>')
            else:
                out.append(metric_comparison(row))
                out.append('<details><summary>Selected source fields</summary><pre>' + esc(source_json(summary)) + '</pre></details>')
            out.append(f'<p><a href="#queue-{slug}-index">Back to {name} on this page</a></p></div>')
        out.append('</section>')
    out.append('<p>' + str(len(changes) - len(eaiv)) + ' other EAIV entries are not included in this queue.</p>')
    return "".join(out)

HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Review workshop</title><style>
:root{color-scheme:light;--ink:#1b292d;--muted:#536469;--line:#c8d0cd;--paper:#f5f5f0;--accent:#264db6}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:17px/1.55 system-ui,sans-serif}
main{max-width:1180px;margin:auto;padding:40px clamp(24px,5vw,72px) 88px}
.eyebrow{border-top:3px solid var(--ink);padding-top:14px;margin:0 0 44px;color:var(--muted);font-size:.72rem;letter-spacing:.12em;text-transform:uppercase;font-weight:700}
h1{font-size:clamp(2.4rem,4.5vw,3.8rem);line-height:1.05;letter-spacing:-.045em;margin:0 0 14px}
.lede{font-size:1.05rem;max-width:62ch;color:var(--muted);margin:0 0 34px}
.notice{border-left:3px solid var(--accent);padding:12px 18px;background:#e9eceb;font-size:.92rem;line-height:1.5}
.notice+.notice{margin-top:8px}.notice strong{color:var(--ink)}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:32px 0}
.card{min-width:0;background:#fff;border:1px solid var(--line);padding:24px}.card h2{font-size:1.12rem;letter-spacing:-.02em;margin:0 0 14px}
.card p,.card li{font-size:.94rem;line-height:1.55}.card ul{padding-left:20px}.card li+li{margin-top:8px}
.grid{grid-template-columns:repeat(3,minmax(0,1fr))}.card:first-child{background:#eef1ef}li{overflow-wrap:anywhere}
main>h2{margin:48px 0 16px;padding-top:18px;border-top:1px solid var(--line);font-size:1.1rem}
details{border-bottom:1px solid var(--line)}summary{cursor:pointer;padding:16px 0;font-weight:700}summary:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#e9eceb;padding:18px;font: 1rem/1.5 ui-monospace,monospace}
.case{border:1px solid var(--line);background:#fff;padding:16px;margin:16px 0 0}
.record-links{display:flex;flex-wrap:wrap;gap:8px 16px;list-style:none;padding:0}.record-links li{max-width:100%;overflow-wrap:anywhere}.record-links a{display:inline-block;padding:4px}
.case h4{margin:0 0 8px;font-size:1.05rem}
.case table{border-collapse:collapse;table-layout:fixed;width:100%;font-size:.95rem}
.case caption{text-align:left;color:var(--muted);font-size:.82rem;margin-bottom:8px}
.case th,.case td{border-top:1px solid var(--line);padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
.case th{font-weight:700}.case small{display:block;margin-top:8px;color:var(--muted);font-size:.88rem}
.table-scroll{overflow-x:auto}.table-scroll:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.scroll-hint{display:none;color:var(--muted);font-size:.82rem}
@media(max-width:720px){.scroll-hint{display:block}.table-scroll table{min-width:36rem}}
@media(max-width:720px){.table-scroll th:first-child{position:sticky;left:0;background:#fff;z-index:1;width:6rem}}
@media(max-width:720px){.grid{grid-template-columns:1fr}.card{padding:20px}}
nav[aria-label="Report sections"]{display:flex;flex-wrap:wrap;gap:12px;margin:24px 0}
nav a:focus-visible,h2[tabindex="-1"]:focus{outline:3px solid var(--accent);outline-offset:3px}
nav[aria-label="Queue sources"]{display:flex;flex-wrap:wrap;gap:12px;margin:16px 0}h3[tabindex="-1"]:focus{outline:3px solid var(--accent);outline-offset:3px}
nav[aria-label="Report sections"] a,nav[aria-label="Queue sources"] a,.record-links a{display:inline-block;min-height:44px;max-width:100%;padding:9px 14px;border:1px solid var(--line);border-radius:6px;background:#fff;color:#173878;font-weight:600;text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}
nav[aria-label="Report sections"] a:hover,nav[aria-label="Queue sources"] a:hover,.record-links a:hover{background:#edf2ff}
a[href^="#queue-"][href$="-index"]{display:inline-block;min-height:44px;max-width:100%;padding:9px 14px;border:1px solid var(--line);border-radius:6px;background:#fff;color:#173878;font-weight:600;text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}a[href^="#queue-"][href$="-index"]:hover{background:#edf2ff}a[href^="#queue-"][href$="-index"]:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
section a[href="#review-queue"]{display:inline-block;min-height:44px;max-width:100%;padding:9px 14px;border:1px solid var(--line);border-radius:6px;background:#fff;color:#173878;font-weight:600;text-decoration:underline;overflow-wrap:anywhere}
section a[href="#review-queue"]:hover{background:#edf2ff}section a[href="#review-queue"]:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
.copy-list{margin:16px 0}.copy-list label{display:block;font-weight:700;margin:8px 0}.copy-list textarea{display:block;box-sizing:border-box;width:100%;min-height:16em;resize:vertical;padding:12px;font:0.9rem/1.4 monospace;color:var(--ink);background:#fff;border:1px solid var(--line)}.copy-list textarea:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
</style></head><body><main>
<p class="eyebrow">ATLAS / EAIV &nbsp; / &nbsp; Local preview</p>
<h1>Review workshop</h1>
<p class="lede">A local, read-only view of reported evidence and questions for human review.</p>
"""


def pytest_child_summary(data):
    cases = data["cases"]
    labels = ("failure", "error", "skipped")
    counts = {label: sum(label in case["children"] for case in cases) for label in labels}
    counts["other"] = sum(any(tag not in labels for tag in case["children"]) for case in cases)
    counts["no children"] = sum(not case["children"] for case in cases)
    summary = f'<p>Direct child tags among {len(cases)} {"case" if len(cases) == 1 else "cases"} (unverified). '
    summary += 'Counts overlap; no children is not a pass. Other means any different tag.</p>'
    return summary + items([f"{k}: {v}" for k, v in counts.items()])


def eaiv_issues(data):
    issues = data.get("issues")
    notice = ('<h2 id="reported-issues" tabindex="-1">EAIV reported issues / unverified</h2>'
              '<p>Source-reported information may be sensitive and is not a release verdict. '
              'At most the first 10 entries are shown; inspect the full source for context and any remaining entries.</p>')
    if not isinstance(issues, list):
        return notice + '<p>Issues missing or not a list; count unavailable.</p>'
    shown = issues[:10]
    def excerpt(issue):
        serialized = source_json(issue)
        marker = '<p>Excerpt truncated at 2,048 serialized characters; inspect the full source.</p>' if len(serialized) > 2048 else ''
        return '<pre>' + esc(serialized[:2048]) + '</pre>' + marker

    return (notice + f'<p>Showing {len(shown)} of {len(issues)} source-reported entries.</p>'
            + ''.join(excerpt(issue) for issue in shown))


def render(report, synthetic_demo=False, queue_page=1, pytest_data=None, matched=()):
    witness = report["witness"]
    counts = witness["atlas_counts"]
    eaiv = witness["eaiv"]
    parts = [HEAD]
    if synthetic_demo:
        parts.append('<div class="notice"><strong>Synthetic demo label.</strong> The caller labeled ATLAS and EAIV inputs synthetic; this is not verified. The label does not establish a shared build or hardware validation.</div>')

    parts.append('<div class="notice"><strong>Review only.</strong> No approval, gate change or release decision.<br>')
    parts.append('EAIV decimal and exponent numbers are parsed as binary floats and may be rounded; consult the original JSON for exact numeric text.<br>')
    parts.append('Build relationship unverified. Hashes identify bytes, not authenticity. Questions are fixed prompts, not agents.</div>')
    parts.append("<p>" + (("Caller-supplied SHA-256 expectations matched: " + esc(", ".join(matched)) + ". Inputs not listed had no expected hash.") if matched else "No SHA-256 expectations were supplied.") + " Comparison does not authenticate or establish a common build.</p>")
    parts.append('<nav aria-label="Report sections"><a href="#overview">Overview</a> <a href="#reported-issues">EAIV issues</a> <a href="#review-queue">Review queue</a> <a href="#source-streams">Source streams</a> ')
    if pytest_data is not None:
        parts.append('<a href="#pytest-inventory">Pytest inventory</a> ')
    parts.append('<a href="#input-hashes">Input hashes</a></nav>')
    parts.append('<div class="grid"><section class="card"><h2 id="overview" tabindex="-1">01 / Witness</h2><p>Reported ATLAS movements</p>')
    parts.append(items(f"{k}: {v}" for k, v in counts.items()))
    parts.append('<p>EAIV reported compatibility: ' + esc(eaiv["compatibility"]["level"]) + '</p>')
    parts.append('<p>EAIV pass, source counts and change labels are not reconciled here.</p>')
    parts.append('<p>EAIV reported pass: ' + esc(eaiv["passed"]) + '</p></section>')
    parts.append('<section class="card"><h2>02 / Skeptic</h2>' + items(report["skeptic"]) + '</section>')
    parts.append('<section class="card"><h2>03 / Inventor</h2>' + items(report["inventor"]) + '</section></div>')
    parts.append(eaiv_issues(eaiv))
    parts.append(review_queue(witness, queue_page))
    parts.append('<h2 id="source-streams" tabindex="-1">Source streams / kept separate</h2>')
    for name, value in (("ATLAS paired cases", witness["atlas_cases"]), ("EAIV comparison", eaiv)):
        parts.append('<details><summary>' + esc(name) + '</summary><pre>')
        parts.append(esc(source_json(value)))
        parts.append('</pre></details>')
    if pytest_data is not None:
        parts.append('<h2 id="pytest-inventory" tabindex="-1">Pytest XML inventory / unverified</h2><p>Not linked to the other inputs; no outcome or provenance is established. Direct testcase child attributes are omitted by default; all included attributes may be sensitive. Child bodies and nested details are omitted; inspect the original.</p>')
        status = "included by opt-in" if pytest_data["child_attributes_included"] else "omitted"
        parts.append("<p>Direct testcase child attributes in this inventory: " + status + ".</p>")
        parts.append(pytest_child_summary(pytest_data))
        parts.append('<details><summary>Inventory</summary><pre>' + esc(source_json(pytest_data)) + '</pre></details>')
    parts.append('<h2 id="input-hashes" tabindex="-1">ATLAS and EAIV input hashes / SHA-256</h2>')
    parts.append(items(f"{k}: {v}" for k, v in report["sha256"].items()))
    parts.append('</main></body></html>')
    return "".join(parts)

def check_expected_digest(raw, expected, label):
    if expected is None:
        return
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected.lower()):
        raise ValueError(f"invalid {label} expected SHA-256")
    if workshop.digest(raw) != expected.lower():
        raise ValueError(f"{label} SHA-256 mismatch")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline review preview")
    parser.add_argument("paired", help="ATLAS paired CSV")
    parser.add_argument("comparison", help="EAIV comparison JSON")
    parser.add_argument("output", help="New HTML file; must not exist")
    parser.add_argument("--synthetic-demo", action="store_true", help="label ATLAS and EAIV inputs as simulated")

    parser.add_argument("--queue-page", type=int, default=1, help="queue page, 10 per source")
    parser.add_argument("--pytest-xml", help="Optional pytest-style XML inventory")
    parser.add_argument("--expect-paired-sha256", help="expected paired CSV SHA-256")
    parser.add_argument("--expect-comparison-sha256", help="expected comparison JSON SHA-256")
    parser.add_argument("--expect-pytest-sha256", help="expected pytest XML SHA-256")
    parser.add_argument("--include-pytest-child-attributes", action="store_true", help="Include potentially sensitive pytest testcase child attributes")

    args = parser.parse_args(argv)
    try:
        io_role = "ATLAS paired input"
        atlas = workshop.read_bounded(args.paired)
        io_role = "EAIV comparison input"
        eaiv = workshop.read_bounded(args.comparison)
        io_role = "other operation"
        matched = []
        for raw, expected, label in (
            (atlas, args.expect_paired_sha256, "ATLAS paired"),
            (eaiv, args.expect_comparison_sha256, "EAIV comparison"),
        ):
            check_expected_digest(raw, expected, label)
            if expected is not None:
                matched.append(label)
        if args.expect_pytest_sha256 is not None and args.pytest_xml is None:
            raise ValueError("--expect-pytest-sha256 requires --pytest-xml")
        if args.include_pytest_child_attributes and args.pytest_xml is None: raise ValueError("--include-pytest-child-attributes requires --pytest-xml")

        pytest_data = None
        if args.pytest_xml is not None:
            io_role = "pytest XML input"
            with open(args.pytest_xml, "rb") as stream:
                pytest_raw = stream.read(pytest_inventory.MAX_BYTES + 1)
            io_role = "other operation"
            check_expected_digest(pytest_raw, args.expect_pytest_sha256, "pytest XML")
            if args.expect_pytest_sha256 is not None:
                matched.append("pytest XML")
            pytest_data = pytest_inventory.inventory(pytest_raw, include_child_attributes=args.include_pytest_child_attributes)

        document = render(workshop.workshop(atlas, eaiv), args.synthetic_demo, args.queue_page, pytest_data, matched)
        io_role = "HTML output"
        try:
            output = open(args.output, "x", encoding="utf-8")
        except FileExistsError as exc:
            print(f"preview: I/O error (FileExistsError, errno {exc.errno}) during HTML output: already exists; choose a new path. No file was overwritten.", file=sys.stderr)
            return 2
        with output:
            output.write(document)
    except OSError as exc:
        print(f"preview: I/O error ({type(exc).__name__}, errno {exc.errno}) during {io_role}", file=sys.stderr)
        if io_role == "HTML output":
            print("preview: If output creation began, it may be incomplete", file=sys.stderr)
        return 2
    except (ValueError, csv.Error, RecursionError, pytest_inventory.expat.ExpatError) as exc:
        print(f"preview: {exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
