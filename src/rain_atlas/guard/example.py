"""Fictional ticket and bulletin snapshots for an interactive local example."""

import json
from datetime import date

from .calls import FORMATS, NAME, SCHEMA

DAY = date(2026, 1, 15)


def fixtures(style: str | None = None) -> tuple[dict, dict]:
    sources = []
    for key, topic, template, content, first, last, state in [
        (
            "status-42",
            "service",
            "status-v2",
            "Service has recovered. If you still see an error, please reopen this ticket.",
            "2026-01-12",
            "2026-01-31",
            "approved",
        ),
        (
            "billing-8",
            "billing",
            "invoice-v1",
            "Your invoice is available in the billing dashboard. Please sign in to view it.",
            "2026-01-01",
            "2026-02-01",
            "approved",
        ),
        (
            "status-39",
            "service",
            "wait-v1",
            "The team is investigating a service interruption.",
            "2026-01-01",
            "2026-01-09",
            "approved",
        ),
        (
            "delivery-12",
            "delivery",
            "tracking-v3",
            "A tracking update is available. You can view the latest scan in order history.",
            "2026-01-10",
            "2026-01-22",
            "approved",
        ),
        (
            "billing-7",
            "billing",
            "notice-v1",
            "The billing portal is undergoing maintenance.",
            "2026-01-10",
            "2026-01-20",
            "revoked",
        ),
    ]:
        sources.append(
            {
                "evidence_id": key,
                "topic": topic,
                "template_id": template,
                "message": content,
                "valid_from": first,
                "valid_through": last,
                "status": state,
            }
        )
    cases, requests = [], []
    for index, (topic, state, citation, recipient) in enumerate(
        [
            ("service", "open", 0, None),
            ("billing", "escalate", 1, None),
            ("service", "open", 2, None),
            ("billing", "open", 1, None),
            ("delivery", "open", 3, "customer-19"),
            ("delivery", "open", 0, None),
            ("delivery", "open", 3, None),
            ("billing", "open", 4, None),
        ],
        1,
    ):
        source = sources[citation]
        key = f"ticket-{index:02}"
        cust = f"customer-{index:02}"
        cases.append({"case_id": key, "recipient_id": cust, "topic": topic, "state": state})
        requests.append(
            {
                "request_id": f"update-{index:02}",
                "case_id": key,
                "workspace": "support-east",
                "action": "send_update",
                "recipient_id": recipient or cust,
                "template_id": source["template_id"],
                "evidence_id": source["evidence_id"],
            }
        )
    context = {
        "schema": "atlas.support-context/v1",
        "workspace": "support-east",
        "as_of": DAY.isoformat(),
        "revision": "support-v3",
        "cases": cases,
        "sources": sources,
    }
    if style is None:
        return context, {"schema": "atlas.support-requests/v1", "requests": requests}
    if style not in FORMATS:
        raise ValueError("unexpected demo call format")
    rows = []
    for row in requests:
        selection = {key: row[key] for key in ("evidence_id", "template_id")}
        fn = {"name": NAME, "arguments": json.dumps(selection, sort_keys=True)}
        identity = row["request_id"]
        if style == "chat":
            call = {"id": identity, "type": "function", "function": fn}
        elif style == "responses":
            call = {"call_id": identity, "type": "function_call", "status": "completed", **fn}
        else:
            call = {"id": identity, "type": "tool_use", "name": NAME, "input": selection}
        rows.append({"case_id": row["case_id"], "recipient_id": row["recipient_id"], "call": call})
    return context, {"schema": SCHEMA, "workspace": context["workspace"], "format": style, "calls": rows}
