"""Capture direct tool proposals from completed responses in host memory.

The host supplies authenticated ticket bindings. No SDK import, raw-response
storage, tool invocation, or fallback from an incomplete response.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from ..canonical import canonical_bytes
from ..review import contract
from . import calls
from .policy import MAX_ROWS


def _direct(item: dict, scope: str) -> dict:
    """Only the default tool scope, with no programmatic or asynchronous caller."""
    call = item.copy()
    actor = call.pop("caller", None)
    if actor is not None and actor != {"type": "direct"}:
        raise ValueError("expected a direct model proposal")
    if call.pop(scope, None) is not None:
        raise ValueError("expected an unscoped tool")
    return call


def _parts(value: object) -> Iterator[dict]:
    if not isinstance(value, list) or not value:
        raise ValueError("expected a nonempty list of output items")
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("expected an output object")
        yield item


def _items(style: str, response: dict) -> Iterator[dict]:
    if not isinstance(response, dict):
        raise ValueError("pass a completed JSON response object")
    if style == "responses":
        if (
            response.get("object") != "response"
            or response.get("status") != "completed"
            or response.get("error") is not None
            or response.get("incomplete_details") is not None
        ):
            raise ValueError("expected a completed Responses turn")
        for item in _parts(response.get("output")):
            if item.get("type") == "reasoning":
                continue
            if item.get("type") != "function_call" or item.get("status") != "completed":
                raise ValueError("expected completed function items only")
            call = _direct(item, "namespace")
            asynchronous = call.pop("async", None)
            if asynchronous is not None and asynchronous is not False:
                raise ValueError("asynchronous calls are unsupported")
            if call.get("id") is None:
                call.pop("id", None)
            yield call
    elif style == "chat":
        options = response.get("choices")
        if response.get("object") != "chat.completion" or not isinstance(options, list) or len(options) != 1:
            raise ValueError("expected a single Chat Completions choice")
        option = options[0]
        if not isinstance(option, dict) or option.get("finish_reason") != "tool_calls":
            raise ValueError("expected a finished tool_calls turn")
        message = option.get("message")
        if (
            not isinstance(message, dict)
            or message.get("role") != "assistant"
            or message.get("refusal") is not None
            or message.get("function_call") is not None
        ):
            raise ValueError("expected an unambiguous assistant tool proposal")
        yield from _parts(message.get("tool_calls"))
    else:
        if (
            response.get("type") != "message"
            or response.get("role") != "assistant"
            or response.get("stop_reason") != "tool_use"
            or response.get("stop_details") is not None
        ):
            raise ValueError("expected a completed Messages tool-use turn")
        for item in _parts(response.get("content")):
            if item.get("type") in ("text", "thinking", "redacted_thinking"):
                continue
            if item.get("type") != "tool_use":
                raise ValueError("expected only direct tool_use blocks")
            yield _direct(item, "toolset_name")


def capture_calls(style: str, *, workspace: str, turns: Iterable[tuple[str, str, dict]]) -> dict:
    """Reduce (case_id, recipient_id, completed response) tuples to a v1 capture.

    Supply decoded JSON or SDK model_dump(mode="json", by_alias=True) in memory.
    Every supplied turn must propose at least one direct call. Unrelated tools,
    unsupported output items and ambiguous turns refuse the whole capture.
    """
    if style not in calls.FORMATS:
        raise ValueError("expected a responses, chat or messages tool format")
    contract.token(workspace, contract.IDENTIFIER, "workspace")
    rows: list[dict] = []
    seen: set[str] = set()
    for index, turn in enumerate(turns, 1):
        if not isinstance(turn, (tuple, list)) or len(turn) != 3:
            raise ValueError("expected a ticket, recipient and completed turn")
        case, recipient, response = turn
        for item in (case, recipient):
            contract.token(item, contract.IDENTIFIER, "host binding")
        start = len(rows)
        try:
            for call in _items(style, response):
                if len(rows) >= MAX_ROWS:
                    raise ValueError("too many calls in one capture")
                identity, _ = calls.parse_call(call, style)
                if identity in seen:
                    raise ValueError("duplicate call ID")
                seen.add(identity)
                # A host iterator can reuse nested objects on its next turn.
                saved = contract.decode(canonical_bytes(call))
                rows.append({"case_id": case, "recipient_id": recipient, "call": saved})
            if len(rows) == start:
                raise ValueError("expected at least one tool proposal")
        except ValueError as exc:
            raise ValueError(f"turn {index} refused. {exc}") from exc
    if not rows:
        raise ValueError("empty call capture")
    batch = {"schema": calls.SCHEMA, "format": style, "workspace": workspace, "calls": rows}
    if len(canonical_bytes(batch)) > contract.MAX_FILE:
        raise ValueError("call capture exceeds 2 MiB")
    return batch
