"""Recheck only the four fixed Proof Room 0.1.0 educational investigations."""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

from . import contract

FORMAT = "proof-room-0.1.0"
SCOPE = "Original educational examples; bounded checker, not Lean; unauthenticated session record"
MAX_ATTEMPTS = 128
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
FAILED = "Selected argument did not establish requested result."

# This closed case table documents the accepted interchange format, not
# executable source or a general proof language. It is independent of the
# Proof Room repository or any server. Origin: v0.1.0, source commit d8b995d.
CASES = {
    "Reorder a conjunction": (
        "P ∧ Q ⊢ Q ∧ P",
        ("Extract Q, extract P, then introduce Q ∧ P.", "Extract P, extract Q, then introduce P ∧ Q."),
        "Verified deduction relative to the premise and these rules.",
    ),
    "Follow an implication": (
        "P, P → Q ⊢ Q",
        ("Apply modus ponens to P → Q and P.", "Apply modus ponens with P as the implication."),
        "Verified deduction relative to the premises and these rules.",
    ),
    "Find a counterexample": (
        "(P → Q) → (Q → P)",
        ("P = true, Q = true", "P = false, Q = true", "P = true, Q = false", "P = false, Q = false"),
        "Verified counterexample, not a proof of an alternative theorem.",
    ),
    "Look beyond the sample": (
        "For every n ∈ ℕ, n ≤ 10",
        ("n = 10", "n = 11", "n = 0"),
        "The finite sample passes, but the universal statement is false.",
    ),
}


def _bool(value: bool) -> str:
    return str(value).lower()


def _deduction_end(ok: bool) -> str:
    return "Last line matches the goal." if ok else "Last line does not match the goal."


def _recheck(title: str, index: int) -> tuple[bool, list[str]]:
    """Recompute a bounded exercise from the trusted case and option index.

    Never evaluate imported formulas, traces, or code. The two deductions
    apply introduction/elimination or implication to fixed premises. The
    other exercises evaluate ordinary Boolean implication or a natural
    number witness independently of the original JavaScript checker.
    """
    if title == "Reorder a conjunction":
        premise = ("P", "Q")
        if index == 0:
            terms, rules = premise[::-1], ("right", "left")
        else:
            terms, rules = premise, ("left", "right")
        ok = terms == ("Q", "P")
        return ok, [
            "Step 1: (P ∧ Q) (premise).",
            f"Step 2: {terms[0]} ({rules[0]}).",
            f"Step 3: {terms[1]} ({rules[1]}).",
            f"Step 4: ({' ∧ '.join(terms)}) (and).",
            _deduction_end(ok),
        ]
    if title == "Follow an implication":
        atom = "P"
        implication = ("P", "Q")
        trace = ["Step 1: P (premise).", "Step 2: (P → Q) (premise)."]
        # The second option reverses the implication and atom operands.
        antecedent, consequent = implication
        if index == 0 and antecedent == atom:
            ok = consequent == "Q"
            return ok, [*trace, f"Step 3: {consequent} (mp).", _deduction_end(ok)]
        return False, [*trace, "Step 3: rule mp does not apply."]
    if title == "Find a counterexample":
        p, q = ((True, True), (False, True), (True, False), (False, False))[index]
        forward, converse = not p or q, not q or p
        whole = not forward or converse
        return not whole, [
            f"P = {_bool(p)}, Q = {_bool(q)}.",
            f"P → Q = {_bool(forward)}; Q → P = {_bool(converse)}.",
            f"Whole claim evaluates to {_bool(whole)}.",
            "This assignment does not refute the claim."
            if whole
            else "One counterexample refutes the universal claim.",
        ]
    n = (10, 11, 0)[index]
    sample = all(number <= 10 for number in range(11))
    ok = n > 10
    return ok, [
        f"All eleven values from 0 through 10 satisfy n ≤ 10: {_bool(sample)}.",
        f"Candidate witness n = {n}.",
        "The witness violates n ≤ 10. The universal claim fails."
        if ok
        else "This value does not refute the claim. Passing a finite sample does not establish universality.",
    ]


def _time(value: Any) -> None:
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise ValueError("expected an ISO UTC timestamp with milliseconds")
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("invalid ISO UTC timestamp") from exc


