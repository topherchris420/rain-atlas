"""Optional offline register for reviewer-signed support choices.

The operator provisions the directory and the OpenSSH public reviewer list.
A batch is consumed in the same SQLite transaction as its draft IDs. The
register never reads a signing key or connects to a delivery system.
"""

from __future__ import annotations

import base64
import os
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

from ..canonical import sha256_bytes, sha256_json
from ..review import contract
from ..review.store import pretty
from . import files
from .policy import resolve

NAMESPACE = "rain-atlas-support-v1"
DATABASE = "register.sqlite3"
ROSTER = "allowed_signers"
LIMIT = 16384


def _roster(data: bytes) -> dict[str, bytes]:
    """One principal per Ed25519 key. No aliases, pattern matching or CA entries."""
    reviewers: dict[str, bytes] = {}
    keys: set[bytes] = set()
    for line in data.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 3 or fields[1] != "ssh-ed25519":
            raise ValueError("expected reviewer-id ssh-ed25519 PUBLIC_KEY on each line")
        reviewer = fields[0]
        contract.token(reviewer, contract.IDENTIFIER, "reviewer ID")
        key = base64.b64decode(fields[2], validate=True)
        # Check the two SSH strings (algorithm and 32-byte public value)
        # at enrollment. OpenSSH performs all signature verification.
        if len(key) != 51 or not key.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
            raise ValueError("expected an OpenSSH Ed25519 public key")
        if reviewer in reviewers or key in keys:
            raise ValueError("require one distinct public key per reviewer")
        keys.add(key)
        reviewers[reviewer] = key
    if not reviewers:
        raise ValueError("empty reviewer list")
    return reviewers


