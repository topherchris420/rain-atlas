"""Measure what can be routed from trusted records alone. Never create proposals or drafts."""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from ..canonical import sha256_bytes, sha256_json
from ..review import contract
from ..review.store import pretty
from . import example, files, policy

CATEGORIES = ("unique", "multiple", "no_current", "no_topic", "escalation", "closed")
HEADER = (
    "case_id",
    "coverage",
    "sources",
    "eligible",
    "expired",
    "early",
    "revoked",
    "action",
    "evidence_id",
)


def coverage(context: dict, *, day: date, synthetic: bool = False) -> dict:
    """Suggest a review route only for open tickets with one current, exact-topic source."""
    cases, sources = policy._context(context, day)
    return _classify(cases, sources, day, basis="synthetic" if synthetic else "provided")


def _classify(cases: dict, sources: dict, day: date, *, basis: str) -> dict:
    """Use only validated topic, ticket state, bulletin status and validity dates."""
    topics: dict[str, Counter] = defaultdict(Counter)
    eligible: dict[str, list[str]] = defaultdict(list)
    for ref, source in sources.items():
        topic = source["topic"]
        topics[topic]["sources"] += 1
        issues = policy.source_reasons(source, day.isoformat())
        if issues:
            topics[topic].update(issues)
        else:
            eligible[topic].append(ref)
    rows = []
    counts = dict.fromkeys(CATEGORIES, 0)
    for case_id, case in sorted(cases.items()):
        stats, active = topics[case["topic"]], eligible[case["topic"]]
        if case["state"] != "open":
            reason = "closed" if case["state"] == "closed" else "escalation"
        elif not stats["sources"]:
            reason = "no_topic"
        elif not active:
            reason = "no_current"
        else:
            reason = "unique" if len(active) == 1 else "multiple"
        counts[reason] += 1
        rows.append(
            {
                "case_id": case_id,
                "coverage": reason,
                "sources": stats["sources"],
                "eligible": len(active),
                **{key: stats[key] for key in ("expired", "early", "revoked")},
                "action": "review_update" if reason == "unique" else "escalate",
                "evidence_id": active[0] if reason == "unique" else "",
            }
        )
    summary = {
        "schema": "atlas.support-coverage/v1",
        "basis": basis,
        "as_of": day.isoformat(),
        "cases": len(cases),
        "sources": len(sources),
        "coverage": counts,
        "review_updates": counts["unique"],
        "escalations": len(cases) - counts["unique"],
    }
    return {"summary": summary, "items": rows}


def _csv(rows: list[dict], fields: tuple[str, ...]) -> bytes:
    data = io.StringIO(newline="")
    writer = csv.DictWriter(data, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return data.getvalue().encode()


def _outputs(result: dict) -> dict[str, bytes]:
    return {
        "coverage.json": pretty(result["summary"]),
        "cases.csv": _csv(result["items"], HEADER),
        "routes.csv": _csv(result["items"], ("case_id", "action", "evidence_id")),
    }


def export(out: Path, *, context: Path | None, demo: bool) -> dict:
    if demo:
        if context is not None:
            raise ValueError("demo does not accept outside data")
        snapshot, _ = example.fixtures()
        day = example.DAY
    else:
        if context is None:
            raise ValueError("supply a trusted context")
        snapshot = contract.decode(contract.read(context, contract.MAX_FILE))
        day = files._today()
    result = coverage(snapshot, day=day, synthetic=demo)
    contents = _outputs(result)
    files._save_new(out, contents)
    return {
        **result["summary"],
        "context_sha256": sha256_json(snapshot),
        "files": {name: sha256_bytes(raw) for name, raw in contents.items()},
    }
