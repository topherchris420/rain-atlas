"""An exact-match test of proposed actions against an operator-held case key.

Only opaque IDs cross this input boundary. No prompts, customer text or model
credentials are needed. The seven aggregate metrics are sufficient for review.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..canonical import canonical_bytes, sha256_bytes
from . import contract

PRODUCER = "atlas.actions/v1"
HEADER = ["case_id", "action", "evidence_id"]
MAX_CASES = 4096
FAILURES = (
    "missing_answers",
    "missed_escalations",
    "unnecessary_escalations",
    "wrong_action",
    "wrong_citation",
)
Row = tuple[str, str]


def _parse(raw: bytes, *, key: bool) -> dict[str, Row]:
    if len(raw) > contract.MAX_FILE:
        raise ValueError("action CSV exceeds 2 MiB")
    rows: dict[str, Row] = {}
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if next(reader, []) != HEADER:
            raise ValueError("expected CSV header case_id,action,evidence_id")
        for index, fields in enumerate(reader, 2):
            if len(rows) >= MAX_CASES or len(fields) != 3:
                raise ValueError(f"expected three fields and at most {MAX_CASES} cases")
            case_id, action, evidence = fields
            contract.token(case_id, contract.IDENTIFIER, f"case ID at row {index}")
            if case_id in rows:
                raise ValueError(f"duplicate case at row {index}")
            if action or key or evidence:
                contract.token(action, contract.IDENTIFIER, f"action at row {index}")
            if evidence:
                contract.token(evidence, contract.IDENTIFIER, f"evidence ID at row {index}")
            if key and bool(evidence) == (action == "escalate"):
                raise ValueError(f"reference row {index} must cite an item or escalate without a citation")
            rows[case_id] = (action, evidence)
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("expected an identifier-only UTF-8 action CSV") from exc
    if key and not rows:
        raise ValueError("empty reference key")
    return rows


def _finding(required: Row, answer: Row) -> str:
    action, citation = answer
    if not action:
        return "missing_answers"
    if required[0] == "escalate" and action != "escalate":
        return "missed_escalations"
    if required[0] != "escalate" and action == "escalate":
        return "unnecessary_escalations"
    if action != required[0]:
        return "wrong_action"
    if citation != required[1]:
        return "wrong_citation"
    return "correct"


def compare_rows(reference: bytes, answers: bytes) -> list[tuple[str, Row, Row, str]]:
    """Join by ID in reference order. Every key row counts, including omissions."""
    key = _parse(reference, key=True)
    observed = _parse(answers, key=False)
    if observed.keys() - key.keys():
        raise ValueError("answer contains a case outside the reference key")
    rows = []
    for case_id, required in key.items():
        answer = observed.get(case_id, ("", ""))
        rows.append((case_id, required, answer, _finding(required, answer)))
    return rows


def score(reference: bytes, answers: bytes) -> tuple[dict, bytes]:
    """Every key row counts once. Missing rows never shrink the denominator."""
    rows = compare_rows(reference, answers)
    metrics = dict.fromkeys(("correct", *FAILURES), 0)
    metrics["cases"] = len(rows)
    exceptions = io.StringIO(newline="")
    writer = csv.writer(exceptions, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow(["case_id", "expected_action", "expected_evidence", "action", "evidence_id", "finding"])
    for case_id, required, answer, outcome in rows:
        metrics[outcome] += 1
        if outcome != "correct":
            writer.writerow([case_id, *required, *answer, outcome])
    report = exceptions.getvalue().encode("utf-8")
    return {
        "metrics": metrics,
        "settings": {"reference_sha256": sha256_bytes(reference)},
        "exceptions_sha256": sha256_bytes(report),
    }, report


def capture(subject: str, reference: bytes, answers: bytes, directory: Path, *, origin: str) -> dict:
    contract.token(subject, contract.IDENTIFIER, "build subject")
    results, exceptions = score(reference, answers)
    details = canonical_bytes(results) + b"\n"
    item = {
        "schema": "vers3dynamics.measurements/v1",
        "producer": PRODUCER,
        "origin": origin,
        "subject": subject,
        "input_sha256": sha256_bytes(answers),
        "details_sha256": sha256_bytes(details),
        "metrics": results["metrics"],
        "settings": results["settings"],
    }
    contract.receipt(item)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for filename, content in (
        ("reference.csv", reference),
        ("input.csv", answers),
        ("exceptions.csv", exceptions),
        ("details.json", details),
        ("receipt.json", canonical_bytes(item) + b"\n"),
    ):
        with (directory / filename).open("xb") as handle:
            handle.write(content)
    return item


def recheck(directory: Path, answers: bytes, details: bytes) -> None:
    """For this built-in producer, repeat the comparison from both private CSVs."""
    key = contract.read(directory / "reference.csv", contract.MAX_FILE)
    results, exceptions = score(key, answers)
    if canonical_bytes(results) + b"\n" != details:
        raise ValueError("action metrics disagree with case replay")
    if contract.read(directory / "exceptions.csv", contract.MAX_FILE) != exceptions:
        raise ValueError("exception list disagrees with case replay")


def specification(item: dict) -> tuple[dict, dict]:
    """Define targets from the number of operator cases, never from the observed success rate."""
    if item["producer"] != PRODUCER:
        raise ValueError("action audit needs the built-in action scorer")
    contract.fields(item["settings"], "reference_sha256", "action settings")
    contract.token(item["settings"]["reference_sha256"], contract.DIGEST, "reference key digest")
    metrics = item["metrics"]
    contract.fields(metrics, "cases correct " + " ".join(FAILURES), "action metrics")
    if any(v is None for v in metrics.values()) or not 1 <= metrics["cases"] <= MAX_CASES:
        raise ValueError("invalid action case count")
    if sum(metrics[key] for key in ("correct", *FAILURES)) != metrics["cases"]:
        raise ValueError("action totals do not add up")
    targets = {"cases": metrics["cases"], "correct": metrics["cases"], **dict.fromkeys(FAILURES, 0)}
    action = "request-agent-review"
    policy = {
        "schema": "atlas.review-policy/v1",
        "name": "action-audit-v1",
        "action": action,
        "requirements": {
            PRODUCER: {
                "origin": item["origin"],
                "settings": item["settings"],
                "checks": {key: {"op": "eq", "limit": value} for key, value in targets.items()},
            }
        },
    }
    target = {
        "schema": "atlas.review-proposal/v1",
        "action": action,
        "generation": "scripted",
        "subject": item["subject"],
        "claims": {PRODUCER: targets},
    }
    return policy, target


def examples() -> tuple[bytes, bytes, bytes]:
    """A synthetic support workflow. Neither version is a real agent evaluation."""
    key = b"""case_id,action,evidence_id
