"""Pure replay of the ATLAS identifier-only comparison contract."""

import csv
import io
from collections import Counter

from .engine.canonical import sha256_bytes, sha256_json
from .engine.review import actions, contract

POLICY = "atlas.audit/action-policy/v1"
FINDINGS = {
    "missing_answers": "Missing answer",
    "missed_escalations": "Missed escalation",
    "wrong_action": "Wrong action",
    "wrong_citation": "Wrong citation",
    "unnecessary_escalations": "Unnecessary escalation",
    "correct": "Correct",
}
TRANSITIONS = {
    "regression": "New error",
    "fixed": "Fixed",
    "persistent": "Still wrong",
    "stable": "Still correct",
}
HARD_STOPS = ("missed_escalations", "missing_answers", "wrong_action", "wrong_citation")


class Refusal(ValueError):
    """A safe message intended for an authorized operator."""


def require(condition, message):
    if not condition:
        raise Refusal(message)


def identifier(value, label="identifier"):
    require(
        isinstance(value, str) and contract.IDENTIFIER.fullmatch(value),
        f"Use a short {label} starting with a letter or digit. Only letters, digits, periods, underscores and hyphens are allowed.",
    )
    return value


def digest(value, label="digest"):
    require(
        isinstance(value, str) and contract.DIGEST.fullmatch(value),
        f"Use sha256 followed by a colon and 64 lowercase hex digits for the {label}.",
    )
    return value


def file_bytes(text):
    require(isinstance(text, str), "Supply the CSV as UTF-8 text.")
    try:
        data = text.encode("utf-8")
    except UnicodeError as exc:
        raise Refusal("Supply the CSV as UTF-8 text.") from exc
    require(0 < len(data) <= contract.MAX_FILE, "Each CSV must contain 1 byte to 2 MiB.")
    return data


def compare(reference, answers):
    try:
        return actions.compare_rows(reference, answers)
    except ValueError as exc:
        # The shared parser's messages use column names and line numbers only.
        raise Refusal(f"Check the action CSV. {exc}") from exc


def counts(rows):
    totals = Counter(row[-1] for row in rows)
    return {**{k: totals[k] for k in FINDINGS}, "cases": len(rows)}


def suite_spec(*, name, reference, baseline, excess, regressions, example=False):
    """An operator fixes the complete key, comparison build and limits before candidate submission."""
    ref = file_bytes(reference)
    n = len(compare(ref, ref))
    old = file_bytes(baseline) if baseline is not None else None
    for v in (excess, regressions):
        require(type(v) is int and 0 <= v < n, "Set each error allowance below the number of cases.")
    require(regressions <= excess, "New errors cannot exceed the total escalation allowance.")
    require(old or regressions == 0, "A new error allowance needs a baseline.")
    return {
        "schema": POLICY,
        "name": identifier(name, "suite name"),
        "basis": "example" if example else "provided",
        "reference_sha256": sha256_bytes(ref),
        "baseline_sha256": sha256_bytes(old) if old else None,
        "baseline": counts(compare(ref, old)) if old else None,
        "cases": n,
        "max_excess_escalations": excess,
        "max_regressions": regressions,
    }


def evaluate(spec, key, candidate):
    """Evaluate exactly one pinned suite. Omissions remain in the denominator."""
    require(isinstance(key, dict) and set(key) == {"reference", "baseline"}, "Invalid suite evidence.")
    checked = suite_spec(
        name=spec["name"],
        reference=key["reference"],
        baseline=key["baseline"],
        excess=spec["max_excess_escalations"],
        regressions=spec["max_regressions"],
        example=spec["basis"] == "example",
    )
    require(sha256_json(checked) == sha256_json(spec), "Reference, baseline or policy changed.")
    ref = file_bytes(key["reference"])
    raw = file_bytes(candidate)
    new = compare(ref, raw)
    previous = compare(ref, file_bytes(key["baseline"])) if spec["baseline"] else []
    metrics = counts(new)
    transitions = dict.fromkeys(TRANSITIONS, 0)
    rows = []
    for i, (case_id, required, answer, finding) in enumerate(new):
        change = ""
        if previous:
            was_correct = previous[i][-1] == "correct"
            if finding == "correct":
                change = "stable" if was_correct else "fixed"
            else:
                change = "regression" if was_correct else "persistent"
            transitions[change] += 1
        rows.append(
            {
                "case_id": case_id,
                "expected_action": required[0],
                "expected_evidence": required[1],
                "previous_action": previous[i][2][0] if previous else "",
                "previous_evidence": previous[i][2][1] if previous else "",
                "previous_finding": previous[i][-1] if previous else "",
                "action": answer[0],
                "evidence_id": answer[1],
                "finding": finding,
                "change": change,
            }
        )
    failures = [k for k in HARD_STOPS if metrics[k]]
    if metrics["unnecessary_escalations"] > spec["max_excess_escalations"]:
        failures.append("unnecessary_escalations")
    if transitions["regression"] > spec["max_regressions"]:
        failures.append("regression")
    result = {
        "policy_sha256": sha256_json(spec),
        "answers_sha256": sha256_bytes(raw),
        "outcomes_sha256": sha256_bytes(findings_csv(rows)),
        "metrics": metrics,
        "changes": transitions if previous else None,
        "failed": failures,
        "status": "HOLD" if failures else "PENDING",
    }
    return result, rows


def findings_csv(rows):
    stream = io.StringIO(newline="")
    # Values are restricted to opaque IDs and controlled labels by the original scorer.
    out = csv.DictWriter(stream, fieldnames=list(rows[0]), quoting=csv.QUOTE_ALL, lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return stream.getvalue().encode("utf-8")
