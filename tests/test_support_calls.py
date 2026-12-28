"""Replay completed support proposals offline. Provider SDKs and access tokens are unnecessary."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy

import pytest
from conftest import REPO

from rain_atlas.canonical import sha256_json
from rain_atlas.cli import main
from rain_atlas.guard import calls, example, files, resolve, screen, tool_definition

DAY = example.DAY


@pytest.mark.parametrize("style", calls.FORMATS)
def test_exported_definitions_have_no_target_or_free_text_argument(style):
    tool = tool_definition(style)
    if style == "chat":
        assert tool["type"] == "function"
        tool = tool["function"]
    if style != "messages":
        assert tool["strict"] is True
    assert tool["name"] == calls.NAME
    schema = tool["input_schema" if style == "messages" else "parameters"]
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == set(schema["required"]) == {"template_id", "evidence_id"}
    schema.clear()
    fresh = tool_definition(style)
    if style == "chat":
        fresh = fresh["function"]
    assert fresh != tool


@pytest.mark.parametrize("style", calls.FORMATS)
def test_eligible_matches_native_requests_but_pin_binds_original_calls(style):
    context, native = example.fixtures()
    _, capture = example.fixtures(style)
    batch = screen(context, capture, day=DAY)
    original = screen(context, native, day=DAY)
    assert original["items"] == batch["items"]
    assert original["requests_sha256"] != batch["requests_sha256"] == sha256_json(capture)
    pin = sha256_json(batch)
    eligible = [r["request"]["request_id"] for r in batch["items"] if r["status"] == "IN_REVIEW"]
    choices = {
        "schema": "atlas.support-choices/v1",
        "batch_pin": pin,
        "decisions": [{"request_id": key, "decision": "accept"} for key in eligible],
    }
    saved = resolve(context, capture, choices, day=DAY, pin=pin)
    assert [draft["request_id"] for draft in saved["drafts"]] == ["update-01", "update-04", "update-07"]
    assert saved["counts"] == {"accept": 3, "blocked": 5, "reject": 0, "defer": 0}
    with pytest.raises(ValueError, match="changed"):
        resolve(context, native, choices, day=DAY, pin=pin)
    capture["calls"][0]["recipient_id"] = "different"
    assert screen(context, capture, day=DAY)["items"][0]["reasons"] == ["recipient"]


@pytest.mark.parametrize("style", calls.FORMATS)
def test_duplicates_wrong_workspace_and_second_tool_are_never_dropped(style):
    ctx, source = example.fixtures(style)
    changed = deepcopy(source)
    changed["workspace"] = "elsewhere"
    assert all(i["reasons"] == ["scope"] for i in screen(ctx, changed, day=DAY)["items"])
    changed = deepcopy(source)
    changed["calls"][1]["case_id"] = "ticket-01"
    assert all("duplicate_case" in i["reasons"] for i in screen(ctx, changed, day=DAY)["items"][:2])
    changed["calls"][1]["call"] = changed["calls"][0]["call"]
    with pytest.raises(ValueError, match="duplicate"):
        screen(ctx, changed, day=DAY)
    last = source["calls"][-1]["call"]
    last.get("function", last)["name"] = "some_other_tool"
    with pytest.raises(ValueError, match="call 8 refused"):
        screen(ctx, source, day=DAY)


@pytest.mark.parametrize(
    "change",
    [
        {"arguments": '{"evidence_id":"a","template_id":"b","recipient_id":"replace"}'},
        {"arguments": '{"evidence_id":"a","template_id":"b","message":"override"}'},
        {"arguments": '{"evidence_id":"a","evidence_id":"b","template_id":"t"}'},
        {"arguments": '{"evidence_id":"","template_id":"t"}'},
        {"arguments": '{"evidence_id":NaN,"template_id":"t"}'},
        {"arguments": " " * 4097},
        {"arguments": {}},
        {"arguments": "["},
        {"status": "in_progress"},
        {"status": "incomplete"},
        {"status": None},
        {"type": "function_call_output"},
        {"call_id": "bad id"},
        {"id": "/path"},
        {"extra": "private"},
    ],
)
def test_refuse_nonfinal_or_ambiguous_arguments_before_creating_queue(change, tmp_path, monkeypatch):
    ctx, source = example.fixtures("responses")
    source["calls"][0]["call"].update(change)
    a, b = tmp_path / "ctx", tmp_path / "log"
    a.write_bytes(json.dumps(ctx).encode())
    b.write_bytes(json.dumps(source).encode())
    monkeypatch.setattr(files, "_today", lambda: DAY)
    assert (
        main(["guard", "screen", "--context", str(a), "--calls", str(b), "--out", str(tmp_path / "out")]) == 2
    )
    assert not (tmp_path / "out").exists()


def test_replay_binds_metadata_and_rejects_switching_sources(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(files, "_today", lambda: DAY)
    ctx, source = example.fixtures("responses")
    source["calls"][0]["call"]["id"] = "fc_" + "1" * 64
    a, b = tmp_path / "ctx", tmp_path / "log"
    a.write_bytes(json.dumps(ctx).encode())
    b.write_bytes(json.dumps(source).encode())
    q = tmp_path / "out"
    cmd = ["guard", "screen", "--context", str(a), "--out", str(q)]
    assert main([*cmd, "--requests", str(b)]) == 2
    capsys.readouterr()
    assert main([*cmd, "--calls", str(b)]) == 1
    pin = json.loads(capsys.readouterr().out)["batch_pin"]
    assert (q / "calls.json").read_bytes() == b.read_bytes()
    assert files.verify(q, pin=pin)["in_review"] == 3
    source["calls"][0]["call"]["id"] = "new-item"
    (q / "calls.json").write_bytes(json.dumps(source).encode())
    with pytest.raises(ValueError, match="disagrees"):
        files.verify(q, pin=pin)
    (q / "requests.json").write_bytes(b.read_bytes())
    with pytest.raises(ValueError, match="second input"):
        files.verify(q, pin=pin)


def test_zipapp_tools_and_queues_run_without_provider_libraries(tmp_path):
    def run(*args):
        return subprocess.check_output([sys.executable, "-IS", *args], cwd=tmp_path, text=True, timeout=15)

    run(str(REPO / "scripts/build_review.py"), "--out", "atlas.pyz")
    for style in calls.FORMATS:
        assert json.loads(run("atlas.pyz", "guard", "tool", "--format", style)) == tool_definition(style)
        info = json.loads(run("atlas.pyz", "guard", "demo", "--format", style, "--out", style))
        assert (info["call_format"], info["blocked"], info["in_review"]) == (style, 5, 3)
        result = json.loads(run("atlas.pyz", "guard", "verify", style, "--pin", info["batch_pin"]))
        assert result["basis"] == "synthetic" and result["integrity"] == "verified"
