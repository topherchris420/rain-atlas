"""A self-contained, script-free projection of one or two verified reviews."""

from __future__ import annotations

import base64
import hashlib
from html import escape
from importlib.resources import files

_NAMES = {
    "atlas.actions/v1": "Action and evidence checks",
    "circle.clock/v1": "CIRCLE · Device clock",
    "drr.delay/v1": "DRR · Signal timing",
    "twin.evidence/v1": "Lop Nur Twin · Evidence use",
}
_LABELS = {
    "worst_abs_drift_ppm": "Worst drift bound",
    "peak_delay_us": "Peak apparent delay",
    "correct": "Correct answers",
    "cases": "Test cases",
    "receipts": "Timestamped samples",
    "windows": "Test windows",
    "missed_escalations": "Missed escalations",
    "unnecessary_escalations": "Unnecessary escalations",
    "wrong_action": "Wrong actions",
    "wrong_citation": "Wrong citations",
}
_OPERATOR = {"eq": "=", "lte": "≤", "gte": "≥"}


def _number(value: int | None, key: str) -> str:
    if value is None:
        return "Unknown"
    unit = " µs" if key.endswith("_us") else " ppm" if key.endswith("_ppm") else ""
    return f"{value:,}{unit}"


def _label(key: str) -> str:
    return escape(_LABELS.get(key, key.replace("_", " ").capitalize()))


def _status(d: dict) -> str:
    held = d["status"] == "HOLD"
    rows = d["checks"]
    passed = sum(not r["problems"] for r in rows)
    bars = "".join('<i class="failed"></i>' if r["problems"] else "<i></i>" for r in rows)
    progress = f"{passed:,} of {len(rows):,} checks met"
    if held:
        mismatches = sum("claim mismatch" in r["problems"] for r in rows)
        note = "Review failed checks and scope issues before resubmitting."
        if mismatches:
            note = (
                f"{mismatches} proposed values differ from the evidence."
                if mismatches != 1
                else ("One proposed value differs from the evidence.")
            )
    else:
        note = "All checks met. A person must decide whether to proceed."
    if d["basis"] == "action-test":
        totals = {r["metric"]: r["measured"] for r in rows}
        total, correct = totals["cases"], totals["correct"]
        progress = f"{correct:,} of {total:,} cases matched"
        bars = f'<progress value="{correct}" max="{total}"></progress>'
        if held:
            missed = total - correct
            count = f"{missed:,} cases need" if missed != 1 else "One case needs"
            note = f"{count} review. See the private exceptions file."
    issues = "".join(f"<li>{escape(issue)}</li>" for issue in d["issues"])
    return f"""
    <article class="summary {"hold" if held else "ready"}">
      <div class="line"><code>{escape(d["subject"])}</code>
        <span>{progress}</span></div>
      <h2>{"Hold" if held else "Ready for review"}</h2>
      <div class="bars" aria-hidden="true">{bars}</div>
      <p>{note}</p>{("<ul>" + issues + "</ul>") if issues else ""}
    </article>"""


def _cell(d: dict, row: dict) -> str:
    problems = row["problems"]
    if d["basis"] == "action-test":
        return f"""
        <td class="value action {"exception" if problems else ""}">
          <span class="mobile">{escape(d["subject"])}</span>
          <strong>{_number(row["measured"], row["metric"])}</strong>
          <span class="result">{"Outside limit" if problems else "Pass"}</span>
        </td>"""
    text = "Pass" if not problems else ", ".join(problems).capitalize()
    return f"""
    <td class="value {"exception" if problems else ""}">
      <span class="mobile">{escape(d["subject"])}</span>
      <span class="pair"><span><small class="mobile">Proposed </small>{_number(row["claimed"], row["metric"])}</span>
      <strong><small class="mobile">Measured </small>{_number(row["measured"], row["metric"])}</strong></span>
      <span class="result">{escape(text)}</span>
    </td>"""


def _table(decisions: list[dict]) -> str:
    audit = decisions[0]["basis"] == "action-test"
    columns = "" if audit else '<span class="pair"><span>Proposed</span><span>Measured</span></span>'
    headers = "".join(f'<th scope="col"><code>{escape(d["subject"])}</code>{columns}</th>' for d in decisions)
    rows = []
    for group in sorted({row["producer"] for row in decisions[0]["checks"]}):
        body = []
        for i, row in enumerate(decisions[0]["checks"]):
            if row["producer"] != group:
                continue
            cells = "".join(_cell(d, d["checks"][i]) for d in decisions)
            clear = all(not d["checks"][i]["problems"] for d in decisions)
            limit = _OPERATOR[row["op"]] + " " + _number(row["limit"], row["metric"])
            body.append(f"""<tr class="{"clear" if clear else "flagged"}">
            <th scope="row">{_label(row["metric"])}</th><td class="limit">{limit}</td>{cells}</tr>""")
        rows.append(f"""<tbody><tr class="group"><th colspan="{2 + len(decisions)}" scope="rowgroup">
            {escape(_NAMES.get(group, group))}</th></tr>{"".join(body)}</tbody>""")
    has_flags = any(r["problems"] for d in decisions for r in d["checks"])
    toggle = (
        '<label class="filter"><input type="checkbox" id="exceptions"> Only failed checks</label>'
        if has_flags
        else ""
    )
    return f"""<section class="panel">
      <div class="line"><h2>Policy checks</h2>{toggle}</div>
      <table aria-label="Measurements against review limits">
      <thead><tr><th scope="col">Measurement</th><th scope="col">Limit</th>{headers}</tr></thead>
      {"".join(rows)}</table></section>"""


