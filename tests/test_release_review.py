"""Operator-controlled review, input privacy, replay and distribution contracts."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO

from rain_atlas.canonical import sha256_bytes
from rain_atlas.cli import main
from rain_atlas.ledger.store import Ledger
from rain_atlas.review import contract
from rain_atlas.review.policy import evaluate, fingerprint
from rain_atlas.review.store import check, compare, demo, pretty, verify

SUBJECT = "release-104"
NAME = "counter/v1"
KEY = "overruns"
RAW = b"count,private_label\r\n0,do-not-export\r\n"


def _case():
    spec = {"origin": "provided", "settings": {"period_us": 10}, "checks": {KEY: {"op": "lte", "limit": 0}}}
    policy = {
        "schema": "atlas.review-policy/v1",
        "name": "qa-v1",
        "action": "request-review",
        "requirements": {NAME: spec},
    }
    proposal = {
        "schema": "atlas.review-proposal/v1",
        "action": "request-review",
        "subject": SUBJECT,
        "generation": "model",
        "claims": {NAME: {KEY: 0}},
    }
    receipt = {
        "subject": SUBJECT,
        "schema": "vers3dynamics.measurements/v1",
        "producer": NAME,
        "origin": "provided",
        "input_sha256": sha256_bytes(RAW),
        "details_sha256": sha256_bytes(b"dummy"),
        "settings": {"period_us": 10},
        "metrics": {KEY: 0},
    }
    return policy, proposal, receipt


def _write_capture(evidence, receipt, raw=RAW):
    evidence.mkdir()
    details = pretty({"settings": receipt["settings"], "metrics": receipt["metrics"], "note": "restricted"})
    item = {**receipt, "input_sha256": sha256_bytes(raw), "details_sha256": sha256_bytes(details)}
    (evidence / "input.csv").write_bytes(raw)
    (evidence / "details.json").write_bytes(details)
    (evidence / "receipt.json").write_bytes(pretty(item))


@pytest.fixture
def inputs(tmp_path):
    policy, proposal, receipt = _case()
    _write_capture(tmp_path / "source", receipt)
    (tmp_path / "policy.json").write_bytes(pretty(policy))
    (tmp_path / "proposal.json").write_bytes(pretty(proposal))
    return {
        "subject": SUBJECT,
        "policy": tmp_path / "policy.json",
        "proposal": tmp_path / "proposal.json",
        "evidence": [tmp_path / "source"],
        "out": tmp_path / "report",
    }


def test_demo_is_offline_and_neither_grants_nor_executes(tmp_path, monkeypatch, capsys):
    def denied(*args, **kwargs):
        pytest.fail("unexpected network or process invocation")

    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(subprocess, "Popen", denied)
    path = tmp_path / "offline"
    assert main(["review", "demo", "--out", str(path)]) == 0
    a, b = json.loads(capsys.readouterr().out)["reviews"]
    assert (a["status"], b["status"]) == ("HOLD", "READY_FOR_REVIEW")
    assert (a["failed_checks"], b["failed_checks"]) == (5, 0)
    report = (path / "index.html").read_text(encoding="utf-8")
    assert "Recorded demo" in report and "Synthetic" in report
    assert "default-src 'none'" in report and "<script" not in report
    assert report.count('class="flagged"') == 5
    assert "1,362 ppm" in report and "6,000 µs" in report
    for row in [a, b]:
        directory = path / row["subject"]
        assert not Ledger(directory / "ledger").verify()
        assert main(["review", "verify", str(directory), "--pin", row["ledger_head"]]) == 0
        info = json.loads(capsys.readouterr().out)
        assert info["status"] == row["status"] and info["pinned"] and not info["files_rechecked"]
        assert info["basis"] == "recorded-demo"
    assert main(["review", "demo", "--out", str(path)]) == 2


def test_bounded_reader_refuses_an_opened_replacement(tmp_path, monkeypatch):
    path = tmp_path / "source"
    other = tmp_path / "other"
    path.write_bytes(b"a")
    other.write_bytes(b"b")
    real_open = os.open
    with monkeypatch.context() as scoped:
        scoped.setattr(os, "open", lambda requested, flags: real_open(other, flags))
        with pytest.raises(ValueError, match="changed"):
            contract.read(path)
    assert contract.read(path, 1) == b"a"
    with pytest.raises(ValueError, match="regular"):
        contract.read(tmp_path)
    with pytest.raises(ValueError, match="bytes"):
        contract.read(path, 0)


def test_bounded_reader_refuses_modification_during_read(tmp_path, monkeypatch):
    path = tmp_path / "source"
    path.write_bytes(b"abc")
    original = os.fstat
    calls = 0

    def changed(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            with path.open("ab") as stream:
                stream.write(b"d")
        return original(fd)

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "fstat", changed)
        with pytest.raises(ValueError, match="changed"):
            contract.read(path)


def test_one_bounded_read_per_file_for_policy_and_ledger_validation(inputs, monkeypatch):
    _, pin = check(**inputs)
    reads = set()
    bounded = contract.read

    def once(path, *args):
        assert path not in reads
        reads.add(path)
        return bounded(path, *args)

    normal = Path.open

    def reopened(path, *args, **kwargs):
        if path.is_relative_to(inputs["out"]):
            pytest.fail("native verification reopened an unbounded path")
        return normal(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(contract, "read", once)
        scoped.setattr(Path, "open", reopened)
        assert verify(inputs["out"], pin=pin)[1] == pin
    assert len(reads) == 8  # Five objects, the log, the JSON decision and the HTML report.


def test_cli_pins_files_without_recording_the_raw_payload(inputs, capsys, tmp_path):
    path = inputs["out"]
    args = ["--subject", SUBJECT, "--policy", str(inputs["policy"]), "--evidence", str(inputs["evidence"][0])]
    assert main(["review", "fingerprint", *args]) == 0
    pin = capsys.readouterr().out.strip()
    command = ["review", "check", *args, "--proposal", str(inputs["proposal"]), "--out", str(path)]
    assert main(command + ["--expect", "wrong"]) == 2
    assert not path.exists()
    assert main(command + ["--expect", pin]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["inputs_sha256"] == pin
    assert result["basis"] == "files"
    assert result["status"] == "READY_FOR_REVIEW"
    for stored in path.rglob("*"):
        if stored.is_file():
            data = stored.read_bytes()
            assert b"do-not-export" not in data and b"restricted" not in data

    assert main(command) == 2
    assert main(["review", "verify", str(path), "--pin", "sha256:" + "0" * 64]) == 2
    assert main(["review", "verify", str(path), "--pin", result["ledger_head"], *args[-2:]]) == 0
    assert json.loads(capsys.readouterr().out)["files_rechecked"]
    _write_capture(tmp_path / "other", _case()[2], raw=b"other source")
    with pytest.raises(ValueError, match="differs"):
        verify(path, evidence=[tmp_path / "other"])
    shutil.rmtree(inputs["evidence"][0])
    assert verify(path, pin=result["ledger_head"])[0]["status"] == "READY_FOR_REVIEW"


def test_missing_evidence_preserves_hold_and_returns_nonzero(inputs, capsys):
    args = ["--subject", SUBJECT, "--policy", str(inputs["policy"]), "--proposal", str(inputs["proposal"])]
    assert main(["review", "check", *args, "--out", str(inputs["out"])]) == 1
    info = json.loads(capsys.readouterr().out)
    decision, _ = verify(inputs["out"], pin=info["ledger_head"])
    assert decision["status"] == "HOLD"
    assert decision["checks"][0]["problems"] == ["missing receipt"]


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"origin": "synthetic"}, "wrong origin"),
        ({"subject": "other-build"}, "different build"),
        ({"settings": {"period_us": 25}}, "settings changed"),
        ({"metrics": {KEY: None}}, "unresolved measurement"),
        ({"metrics": {"another": 0}}, "missing measurement"),
        ({"metrics": {KEY: 1}}, "outside limit"),
    ],
)
def test_hold_on_ineligible_source_or_measurement(changes, problem):
    policy, proposal, receipt = _case()
    d = evaluate(SUBJECT, policy, proposal, [{**receipt, **changes}], basis="files")
    assert d["status"] == "HOLD" and problem in d["checks"][0]["problems"]


@pytest.mark.parametrize(
    "changes",
    [
        {"action": "deploy"},
        {"subject": "another-build"},
        {"claims": {}},
        {"claims": {NAME: {KEY: None}}},
        {"claims": {NAME: {KEY: 1}}},
        {"claims": {NAME: {KEY: 0, "untested": 0}}},
        {"claims": {NAME: {KEY: 0}, "extra/v1": {KEY: 0}}},
    ],
)
def test_scope_issues_and_claim_failures_are_holds_even_with_a_good_measurement(changes):
    policy, proposal, receipt = _case()
    decision = evaluate(SUBJECT, policy, {**proposal, **changes}, [receipt], basis="files")
    assert decision["status"] == "HOLD"


def test_identical_evidence_is_independent_of_order_but_not_content():
    policy, proposal, receipt = _case()
    extra = {**receipt, "producer": "extra/v1"}
    a, b = [receipt, extra], [extra, receipt]
    assert fingerprint(SUBJECT, policy, a) == fingerprint(SUBJECT, policy, b)
    assert fingerprint(SUBJECT, policy, a) != fingerprint(SUBJECT, policy, [receipt])
    assert evaluate(SUBJECT, policy, proposal, b, basis="files")["status"] == "HOLD"
    with pytest.raises(ValueError, match="duplicate"):
        fingerprint(SUBJECT, policy, [receipt, receipt])


@pytest.mark.parametrize("bad", [-1, True, 1.1, 2**53, "0", {"value": 2}])
def test_only_safe_nonnegative_integer_measurements(bad):
    _, _, receipt = _case()
    receipt["metrics"][KEY] = bad
    with pytest.raises(ValueError):
        contract.receipt(receipt)


@pytest.mark.parametrize(
    "raw",
    [
        b"{}",
        b"null",
        b'{"n":2,"n":1}',
        b'{"n":NaN}',
        b'{"n":1e1000}',
        b"\xff",
        b"[]" * 70000,
        b'{"a":' + b"[" * 1500 + b"]" * 1500 + b"}",
    ],
)
def test_invalid_proposals_do_not_create_a_decision(inputs, raw):
    inputs["proposal"].write_bytes(raw)
    with pytest.raises(ValueError):
        check(**inputs)
    assert not inputs["out"].exists()


@pytest.mark.parametrize("name", ["input.csv", "details.json", "receipt.json"])
def test_inconsistent_source_bytes_are_rejected_even_on_valid_looking_summary(inputs, name):
    path = inputs["evidence"][0] / name
    raw = path.read_bytes()
    if name == "receipt.json":
        raw = raw.replace(b'"overruns": 0', b'"overruns": 1')
    else:
        raw += b" "
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="digest|disagrees"):
        check(**inputs)
    assert not inputs["out"].exists()


@pytest.mark.parametrize("target", ["decision.json", "index.html", "ledger/log.jsonl", "object"])
def test_replay_detects_changes_to_each_projection_or_history(inputs, target):
    _, head = check(**inputs)
    report = inputs["out"]
    path = report / target
    if target == "object":
        path = next((report / "ledger/objects/sha256").glob("*/*"))
    path.write_bytes(path.read_bytes() + b"\n")
    assert main(["review", "verify", str(report), "--pin", head]) == 2


def test_replay_checks_the_chain_even_without_an_external_pin(inputs):
    check(**inputs)
    path = inputs["out"] / "ledger/log.jsonl"
    path.write_bytes(path.read_bytes().replace(b'"seq":0', b'"seq":9'))
    with pytest.raises(ValueError, match="integrity"):
        verify(inputs["out"])


def test_comparison_uses_same_policy_and_distinct_subjects(inputs, tmp_path):
    first = inputs["out"]
    check(**inputs)
    output = tmp_path / "paired.html"
    with pytest.raises(ValueError, match="distinct"):
        compare(first, first, output)
    other = {**inputs, "subject": "other", "out": tmp_path / "second"}
    check(**other)
    policy, _, _ = _case()
    policy["requirements"][NAME]["checks"][KEY]["limit"] = 1
    inputs["policy"].write_bytes(pretty(policy))
    check(**{**other, "out": tmp_path / "third"})
    with pytest.raises(ValueError, match="same policy"):
        compare(first, tmp_path / "third", output)
    assert not output.exists()
    compare(first, other["out"], output)
    with pytest.raises(FileExistsError):
        compare(first, other["out"], output)


def test_controls_reject_unrelated_fresh_data(inputs, tmp_path):
    target = tmp_path / "captures/bench-01"
    for name in ["circle", "drr", "twin"]:
        shutil.copytree(inputs["evidence"][0], target / name)
    with pytest.raises(ValueError):
        demo(tmp_path / "cross", captures=target.parent)
    assert not (tmp_path / "cross/index.html").exists()


def test_portable_reviewer_works_with_site_packages_disabled(tmp_path):
    def run(*args):
        return subprocess.run(
            [sys.executable, "-IS", *args], cwd=tmp_path, check=True, text=True, capture_output=True
        ).stdout

    for package in ("atlas.pyz", "again.pyz"):
        run(str(REPO / "scripts/build_review.py"), "--out", package)
    assert (tmp_path / "atlas.pyz").read_bytes() == (tmp_path / "again.pyz").read_bytes()
    run("atlas.pyz", "review", "desk", "--out", "desk.html")
    assert "compareActions" in (tmp_path / "desk.html").read_text(encoding="utf-8")
    run("atlas.pyz", "review", "trial", "--out", "support")
    pair = json.loads(
        run(
            "atlas.pyz",
            "review",
            "pair",
            "--reference",
            "support/support-01/private/reference.csv",
            "--before",
            "support/support-01/private/input.csv",
            "--after",
            "support/support-02/private/input.csv",
            "--out",
            "joined",
        )
    )
    assert pair["changes"]["fixed"] == 4
    run("atlas.pyz", "review", "verify-pair", "joined", "--pin", pair["pair_pin"])
    run(
        "atlas.pyz",
        "review",
        "verify",
        "support/support-01/review",
        "--evidence",
        "support/support-01/private",
    )
    data = json.loads(run("atlas.pyz", "review", "demo", "--out", "controls"))
    for row in data["reviews"]:
        path = Path("controls") / row["subject"]
        replay = json.loads(run("atlas.pyz", "review", "verify", str(path), "--pin", row["ledger_head"]))
        assert replay["pinned"] and replay["status"] == row["status"]
