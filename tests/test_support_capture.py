"""Application boundary. No provider clients or requests."""

import json
from copy import deepcopy

import pytest

from rain_atlas.guard import calls, capture_calls, example, screen

WORKSPACE = "support-east"


def wrap(style, call):
    if style == "responses":
        return {
            "object": "response",
            "status": "completed",
            "instructions": "private",
            "output": [
                {"type": "reasoning", "summary": ["private"]},
                {**call, "id": None, "caller": {"type": "direct"}, "async": False, "namespace": None},
            ],
        }
    if style == "chat":
        return {
            "object": "chat.completion",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": "private", "tool_calls": [call]},
                }
            ],
        }
    return {
        "type": "message",
        "role": "assistant",
        "stop_reason": "tool_use",
        "content": [
            {"type": "text", "text": "private"},
            {**call, "caller": {"type": "direct"}, "toolset_name": None},
        ],
    }


def calls_in(style, response):
    if style == "responses":
        return response["output"]
    if style == "messages":
        return response["content"]
    return response["choices"][0]["message"]["tool_calls"]


def capture(style, *responses):
    return capture_calls(
        style, workspace=WORKSPACE, turns=[("ticket-01", "customer-01", r) for r in responses]
    )


@pytest.mark.parametrize("style", calls.FORMATS)
def test_in_memory_response_matches_manual_capture_and_keeps_no_transcript(style):
    ctx, expected = example.fixtures(style)
    turns = [
        (row["case_id"], row["recipient_id"], wrap(style, deepcopy(row["call"]))) for row in expected["calls"]
    ]
    result = capture_calls(style, workspace=WORKSPACE, turns=turns)
    assert result == expected and "private" not in json.dumps(result)
    calls_in(style, turns[0][2])[-1].clear()
    assert result == expected
    assert screen(ctx, result, day=example.DAY) == screen(ctx, expected, day=example.DAY)


@pytest.mark.parametrize("style", calls.FORMATS)
def test_parallel_proposals_kept_for_conflict_check_no_second_tool_or_duplicate_id(style):
    context, batch = example.fixtures(style)
    first = wrap(style, batch["calls"][0]["call"])
    second = deepcopy(calls_in(style, first)[-1])
    calls_in(style, first).append(second)
    with pytest.raises(ValueError, match="duplicate"):
        capture(style, first)
    second["call_id" if style == "responses" else "id"] = "parallel"
    reviewed = screen(context, capture(style, first), day=example.DAY)
    assert [r["reasons"] for r in reviewed["items"]] == [["duplicate_case"]] * 2
    second.get("function", second)["name"] = "different_tool"
    with pytest.raises(ValueError, match="unexpected tool"):
        capture(style, first)


@pytest.mark.parametrize(
    ("style", "change"),
    [
        ("responses", {"status": "in_progress"}),
        ("responses", {"error": {"message": "private"}}),
        ("responses", {"incomplete_details": {}}),
        ("responses", {"output": [{"type": "reasoning"}]}),
        ("responses", {"output": [{"type": "message"}]}),
        ("chat", {"choices": []}),
        ("chat", {"choices": [{}, {}]}),
        ("chat", {"choices": [{"finish_reason": "length"}]}),
        ("messages", {"stop_reason": "max_tokens"}),
        ("messages", {"role": "user"}),
        ("messages", {"content": [{"type": "text"}]}),
        ("messages", {"content": [{"type": "server_tool_use"}]}),
    ],
)
def test_refused_turn_has_no_partial_capture(style, change):
    _, batch = example.fixtures(style)
    first = wrap(style, batch["calls"][0]["call"])
    second = wrap(style, batch["calls"][1]["call"])
    with pytest.raises(ValueError, match="turn 2 refused"):
        capture(style, first, {**second, **change})


@pytest.mark.parametrize(
    ("style", "change"),
    [
        ("responses", {"async": True}),
        ("responses", {"async": 0}),
        ("responses", {"namespace": "hidden"}),
        ("responses", {"caller": {"type": "program", "caller_id": "other"}}),
        ("responses", {"status": None}),
        ("messages", {"caller": {"type": "code_execution"}}),
        ("messages", {"toolset_name": "other"}),
        ("messages", {"caller": {"type": "direct", "extra": "x"}}),
    ],
)
def test_only_direct_default_proposals(style, change):
    response = wrap(style, example.fixtures(style)[1]["calls"][0]["call"])
    calls_in(style, response)[-1].update(change)
    with pytest.raises(ValueError, match="turn 1 refused"):
        capture(style, response)


def test_snapshot_inputs_before_iterator_advances():
    _, source = example.fixtures("messages")
    response = wrap("messages", source["calls"][0]["call"])

    def turns():
        yield "ticket-01", "customer-01", response
        response["content"][-1]["input"]["message"] = "private text"

    result = capture_calls("messages", workspace=WORKSPACE, turns=turns())
    assert "private" not in json.dumps(result)
    assert len(result["calls"]) == 1


def test_capture_limits_and_invalid_binding(monkeypatch):
    _, source = example.fixtures("responses")
    items = [wrap("responses", r["call"]) for r in source["calls"][:2]]
    with pytest.raises(ValueError, match="empty"):
        capture("responses")
    with pytest.raises(ValueError, match="host binding"):
        capture_calls("responses", workspace=WORKSPACE, turns=[("invalid id", "recipient", items[0])])
    with pytest.raises(ValueError, match="too many"):
        monkeypatch.setattr("rain_atlas.guard.capture.MAX_ROWS", 1)
        capture("responses", *items)
    monkeypatch.setattr("rain_atlas.review.contract.MAX_FILE", 1)
    with pytest.raises(ValueError, match="2 MiB"):
        capture("responses", items[0])