def _string(value: Any, maximum: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= maximum


def inspect_export(raw: bytes) -> dict:
    """Inspect one bounded export, retaining only fixed local exercise text."""
    if not 0 < len(raw) <= contract.MAX_JSON:
        raise ValueError("Proof Room evidence requires 1 to 131072 bytes")
    data = contract.decode(raw)
    contract.fields(data, "format exportedAt scope attempts", "Proof Room export")
    if data["format"] != FORMAT or data["scope"] != SCOPE:
        raise ValueError("unsupported Proof Room format or scope")
    _time(data["exportedAt"])
    attempts = data["attempts"]
    if not isinstance(attempts, list) or not 0 < len(attempts) <= MAX_ATTEMPTS:
        raise ValueError(f"Proof Room evidence requires 1 to {MAX_ATTEMPTS} attempts")
    rows: list[dict] = []
    for number, attempt in enumerate(attempts, 1):
        contract.fields(attempt, "time caseTitle claim choice passed trace interpretation", "attempt")
        _time(attempt["time"])
        title, choice = attempt["caseTitle"], attempt["choice"]
        if not isinstance(title, str) or title not in CASES or not isinstance(choice, str):
            raise ValueError(f"attempt {number}: unknown exercise or choice")
        claim, choices, meaning = CASES[title]
        if choice not in choices:
            raise ValueError(f"attempt {number}: unknown exercise or choice")
        trace = attempt["trace"]
        if (
            type(attempt["passed"]) is not bool
            or not _string(attempt["claim"], 256)
            or not _string(attempt["interpretation"], 256)
            or not isinstance(trace, list)
            or not 0 < len(trace) <= 16
            or not all(_string(line, 256) for line in trace)
        ):
            raise ValueError(f"attempt {number}: invalid outcome or evidence text")
        passed, local_trace = _recheck(title, choices.index(choice))
        expected = {
            "claim": claim,
            "passed": passed,
            "trace": local_trace,
            "interpretation": meaning if passed else FAILED,
        }
        disagreements = [key for key, value in expected.items() if attempt[key] != value]
        # No arbitrary imported text, filenames, timestamps, or paths leave
        # the parser; known labels are selected from a closed local table.
        rows.append(
            {
                "number": number,
                "case": title,
                "claim": claim,
                "choice": choices[choices.index(choice)],
                "reported_passed": attempt["passed"],
                "rechecked_passed": passed,
                "rechecked_trace": local_trace,
                "rechecked_interpretation": expected["interpretation"],
                "disagreements": disagreements,
            }
        )
    return {
        "scope": "fixed educational exercise replay only; unauthenticated evidence; no authorization",
        "source_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "attempts": len(rows),
        "agreeing_records": sum(not row["disagreements"] for row in rows),
        "rechecked_successes": sum(row["rechecked_passed"] for row in rows),
        "rechecked_failures": sum(not row["rechecked_passed"] for row in rows),
        "rows": rows,
    }


CSS = """body{font:1rem/1.6 system-ui,sans-serif;max-width:65rem;margin:2rem auto;padding:0 1rem;color:#183134;background:#f6f8f8}header,article{border:1px solid #b7c8c9;background:white;padding:1rem 1.5rem;margin:1rem 0;border-radius:.5rem}code{overflow-wrap:anywhere}h1,h2{line-height:1.2}.mismatch{border-left:.35rem solid #9b3327}.match{border-left:.35rem solid #276d62}dt{font-weight:bold}dd{margin:0 0 .6rem}p{margin:.7rem 0}ol{padding-left:1.7rem}"""


def render_review(result: dict) -> bytes:
    """Script-free local review; all dynamic text goes through HTML escaping."""
    blocks = []
    for row in result["rows"]:
        mismatches = row["disagreements"]
        state = "Disagreement" if mismatches else "Record agrees"
        trace = "".join(f"<li>{escape(line)}</li>" for line in row["rechecked_trace"])
        reported = "Check passed" if row["reported_passed"] else "Check failed"
        rechecked = "Check passed" if row["rechecked_passed"] else "Check failed"
        blocks.append(
            f'<article class="{"mismatch" if mismatches else "match"}">'
            f"<h2>{row['number']}. {escape(row['case'])}</h2><strong>{state}</strong>"
            f"<dl><dt>Known exercise</dt><dd>{escape(row['claim'])}</dd>"
            f"<dt>Selected answer</dt><dd>{escape(row['choice'])}</dd>"
            f"<dt>Reported (untrusted)</dt><dd>{reported}</dd><dt>Local replay</dt><dd>{rechecked}</dd></dl>"
            f"<p>Fields disagreeing: {escape(', '.join(mismatches) or 'none')}</p>"
            f"<ol>{trace}</ol><p>{escape(row['rechecked_interpretation'])}</p></article>"
        )
    css_hash = base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        f"style-src 'sha256-{css_hash}'; base-uri 'none'; form-action 'none'\">"
        f"<title>ATLAS · Proof Room evidence review</title><style>{CSS}</style></head><body>"
        "<header><p>ATLAS · Educational evidence review</p><h1>Review Proof Room evidence</h1>"
        "<p>Unauthenticated export: fixed-case replay only, not Lean, source authentication, "
        "a deployment gate, or approval. A human must interpret the findings. "
        "A recorded failed attempt can agree with a local failed replay.</p>"
        f"<p>{result['agreeing_records']} of {result['attempts']} records agree. "
        f"{result['rechecked_successes']} local checks succeeded; "
        f"{result['rechecked_failures']} failed.</p>"
        f"<p>Exact input digest: <code>{escape(result['source_sha256'])}</code></p>"
        "<p>Imported free text and timestamps are not included. Keep the original record "
        "and saved digest separately for a private review.</p></header><main>"
        + "".join(blocks)
        + "</main><footer>Vers3Dynamics · No network requests or executable imported content.</footer></body></html>"
    ).encode()


def write_review(evidence: Path, output: Path) -> dict:
    result = inspect_export(contract.read(evidence))
    page = render_review(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as handle:
        handle.write(page)
    return {key: value for key, value in result.items() if key != "rows"}
