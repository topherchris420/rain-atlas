"""Incremental evidence retention outside the server's trust boundary.

Each directory is a complete, independently verifiable segment. Consumers must
retain the previous checkpoint separately and never advance on a partial read.
"""

import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from . import client, config, proofs, rules
from .engine.canonical import canonical_bytes
from .engine.review import contract
from .proofs import check

CHECKPOINT = "checkpoint.json"
EVENTS = "events.jsonl"


def _checkpoint(value, trusted, workspace):
    body = proofs.unseal(value, trusted, proofs.CHECKPOINT)
    contract.fields(body, "schema workspace nonce at sequence head last_event", "checkpoint")
    check(body["workspace"] == workspace)
    check(type(body["sequence"]) is int and 0 < body["sequence"] < 2**53)
    rules.digest(body["head"])
    check(body["at"] >= body["last_event"])
    return body


def _read(path, trusted, workspace):
    if path is None:
        return {"sequence": 0, "head": proofs.BEGIN, "last_event": ""}
    return _checkpoint(contract.decode(contract.read(path, 16384)), trusted, workspace)


def _summary(workspace, start, end):
    return {
        "workspace": workspace,
        "after": start["sequence"],
        "through": end["sequence"],
        "events": end["sequence"] - start["sequence"],
        "head": end["head"],
        "checked_at": end["at"],
    }


def _update(cursor, receipt, trusted, workspace):
    n = cursor["sequence"] + 1
    head, last = proofs.verify_next(receipt, trusted, workspace, n, cursor["head"], cursor["last_event"])
    return {"sequence": n, "head": head, "last_event": last}


def _matches(cursor, end):
    return all(cursor[key] == end[key] for key in ("head", "sequence", "last_event"))


def verify(path, trusted, *, workspace, since=None):
    workspace = client._uuid(workspace)
    check(path.is_dir() and not path.is_symlink())
    check({p.name for p in path.iterdir()} == {CHECKPOINT, EVENTS})
    start = cursor = _read(since, trusted, workspace)
    end = _read(path / CHECKPOINT, trusted, workspace)
    file = path / EVENTS
    check(file.is_file() and not file.is_symlink())
    check(start["sequence"] <= end["sequence"])
    with file.open("rb") as stream:
        while raw := stream.readline(contract.MAX_JSON + 1):
            check(cursor["sequence"] < end["sequence"] and len(raw) <= contract.MAX_JSON)
            receipt = contract.decode(raw)
            check(raw == canonical_bytes(receipt) + b"\n")
            cursor = _update(cursor, receipt, trusted, workspace)
    check(_matches(cursor, end))
    return _summary(workspace, start, end)


def pull(service, destination, *, workspace, since=None):
    """Capture one consistent prefix, even when new events arrive during a download."""
    workspace = client._uuid(workspace)
    trusted = service.trusted
    start = cursor = _read(since, trusted, workspace)
    rules.require(
        not destination.exists() and not destination.is_symlink(), "Choose a new archive directory."
    )
    end = None
    # A failed or interrupted transfer leaves no consumable segment at the requested path.
    with TemporaryDirectory(prefix=".atlas-", dir=destination.parent) as tmp:
        stage = Path(tmp) / "segment"
        stage.mkdir(mode=0o700)
        with (stage / EVENTS).open("xb") as stream:
            while True:
                nonce = "a" + secrets.token_hex(24)
                page = service._post(
                    "history",
                    {
                        "workspace": workspace,
                        "nonce": nonce,
                        "after": cursor["sequence"],
                        "previous": cursor["head"],
                        "through": end["sequence"] if end else 0,
                    },
                )
                contract.fields(page, "events checkpoint", "archive page")
                statement = _checkpoint(page["checkpoint"], trusted, workspace)
                client._fresh(statement, nonce)
                if end:
                    check(_matches(statement, end))
                end = statement
                remaining = end["sequence"] - cursor["sequence"]
                batch = page["events"]
                check(isinstance(batch, list) and len(batch) == min(remaining, proofs.PAGE_SIZE))
                for receipt in batch:
                    cursor = _update(cursor, receipt, trusted, workspace)
                    line = canonical_bytes(receipt) + b"\n"
                    check(len(line) <= contract.MAX_JSON)
                    stream.write(line)
                if cursor["sequence"] == end["sequence"]:
                    check(_matches(cursor, end))
                    stream.flush()
                    os.fsync(stream.fileno())
                    config.store_secret(stage / CHECKPOINT, canonical_bytes(page["checkpoint"]) + b"\n")
                    break
        stage.rename(destination)
    return _summary(workspace, start, end)
