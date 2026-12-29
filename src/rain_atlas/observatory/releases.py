"""Project saved release evidence into a read-only, revision-specific decision."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .release_planner import dependency_order

INPUT_SCHEMA = "atlas.release-evidence/v1"
OUTPUT_SCHEMA = "atlas.release-board/v1"
FAILURES = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}


def _obj(value: Any) -> dict:
    if not isinstance(value, dict):
        raise ValueError("expected a release evidence object")
    return value


def _list(value: Any, maximum: int) -> list:
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError("invalid or oversized release evidence list")
    return value


def _str(value: Any, maximum: int = 180) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("invalid release evidence text")
    return value


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("release evidence requires full commit SHAs")
    return value


def _id(value: Any) -> int:
    if type(value) is not int or not 0 < value < 10**16:
        raise ValueError("invalid GitHub numeric ID")
    return value


@dataclass(frozen=True)
class CheckRule:
    name: str
    needs: tuple[str, ...]


def _policy(evidence: dict) -> tuple[CheckRule, ...]:
    names = [_str(name) for name in _list(evidence.get("required_checks"), 100)]
    name_set = set(names)
    if not names or len(name_set) != len(names):
        raise ValueError("declare a nonempty list of unique required checks")
    declarations = _obj(evidence.get("dependencies", {}))
    if declarations.keys() - name_set:
        raise ValueError("dependencies contain an undeclared check")
    needs = {name: tuple(_str(dep) for dep in _list(declarations.get(name, []), 100)) for name in names}
    return tuple(CheckRule(name, needs[name]) for name in dependency_order(needs))


def _snapshot(record: dict, required: tuple[CheckRule, ...], root: str) -> dict:
    head, base = _sha(record.get("head")), _sha(record.get("base"))
    run = _obj(record.get("run"))
    run_id = _id(run.get("id"))
    current = (
        run.get("head") == head
        and run.get("base") == base
        and run.get("event") == "pull_request"
        and run.get("workflow") == "ci"
    )
    jobs: dict[str, list[dict]] = {}
    for raw in _list(run.get("jobs"), 200):
        job = _obj(raw)
        jobs.setdefault(_str(job.get("name")), []).append(job)

    checks = []
    state_by_name: dict[str, str] = {}
    for gate in required:
        candidates = jobs.get(gate.name, [])
        state, reason, url = "unknown", "No matching check in this snapshot.", None
        if not current:
            reason = "The run does not match both release revisions and the PR workflow."
        elif len(candidates) > 1:
            reason = "Conflicting check records; no result selected."
        elif candidates:
            job = candidates[0]
            url = f"{root}/actions/runs/{run_id}/job/{_id(job.get('id'))}"
            conclusion = job.get("conclusion")
            if job.get("status") != "completed":
                reason = "The check has not finished."
            elif conclusion == "success":
                state, reason = "passed", "Passed on the selected revision."
            elif isinstance(conclusion, str) and conclusion in FAILURES:
                state, reason = "failed", f"GitHub reported {conclusion.replace('_', ' ')}."
            else:
                reason = "This result does not establish a pass."
        unfinished = [name for name in gate.needs if state_by_name[name] != "passed"]
        if unfinished and state != "failed":
            state = "unknown"
            reason += " Prerequisites not confirmed: " + ", ".join(unfinished) + "."
        state_by_name[gate.name] = state
        checks.append(
            {"name": gate.name, "state": state, "reason": reason, "url": url, "needs": list(gate.needs)}
        )

    # Known failures outrank missing evidence; missing or stale evidence can never pass.
    states = {check["state"] for check in checks}
    verdict = "blocked" if "failed" in states else "unknown" if "unknown" in states else "ready"
    return {
        "label": _str(record.get("label")),
        "head": head,
        "base": base,
        "verdict": verdict,
        "checks": checks,
        "run_url": f"{root}/actions/runs/{run_id}",
        "note": _str(record.get("note"), 600),
    }


def release_board(path: Path) -> dict:
    if path.stat().st_size > 512_000:
        raise ValueError("release evidence exceeds 512 KB")
    evidence = _obj(json.loads(path.read_text(encoding="utf-8")))
    if evidence.get("schema") != INPUT_SCHEMA:
        raise ValueError("unsupported release evidence schema")
    repo = _str(evidence.get("repository"))
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo) or repo.split("/")[1] in {".", ".."}:
        raise ValueError("invalid GitHub repository")
    number = _id(evidence.get("pull_request"))
    root = f"https://github.com/{repo}"
    gates = _policy(evidence)
    snapshots = [_snapshot(_obj(row), gates, root) for row in _list(evidence.get("snapshots"), 20)]
    if not snapshots:
        raise ValueError("no release snapshots supplied")
    for previous, current in zip(snapshots, snapshots[1:], strict=False):
        current["changes"] = [
            {"name": new["name"], "before": old["state"], "after": new["state"]}
            for old, new in zip(previous["checks"], current["checks"], strict=True)
            if old["state"] != new["state"]
        ]
    portfolio = _obj(evidence.get("portfolio"))
    source = _sha(portfolio.get("atlas_commit"))
    limits = []
    for raw in _list(portfolio.get("uncheckable"), 100):
        claim = _obj(raw)
        limits.append({"id": _str(claim.get("id")), "detail": _str(claim.get("detail"), 600)})
    return {
        "schema": OUTPUT_SCHEMA,
        "repository": repo,
        "pull_request": number,
        "url": f"{root}/pull/{number}",
        "pin": {
            "before": _sha(evidence.get("pin_before")),
            "after": _sha(evidence.get("pin_after")),
        },
        "snapshots": snapshots,
        "authorization": "not evaluated",
        "lesson": _str(evidence["lesson"], 600) if "lesson" in evidence else None,
        "portfolio": {
            "uncheckable": limits,
            "source_url": f"{root}/blob/{source}/portfolio/LEDGER.md",
        },
    }
