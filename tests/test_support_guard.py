"""Policy, private queue, operator decisions, freshness and offline portability."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
from copy import deepcopy
from datetime import timedelta

import pytest
from conftest import REPO

from rain_atlas.canonical import sha256_json
from rain_atlas.cli import main
from rain_atlas.guard import example, resolve, screen
from rain_atlas.guard import files as store

DAY = example.DAY


def valid():
    context, requests = example.fixtures()
    requests["requests"] = requests["requests"][:1]
    return context, requests


def choices(batch):
    return {
        "schema": "atlas.support-choices/v1",
        "batch_pin": sha256_json(batch),
        "decisions": [
            {"request_id": item["request"]["request_id"], "decision": "accept"}
            for item in batch["items"]
            if item["status"] == "IN_REVIEW"
        ],
    }


def write(path, obj):
    path.write_bytes(json.dumps(obj).encode())
    return path


@pytest.mark.parametrize(
    ("where", "key", "value", "reason"),
    [
        ("request", "workspace", "support-west", "scope"),
        ("request", "action", "close", "action"),
        ("request", "action", "", "action"),
        ("request", "recipient_id", "unknown", "recipient"),
        ("request", "case_id", "missing", "unknown_case"),
        ("request", "evidence_id", "", "unknown_source"),
        ("request", "template_id", "retired", "template"),
        ("source", "status", "revoked", "revoked"),
        ("source", "valid_from", "2026-01-16", "early"),
        ("source", "valid_through", "2026-01-14", "expired"),
        ("source", "topic", "billing", "topic"),
        ("case", "state", "escalate", "escalation"),
        ("case", "state", "closed", "closed"),
    ],
)
def test_one_rule_blocks_a_draft_and_cannot_be_overridden(where, key, value, reason):
    ctx, req = valid()
    edit = {"request": req["requests"][0], "source": ctx["sources"][0], "case": ctx["cases"][0]}[where]
    edit[key] = value
    batch = screen(ctx, req, day=DAY)
    row = batch["items"][0]
    assert row["status"] == "BLOCKED" and reason in row["reasons"]
    if reason == "scope":
        assert row["source"] is None and row["case"] is None
    selection = choices(batch)
    assert resolve(ctx, req, selection, day=DAY, pin=sha256_json(batch))["drafts"] == []
    selection["decisions"] = [{"request_id": "update-01", "decision": "accept"}]
    with pytest.raises(ValueError, match="none for blocked"):
        resolve(ctx, req, selection, day=DAY, pin=sha256_json(batch))


def test_conflicting_requests_block_all_for_that_ticket_and_unknown_workspace_is_isolated():
    ctx, req = valid()
    original = req["requests"][0]
    req["requests"].append({**original, "request_id": "second"})
    rows = screen(ctx, req, day=DAY)["items"]
    assert all(row["reasons"] == ["duplicate_case"] for row in rows)
    req["requests"][1]["workspace"] = "foreign"
    rows = screen(ctx, req, day=DAY)["items"]
    assert rows[0]["status"] == "IN_REVIEW" and rows[1]["reasons"] == ["scope"]


@pytest.mark.parametrize(
    "change",
    [
        "case_id",
        "request_id",
        "source_id",
        "action_as_object",
        "message",
        "empty",
        "too_many",
        "template_collision",
        "state",
        "source_state",
        "invalid_date",
        "range",
        "unsafe_id",
        "untrusted_text",
        "unknown_schema",
    ],
)
def test_invalid_data_is_not_a_decision(change):
    ctx, req = valid()
    q = req["requests"][0]
    s = ctx["sources"][0]
    if change == "case_id":
        ctx["cases"].append(ctx["cases"][0])
    elif change == "request_id":
        req["requests"].append(dict(q))
    elif change == "source_id":
        ctx["sources"].append(s)
    elif change == "action_as_object":
        q["action"] = {"action": "send_update"}
    elif change == "message":
        s["message"] = "a" * 481
    elif change == "empty":
        req["requests"] = []
    elif change == "too_many":
        req["requests"] = [q] * 2049
    elif change == "template_collision":
        ctx["sources"][1]["template_id"] = s["template_id"]
    elif change == "state":
        ctx["cases"][0]["state"] = "unknown"
    elif change == "source_state":
        s["status"] = "new"
    elif change == "invalid_date":
        s["valid_from"] = "2026-02-30"
    elif change == "range":
        s["valid_through"] = "2026-01-01"
    elif change == "unsafe_id":
        q["template_id"] = "=formula"
    elif change == "untrusted_text":
        q["message"] = "This is not a trusted template."
    elif change == "unknown_schema":
        ctx["schema"] = "v2"
    with pytest.raises(ValueError):
        screen(ctx, req, day=DAY)


def test_reviewer_file_controls_only_eligible_drafts_and_cannot_change_their_contents():
    ctx, req = example.fixtures()
    review = screen(ctx, req, day=DAY)
    selections = choices(review)
    selections["decisions"][1]["decision"] = "reject"
    selections["decisions"][2]["decision"] = "defer"

    def finish():
        return resolve(ctx, req, selections, day=DAY, pin=sha256_json(review))

    draft = finish()
    assert draft["counts"] == {"accept": 1, "reject": 1, "defer": 1, "blocked": 5}
    assert len(draft["drafts"]) == 1
    entry = draft["drafts"][0]
    assert entry["request_id"] == "update-01"
    assert entry["message"] == ctx["sources"][0]["message"]
    assert entry["recipient_id"] == ctx["cases"][0]["recipient_id"]
    assert finish() == draft
    for key, value in [("message", "extra"), ("decision", "send"), ("request_id", "update-04")]:
        copy = deepcopy(selections)
        copy["decisions"][0][key] = value
        with pytest.raises(ValueError):
            resolve(ctx, req, copy, day=DAY, pin=sha256_json(review))
    selections["decisions"].pop()
    with pytest.raises(ValueError):
        finish()


def test_expiration_boundaries_and_current_snapshot_supersede_saved_choices():
    ctx, req = valid()
    src = ctx["sources"][0]
    src["valid_from"] = src["valid_through"] = DAY.isoformat()
    batch = screen(ctx, req, day=DAY)
    pin = sha256_json(batch)
    assert batch["items"][0]["status"] == "IN_REVIEW"
    selected = choices(batch)
    with pytest.raises(ValueError, match="review day"):
        resolve(ctx, req, selected, day=DAY + timedelta(days=1), pin=pin)
    with pytest.raises(ValueError, match="another review"):
        resolve(ctx, req, {**selected, "batch_pin": "wrong"}, day=DAY, pin=pin)
    for key, value in [("status", "revoked"), ("message", "New text"), ("template_id", "other")]:
        current = deepcopy(ctx)
        current["sources"][0][key] = value
        with pytest.raises(ValueError, match="changed or expired"):
            resolve(current, req, selected, day=DAY, pin=pin)
    req["requests"][0]["request_id"] = "replaced"
    with pytest.raises(ValueError):
        resolve(ctx, req, selected, day=DAY, pin=pin)


def test_html_treats_messages_as_text_with_its_exact_csp():
    ctx, req = valid()
    ctx["sources"][0]["message"] = "</script><b>🔍 & 확인</b> /*DATA*/ STYLE_HASH"
    page = store.render(screen(ctx, req, day=DAY))
    assert page.count(b"</script>") == 1 and b"<b>\\ud83d" not in page
    assert b"connect-src 'none'" in page and b"default-src 'none'" in page
    assert not any(key in page for key in [b"innerHTML", b"fetch(", b"XMLHttpRequest", b"localStorage"])
    for name in (b"style", b"script"):
        (raw,) = re.findall(b"<" + name + b">(.*?)</" + name + b">", page, re.S)
        digest = base64.b64encode(hashlib.sha256(raw).digest())
        assert name + b"-src 'sha256-" + digest + b"'" in page


def test_file_flow_rechecks_current_facts_while_archives_replay_by_historical_date(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(store, "_today", lambda: DAY)
    root = tmp_path / "queue"
    ctx, req = example.fixtures()
    outside = write(tmp_path / "snapshot.json", ctx)
    incoming = write(tmp_path / "requests.json", req)
    command = ["guard", "screen", "--context", str(outside), "--requests", str(incoming), "--out", str(root)]
    assert main(command) == 1
    stats = json.loads(capsys.readouterr().out)
    assert stats["basis"] == "provided" and stats["blocked"] == 5 and stats["in_review"] == 3
    pin = stats["batch_pin"]
    assert main(command) == 2
    selected = write(tmp_path / "operator.json", choices(screen(ctx, req, day=DAY)))
    work = tmp_path / "out"
    args = [
        "guard",
        "finalize",
        str(root),
        "--pin",
        pin,
        "--choices",
        str(selected),
        "--out",
        str(work),
        "--context",
    ]
    assert main([*args, str(root / "context.json")]) == 2
    ctx["cases"][0]["state"] = "closed"
    assert main([*args, str(write(outside, ctx))]) == 2
    assert not work.exists()
    ctx["cases"][0]["state"] = "open"
    assert main([*args, str(write(outside, ctx))]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["counts"]["accept"] == 3
    monkeypatch.setattr(store, "_today", lambda: DAY + timedelta(days=1))
    full = ["guard", "verify", str(root), "--pin", pin, "--result", str(work)]
    assert main(full) == 2
    assert main([*full, "--result-pin", "wrong"]) == 2
    assert main([*full, "--result-pin", result["result_pin"]]) == 0
    assert main([*args, str(outside)]) == 2
    for item in [root / "queue.html", root / "screen.json", work / "drafts.json"]:
        raw = item.read_bytes()
        item.write_bytes(raw + b"\n")
        assert main([*full, "--result-pin", result["result_pin"]]) == 2
        item.write_bytes(raw)
    (work / "choices.json").write_bytes(b'{"decisions":[],"decisions":[]}')
    assert main([*full, "--result-pin", result["result_pin"]]) == 2


def test_packaged_guard_uses_no_site_packages_and_replays_browser_choices(tmp_path):
    def run(*args):
        return subprocess.run(
            [sys.executable, "-IS", *args], cwd=tmp_path, check=True, text=True, capture_output=True
        ).stdout

    run(str(REPO / "scripts/build_review.py"), "--out", "atlas.pyz")
    stats = json.loads(run("atlas.pyz", "guard", "demo", "--out", "example"))
    root = tmp_path / "example"
    assert stats["basis"] == "synthetic"
    batch = json.loads((root / "screen.json").read_bytes())
    selected = write(tmp_path / "operator.json", choices(batch))
    pin = stats["batch_pin"]
    result = json.loads(
        run(
            "atlas.pyz",
            "guard",
            "finalize",
            "example",
            "--pin",
            pin,
            "--context",
            "example/context.json",
            "--choices",
            str(selected),
            "--out",
            "out",
        )
    )
    assert result["counts"]["accept"] == 3
    replay = json.loads(
        run(
            "atlas.pyz",
            "guard",
            "verify",
            "example",
            "--pin",
            pin,
            "--result",
            "out",
            "--result-pin",
            result["result_pin"],
        )
    )
    assert replay["integrity"] == "verified" and replay["basis"] == "synthetic"
