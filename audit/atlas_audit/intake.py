"""Prepare pseudonymous action exports on a customer's trusted workstation.

Only a reviewed action map and a dedicated key may control the output. This path
has no web endpoint, service credentials, model SDK, network or database.
"""

import base64
import csv
import hmac
import io
import re
import secrets

from . import config, rules
from .engine.canonical import sha256_bytes
from .engine.review import actions, contract
from .rules import Refusal, require

PROFILE = "atlas.audit/intake/v1"
PREFIX = b"atlas.audit/intake-key/v1:"
SOURCE_MAX = 16 * 1024 * 1024
FIELDS = ("case", "action", "evidence")


def keygen(path):
    config.store_secret(path, PREFIX + secrets.token_hex(32).encode("ascii") + b"\n")
    return {"created": True}


def _secret(path):
    raw = config.secret_file(path)
    require(
        raw.startswith(PREFIX) and re.fullmatch(rb"[0-9a-f]{64}\n?", raw[len(PREFIX) :]),
        "Use a dedicated key from intake-key.",
    )
    return bytes.fromhex(raw[len(PREFIX) :].decode("ascii"))


def _alias(key, role, value):
    # Separate case and source identifiers even if they have the same input value.
    tag = hmac.digest(key, f"{PROFILE}\0{role}\0{value}".encode(), "sha256")
    return role + "-" + base64.b32encode(tag).decode().rstrip("=").lower()


def _label(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value == value.strip() and value.isprintable()


def _profile(raw):
    try:
        profile = contract.decode(raw)
    except ValueError as exc:
        raise Refusal("Use a UTF-8 JSON profile with unique fields.") from exc
    contract.fields(profile, "schema case action evidence actions", "profile")
    columns = [profile[name] for name in FIELDS]
    require(
        profile["schema"] == PROFILE and all(map(_label, columns)) and len(set(columns)) == len(columns),
        "Use an intake v1 profile with three distinct field names.",
    )
    mapping = profile["actions"]
    require(
        isinstance(mapping, dict) and 1 <= len(mapping) <= 128 and all(map(_label, mapping)),
        "Define 1 to 128 named actions in the profile.",
    )
    for code in mapping.values():
        rules.identifier(code, "public action code")
    require(len(set(mapping.values())) == len(mapping), "Use a distinct public code for each action.")
    return columns, mapping


def _extract(values, fields, index):
    require(all(k in values for k in fields), f"Record {index} is missing a configured field.")
    return tuple(values[k] for k in fields)


def _records(raw, suffix, fields):
    try:
        stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
        if suffix == ".jsonl":
            for index, line in enumerate(stream, 1):
                try:
                    row = contract.decode(line.encode("utf-8"))
                except ValueError as exc:
                    raise Refusal(f"Record {index} needs one JSON object with unique fields.") from exc
                yield _extract(row, fields, index)
        else:
            reader = csv.reader(stream, strict=True)
            headers = next(reader, [])
            require(
                3 <= len(headers) <= 256 and all(map(_label, headers)) and len(headers) == len(set(headers)),
                "Use a CSV header with 3 to 256 distinct, nonempty field names.",
            )
            require(set(fields) <= set(headers), "The CSV header does not match the configured fields.")
            positions = [headers.index(k) for k in fields]
            for index, values in enumerate(reader, 1):
                require(len(values) == len(headers), f"Check the CSV field count at record {index}.")
                yield tuple(values[n] for n in positions)
    except (UnicodeError, csv.Error) as exc:
        raise Refusal("Check the UTF-8 encoding, CSV quotes and field sizes.") from exc


def prepare(*, source, profile, key_file, kind, out=None, locate=None, against=None):
    """Validate all records before writing anything. Never log values or emit a crosswalk."""
    require(kind in ("reference", "answers"), "Choose reference or answers.")
    require((out is None) != (locate is None), "Choose either an output file or local lookup.")
    require(against is None or kind == "answers", "Only answers can be compared with a reference.")
    if locate is not None:
        require(re.fullmatch(r"case-[a-z2-7]{52}", locate), "Provide a prepared case ID.")
    suffix = source.suffix.lower()
    require(suffix in {".csv", ".jsonl"}, "Use a .csv or .jsonl source.")
    key = _secret(key_file)
    fields, mapping = _profile(contract.read(profile))
    raw = contract.read(source, SOURCE_MAX)
    result = io.StringIO(newline="")
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(actions.HEADER)
    positions = {}
    for index, (case, action, evidence) in enumerate(_records(raw, suffix, fields), 1):
        require(index <= actions.MAX_CASES, "Limit the export to 4,096 records.")
        require(_label(case), f"Record {index} requires a case ID string.")
        require(evidence == "" or _label(evidence), f"Check the evidence ID string at record {index}.")
        require(
            isinstance(action, str) and (not action or action in mapping),
            f"Check the action against the approved profile at record {index}.",
        )
        code = mapping.get(action, "")
        if kind == "reference":
            require(
                code and bool(evidence) != (code == "escalate"),
                f"Reference record {index} must cite evidence or escalate without a citation.",
            )
        require(code or not evidence, f"Missing action with a citation at record {index}.")
        alias = _alias(key, "case", case)
        require(alias not in positions, f"Duplicate case at record {index}.")
        positions[alias] = index
        writer.writerow([alias, code, _alias(key, "src", evidence) if evidence else ""])
    require(positions, "Supply at least one data record.")
    prepared = result.getvalue().encode("ascii")
    # Use exactly the same parser and comparison as the team installation.
    actions._parse(prepared, key=kind == "reference")
    summary = {"kind": kind, "records": len(positions), "sha256": sha256_bytes(prepared)}
    if against is not None:
        reference = contract.read(against, contract.MAX_FILE)
        summary["preview"] = rules.counts(rules.compare(reference, prepared))
    if locate is not None:
        require(locate in positions, "No match. Check the source export and intake key.")
        summary["source_record"] = positions[locate]
    else:
        config.store_secret(out, prepared)
    return summary
