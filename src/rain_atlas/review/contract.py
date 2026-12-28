"""Closed v1 input contracts shared by the CLI, evaluator and ledger replay."""

from __future__ import annotations

import json
import math
import os
import re
import stat
from pathlib import Path
from typing import Any

from ..canonical import canonical_bytes, sha256_bytes

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PRODUCER = re.compile(r"[a-z][a-z0-9._-]{0,47}/v[1-9][0-9]{0,3}")
METRIC = re.compile(r"[a-z][a-z0-9_]{0,47}")
MAX_PRODUCERS = 16
MAX_FILE = 2 * 1024 * 1024
MAX_JSON = 128 * 1024


def read(path: Path, limit: int = MAX_JSON) -> bytes:
    """Read one bounded, stable regular file in an operator-controlled directory."""
    try:
        before = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"expected a regular file at {path}") from exc
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"expected a regular file at {path}")
    if not 0 < before.st_size <= limit:
        raise ValueError(f"{path.name} must contain 1 to {limit} bytes")
    flags = (
        os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )

    def check(current: os.stat_result) -> None:
        if not (
            stat.S_ISREG(current.st_mode)
            and os.path.samestat(before, current)
            and current.st_size == before.st_size
            and current.st_mtime_ns == before.st_mtime_ns
        ):
            raise ValueError(f"{path.name} changed during review")

    with os.fdopen(os.open(path, flags), "rb") as stream:
        check(os.fstat(stream.fileno()))
        data = stream.read(limit + 1)
        check(os.fstat(stream.fileno()))
        check(path.lstat())
    if len(data) != before.st_size:
        raise ValueError(f"{path.name} changed during review")
    return data


def _pairs(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def decode(raw: bytes) -> dict:
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_pairs, parse_float=_finite, parse_constant=_finite
        )
    except (RecursionError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid or excessively nested UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def fields(value: Any, names: str, label: str) -> None:
    if not isinstance(value, dict) or set(value) != set(names.split()):
        raise ValueError(f"{label} requires exactly these fields: {names}")


def token(value: Any, pattern: re.Pattern, label: str) -> None:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid {label}")


def _count(value: Any) -> None:
    # Booleans are not counts. Keep values exactly representable by JS readers.
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError("expected a nonnegative safe integer")


def _map(value: Any, label: str, maximum: int = 64, *, empty: bool = False) -> dict:
    if not isinstance(value, dict) or len(value) > maximum or (not value and not empty):
        raise ValueError(f"{label} requires {0 if empty else 1} to {maximum} entries")
    return value


def _settings(source: dict) -> None:
    if source["origin"] not in ("synthetic", "provided"):
        raise ValueError("origin must be synthetic or provided")
    for name, value in _map(source["settings"], "settings", empty=True).items():
        token(name, METRIC, "setting name")
        if isinstance(value, str):
            if not DIGEST.fullmatch(value):
                token(value, IDENTIFIER, "setting value")
        else:
            _count(value)


def _measurements(values: Any, *, empty: bool = False) -> None:
    for name, value in _map(values, "measurements", empty=empty).items():
        token(name, METRIC, "metric name")
        if value is not None:
            _count(value)


def policy(value: dict) -> None:
    fields(value, "schema name action requirements", "policy")
    if value["schema"] != "atlas.review-policy/v1":
        raise ValueError("unsupported policy schema")
    token(value["name"], IDENTIFIER, "policy name")
    token(value["action"], IDENTIFIER, "policy action")
    requirements = _map(value["requirements"], "requirements", MAX_PRODUCERS)
    for producer, source in requirements.items():
        token(producer, PRODUCER, "producer")
        fields(source, "origin settings checks", "requirement")
        _settings(source)
        for name, rule in _map(source["checks"], "checks").items():
            token(name, METRIC, "metric name")
            fields(rule, "op limit", "check")
            if rule["op"] not in ("eq", "lte", "gte"):
                raise ValueError("check op must be eq, lte or gte")
            _count(rule["limit"])


def proposal(value: dict) -> None:
    fields(value, "schema subject action generation claims", "proposal")
    if value["schema"] != "atlas.review-proposal/v1":
        raise ValueError("unsupported proposal schema")
    token(value["subject"], IDENTIFIER, "proposal subject")
    token(value["action"], IDENTIFIER, "requested action")
    if value["generation"] not in ("scripted", "model", "human"):
        raise ValueError("unknown proposal generation")
    for producer, claims in _map(value["claims"], "claims", MAX_PRODUCERS, empty=True).items():
        token(producer, PRODUCER, "producer")
        _measurements(claims, empty=True)


def receipt(value: dict) -> None:
    fields(value, "schema subject producer origin settings metrics input_sha256 details_sha256", "receipt")
    if value["schema"] != "vers3dynamics.measurements/v1":
        raise ValueError("unsupported receipt schema")
    token(value["subject"], IDENTIFIER, "receipt subject")
    token(value["producer"], PRODUCER, "producer")
    for key in ("input_sha256", "details_sha256"):
        token(value[key], DIGEST, key)
    _settings(value)
    _measurements(value["metrics"])


def read_receipt(directory: Path) -> dict:
    """Hash exact private files locally. Only the compact receipt enters ATLAS."""
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("expected a local evidence directory")
    item = decode(read(directory / "receipt.json"))
    receipt(item)
    source = read(directory / "input.csv", MAX_FILE)
    details = read(directory / "details.json", MAX_FILE)
    if sha256_bytes(source) != item["input_sha256"] or sha256_bytes(details) != item["details_sha256"]:
        raise ValueError(f"{item['producer']} input or details digest mismatch")
    report = decode(details)
    for key in ("settings", "metrics"):
        if canonical_bytes(report.get(key)) != canonical_bytes(item[key]):
            raise ValueError(f"{item['producer']} receipt disagrees with {key} in details")
    if item["producer"] == "atlas.actions/v1":
        from .actions import recheck

        recheck(directory, source, details)
    return item
