"""Compare two independent exports against the same reference, case by case."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..canonical import sha256_bytes
from . import actions, contract
from .report import render
from .store import _audit, pretty, verify


def movements(reference: bytes, before: bytes, after: bytes) -> tuple[dict[str, int], bytes]:
    """Return disjoint counts plus the complete private join in key order."""
    old = actions.compare_rows(reference, before)
    new = actions.compare_rows(reference, after)
    counts = dict.fromkeys(("regression", "fixed", "persistent", "stable"), 0)
    rows = io.StringIO(newline="")
    writer = csv.writer(rows, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "case_id",
            "expected_action",
            "expected_evidence",
            "previous_action",
            "previous_evidence",
            "previous_finding",
            "candidate_action",
            "candidate_evidence",
            "candidate_finding",
            "change",
        ]
    )
    for (case, expected, previous, a), (_, _, candidate, b) in zip(old, new, strict=True):
        if a == "correct":
            change = "stable" if b == "correct" else "regression"
        else:
            change = "fixed" if b == "correct" else "persistent"
        counts[change] += 1
        writer.writerow([case, *expected, *previous, a, *candidate, b, change])
    return counts, rows.getvalue().encode()


def _project(directory: Path) -> tuple[dict, bytes, bytes]:
    private = directory / "private"
    if any(p.is_symlink() or not p.is_dir() for p in (directory, private, directory / "review")):
        raise ValueError("expected a paired review directory")
    reviews = []
    exports = []
    for name in ("previous", "candidate"):
        base = private / name
        if base.is_symlink() or not base.is_dir():
            raise ValueError("expected a private paired audit")
        raw = base / "private"
        decision, head = verify(base / "review", evidence=[raw])
        if decision["basis"] != "action-test":
            raise ValueError("expected an action audit")
        data = contract.read(raw / "input.csv", contract.MAX_FILE)
        if sha256_bytes(data) != decision["sources"][0]["input_sha256"]:
            raise ValueError("export changed during comparison")
        exports.append(data)
        reviews.append((decision, head))
    first, second = (d for d, _ in reviews)
    if first["subject"] == second["subject"] or first["policy_sha256"] != second["policy_sha256"]:
        raise ValueError("expected distinct builds with the same action policy and reference")
    key = contract.read(private / "previous/private/reference.csv", contract.MAX_FILE)
    if sha256_bytes(key) != first["reference_sha256"]:
        raise ValueError("reference changed during comparison")
    counts, changes = movements(key, exports[0], exports[1])
    summary = {
        "schema": "atlas.action-pair/v1",
        "reference_sha256": first["reference_sha256"],
        "policy_sha256": first["policy_sha256"],
        "changes_sha256": sha256_bytes(changes),
        "changes": counts,
        "cases": sum(counts.values()),
        "builds": [
            {"subject": decision["subject"], "status": decision["status"], "ledger_head": head}
            for decision, head in reviews
        ],
        "status": second["status"],
    }
    return summary, changes, render(reviews, changes=counts)


def verify_pair(directory: Path, *, pin: str) -> dict:
    """Recompute the two audits and all projections against a single trusted digest."""
    summary, changes, page = _project(directory)
    public = directory / "review"
    raw = pretty(summary)
    if sha256_bytes(raw) != pin:
        raise ValueError("paired review differs from saved pin")
    if contract.read(public / "summary.json") != raw or contract.read(public / "index.html") != page:
        raise ValueError("paired summary or page disagrees with replay")
    if contract.read(directory / "private/changes.csv", 2 * contract.MAX_FILE) != changes:
        raise ValueError("private changes disagree with replay")
    return {**summary, "pair_pin": pin}


def audit_pair(
    *,
    out: Path,
    reference: Path,
    before: Path,
    after: Path,
    previous_id: str = "previous",
    candidate_id: str = "candidate",
    expected: str | None = None,
) -> dict:
    """Record two exports and the exact transition for each case. No data leaves the machine."""
    for name in (previous_id, candidate_id):
        contract.token(name, contract.IDENTIFIER, "build subject")
    if previous_id == candidate_id:
        raise ValueError("the two builds need distinct IDs")
    key = contract.read(reference, contract.MAX_FILE)
    if expected is not None and sha256_bytes(key) != expected:
        raise ValueError("trusted reference digest mismatch")
    a, b = (contract.read(p, contract.MAX_FILE) for p in (before, after))
    if reference.samefile(before) or reference.samefile(after) or before.samefile(after):
        raise ValueError("choose three independent files")
    # Refuse malformed exports before creating any output, even for the first build.
    actions.compare_rows(key, a)
    actions.compare_rows(key, b)
    return _record(out, key, a, b, previous_id, candidate_id, origin="provided")


def example_pair(out: Path) -> dict:
    key, before, _ = actions.examples()
    return _record(
        out, key, before, actions.sample_update(), "support-01", "support-update", origin="synthetic"
    )


def _record(
    out: Path, key: bytes, a: bytes, b: bytes, previous_id: str, candidate_id: str, *, origin: str
) -> dict:
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    private, public = out / "private", out / "review"
    private.mkdir(mode=0o700)
    public.mkdir(mode=0o700)
    _audit(private / "previous", previous_id, key, a, origin=origin)
    _audit(private / "candidate", candidate_id, key, b, origin=origin)
    summary, changes, page = _project(out)
    raw = pretty(summary)
    for path, value in (
        (private / "changes.csv", changes),
        (public / "summary.json", raw),
        (public / "index.html", page),
    ):
        with path.open("xb") as handle:
            handle.write(value)
    return verify_pair(out, pin=sha256_bytes(raw))