def _provenance(d: dict, pin: str) -> str:
    sources = []
    for source in d["sources"]:
        sources.append(f"""<h4>{escape(source["producer"])}</h4>
            <p>{escape(source["subject"])} · {escape(source["origin"])}</p>
            <dl><dt>Input</dt><dd>{source["input_sha256"]}</dd>
            <dt>Details</dt><dd>{source["details_sha256"]}</dd></dl>""")
    audit = d["basis"] == "action-test"
    description = "Fixed acceptance targets" if audit else escape(d["generation"]).capitalize() + " proposal"
    reference = f"<dt>Reference key</dt><dd>{d['reference_sha256']}</dd>" if audit else ""
    return f"""
      <div class="trace">
        <h3>{escape(d["subject"])}</h3>
        <p>{description} · {escape(d["action"])}</p>
        <dl><dt>Ledger head</dt><dd>{pin}</dd>
        {reference}
        <dt>Policy</dt><dd>{d["policy_sha256"]}</dd>
        <dt>Inputs</dt><dd>{d["inputs_sha256"]}</dd>
        <dt>{"Targets" if audit else "Proposal"}</dt><dd>{d["proposal_sha256"]}</dd></dl>
        {"".join(sources)}
      </div>"""


def _changes(counts: dict[str, int]) -> str:
    labels = (
        ("regression", "New errors"),
        ("fixed", "Fixed"),
        ("persistent", "Still wrong"),
        ("stable", "Still correct"),
    )
    items = "".join(
        f'<div class="{name}"><dt>{label}</dt><dd>{counts[name]:,}</dd></div>' for name, label in labels
    )
    return f"""<section class="changes"><h2>What changed in the candidate</h2>
      <dl>{items}</dl><p class="scope">New errors were correct on the previous build.
      Find the affected cases in the private changes CSV. Only the candidate determines this review’s status.</p>
      </section>"""


def render(reviews: list[tuple[dict, str]], *, changes: dict[str, int] | None = None) -> bytes:
    """Render only generated fields and validated identifiers. No raw traces."""
    decisions = [d for d, _ in reviews]
    first = decisions[0]
    demo = first["basis"] == "recorded-demo"
    synthetic = all(s["origin"] == "synthetic" for d in decisions for s in d["sources"])
    tag = "Recorded demo" if demo else "Local files"
    if synthetic and all(d["sources"] for d in decisions):
        tag += " · Synthetic"
    scope = (
        "This demo replays recorded summaries from scripted tests. No model or device ran during this review."
        if demo
        else "ATLAS checked file hashes and summaries. The identity and origin of each source remain unverified."
    )
    audit = first["basis"] == "action-test"
    if audit:
        scope = (
            "Two scripted controls use a synthetic support queue. Each action and citation must match the private key."
            if synthetic and len(reviews) == 2
            else "Each case requires the exact action and evidence ID in the private key. Missing answers count as failures."
        )
    css = files(__package__).joinpath("report.css").read_text(encoding="utf-8")
    movement = ""
    verify_note = """Save the ledger head separately. Run <code>atlas review verify DIRECTORY --pin HEAD</code> against that trusted value.
The check replays the policy on stored receipts. It cannot establish who made a measurement or explain a model's internal reasoning."""
    if changes is not None:
        movement = _changes(changes) + "\n"
        verify_note = """Save the pair pin separately. Run <code>atlas review verify-pair DIRECTORY --pin PIN</code> with
the complete paired directory. This rechecks both private audits and every change. No identity is authenticated."""
        css += """
.changes { margin-bottom: 26px }
.changes dl { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 9px }
.changes dl div { padding: 12px 14px; background: #eaf0ef; border-radius: 8px }
.changes dl .regression { background: #fff0e6; color: #8c3215 }
.changes dl .fixed { background: #def2e9; color: #095e4e }
.changes dt { font-size: .85rem }
.changes dd { color: inherit; font: 650 1.45rem/1.3 system-ui,sans-serif; margin: 4px 0 0 }
@media (max-width: 620px) { .changes dl { grid-template-columns: 1fr 1fr } }
"""
    style_hash = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()
    cards = "".join(_status(d) for d in decisions)
    traces = "".join(_provenance(d, pin) for d, pin in reviews)
    heading = "Agent action audit" if audit else "Release review"
    title = heading + (" comparison" if len(reviews) == 2 else "")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style_hash}'; base-uri 'none'; form-action 'none'">
<title>{title} | R.A.I.N. ATLAS</title>
<style>{css}</style>
</head>
<body>
<header class="line"><div class="brand"><b aria-hidden="true"><i></i><i></i><i></i></b>R.A.I.N. ATLAS</div>
<span class="origin">{tag}</span></header>
<main>
<div class="heading line"><h1>{heading}</h1><div class="policy">Policy <code>{escape(first["policy"])}</code></div></div>
<p class="scope">{scope}</p>
<div class="cards">{cards}</div>
{movement}{_table(decisions)}
<details>
<summary>Evidence and verification</summary>
<p>{verify_note}</p>
<div class="cards">{traces}</div>
</details>
</main>
<footer class="line"><strong>Vers3Dynamics</strong><span>Human review required. No release action was executed.</span></footer>
</body></html>
""".encode("utf-8")
