"""No model calls, IO, time, operator identity or authority to execute an action."""

from __future__ import annotations

from operator import eq, ge, le

from ..canonical import sha256_json
from . import actions, contract

_OPERATIONS = {"eq": eq, "lte": le, "gte": ge}


def _index(subject: str, policy: dict, receipts: list[dict]) -> dict[str, dict]:
    contract.token(subject, contract.IDENTIFIER, "build subject")
    contract.policy(policy)
    if not isinstance(receipts, list) or len(receipts) > contract.MAX_PRODUCERS:
        raise ValueError("invalid receipt list")
    indexed = {}
    for item in receipts:
        contract.receipt(item)
        name = item["producer"]
        if name in indexed:
            raise ValueError(f"duplicate producer {name}")
        indexed[name] = item
    return indexed


def fingerprint(subject: str, policy: dict, receipts: list[dict]) -> str:
    """Compute from trusted CI inputs before accepting an agent's proposal."""
    sources = _index(subject, policy, receipts)
    return sha256_json({"subject": subject, "policy": policy, "receipts": sources})


def evaluate(subject: str, policy: dict, proposal: dict, receipts: list[dict], *, basis: str) -> dict:
    """Apply an operator-owned policy to every required metric, including absent ones.

    The caller is responsible for checking file hashes before using basis=files.
    Use check() for the end-to-end path. A hold is a recorded result, not a parse error.
    """
    if basis not in ("files", "recorded-demo", "action-test"):
        raise ValueError("unknown review basis")
    sources = _index(subject, policy, receipts)
    contract.proposal(proposal)
    if basis == "action-test" and (
        len(receipts) != 1
        or receipts[0]["subject"] != subject
        or (policy, proposal) != actions.specification(receipts[0])
    ):
        raise ValueError("action review must use the fixed targets and same subject")
    required = policy["requirements"]
    issues = []
    checks = []
    if proposal["subject"] != subject:
        issues.append("Proposal names a different build")
    if proposal["action"] != policy["action"]:
        issues.append("Requested action is outside policy")
    for name in sorted(sources.keys() - required.keys()):
        issues.append(f"Unexpected receipt from {name}")
    for name, claims in sorted(proposal["claims"].items()):
        if name not in required:
            issues.append(f"Unexpected claims from {name}")
        else:
            for key in sorted(claims.keys() - required[name]["checks"].keys()):
                issues.append(f"Unreviewed claim for {name} / {key}")
    for name, spec in sorted(required.items()):
        item = sources.get(name)
        stated = proposal["claims"].get(name, {})
        source_issues = []
        if item is None:
            source_issues.append("missing receipt")
        else:
            if item["subject"] != subject:
                source_issues.append("different build")
            if item["origin"] != spec["origin"]:
                source_issues.append("wrong origin")
            if item["settings"] != spec["settings"]:
                source_issues.append("settings changed")
        for metric, rule in sorted(spec["checks"].items()):
            problems = source_issues.copy()
            observed = item["metrics"].get(metric) if item else None
            claimed = stated.get(metric)
            if item and metric not in item["metrics"]:
                problems.append("missing measurement")
            elif item and observed is None:
                problems.append("unresolved measurement")
            if metric not in stated:
                problems.append("missing claim")
            elif claimed is None:
                problems.append("unresolved claim")
            elif basis != "action-test" and observed is not None and observed != claimed:
                problems.append("claim mismatch")
            if observed is not None and not _OPERATIONS[rule["op"]](observed, rule["limit"]):
                problems.append("outside limit")
            checks.append(
                {
                    "producer": name,
                    "metric": metric,
                    **rule,
                    "measured": observed,
                    "claimed": claimed,
                    "problems": problems,
                }
            )
    eligible = not issues and all(not row["problems"] for row in checks)
    return {
        "schema": "atlas.review-decision/v1",
        "subject": subject,
        "action": proposal["action"],
        "generation": proposal["generation"],
        "basis": basis,
        "policy": policy["name"],
        "policy_sha256": sha256_json(policy),
        **(
            {"reference_sha256": receipts[0]["settings"]["reference_sha256"]}
            if basis == "action-test"
            else {}
        ),
        "inputs_sha256": fingerprint(subject, policy, receipts),
        "proposal_sha256": sha256_json(proposal),
        "status": "READY_FOR_REVIEW" if eligible else "HOLD",
        "issues": issues,
        "checks": checks,
        "sources": [
            {key: item[key] for key in ("producer", "subject", "origin", "input_sha256", "details_sha256")}
            for _, item in sorted(sources.items())
        ],
    }
