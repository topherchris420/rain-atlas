"""Reproducible monthly release and support activity from a verified log prefix.

Version 1 is a byte-stable rendering. Keep its template when introducing new
formats so an auditor can reconstruct an earlier report after an upgrade.
"""

from collections import Counter, deque
from datetime import datetime
from itertools import islice
from pathlib import Path
from uuid import UUID

from django.template import Context, Engine

from . import billing, proofs, rules
from .engine.canonical import sha256_bytes
from .proofs import check

SCHEMA = "atlas.audit/monthly-report/v1"
DECISIONS = {
    "run.approved": "Approved",
    "run.rejected": "Rejected",
    "run.revoked": "Revoked",
}
ROW_LIMIT = 12
# These labels are part of the signed report format. Console copy may evolve separately.
FINDINGS = {
    "missing_answers": "Missing answer",
    "missed_escalations": "Missed escalation",
    "wrong_action": "Wrong action",
    "wrong_citation": "Wrong citation",
    "unnecessary_escalations": "Unnecessary escalation",
}


class Totals:
    """Only aggregate values and a fixed number of display rows are retained."""

    def __init__(self, period):
        self.period = period
        self.count = Counter()
        self.errors = Counter()
        self.decisions = deque(maxlen=ROW_LIMIT)
        self.gates = deque(maxlen=ROW_LIMIT)
        self.first = None
        self.last = None

    def observe(self, event):
        kind, data, at = event["kind"], event["data"], event["at"]
        if self.first is None:
            self.first = event
        self.last = at
        if at[:7] != self.period:
            return
        n = self.count
        n["events"] += 1
        n[kind] += 1
        if kind == "run.submitted":
            result = data["result"]
            metrics = result["metrics"]
            n["cases"] += metrics["cases"]
            n["held"] += result["status"] == "HOLD"
            n["correct"] += metrics["correct"]
            n["new"] += (result["changes"] or {}).get("regression", 0)
            n["compared"] += result["changes"] is not None
            for name in FINDINGS:
                self.errors[name] += metrics[name]
        elif kind in DECISIONS:
            n["decisions"] += 1
            self.decisions.appendleft(
                (
                    event["sequence"],
                    at[8:16].replace("T", " "),
                    DECISIONS[kind],
                    event["actor"],
                    data["ticket"],
                    data["run_pin"][7:23],
                )
            )
        elif kind == "gate.checked":
            n["allowed"] += data["allowed"]
            self.gates.appendleft(
                (
                    event["sequence"],
                    at[8:16].replace("T", " "),
                    "Allowed" if data["allowed"] else "Denied",
                    data["state"],
                    data["run_pin"][7:23],
                )
            )
        elif kind == "screening.checked":
            n["proposals"] += data["result"]["requests"]
            n["blocked"] += data["result"]["blocked"]
        elif kind == "screening.reviewed":
            n["selected"] += data["selected"]
        elif kind == "drafts.checked":
            n["references"] += data["returned"]
        elif kind == "evidence.exported":
            n["private_exports"] += data["private"]

    def context(self):
        n = self.count
        return {
            "events": n["events"],
            "practice": self.first["data"]["demo"],
            "builds": n["run.submitted"],
            "cases": n["cases"],
            "correct": n["correct"],
            "held": n["held"],
            "eligible": n["run.submitted"] - n["held"],
            "approved": n["run.approved"],
            "rejected": n["run.rejected"],
            "revoked": n["run.revoked"],
            "new_errors": n["new"],
            "compared": n["compared"],
            "allowed": n["allowed"],
            "denied": n["gate.checked"] - n["allowed"],
            "gate_total": n["gate.checked"],
            "decision_total": n["decisions"],
            "controls": [
                ("Suites registered", n["suite.created"]),
                ("Suites retired", n["suite.retired"]),
                ("Role changes", n["membership.changed"]),
                ("Accounts disabled", n["account.disabled"]),
                ("Credentials issued", n["key.issued"]),
                ("Credentials revoked", n["key.revoked"]),
                ("Evidence exports", n["evidence.exported"]),
                ("With private rows", n["private_exports"]),
            ],
            "findings": [(label, self.errors[key]) for key, label in FINDINGS.items()],
            "support": [
                ("Batches screened", n["screening.checked"]),
                ("Proposals checked", n["proposals"]),
                ("Blocked by policy", n["blocked"]),
                ("Selected in reviews", n["selected"]),
                ("Reviews revoked", n["screening.revoked"]),
                ("Draft references returned", n["references"]),
            ],
            "decisions": list(self.decisions),
            "gates": list(self.gates),
        }


def render(events, trusted, workspace, report_id, snapshot):
    """Derive the report from receipts only. No access to the original database is needed."""
    check(snapshot["schema"] == SCHEMA)
    period = snapshot["period"]
    start, end = billing.month(period)
    as_of = datetime.fromisoformat(snapshot["as_of"])
    totals = Totals(period)
    through = proofs.verify_history(
        events,
        trusted,
        workspace=workspace,
        expected_head=snapshot["head"],
        visit=totals.observe,
    )
    check(through == snapshot["through"] and snapshot["as_of"] >= totals.last)
    first = datetime.fromisoformat(totals.first["at"])
    check(first < end and start <= as_of)
    data = {
        **totals.context(),
        "workspace": workspace,
        "period": period,
        "key_id": proofs.fingerprint(trusted),
        "through": through,
        "head": snapshot["head"],
        "as_of": snapshot["as_of"],
        "partial": as_of < end,
        "opened": totals.first["at"] if first > start else None,
        "report_id": report_id,
    }
    template = (Path(__file__).parent / "templates" / "monthly-v1.html").read_text(encoding="utf-8")
    page = Engine().from_string(template).render(Context(data, use_l10n=False, use_tz=False))
    return page.encode("utf-8")


def reproduce(lines, trusted, *, workspace, head, report_id):
    """Verify the retained head, then check the exact prefix again before saving any bytes."""
    rules.require(str(UUID(report_id)) == report_id, "Supply a report UUID from the event log.")
    target = None

    def find(event):
        nonlocal target
        if event["kind"] == "report.exported" and event["resource"] == report_id:
            check(target is None)
            target = event

    count = proofs.verify_history(lines(), trusted, workspace=workspace, expected_head=head, visit=find)
    rules.require(target is not None, "Use a complete log exported after the requested report.")
    snapshot = target["data"]
    through = snapshot["through"]
    check(type(through) is int and 0 < through < target["sequence"] and snapshot["as_of"] <= target["at"])
    raw = render(islice(lines(), through), trusted, workspace, report_id, snapshot)
    digest = sha256_bytes(raw)
    check(digest == snapshot["report_sha256"])
    return {
        "workspace": workspace,
        "verified_events": count,
        "head": head,
        "report_id": report_id,
        "report_sha256": digest,
        "report_through": through,
        "period": snapshot["period"],
    }, raw
