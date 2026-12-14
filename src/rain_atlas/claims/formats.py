"""Readers for the claim formats used across the Vers3Dynamics repositories.

Each reader takes a repository at a pinned commit and returns one result per
claim. A result never says more than ATLAS actually checked: a number ATLAS
recomputed is ``RECOMPUTED``; a sentence whose cited records ATLAS hashed, but
whose number came from code ATLAS did not run, is ``ANCHORED``.
"""

from __future__ import annotations

import hashlib
import json
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .sources import PinnedRepo

RECOMPUTED = "RECOMPUTED"
ANCHORED = "ANCHORED"
DRIFTED = "DRIFTED"
BROKEN = "BROKEN"
UNCHECKABLE = "UNCHECKABLE"

OPS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}
MINUS = "−"


class FormatError(ValueError):
    """A claims file could not be read at all."""


@dataclass(frozen=True)
class ClaimResult:
    id: str
    verdict: str
    claim: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        out = {"id": self.id, "verdict": self.verdict, "claim": self.claim}
        if self.detail:
            out["detail"] = self.detail
        return out


def normalise(text: str) -> str:
    """Collapse every run of whitespace to one space, as Markdown readers see it."""

    return re.sub(r"\s+", " ", text).strip()


def resolve(doc: Any, pointer: str) -> Any:
    """RFC 6901 JSON pointer."""

    if pointer == "":
        return doc
    if not pointer.startswith("/"):
        raise ValueError(f"JSON pointers start with '/': {pointer!r}")
    node = doc
    for raw in pointer.split("/")[1:]:
        key = raw.replace("~1", "/").replace("~0", "~")
        node = node[int(key)] if isinstance(node, list) else node[key]
    return node


def _json(repo: PinnedRepo, path: str) -> Any:
    data = repo.read(path)
    if data is None:
        raise FileNotFoundError(f"{path} is not in the pinned commit")
    return json.loads(data.decode("utf-8"))


def _text(repo: PinnedRepo, path: str) -> str:
    data = repo.read(path)
    if data is None:
        raise FileNotFoundError(f"{path} is not in the pinned commit")
    return data.decode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# TRIAD: docs/claims-ledger.json ("triad-claims-ledger-1")
# --------------------------------------------------------------------------


def triad_display(value: Any, claim: dict[str, Any]) -> str:
    """Format a value exactly as TRIAD's README prints it.

    An independent port of ``display`` in TRIAD's ``scripts/check-claims.py``,
    so that a bug in one implementation shows up as a disagreement.
    """

    if "expect" in claim:
        if value != claim["expect"]:
            raise ValueError(f"artifact holds {value!r}, ledger expects {claim['expect']!r}")
        return str(claim["display"])
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"non-numeric value {value!r} needs an 'expect' field")
    transform = claim.get("transform")
    if transform == "percent":
        value = value * 100
    elif transform == "complement_percent":
        value = (1 - value) * 100
    elif transform is not None:
        raise ValueError(f"unknown transform {transform!r}")
    decimals = claim.get("decimals")
    if decimals is None:
        if value != int(value):
            raise ValueError(f"{value!r} is not an integer; declare decimals")
        value = int(value)
    sep = "," if claim.get("thousands") else ""
    text = f"{abs(value):{sep}}" if decimals is None else f"{abs(value):{sep}.{decimals}f}"
    if claim.get("signed"):
        text = ("+" if round(value, decimals or 0) >= 0 else MINUS) + text
    elif value < 0:
        text = MINUS + text
    return text + str(claim.get("suffix", ""))


