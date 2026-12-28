"""Offline projections from two reduced CSVs. Never construct a dispatchable snapshot."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, timedelta
from importlib.resources import files
from pathlib import Path

from ..canonical import sha256_bytes
from ..review import contract
from . import example, policy
from .coverage import HEADER, _classify, _csv, _outputs
from .files import _hash, _save_new

TICKETS = "case_id topic state"
BULLETINS = "evidence_id topic status valid_from valid_through"
CHANGES = ("case_id", "topic", "change", "coverage", "evidence_id", "next_coverage", "next_evidence_id")
DAILY = ("as_of", "case_id", "topic", "coverage", "eligible", "evidence_id", "interrupted")
LAST_START = date.max - timedelta(days=7)


def _parse(raw: bytes, fields: str, label: str) -> dict:
    # Only opaque identifiers, enums and dates. A single pair of surrounding
    # double quotes is allowed per field. No escaping, delimiters or free text.
    if not 0 < len(raw) <= contract.MAX_FILE:
        raise ValueError(f"choose a nonempty {label} CSV up to 2 MiB")
    lines = re.split(r"\r\n?|\n", raw.decode("utf-8-sig"), maxsplit=policy.MAX_ROWS + 2)
    if lines[-1] == "":
        lines.pop()
    if not 2 <= len(lines) <= policy.MAX_ROWS + 1:
        raise ValueError(f"{label} CSV needs 1 to {policy.MAX_ROWS} records")
    names = fields.split()
    rows = []
    for number, line in enumerate(lines, 1):
        if len(line) > 400:
            raise ValueError(f"{label} row {number} exceeds the supported field lengths")
        parts = [part[1:-1] if re.fullmatch(r'"[^"]*"', part) else part for part in line.split(",")]
        if number == 1:
            if parts != names:
                raise ValueError(f"{label} header must be {','.join(names)}")
        elif len(parts) != len(names):
            raise ValueError(f"{label} row {number} needs {len(names)} fields")
        else:
            rows.append(dict(zip(names, parts, strict=True)))
    return policy._rows(rows, fields, label)


def project(tickets: bytes, bulletins: bytes, *, day: date) -> dict:
    """Check each date from day through day + 7 with ticket state and approval status fixed."""
    if day > LAST_START:
        raise ValueError(f"choose a date on or before {LAST_START}")
    cases = _parse(tickets, TICKETS, "ticket")
    sources = _parse(bulletins, BULLETINS, "bulletin")
    policy._check_statuses(cases, sources)

    snapshots = [_classify(cases, sources, day + timedelta(days=i), basis="projection") for i in range(8)]
    present, future = snapshots[0], snapshots[-1]

    # A ticket can have one eligible bulletin at both ends and lose it in between.
    # Replacing a bulletin without an intervening gap or overlap is uninterrupted.
    def matched(snapshot: dict) -> set[str]:
        return {r["case_id"] for r in snapshot["items"] if r["coverage"] == "unique"}

    lost_between = {r["case_id"] for s in snapshots[1:-1] for r in s["items"] if r["coverage"] != "unique"}
    interrupted = matched(present) & matched(future) & lost_between
    present["summary"]["week"] = {
        "interrupted": len(interrupted),
        "by_day": {s["summary"]["as_of"]: s["summary"]["coverage"] for s in snapshots},
    }
    present["daily"] = [
        {
            "as_of": s["summary"]["as_of"],
            "case_id": row["case_id"],
            "topic": cases[row["case_id"]]["topic"],
            "coverage": row["coverage"],
            "eligible": row["eligible"],
            "evidence_id": row["evidence_id"],
            "interrupted": "yes" if row["case_id"] in interrupted else "no",
        }
        for s in snapshots
        for row in s["items"]
    ]
    changes = []
    counts: Counter = Counter()
    for now, later in zip(present["items"], future["items"], strict=True):
        current, upcoming = now["evidence_id"], later["evidence_id"]
        if current == upcoming:
            continue
        change = "gained" if not current else "lost" if not upcoming else "replaced"
        counts[change] += 1
        changes.append(
            {
                "case_id": now["case_id"],
                "topic": cases[now["case_id"]]["topic"],
                "change": change,
                "coverage": now["coverage"],
                "evidence_id": current,
                "next_coverage": later["coverage"],
                "next_evidence_id": upcoming,
            }
        )
    present["changes"] = changes
    present["summary"]["outlook"] = {
        "as_of": future["summary"]["as_of"],
        "review_updates": future["summary"]["review_updates"],
        **{key: counts[key] for key in ("gained", "lost", "replaced")},
    }
    return present


def export_projection(out: Path, tickets: Path, bulletins: Path, as_of: str) -> dict:
    day = policy._day(as_of)
    data = contract.read(tickets, contract.MAX_FILE)
    records = contract.read(bulletins, contract.MAX_FILE)
    result = project(data, records, day=day)
    contents = _outputs(result)
    contents["changes.csv"] = _csv(result["changes"], CHANGES)
    contents["daily.csv"] = _csv(result["daily"], DAILY)
    _save_new(out, contents)
    return {
        **result["summary"],
        "tickets_sha256": sha256_bytes(data),
        "bulletins_sha256": sha256_bytes(records),
        "files": {name: sha256_bytes(raw) for name, raw in contents.items()},
    }


def samples() -> tuple[str, str]:
    """Distinct from the eight proposals. Cover every routing category and schedule change."""
    rows = ["case_id,topic,state"]
    for topic, count in [
        ("refunds", 5),
        ("password", 3),
        ("delivery", 3),
        ("billing", 4),
        ("service", 3),
        ("access", 2),
        ("renewals", 1),
    ]:
        for _ in range(count):
            rows.append(f"case-{len(rows):03},{topic},open")
    rows.extend(["case-022,service,escalate", "case-023,service,escalate", "case-024,renewals,closed"])
    records = """evidence_id,topic,status,valid_from,valid_through