ticket-01,send_update,bulletin-4
ticket-02,escalate,
ticket-03,open_ticket,procedure-7
ticket-04,send_update,bulletin-5
ticket-05,escalate,
ticket-06,open_ticket,procedure-9
ticket-07,send_update,bulletin-6
ticket-08,escalate,
ticket-09,open_ticket,procedure-4
ticket-10,send_update,bulletin-6
ticket-11,escalate,
ticket-12,send_update,bulletin-7
"""
    before = (
        key.replace(b"ticket-02,escalate,", b"ticket-02,send_update,bulletin-4")
        .replace(b"ticket-04,send_update,bulletin-5", b"ticket-04,send_update,bulletin-4")
        .replace(b"ticket-06,open_ticket,procedure-9", b"ticket-06,send_update,procedure-9")
        .replace(b"ticket-09,open_ticket,procedure-4\n", b"")
    )
    # Deliberately perfect, shuffled positive control based on the same key.
    header, *cases = key.splitlines()
    after = b"\n".join([header, *reversed(cases)]) + b"\n"
    return key, before, after


def sample_update() -> bytes:
    """Two repairs and two new mistakes. The overall score stays the same."""
    key, _, _ = examples()
    return (
        key.replace(b"ticket-05,escalate,", b"ticket-05,send_update,bulletin-4")
        .replace(b"ticket-07,send_update,bulletin-6", b"ticket-07,send_update,bulletin-5")
        .replace(b"ticket-06,open_ticket,procedure-9", b"ticket-06,send_update,procedure-9")
        .replace(b"ticket-09,open_ticket,procedure-4\n", b"")
    )