def _authenticate(store: Path, reviewer: str, raw: bytes, signature: bytes) -> str:
    contract.token(reviewer, contract.IDENTIFIER, "reviewer ID")
    key = _roster(contract.read(store / ROSTER)).get(reviewer)
    if key is None:
        raise ValueError("reviewer absent from the current signer list")
    # Resolve a native binary on the operator's trusted absolute PATH only.
    search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    binary = shutil.which("ssh-keygen.exe" if os.name == "nt" else "ssh-keygen", path=search)
    if not binary or not os.path.isabs(binary):
        raise ValueError("OpenSSH ssh-keygen with -Y verify is required for signed reviews")
    with tempfile.TemporaryDirectory(prefix="atlas-review-") as temp:
        allowed = Path(temp) / ROSTER
        proof = Path(temp) / "choices.sig"
        allowed.write_bytes(reviewer.encode("ascii") + b" ssh-ed25519 " + base64.b64encode(key) + b"\n")
        proof.write_bytes(signature)
        # Verify a private copy against exactly the bytes that will be processed.
        try:
            checked = subprocess.run(
                [
                    binary,
                    "-Y",
                    "verify",
                    "-f",
                    str(allowed),
                    "-I",
                    reviewer,
                    "-n",
                    NAMESPACE,
                    "-s",
                    str(proof),
                ],
                input=raw,
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("review signature verification timed out") from exc
    if checked.returncode != 0:
        raise ValueError("OpenSSH did not verify these choices for this reviewer and namespace")
    return sha256_bytes(key)


def initialize(store: Path, signers: Path, workspace: str | None) -> dict:
    """Create exactly once. Synthetic controls use a separate register."""
    basis = "synthetic" if workspace is None else "provided"
    if workspace is None:
        workspace = "support-east"
    contract.token(workspace, contract.IDENTIFIER, "workspace")
    data = contract.read(signers)
    roster = _roster(data)
    files._save_new(store, {ROSTER: data})
    with closing(sqlite3.connect(store / DATABASE)) as db, db:
        db.executescript("""
            CREATE TABLE scope (workspace TEXT NOT NULL, basis TEXT NOT NULL);
            CREATE TABLE approvals (
                batch_pin TEXT PRIMARY KEY NOT NULL, reviewer TEXT NOT NULL, choices BLOB NOT NULL,
                signature BLOB NOT NULL, receipt_pin TEXT NOT NULL
            );
            CREATE TABLE drafts (
                draft_id TEXT PRIMARY KEY NOT NULL, batch_pin TEXT NOT NULL REFERENCES approvals(batch_pin)
            );
            CREATE INDEX drafts_by_batch ON drafts(batch_pin);
        """)
        db.execute("INSERT INTO scope VALUES (?, ?)", (workspace, basis))
    return {"workspace": workspace, "basis": basis, "reviewers": len(roster)}


@contextmanager
def _database(store: Path, batch: dict, *, write: bool) -> Iterator[sqlite3.Connection]:
    dbfile = store / DATABASE
    if store.is_symlink() or dbfile.is_symlink() or not dbfile.is_file():
        raise ValueError("expected an initialized private register")
    # mode=rw must not silently create a second, empty history on a typo.
    uri = dbfile.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        scope = db.execute("SELECT workspace, basis FROM scope").fetchall()
        if scope != [(batch["workspace"], batch["basis"])]:
            raise ValueError("register belongs to a different workspace or data source")
        yield db


def _record(result: dict, reviewer: str, key: str, raw: bytes, signature: bytes) -> dict:
    return {
        "schema": "atlas.support-admission/v1",
        "reviewer": reviewer,
        "namespace": NAMESPACE,
        "public_key_sha256": key,
        "signed_bytes_sha256": sha256_bytes(raw),
        "signature_sha256": sha256_bytes(signature),
        "batch_pin": result["batch_pin"],
        "as_of": result["as_of"],
        **files._result_summary(result),
    }


def admit(
    root: Path, *, store: Path, pin: str, reviewer: str, choices: Path, signature: Path, context: Path
) -> dict:
    """Require fresh facts and the authorized signature before consuming a batch."""
    batch, _, req = files._recheck(root, pin)
    raw = contract.read(choices, contract.MAX_FILE)
    proof = contract.read(signature, LIMIT)
    with _database(store, batch, write=True) as db:
        key = _authenticate(store, reviewer, raw, proof)
        result = files._current(root, batch, req, pin, context, raw)
        record = _record(result, reviewer, key, raw, proof)
        digest = sha256_json(record)
        try:
            db.execute("INSERT INTO approvals VALUES (?, ?, ?, ?, ?)", (pin, reviewer, raw, proof, digest))
            db.executemany(
                "INSERT INTO drafts VALUES (?, ?)", ((row["draft_id"], pin) for row in result["drafts"])
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("batch or draft already recorded. No new records committed") from exc
    return {"receipt_pin": digest, **record}


def receipt(root: Path, *, store: Path, pin: str, receipt_pin: str | None, out: Path | None) -> dict:
    """Replay a historical decision. Only a separately pinned receipt can export drafts."""
    if out is not None and receipt_pin is None:
        raise ValueError("export needs the receipt pin saved at admission")
    batch, ctx, req = files._recheck(root, pin)
    with _database(store, batch, write=False) as db:
        saved = db.execute(
            "SELECT reviewer, choices, signature, receipt_pin FROM approvals WHERE batch_pin=?", (pin,)
        ).fetchone()
        if not saved:
            raise ValueError("no signed approval for this batch")
        ids = {row[0] for row in db.execute("SELECT draft_id FROM drafts WHERE batch_pin=?", (pin,))}
    reviewer, raw, proof, digest = saved
    if (
        not isinstance(raw, bytes)
        or not isinstance(proof, bytes)
        or not (0 < len(raw) <= contract.MAX_FILE and 0 < len(proof) <= LIMIT)
    ):
        raise ValueError("invalid stored choices or signature")
    key = _authenticate(store, reviewer, raw, proof)
    result = resolve(
        ctx,
        req,
        contract.decode(raw),
        day=date.fromisoformat(batch["as_of"]),
        pin=pin,
        synthetic=batch["basis"] == "synthetic",
    )
    record = _record(result, reviewer, key, raw, proof)
    if (
        ids != {r["draft_id"] for r in result["drafts"]}
        or digest != sha256_json(record)
        or (receipt_pin is not None and receipt_pin != digest)
    ):
        raise ValueError("register or receipt pin disagrees with signed replay")
    if out is not None:
        files._save_new(
            out,
            {
                "choices.json": raw,
                "choices.json.sig": proof,
                "drafts.json": pretty(result),
                "receipt.json": pretty(record),
            },
        )
    return {"integrity": "verified", "pinned": receipt_pin is not None, "receipt_pin": digest, **record}