def check_triad(repo: PinnedRepo, path: str) -> list[ClaimResult]:
    try:
        ledger = _json(repo, path)
        readme = _text(repo, "README.md")
    except (OSError, ValueError) as exc:
        raise FormatError(str(exc)) from None
    if ledger.get("schema_version") != "triad-claims-ledger-1":
        raise FormatError(f"unknown TRIAD ledger schema {ledger.get('schema_version')!r}")
    cache: dict[str, Any] = {}
    results = []
    for cid, claim in ledger["claims"].items():
        text = str(claim.get("quote", claim.get("display", "")))
        artifact = claim.get("artifact", "")
        try:
            if artifact not in cache:
                cache[artifact] = _json(repo, artifact)
            doc = cache[artifact]
        except (OSError, ValueError) as exc:
            results.append(ClaimResult(cid, BROKEN, text, f"cannot read {artifact}: {exc}"))
            continue
        try:
            if "count_where" in claim:
                conds = [(field, OPS[op], value) for field, op, value in claim["count_where"]]
                value = sum(all(op(rec[field], v) for field, op, v in conds) for rec in doc)
            else:
                value = resolve(doc, claim["pointer"])
            shown = triad_display(value, claim)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            results.append(ClaimResult(cid, DRIFTED, text, f"{artifact}: {exc}"))
            continue
        problems = []
        if shown != claim["display"]:
            problems.append(f"{artifact} gives {shown!r}; the ledger displays {claim['display']!r}")
        quote = claim.get("quote")
        if quote is not None:
            if claim["display"] not in quote:
                problems.append(f"the quote does not contain {claim['display']!r}")
            if quote not in readme:
                problems.append("README.md no longer contains the quoted sentence")
        if problems:
            results.append(ClaimResult(cid, DRIFTED, text, "; ".join(problems)))
        else:
            results.append(ClaimResult(cid, RECOMPUTED, text, f"{shown} from {artifact}"))
    return results


# --------------------------------------------------------------------------
# lop-nur-twin: docs/claims/bindings.json ("claim-bindings/v1")
# --------------------------------------------------------------------------


def evidence_digest(paths: list[str], records: dict[str, str]) -> str:
    lines = "".join(f"{p} {records[p]}\n" for p in sorted(paths))
    return _sha256(lines.encode("utf-8"))


def check_bindings(repo: PinnedRepo, path: str) -> list[ClaimResult]:
    try:
        index = _json(repo, path)
    except (OSError, ValueError) as exc:
        raise FormatError(str(exc)) from None
    if index.get("schema") != "claim-bindings/v1":
        raise FormatError(f"unknown bindings schema {index.get('schema')!r}")
    recorded: dict[str, str] = index.get("records", {})
    documents: dict[str, str | None] = {}
    hashed: dict[str, str | None] = {}
    results = []
    for binding in index["bindings"]:
        bid = str(binding["id"])
        statement = normalise(str(binding["statement"]))
        document = str(binding["document"])
        if document not in documents:
            raw = repo.read(document)
            documents[document] = None if raw is None else normalise(raw.decode("utf-8"))
        prose = documents[document]
        if prose is None:
            results.append(ClaimResult(bid, BROKEN, statement, f"{document} is not in the pinned commit"))
            continue
        problems = []
        if statement not in prose:
            problems.append(f"{document} no longer contains the bound sentence")
        missing = [part for part in binding.get("computed", []) if str(part) not in statement]
        if missing:
            problems.append(f"computed values {missing} are not in the sentence")
        if problems:
            results.append(ClaimResult(bid, DRIFTED, statement, "; ".join(problems)))
            continue
        cited = list(binding.get("records", []))
        if not cited:
            model = binding.get("model")
            why = f"computed from {model}, which ATLAS does not run" if model else "no archived record cited"
            results.append(ClaimResult(bid, UNCHECKABLE, statement, why))
            continue
        broken = []
        for record in cited:
            if record not in hashed:
                blob = repo.read(record)
                hashed[record] = None if blob is None else _sha256(blob)
            if record not in recorded:
                broken.append(f"{record} has no recorded hash")
            elif hashed[record] is None:
                broken.append(f"{record} is missing")
            elif hashed[record] != recorded[record]:
                broken.append(f"{record} no longer matches its recorded hash")
        if broken:
            results.append(ClaimResult(bid, BROKEN, statement, "; ".join(broken)))
            continue
        if evidence_digest(cited, recorded) != binding.get("evidence_sha256"):
            results.append(ClaimResult(bid, BROKEN, statement, "evidence digest does not match its records"))
            continue
        noun = "record" if len(cited) == 1 else "records"
        results.append(ClaimResult(bid, ANCHORED, statement, f"{len(cited)} {noun} verified"))
    return results


# --------------------------------------------------------------------------
# ATLAS's own format: "vers3dynamics-claims-1"
# --------------------------------------------------------------------------


