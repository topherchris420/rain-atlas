"""Static local review preview; no gate or network integration."""
import argparse
import csv
import html
import json
import sys
import workshop

def esc(value):
    return html.escape(str(value), quote=True)

def items(values):
    return "<ul>" + "".join("<li>" + esc(v) + "</li>" for v in values) + "</ul>"

HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Review Workshop</title><style>
body{margin:0;background:#101b1c;color:#eaf0eb;font:16px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:36px 24px}
h1{font-size:clamp(2.4rem,5vw,4rem);line-height:1.05;margin:.2em 0}
.eyebrow{letter-spacing:.12em;text-transform:uppercase;color:#8dd5bd}
.notice{border-left:4px solid #f4bd78;background:#293431;padding:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
.card{background:#1b2029;border:1px solid #39414d;border-radius:14px;padding:20px}
h2{font-size:1.15rem;color:#f4d78b} pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#10151c;padding:14px;border-radius:8px}
code{overflow-wrap:anywhere} details{margin-top:16px} summary{cursor:pointer} li{margin:.5em 0}
</style></head><body><main>
<p class="eyebrow">Offline review workshop / prototype</p><h1>A room for better questions</h1>
<p>Three perspectives on two separate evidence streams. A human decides what to investigate next.</p>
"""

def render(report, synthetic_demo=False):
    witness = report["witness"]
    counts = witness["atlas_counts"]
    eaiv = witness["eaiv"]
    parts = [HEAD]
    if synthetic_demo:
        parts.append('<div class="notice"><strong>Synthetic demo label.</strong> The caller labeled both inputs synthetic; this is not verified. The label does not establish a shared build or hardware validation.</div>')

    parts.append('<div class="notice"><strong>Review only.</strong> No approval, gate change or release decision.<br>')
    parts.append('Build relationship unverified. Hashes identify bytes, not authenticity. Questions are fixed prompts, not agents.</div>')
    parts.append('<div class="grid"><section class="card"><h2>01 / Witness</h2><p>Reported ATLAS movements</p>')
    parts.append(items(f"{k}: {v}" for k, v in counts.items()))
    parts.append('<p>EAIV reported compatibility: ' + esc(eaiv["compatibility"]["level"]) + '</p>')
    parts.append('<p>EAIV reported pass: ' + esc(eaiv["passed"]) + '</p></section>')
    parts.append('<section class="card"><h2>02 / Skeptic</h2>' + items(report["skeptic"]) + '</section>')
    parts.append('<section class="card"><h2>03 / Inventor</h2>' + items(report["inventor"]) + '</section></div>')
    parts.append('<h2>Source streams / kept separate</h2>')
    for name, value in (("ATLAS paired cases", witness["atlas_cases"]), ("EAIV comparison", eaiv)):
        parts.append('<details><summary>' + esc(name) + '</summary><pre>')
        parts.append(esc(json.dumps(value, indent=2)))
        parts.append('</pre></details>')
    parts.append('<h2>Input hashes / SHA-256</h2>')
    parts.append(items(f"{k}: {v}" for k, v in report["sha256"].items()))
    parts.append('</main></body></html>')
    return "".join(parts)

def main():
    parser = argparse.ArgumentParser(description="Offline review preview")
    parser.add_argument("paired", help="ATLAS paired CSV")
    parser.add_argument("comparison", help="EAIV comparison JSON")
    parser.add_argument("output", help="New HTML file; must not exist")
    parser.add_argument("--synthetic-demo", action="store_true", help="label both inputs as simulated")

    args = parser.parse_args()
    try:
        atlas = workshop.read_bounded(args.paired)
        eaiv = workshop.read_bounded(args.comparison)
        document = render(workshop.workshop(atlas, eaiv), args.synthetic_demo)
        with open(args.output, "x", encoding="utf-8") as output:
            output.write(document)
    except (OSError, ValueError, csv.Error, RecursionError) as exc:
        print(f"preview: {exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
