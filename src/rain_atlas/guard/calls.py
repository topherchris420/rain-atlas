"""Project completed tool calls into support requests without invoking anything.

The application binds each call to a workspace, a ticket and a recipient.
The model controls two short identifiers, never the envelope or the destination.
These are data formats only. No provider clients, credentials or networking.
"""

from __future__ import annotations

import re

from ..review import contract

SCHEMA = "atlas.support-calls/v1"
ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
FORMATS = ("responses", "chat", "messages")
NAME = "propose_support_update"
DESCRIPTION = (
    "Propose a support draft for the current ticket. Use only the supplied evidence and template IDs. "
    "A person must review each eligible draft. This tool never sends anything."
)


def tool_definition(style: str) -> dict:
    """Return a fresh function definition to register in an application's tools array."""
    if style not in FORMATS:
        raise ValueError("expected a responses, chat or messages tool format")
    parameters = {
        "type": "object",
        "properties": {
            "evidence_id": {"type": "string", "description": "ID of the supporting source."},
            "template_id": {"type": "string", "description": "Template ID authorized by this source."},
        },
        "required": ["evidence_id", "template_id"],
        "additionalProperties": False,
    }
    base = {"name": NAME, "description": DESCRIPTION}
    if style == "messages":
        return {**base, "input_schema": parameters}
    definition = {**base, "strict": True, "parameters": parameters}
    if style == "chat":
        return {"type": "function", "function": definition}
    return {"type": "function", **definition}


def _arguments(raw: str) -> dict:
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError("expected a complete argument string up to 4096 characters")
    return contract.decode(raw.encode("utf-8"))


def parse_call(call: dict, style: str) -> tuple[str, dict]:
    if not isinstance(call, dict):
        raise ValueError("expected a completed function call")
    if style == "responses":
        allowed = "type call_id name arguments"
        for key in ("id", "status"):
            if key in call:
                allowed += " " + key
        contract.fields(call, allowed, "Responses function call")
        if call["type"] != "function_call" or call.get("status", "completed") != "completed":
            raise ValueError("expected a completed function_call")
        if "id" in call:
            contract.token(call["id"], ITEM_ID, "response item ID")
        identity, name, args = call["call_id"], call["name"], _arguments(call["arguments"])
    elif style == "chat":
        contract.fields(call, "type id function", "Chat tool call")
        fn = call["function"]
        contract.fields(fn, "name arguments", "Chat function")
        if call["type"] != "function":
            raise ValueError("expected a function")
        identity, name, args = call["id"], fn["name"], _arguments(fn["arguments"])
    else:
        contract.fields(call, "type id name input", "Messages tool block")
        if call["type"] != "tool_use":
            raise ValueError("expected a tool_use block")
        identity, name, args = call["id"], call["name"], call["input"]
    if name != NAME:
        raise ValueError("unexpected tool name")
    contract.token(identity, contract.IDENTIFIER, "call ID")
    contract.fields(args, "evidence_id template_id", "tool arguments")
    for value in args.values():
        contract.token(value, contract.IDENTIFIER, "tool argument ID")
    return identity, args


def project(batch: dict, *, limit: int) -> list[dict]:
    """Decode all rows or refuse the batch. Do not silently skip another tool."""
    contract.fields(batch, "schema format workspace calls", "host call capture")
    if batch["schema"] != SCHEMA or batch["format"] not in FORMATS:
        raise ValueError("expected a v1 capture of responses, chat or messages calls")
    contract.token(batch["workspace"], contract.IDENTIFIER, "workspace")
    rows = batch["calls"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError(f"call capture requires 1 to {limit} rows")
    result = []
    for index, bound in enumerate(rows, 1):
        try:
            contract.fields(bound, "case_id recipient_id call", "host binding")
            for field in ("case_id", "recipient_id"):
                contract.token(bound[field], contract.IDENTIFIER, "host " + field)
            identity, arguments = parse_call(bound["call"], batch["format"])
        except ValueError as exc:
            raise ValueError(f"call {index} refused. {exc}") from exc
        result.append(
            {
                "request_id": identity,
                "workspace": batch["workspace"],
                "case_id": bound["case_id"],
                "recipient_id": bound["recipient_id"],
                "action": "send_update",
                "template_id": arguments["template_id"],
                "evidence_id": arguments["evidence_id"],
            }
        )
    return result