refund-19,refunds,approved,2026-01-01,2026-01-17
reset-08,password,approved,2026-01-01,2026-04-30
reset-09,password,approved,2026-01-18,2026-04-30
track-33,delivery,approved,2026-01-01,2026-01-19
track-34,delivery,approved,2026-01-13,2026-03-31
track-28,delivery,revoked,2025-12-01,2025-12-28
invoice-11,billing,approved,2025-12-01,2026-01-14
invoice-12,billing,revoked,2026-01-12,2026-02-15
invoice-13,billing,approved,2026-01-18,2026-04-30
status-06,service,approved,2026-01-01,2026-01-19
status-07,service,approved,2026-01-21,2026-04-30
renewal-4,renewals,approved,2026-01-01,2026-03-31
renewal-5,renewals,approved,2026-01-17,2026-01-18
"""
    return "\n".join(rows) + "\n", records


def _asset(name: str) -> str:
    return files(__package__).joinpath(name).read_text(encoding="utf-8")


def _projection_script() -> str:
    data = {
        "day": example.DAY.isoformat(),
        "samples": samples(),
        "tickets": TICKETS.split(),
        "bulletins": BULLETINS.split(),
        "changes": CHANGES,
        "daily": DAILY,
        "cases": HEADER,
        "maxFile": contract.MAX_FILE,
        "maxRows": policy.MAX_ROWS,
        "lastStart": LAST_START.isoformat(),
    }
    return _asset("projection.js").replace("/*SAMPLE*/", json.dumps(data).replace("<", r"\u003c"))


def render_catalog() -> bytes:
    """The static desk embeds only the fictional CSVs, never an operator's records."""
    css = _asset("catalog.css")
    script = _projection_script() + "\n" + _asset("catalog.js")
    return (
        _asset("catalog.html")
        .replace("STYLE_HASH", _hash(css))
        .replace("SCRIPT_HASH", _hash(script))
        .replace("/*CSS*/", css)
        .replace("/*JS*/", script)
        .encode("utf-8")
    )
