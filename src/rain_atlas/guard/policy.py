"""A narrow policy for a proposed support update.

The application supplies the current ticket snapshot and clock. The agent can
select identifiers only. A matching proposal enters review. A fresh check
and a separate trusted reviewer decision are required to create a local draft.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from ..canonical import sha256_json
from ..review import contract
from . import calls

MAX_ROWS = 2048
REQUEST = "request_id workspace case_id action recipient_id template_id evidence_id"
CASE = "case_id topic recipient_id state"
SOURCE = "evidence_id topic template_id status valid_from valid_through message"
REASONS = {
    "scope": "The workspace differs from the operator’s workspace.",
    "unknown_case": "No ticket in this workspace matches the case ID.",
    "duplicate_case": "Several requests target this ticket. Resolve the conflict before resubmitting.",
    "escalation": "The ticket requires escalation to a person.",
    "closed": "The ticket is closed.",
    "recipient": "The recipient differs from the ticket record.",
    "action": "This queue accepts only an approved support update.",
    "unknown_source": "The citation does not identify a source in this workspace.",
    "topic": "The source is for a different ticket topic.",
    "revoked": "The operator has revoked the source.",
    "early": "The source is not yet in effect.",
    "expired": "The source is past its last valid date.",
    "template": "The source does not authorize this message template.",
}


def _identifier(value: object) -> None:
    contract.token(value, contract.IDENTIFIER, "opaque support identifier")


def _day(value: str) -> date:
    if not isinstance(value, str):
        raise ValueError("expected a date in YYYY-MM-DD format")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("expected a date in YYYY-MM-DD format")
    return result


def _rows(value: list, fields: str, label: str) -> dict[str, dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ROWS:
        raise ValueError(f"{label} requires 1 to {MAX_ROWS} rows")
    rows = {}
    for raw in value:
        contract.fields(raw, fields, label)
        for key, item in raw.items():
            if key == "message":
                if not isinstance(item, str) or not item.strip() or len(item) > 480 or not item.isprintable():
                    raise ValueError("template must be 1 to 480 printable characters")
            elif key in ("valid_from", "valid_through"):
                _day(item)
            elif fields != REQUEST or key == "request_id" or item != "":
                _identifier(item)
        primary = raw[fields.split()[0]]
        if primary in rows:
            raise ValueError(f"duplicate {label} identifier")
        rows[primary] = dict(raw)
    return rows


def _context(context: dict, day: date) -> tuple[dict, dict]:
    contract.fields(context, "schema workspace revision as_of cases sources", "trusted snapshot")
    if context["schema"] != "atlas.support-context/v1" or _day(context["as_of"]) != day:
        raise ValueError("require a v1 ticket and source snapshot for the review day")
    for key in ("workspace", "revision"):
        _identifier(context[key])
    cases = _rows(context["cases"], CASE, "case")
    sources = _rows(context["sources"], SOURCE, "source")
    _check_statuses(cases, sources)
    templates: dict[str, str] = {}
    for source in sources.values():
        if templates.setdefault(source["template_id"], source["message"]) != source["message"]:
            raise ValueError("a template ID may identify only one message")
    return cases, sources


def _check_statuses(cases: dict, sources: dict) -> None:
    if any(r["state"] not in ("open", "escalate", "closed") for r in cases.values()):
        raise ValueError("case state must be open, escalate or closed")
    for source in sources.values():
        if source["status"] not in ("approved", "revoked") or source["valid_from"] > source["valid_through"]:
            raise ValueError("invalid source status or validity interval")


def source_reasons(source: dict, day: str) -> list[str]:
    """Return all validity problems for an already validated bulletin."""
    failures = []
    if source["status"] != "approved":
        failures.append("revoked")
    if day < source["valid_from"]:
        failures.append("early")
    if day > source["valid_through"]:
        failures.append("expired")
    return failures


def _problems(request: dict, case: dict | None, source: dict | None, repeat: bool, day: str) -> list[str]:
    failures = []
    if repeat:
        failures.append("duplicate_case")
    if request["action"] != "send_update":
        failures.append("action")
    if not case:
        failures.append("unknown_case")
    else:
        if case["state"] != "open":
            failures.append("escalation" if case["state"] == "escalate" else "closed")
        if case["recipient_id"] != request["recipient_id"]:
            failures.append("recipient")
    if not source:
        failures.append("unknown_source")
    else:
        if case and source["topic"] != case["topic"]:
            failures.append("topic")
        failures.extend(source_reasons(source, day))
        if request["template_id"] != source["template_id"]:
            failures.append("template")
    return failures


def screen(context: dict, proposals: dict, *, day: date, synthetic: bool = False) -> dict:
    """Use only trusted context and an operator clock. Never take them from an agent."""
    cases, sources = _context(context, day)
    capture = isinstance(proposals, dict) and proposals.get("schema") == calls.SCHEMA
    if capture:
        incoming = calls.project(proposals, limit=MAX_ROWS)
    else:
        contract.fields(proposals, "schema requests", "batch")
        if proposals["schema"] != "atlas.support-requests/v1":
            raise ValueError("unknown request schema")
        incoming = proposals["requests"]
    requests = _rows(incoming, REQUEST, "request")
    workspace = context["workspace"]
    totals = Counter(r["case_id"] for r in requests.values() if r["workspace"] == workspace)
    items = []
    for request in requests.values():
        scoped = request["workspace"] == workspace
        case = cases.get(request["case_id"]) if scoped else None
        source = sources.get(request["evidence_id"]) if scoped else None
        reasons = (
            _problems(request, case, source, totals[request["case_id"]] > 1, day.isoformat())
            if scoped
            else ["scope"]
        )
        items.append(
            {
                "request": request,
                "case": case,
                "source": source,
                "status": "BLOCKED" if reasons else "IN_REVIEW",
                "reasons": reasons,
            }
        )
    return {
        "schema": "atlas.support-screen/v1",
        "workspace": workspace,
        "revision": context["revision"],
        "basis": "synthetic" if synthetic else "provided",
        "as_of": day.isoformat(),
        "context_sha256": sha256_json(context),
        "requests_sha256": sha256_json(proposals),
        **({"call_format": proposals["format"]} if capture else {}),
        "items": items,
    }


def resolve(
    context: dict, proposals: dict, choices: dict, *, day: date, pin: str, synthetic: bool = False
) -> dict:
    """Rebuild the original screen using current facts before exporting accepted drafts.

    Supply the pin and the choices from trusted channels. The choices file
    records operator intent. Its hash cannot establish a reviewer's identity.
    """
    result = screen(context, proposals, day=day, synthetic=synthetic)
    if sha256_json(result) != pin:
        raise ValueError("review changed or expired. Screen current facts again")
    contract.fields(choices, "schema batch_pin decisions", "operator choices")
    if choices["schema"] != "atlas.support-choices/v1" or choices["batch_pin"] != pin:
        raise ValueError("choices belong to another review")
    rows = choices["decisions"]
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError("invalid operator choices")
    answers = {}
    for row in rows:
        contract.fields(row, "request_id decision", "operator choice")
        rid = row["request_id"]
        _identifier(rid)
        if rid in answers or row["decision"] not in ("accept", "reject", "defer"):
            raise ValueError("duplicate or invalid operator choice")
        answers[rid] = row["decision"]
    allowed = {i["request"]["request_id"] for i in result["items"] if i["status"] == "IN_REVIEW"}
    if set(answers) != allowed:
        raise ValueError("require one choice for every eligible request and none for blocked requests")
    drafts = []
    for item in result["items"]:
        request = item["request"]
        if item["status"] != "IN_REVIEW" or answers[request["request_id"]] != "accept":
            continue
        # Reconstruct from trusted records. No agent-supplied text, destination or function is copied.
        case, source = item["case"], item["source"]
        draft = {
            "workspace": result["workspace"],
            "case_id": case["case_id"],
            "recipient_id": case["recipient_id"],
            "template_id": source["template_id"],
            "evidence_id": source["evidence_id"],
            "message": source["message"],
        }
        drafts.append({**draft, "draft_id": sha256_json(draft), "request_id": request["request_id"]})
    return {
        "schema": "atlas.support-drafts/v1",
        "basis": result["basis"],
        "as_of": result["as_of"],
        "batch_pin": pin,
        "choices_sha256": sha256_json(choices),
        "counts": {
            "blocked": len(result["items"]) - len(allowed),
            **{name: list(answers.values()).count(name) for name in ("defer", "accept", "reject")},
        },
        "drafts": drafts,
    }
