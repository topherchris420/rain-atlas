"""Local software work-package planner. It never deploys or executes a package."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum


class Status(StrEnum):
    READY = "ready"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


def _digest(value: object) -> str:
    # Record identity and corruption detection, not an assertion of authenticity.
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def dependency_order(graph: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    names = set(graph)
    for parents in graph.values():
        if set(parents) - names or len(set(parents)) != len(parents):
            raise ValueError("invalid check dependencies: undeclared or duplicate prerequisite")
    result: list[str] = []
    emitted: set[str] = set()
    while len(result) < len(graph):
        next_node = next(
            (node for node, parents in graph.items() if node not in emitted and set(parents) <= emitted),
            None,
        )
        if next_node is None:
            raise ValueError("check dependency cycle")
        result.append(next_node)
        emitted.add(next_node)
    return tuple(result)


@dataclass(frozen=True)
class WorkPackage:
    package_id: str
    description: str
    design_baseline_id: str
    required_evidence: tuple[str, ...]
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Evidence:
    package_id: str
    evidence_id: str
    baseline_id: str
    status: Status


@dataclass(frozen=True)
class Completion:
    package_id: str
    baseline_id: str
    plan_revision: str


@dataclass(frozen=True)
class Readiness:
    package_id: str
    status: Status
    blockers: tuple[str, ...]
    unknowns: tuple[str, ...]


@dataclass(frozen=True)
class ChangeRequest:
    request_id: str
    expected_plan_revision: str
    replacement: WorkPackage

    @property
    def proposal_id(self) -> str:
        return _digest(asdict(self))


@dataclass(frozen=True)
class Approval:
    """Attestation submitted by a trusted caller, not authenticated by this module."""

    reviewer: str
    role: str
    proposal_id: str


@dataclass(frozen=True)
class ChangeReceipt:
    applied: bool
    reason: str
    old_revision: str
    new_revision: str


class ReleasePlanner:
    """Readiness is pure; a separately reviewed change can replace one local package.

    Role assignments and records are supplied by a trusted host. This object does not
    authenticate identities, survive a restart, enforce GitHub policy or execute work.
    """

    def __init__(
        self,
        packages: Iterable[WorkPackage],
        *,
        reviewers: Mapping[str, frozenset[str]] | None = None,
        required_roles: frozenset[str] = frozenset({"engineering", "release"}),
    ) -> None:
        self._packages = self._checked(packages)
        if not required_roles:
            raise ValueError("change policy must require at least one role")
        self._roles = frozenset(required_roles)
        self._reviewers = {name: frozenset(roles) for name, roles in (reviewers or {}).items()}
        self._used_requests: set[str] = set()
        self._used_baselines = {(p.package_id, p.design_baseline_id) for p in self._packages.values()}
        self._audit: list[str] = []

    @staticmethod
    def _checked(packages: Iterable[WorkPackage]) -> dict[str, WorkPackage]:
        result = {}
        for package in packages:
            if (
                not all(
                    (
                        package.package_id.strip(),
                        package.description.strip(),
                        package.design_baseline_id.strip(),
                    )
                )
                or package.package_id in result
                or not package.required_evidence
                or not all(key.strip() for key in package.required_evidence)
                or len(set(package.required_evidence)) != len(package.required_evidence)
                or not isinstance(package.required_evidence, tuple)
                or not isinstance(package.dependencies, tuple)
            ):
                raise ValueError("invalid package or duplicate evidence/package ID")
            result[package.package_id] = package
        if not result:
            raise ValueError("plan cannot be empty")
        dependency_order({key: package.dependencies for key, package in result.items()})
        return result

    @property
    def plan_revision(self) -> str:
        return _digest([asdict(self._packages[key]) for key in sorted(self._packages)])

    @property
    def audit(self) -> tuple[str, ...]:
        """Canonical JSON audit records; callers must persist them if needed."""
        return tuple(self._audit)

    def evaluate_readiness(
        self, package_id: str, evidence: Iterable[Evidence], completions: Iterable[Completion]
    ) -> Readiness:
        package = self._packages[package_id]
        evidence = tuple(evidence)
        revision = self.plan_revision
        done = {
            (record.package_id, record.baseline_id)
            for record in completions
            if record.plan_revision == revision
        }
        blockers = [
            f"Prerequisite not complete on its current baseline: {dep}"
            for dep in package.dependencies
            if (dep, self._packages[dep].design_baseline_id) not in done
        ]
        unknowns = []
        for key in package.required_evidence:
            rows = [
                item
                for item in evidence
                if (item.package_id, item.evidence_id, item.baseline_id)
                == (package_id, key, package.design_baseline_id)
            ]
            if any(item.status is Status.BLOCKED for item in rows):
                blockers.append(f"Evidence failed: {key}")
            elif len(rows) != 1 or rows[0].status is not Status.READY:
                unknowns.append(f"No unique passing evidence on the current baseline: {key}")
        status = Status.BLOCKED if blockers else Status.UNKNOWN if unknowns else Status.READY
        return Readiness(package_id, status, tuple(blockers), tuple(unknowns))

    def suggest_reprioritization(
        self, blocked_package_id: str, evidence: Iterable[Evidence], completions: Iterable[Completion]
    ) -> tuple[str, ...]:
        evidence, completions = tuple(evidence), tuple(completions)
        if self.evaluate_readiness(blocked_package_id, evidence, completions).status is Status.READY:
            return ()
        revision = self.plan_revision
        done = {(item.package_id, item.baseline_id) for item in completions if item.plan_revision == revision}
        order = dependency_order({key: pkg.dependencies for key, pkg in self._packages.items()})
        return tuple(
            key
            for key in order
            if key != blocked_package_id
            and (key, self._packages[key].design_baseline_id) not in done
            and self.evaluate_readiness(key, evidence, completions).status is Status.READY
        )

    def apply_change_request(self, request: ChangeRequest, approvals: Iterable[Approval]) -> ChangeReceipt:
        old_revision = self.plan_revision
        reason = self._change_rejection(request, tuple(approvals))
        if reason is None:
            changed = {**self._packages, request.replacement.package_id: request.replacement}
            try:
                self._packages = self._checked(changed.values())
            except ValueError as exc:
                reason = str(exc)
        applied = reason is None
        if applied:
            self._used_requests.add(request.request_id)
            self._used_baselines.add((request.replacement.package_id, request.replacement.design_baseline_id))
        receipt = ChangeReceipt(
            applied, reason or "Updated local plan only.", old_revision, self.plan_revision
        )
        payload = {
            "at": datetime.now(UTC).isoformat(),
            "request_id": request.request_id,
            "proposal_id": request.proposal_id,
            "previous": json.loads(self._audit[-1])["digest"] if self._audit else None,
            **asdict(receipt),
        }
        self._audit.append(json.dumps({**payload, "digest": _digest(payload)}, sort_keys=True))
        return receipt

    def _change_rejection(self, request: ChangeRequest, approvals: tuple[Approval, ...]) -> str | None:
        if not request.request_id.strip() or request.request_id in self._used_requests:
            return "Invalid or previously applied request ID."
        if request.expected_plan_revision != self.plan_revision:
            return "Plan revision changed; obtain fresh review."
        previous = self._packages.get(request.replacement.package_id)
        if (
            previous is None
            or (request.replacement.package_id, request.replacement.design_baseline_id)
            in self._used_baselines
        ):
            return "Replace an existing package and supply a new work baseline."
        eligible = tuple(
            item
            for item in approvals
            if item.proposal_id == request.proposal_id
            and item.role in self._reviewers.get(item.reviewer, frozenset())
        )
        # Assign distinct reviewers even when a reviewer holds more than one role.
        owners: dict[str, str] = {}

        def can_assign(role: str, seen: set[str]) -> bool:
            for approval in eligible:
                reviewer = approval.reviewer
                if approval.role == role and reviewer not in seen:
                    seen.add(reviewer)
                    if reviewer not in owners or can_assign(owners[reviewer], seen):
                        owners[reviewer] = role
                        return True
            return False

        if not all(can_assign(role, set()) for role in sorted(self._roles)):
            return "Missing independent approvals for this exact proposal."
        return None


def revised_baseline(package: WorkPackage, baseline: str, **changes) -> WorkPackage:
    """Prepare a replacement without changing the planner."""
    return replace(package, design_baseline_id=baseline, **changes)


def plan_replay(board: dict, snapshot: int) -> dict:
    """Map an ATLAS release snapshot to a local plan, with no inferred approvals."""
    if not 1 <= snapshot <= len(board["snapshots"]):
        raise ValueError("snapshot index out of range (starts at 1)")
    selected = board["snapshots"][snapshot - 1]
    baseline = selected["base"] + ":" + selected["head"]
    checks = selected["checks"]
    packages = [WorkPackage("verify-" + str(i), c["name"], baseline, ("ci",)) for i, c in enumerate(checks)]
    release = WorkPackage(
        "review-release",
        "Review the release locally",
        baseline,
        ("manual-review",),
        tuple(p.package_id for p in packages),
    )
    planner = ReleasePlanner([*packages, release])
    lookup = {"passed": Status.READY, "failed": Status.BLOCKED, "unknown": Status.UNKNOWN}
    evidence = tuple(
        Evidence(p.package_id, "ci", baseline, lookup[c["state"]])
        for p, c in zip(packages, checks, strict=True)
    )
    done = tuple(
        Completion(p.package_id, baseline, planner.plan_revision)
        for p, c in zip(packages, checks, strict=True)
        if c["state"] == "passed"
    )
    return {
        "schema": "atlas.release-plan/v1",
        "snapshot": selected["label"],
        "ci_verdict": selected["verdict"],
        "authorization": "not evaluated",
        "readiness": [
            asdict(planner.evaluate_readiness(p.package_id, evidence, done)) for p in (*packages, release)
        ],
        "work_packages": [asdict(p) for p in (*packages, release)],
        "parallel_candidates": planner.suggest_reprioritization("review-release", evidence, done),
    }