def _manifest(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            digest, name = line.split(maxsplit=1)
            out[name.strip()] = digest
    return out


def _load_record(repo: PinnedRepo, spec: dict[str, Any]) -> Any:
    """Load one record, verifying it against the repository's own hash manifest if one is named."""

    artifact = str(spec["artifact"])
    blob = repo.read(artifact)
    if blob is None:
        raise FileNotFoundError(f"{artifact} is not in the pinned commit")
    select = spec.get("select")
    if select is None:
        raw, record = blob, json.loads(blob.decode("utf-8"))
    else:
        matches = []
        for line in blob.splitlines():
            if line.strip():
                parsed = json.loads(line.decode("utf-8"))
                if all(parsed.get(k) == v for k, v in select.items()):
                    matches.append((line, parsed))
        if len(matches) != 1:
            raise LookupError(f"{len(matches)} lines of {artifact} match {select}")
        raw, record = matches[0]
    manifest = spec.get("manifest")
    if manifest is not None:
        listed = _manifest(_text(repo, str(manifest["path"])))
        entry = str(manifest["entry"])
        if entry not in listed:
            raise LookupError(f"{manifest['path']} has no entry {entry!r}")
        if listed[entry] != _sha256(raw):
            raise LookupError(f"{entry} no longer matches its hash in {manifest['path']}")
    return record


def _items(node: Any) -> list[Any]:
    if isinstance(node, dict):
        return list(node.values())
    if isinstance(node, list):
        return node
    raise TypeError(f"expected a list or an object, got {type(node).__name__}")


def _evaluate(spec: dict[str, Any], records: dict[str, Any]) -> Any:
    doc = records[spec["record"]]
    if "pointer" in spec:
        value = resolve(doc, spec["pointer"])
    elif "count" in spec:
        conds = [(field, OPS[op], v) for field, op, v in spec.get("where", [])]
        value = sum(
            all(rec.get(field) is not None and op(rec[field], v) for field, op, v in conds)
            for rec in _items(resolve(doc, spec["count"]))
        )
    elif "size" in spec:
        value = len(_items(resolve(doc, spec["size"])))
    elif "unique" in spec:
        seen = {json.dumps(rec[spec["field"]]) for rec in _items(resolve(doc, spec["unique"]))}
        if len(seen) != 1:
            raise ValueError(f"expected one distinct {spec['field']!r}, found {len(seen)}")
        value = json.loads(seen.pop())
    else:
        raise ValueError(f"value has no pointer, count, size or unique: {spec}")
    if "map" in spec:
        key = json.dumps(value)
        if key not in spec["map"]:
            raise ValueError(f"{key} has no display in {spec['map']}")
        value = spec["map"][key]
    return value


def check_atlas_claims(repo: PinnedRepo, claims: dict[str, Any]) -> list[ClaimResult]:
    if claims.get("schema") != "vers3dynamics-claims-1":
        raise FormatError(f"unknown claims schema {claims.get('schema')!r}")
    records: dict[str, Any] = {}
    record_errors: dict[str, str] = {}
    for name, spec in claims.get("records", {}).items():
        try:
            records[name] = _load_record(repo, spec)
        except (OSError, ValueError, LookupError, KeyError) as exc:
            record_errors[name] = str(exc)
    documents: dict[str, str | None] = {}
    results = []
    for claim in claims["claims"]:
        cid, template = str(claim["id"]), str(claim["text"])
        needed = {spec["record"] for spec in claim["values"].values()}
        needed |= {spec["record"] for _, spec in claim.get("agree", [])}
        failed = sorted(name for name in needed if name in record_errors)
        if failed:
            detail = "; ".join(record_errors[name] for name in failed)
            results.append(ClaimResult(cid, BROKEN, template, detail))
            continue
        try:
            values = {name: _evaluate(spec, records) for name, spec in claim["values"].items()}
            stored = [(name, _evaluate(spec, records)) for name, spec in claim.get("agree", [])]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            results.append(ClaimResult(cid, DRIFTED, template, f"cannot recompute: {exc}"))
            continue
        text = normalise(template.format_map(values))
        document = str(claim["document"])
        if document not in documents:
            raw = repo.read(document)
            documents[document] = None if raw is None else normalise(raw.decode("utf-8"))
        problems = [
            f"recomputed {name} = {values[name]!r}, but the record stores {other!r}"
            for name, other in stored
            if values[name] != other
        ]
        if documents[document] is None:
            results.append(ClaimResult(cid, BROKEN, text, f"{document} is not in the pinned commit"))
            continue
        if text not in str(documents[document]):
            problems.append(f"{document} does not say this")
        if problems:
            results.append(ClaimResult(cid, DRIFTED, text, "; ".join(problems)))
        else:
            checked = "; agrees with the totals the record stores" if stored else ""
            results.append(
                ClaimResult(cid, RECOMPUTED, text, f"recomputed from the archived record{checked}")
            )
    return results
