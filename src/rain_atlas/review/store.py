"""Commit the policy, redacted inputs and computed result to a fresh ATLAS ledger."""

from __future__ import annotations

import json
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path

from ..canonical import canonical_bytes, sha256_bytes, sha256_json
from ..ledger.store import Entry, Ledger
from . import actions, contract
from .policy import evaluate, fingerprint
from .report import render

_AUTHOR = {"generation": "scripted", "role": "release-review"}
_LIMITS = [
    "Receipts describe producer output. Source devices and identities are not authenticated.",
    "The result permits human review only. No release or action is executed.",
]


def pretty(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _records(packet: dict, decision: dict) -> list[tuple[str, dict]]:
    # Register the review specification, not a claim that we registered the
    # source experiments before their owners took their measurements.
    design = {
        "title": "Release review for " + packet["subject"],
        "question": "Does the proposal meet the supplied review policy?",
        "hypothesis": "All requested claims agree with eligible receipts and pass their limits.",
        "null_hypothesis": "At least one claim or eligibility check fails.",
        "design": {"basis": packet["basis"], "inputs_sha256": decision["inputs_sha256"]},
        "acceptance": ["READY_FOR_REVIEW requires all policy checks and no scope issues."],
        "created_by": _AUTHOR,
    }
    experiment = sha256_json(design)
    synthetic = packet["receipts"] and all(r["origin"] == "synthetic" for r in packet["receipts"])
    dataset = {
        "experiment": experiment,
        "name": "release-review-inputs",
        "origin": "synthetic" if synthetic else "external",
        "media_type": "application/json",
        "object": sha256_json(packet),
        "provenance": {"basis": packet["basis"], "identity_verified": False},
    }
    report = {
        "experiment": experiment,
        "findings": [],
        "status": decision["status"],
        "report_object": sha256_json(decision),
        "limitations": _LIMITS,
        "reproduction": "atlas review verify <directory> --pin <saved-ledger-head>",
        "author": _AUTHOR,
    }
    return [("preregistration", design), ("dataset", dataset), ("report", report)]


def _decision(packet: dict) -> dict:
    contract.fields(packet, "subject policy proposal receipts basis", "review inputs")
    return evaluate(**packet)


def _write(out: Path, packet: dict) -> tuple[dict, str]:
    decision = _decision(packet)
    # One writer wins the directory. A partial write never replaces a good review.
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    ledger = Ledger(out / "ledger")
    ledger.put_json(packet)
    ledger.put_json(decision)
    for kind, record in _records(packet, decision):
        ledger.append(kind, record)
    pin = list(ledger.entries())[-1].hash
    (out / "decision.json").write_bytes(pretty(decision))
    (out / "index.html").write_bytes(render([(decision, pin)]))
    return verify(out, pin=pin)


def _receipts(evidence: list[Path]) -> list[dict]:
    if len(evidence) > contract.MAX_PRODUCERS:
        raise ValueError("too many evidence directories")
    return sorted((contract.read_receipt(path) for path in evidence), key=lambda r: r["producer"])


def load_inputs(subject: str, policy: Path, evidence: list[Path]) -> dict:
    spec = contract.decode(contract.read(policy))
    contract.policy(spec)
    return {"subject": subject, "policy": spec, "receipts": _receipts(evidence)}


def check(
    *,
    subject: str,
    policy: Path,
    proposal: Path,
    evidence: list[Path],
    out: Path,
    expected: str | None = None,
) -> tuple[dict, str]:
    """Evaluate files only. No configuration or program paths come from the agent."""
    inputs = load_inputs(subject, policy, evidence)
    if expected is not None and fingerprint(**inputs) != expected:
        raise ValueError("trusted input fingerprint mismatch")
    return _write(out, {**inputs, "proposal": contract.decode(contract.read(proposal)), "basis": "files"})


class _Snapshot(Ledger):
    """Run the native verifier on the exact same bounded bytes as the policy replay."""

    def __init__(self, root: Path, log: bytes):
        super().__init__(root)
        self._cache: dict[str, bytes] = {}
        self._entries: list[Entry] = []
        for line in log[:-1].split(b"\n"):
            raw = contract.decode(line)
            contract.fields(raw, "seq at kind object prev hash", "ledger entry")
            self._entries.append(Entry(**raw))

    def entries(self, kind: str | None = None) -> Iterator[Entry]:
        yield from (entry for entry in self._entries if kind is None or entry.kind == kind)

    def get_bytes(self, ref: str) -> bytes:
        contract.token(ref, contract.DIGEST, "review object digest")
        if ref not in self._cache:
            path = self._object_path(ref)
            if any(parent.is_symlink() for parent in (self.root / "objects", self.objects, path.parent)):
                raise ValueError("linked review object directory")
            raw = contract.read(path, 4 * contract.MAX_FILE)
            if sha256_bytes(raw) != ref:
                raise ValueError("review object digest mismatch")
            self._cache[ref] = raw
        return self._cache[ref]


def verify(
    directory: Path, *, pin: str | None = None, evidence: list[Path] | None = None
) -> tuple[dict, str]:
    """Replay both projections. Recheck private captures only when explicitly supplied."""
    root = directory / "ledger"
    if directory.is_symlink() or root.is_symlink() or not root.is_dir():
        raise ValueError("expected an existing review ledger")
    log = contract.read(root / "log.jsonl")
    if log.count(b"\n") != 3 or not log.endswith(b"\n"):
        raise ValueError("expected a complete three-entry review ledger")
    ledger = _Snapshot(root, log)
    entries = list(ledger.entries())
    if [e.kind for e in entries] != ["preregistration", "dataset", "report"]:
        raise ValueError("unexpected review ledger structure")
    if log != b"".join(canonical_bytes(e.to_dict()) + b"\n" for e in entries):
        raise ValueError("noncanonical ledger log")
    head = entries[-1].hash
    if pin is not None and head != pin:
        raise ValueError("review differs from saved ledger head")

    def object_data(ref: str) -> dict:
        raw = ledger.get_bytes(ref)
        value = contract.decode(raw)
        if canonical_bytes(value) != raw:
            raise ValueError("noncanonical review object")
        return value

    records = [object_data(entry.object) for entry in entries]
    packet = object_data(records[1].get("object", ""))
    decision = _decision(packet)
    if any(
        sha256_json(record) != entry.object for entry, (_, record) in zip(entries, _records(packet, decision))
    ):
        raise ValueError("ledger disagrees with policy replay")
    object_data(sha256_json(decision))
    if ledger.verify():
        raise ValueError("ATLAS ledger integrity check failed")
    if evidence is not None:
        fresh = fingerprint(packet["subject"], packet["policy"], _receipts(evidence))
        if fresh != decision["inputs_sha256"]:
            raise ValueError("supplied evidence differs from recorded inputs")
    if contract.read(directory / "decision.json", 4 * contract.MAX_FILE) != pretty(decision):
        raise ValueError("decision.json disagrees with policy replay")
    if contract.read(directory / "index.html", 4 * contract.MAX_FILE) != render([(decision, head)]):
        raise ValueError("index.html disagrees with policy replay")
    return decision, head


def compare(before: Path, after: Path, output: Path) -> None:
    """Compare only reviews collected on the same basis under the same policy."""
    first, second = verify(before), verify(after)
    if first[0]["policy_sha256"] != second[0]["policy_sha256"] or first[0]["basis"] != second[0]["basis"]:
        raise ValueError("comparison needs the same policy and evidence basis")
    if first[0]["subject"] == second[0]["subject"]:
        raise ValueError("comparison needs distinct build IDs")
    with output.open("xb") as handle:
        handle.write(render([first, second]))


def _audit(out: Path, subject: str, reference: bytes, answers: bytes, *, origin: str) -> tuple[dict, str]:
    private = out / "private"
    actions.capture(subject, reference, answers, private, origin=origin)
    item = contract.read_receipt(private)
    policy, target = actions.specification(item)
    packet = {
        "subject": subject,
        "policy": policy,
        "proposal": target,
        "receipts": [item],
        "basis": "action-test",
    }
    return _write(out / "review", packet)


def audit(
    *, out: Path, subject: str, reference: Path, answers: Path, expected: str | None = None
) -> tuple[dict, str]:
    """Run an exact, private case comparison. Export the aggregate review separately."""
    key = contract.read(reference, contract.MAX_FILE)
    if expected is not None and sha256_bytes(key) != expected:
        raise ValueError("trusted reference digest mismatch")
    if reference.samefile(answers):
        raise ValueError("supply independent reference and answer files")
    data = contract.read(answers, contract.MAX_FILE)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    return _audit(out, subject, key, data, origin="provided")


def trial(out: Path) -> list[tuple[dict, str]]:
    """Run a small customer support example without any external services."""
    reference, before, after = actions.examples()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    results = [
        _audit(out / subject, subject, reference, sample, origin="synthetic")
        for subject, sample in (("support-01", before), ("support-02", after))
    ]
    compare(out / "support-01/review", out / "support-02/review", out / "index.html")
    return results


def demo(out: Path, *, captures: Path | None = None) -> list[tuple[dict, str]]:
    """Use recorded summaries by default. With captures, require exact parity with the controls."""
    sample = contract.decode(files(__package__).joinpath("pilot.json").read_bytes())
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    policy = out / "policy.json"
    policy.write_bytes(pretty(sample["policy"]))
    results = []
    for case in sample["cases"]:
        subject = case["subject"]
        contract.token(subject, contract.IDENTIFIER, "demo subject")
        proposal = out / f"{subject}.proposal.json"
        proposal.write_bytes(pretty(case["proposal"]))
        if captures is None:
            result = _write(out / subject, {**case, "policy": sample["policy"], "basis": "recorded-demo"})
        else:
            evidence = [captures / subject / name for name in ("circle", "drr", "twin")]
            result = check(
                subject=subject,
                policy=policy,
                proposal=proposal,
                evidence=evidence,
                out=out / subject,
                expected=fingerprint(subject, sample["policy"], case["receipts"]),
            )
        results.append(result)
    compare(out / results[0][0]["subject"], out / results[1][0]["subject"], out / "index.html")
    return results
