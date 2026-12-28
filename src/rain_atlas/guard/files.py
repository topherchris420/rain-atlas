"""Private, portable support queue with deterministic replay of every output."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime, timezone
from importlib.resources import files
from pathlib import Path

from ..canonical import sha256_json
from ..review import contract
from ..review.store import pretty
from . import example
from .calls import SCHEMA as CALL_SCHEMA
from .policy import REASONS, resolve, screen


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def render(batch: dict) -> bytes:
    def asset(name: str) -> str:
        return files(__package__).joinpath(name).read_text(encoding="utf-8")

    data = {"batch": batch, "batch_pin": sha256_json(batch), "reasons": REASONS}
    raw = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).replace("<", r"\u003c")
    css = asset("queue.css")
    labels = {"responses": "Responses", "chat": "Chat", "messages": "Messages"}
    label = labels.get(batch.get("call_format", ""))
    # Insert the script last, with no subsequent substitutions on customer data.
    js = asset("queue.js").replace("/*DATA*/", raw)
    return (
        asset("queue.html")
        .replace("<!--CAPTURE-->", f"<strong>{label} format</strong> · " if label else "")
        .replace("STYLE_HASH", _hash(css))
        .replace("SCRIPT_HASH", _hash(js))
        .replace("/*CSS*/", css)
        .replace("/*JS*/", js)
        .encode()
    )


def _read(path: Path) -> dict:
    return contract.decode(contract.read(path, contract.MAX_FILE))


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _save_new(out: Path, items: dict[str, bytes]) -> None:
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, body in items.items():
        with (out / name).open("xb") as handle:
            handle.write(body)


def _summary(batch: dict) -> dict:
    held = sum(i["status"] == "BLOCKED" for i in batch["items"])
    return {
        "batch_pin": sha256_json(batch),
        "blocked": held,
        "in_review": len(batch["items"]) - held,
        **({"call_format": batch["call_format"]} if "call_format" in batch else {}),
        "basis": batch["basis"],
        "as_of": batch["as_of"],
    }


def create(
    out: Path,
    *,
    context: Path | None = None,
    requests: Path | None = None,
    calls: Path | None = None,
    demo: bool = False,
    style: str | None = None,
) -> dict:
    if demo:
        if context is not None or requests is not None or calls is not None:
            raise ValueError("demo does not accept outside data")
        ctx, req = example.fixtures(style)
        raw_ctx, raw_req = pretty(ctx), pretty(req)
        day = example.DAY
    else:
        if style is not None or context is None or (requests is None) == (calls is None):
            raise ValueError("supply the trusted context and exactly one input batch")
        path = calls if calls is not None else requests
        assert path is not None
        raw_ctx = contract.read(context, contract.MAX_FILE)
        raw_req = contract.read(path, contract.MAX_FILE)
        ctx, req = contract.decode(raw_ctx), contract.decode(raw_req)
        if (calls is not None) != (req.get("schema") == CALL_SCHEMA):
            raise ValueError("use --calls for a host call capture and --requests for agent requests")
        day = _today()
    batch = screen(ctx, req, day=day, synthetic=demo)
    _save_new(
        out,
        {
            "context.json": raw_ctx,
            ("calls.json" if "call_format" in batch else "requests.json"): raw_req,
            "screen.json": pretty(batch),
            "queue.html": render(batch),
        },
    )
    return _summary(batch)


def _recheck(root: Path, pin: str) -> tuple[dict, dict, dict]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("expected private queue directory")
    saved = contract.read(root / "screen.json", 16 * contract.MAX_FILE)
    receipt = contract.decode(saved)
    capture = "call_format" in receipt
    extra = root / ("requests.json" if capture else "calls.json")
    if extra.is_symlink() or extra.exists():
        raise ValueError("unexpected second input batch in queue")
    ctx = _read(root / "context.json")
    req = _read(root / ("calls.json" if capture else "requests.json"))
    demo = receipt.get("basis") == "synthetic"
    if demo and (ctx, req) != example.fixtures(receipt.get("call_format")):
        raise ValueError("different demonstration data")
    if not isinstance(ctx.get("as_of"), str):
        raise ValueError("missing review date")
    day = date.fromisoformat(ctx["as_of"])
    batch = screen(ctx, req, day=day, synthetic=demo)
    if saved != pretty(batch) or sha256_json(batch) != pin:
        raise ValueError("recorded batch or trusted pin disagrees with replay")
    if contract.read(root / "queue.html", 16 * contract.MAX_FILE) != render(batch):
        raise ValueError("operator page disagrees with replay")
    return batch, ctx, req


def _result_summary(result: dict) -> dict:
    return {"result_pin": sha256_json(result), "basis": result["basis"], "counts": result["counts"]}


def _current(root: Path, batch: dict, req: dict, pin: str, context: Path, raw: bytes) -> dict:
    """Resolve the exact bytes supplied by the reviewer against the operator's fresh facts."""
    demo = batch["basis"] == "synthetic"
    if not demo and (root / "context.json").samefile(context):
        raise ValueError("supply a fresh trusted snapshot outside the saved queue")
    current = _read(context)
    return resolve(
        current, req, contract.decode(raw), pin=pin, day=example.DAY if demo else _today(), synthetic=demo
    )


def finish(root: Path, *, pin: str, context: Path, choices: Path, out: Path) -> dict:
    batch, _, req = _recheck(root, pin)
    raw = contract.read(choices, contract.MAX_FILE)
    result = _current(root, batch, req, pin, context, raw)
    _save_new(out, {"choices.json": raw, "drafts.json": pretty(result)})
    return _result_summary(result)


def verify(root: Path, *, pin: str, result: Path | None = None, result_pin: str | None = None) -> dict:
    batch, ctx, req = _recheck(root, pin)
    info = {"integrity": "verified", **_summary(batch)}
    if (result is None) != (result_pin is None):
        raise ValueError("verify a result with both --result and --result-pin")
    if result is not None:
        if result.is_symlink() or not result.is_dir():
            raise ValueError("expected private result directory")
        draft = resolve(
            ctx,
            req,
            _read(result / "choices.json"),
            day=date.fromisoformat(batch["as_of"]),
            pin=pin,
            synthetic=batch["basis"] == "synthetic",
        )
        if sha256_json(draft) != result_pin or contract.read(
            result / "drafts.json", 16 * contract.MAX_FILE
        ) != pretty(draft):
            raise ValueError("result or pin disagrees with replay")
        info.update(_result_summary(draft))
    return info
