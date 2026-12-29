"""Optional offline interoperability check. Only fictional, in-memory SDK models.

With the two Python SDKs installed, run python scripts/check_support_sdks.py.
No accounts, clients, credentials or response files are used.
"""

from __future__ import annotations

import json

import anthropic
import openai
from anthropic.types import Message
from anthropic.types.tool_param import ToolParam
from openai.types.chat import ChatCompletion
from openai.types.chat.chat_completion_function_tool_param import ChatCompletionFunctionToolParam
from openai.types.responses import Response
from openai.types.responses.function_tool_param import FunctionToolParam
from pydantic import TypeAdapter


def response(style: str, original: dict) -> dict:
    """Build a complete provider object and return its public JSON representation."""
    note = "fictional-private-text"
    if style == "responses":
        obj = Response.model_validate(
            {
                "object": "response",
                "status": "completed",
                "id": "resp_demo",
                "model": "fixture",
                "created_at": 1,
                "parallel_tool_calls": False,
                "tool_choice": "auto",
                "tools": [],
                "instructions": note,
                "output": [{**original, "caller": {"type": "direct"}, "async": False, "namespace": None}],
            }
        )
    elif style == "chat":
        obj = ChatCompletion.model_validate(
            {
                "object": "chat.completion",
                "id": "chatcmpl_demo",
                "model": "fixture",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {"role": "assistant", "content": note, "tool_calls": [original]},
                    }
                ],
            }
        )
    else:
        obj = Message.model_validate(
            {
                "type": "message",
                "role": "assistant",
                "id": "msg_demo",
                "model": "fixture",
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 1, "output_tokens": 1},
                "content": [{"type": "text", "text": note}, {**original, "caller": {"type": "direct"}}],
            }
        )
    return obj.model_dump(mode="json", by_alias=True)


def main() -> None:
    from rain_atlas.guard import capture_calls, example, screen, tool_definition

    for style, spec in (
        ("responses", FunctionToolParam),
        ("chat", ChatCompletionFunctionToolParam),
        ("messages", ToolParam),
    ):
        tool = tool_definition(style)
        validated = TypeAdapter(spec).validate_python(tool, strict=True)
        if validated != tool:
            raise ValueError(f"Unexpected {style} definition")
        context, expected = example.fixtures(style)
        turns = [
            (row["case_id"], row["recipient_id"], response(style, row["call"])) for row in expected["calls"]
        ]
        batch = capture_calls(style, workspace=context["workspace"], turns=turns)
        if batch != expected or "fictional-private-text" in json.dumps(batch):
            raise ValueError(f"Unexpected {style} capture")
        result = screen(context, batch, day=example.DAY, synthetic=True)
        eligible = sum(i["status"] == "IN_REVIEW" for i in result["items"])
        if eligible != 3 or len(result["items"]) != 8:
            raise ValueError(f"Unexpected {style} result")
        print(f"OK   {style} recovered eight calls, three eligible and five blocked.")
    print(f"Offline fixtures only. openai {openai.__version__}, anthropic {anthropic.__version__}.")


if __name__ == "__main__":
    main()
