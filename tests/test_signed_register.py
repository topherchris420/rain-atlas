"""Reviewer sign-off, independent pins, workspace scoping and duplicate control."""

from __future__ import annotations

import base64
import json
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from conftest import REPO

from rain_atlas.canonical import sha256_bytes, sha256_json
from rain_atlas.guard import example, files
from rain_atlas.guard import register as reg

KEYGEN = shutil.which("ssh-keygen")
PLACEHOLDER = b"ssh-ed25519 " + base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32))


def put(path, data):
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return path


def sign(key, data, namespace=reg.NAMESPACE):
    return subprocess.run(
        [KEYGEN, "-Y", "sign", "-n", namespace, "-f", str(key)],
        input=data,
        capture_output=True,
        check=True,
    ).stdout


@pytest.fixture
def keys(tmp_path):
    if not KEYGEN:
        pytest.skip("optional OpenSSH is unavailable")
    probe = subprocess.run([KEYGEN, "-Y", "verify"], capture_output=True)
    if (
        b"-Y verify" not in probe.stderr
        and b"namespace" not in probe.stderr.lower()
        and b"Too few arguments" not in probe.stderr
    ):
        pytest.skip("this ssh-keygen lacks -Y verify")
    path = tmp_path / "public reviewers"
    lines = []
    for name in ("alex", "sam"):
        key = tmp_path / name
        subprocess.run(
            [KEYGEN, "-q", "-t", "ed25519", "-C", "test", "-N", "", "-f", str(key)],
            capture_output=True,
            check=True,
        )
        lines.append(name.encode() + b" " + key.with_suffix(".pub").read_bytes())
    return put(path, b"".join(lines))


def request(tmp_path: Path, *, label="run", style=None, accept=("update-01",), demo=True):
    directory = tmp_path / label
    directory.mkdir()
    root = directory / "queue"
    ctx, req = example.fixtures(style)
    current = put(directory / "fresh", ctx)
    if demo:
        summary = files.create(root, demo=True, style=style)
    else:
        summary = files.create(root, context=current, requests=put(directory / "agent", req))
    pin = summary["batch_pin"]
    batch = json.loads((root / "screen.json").read_bytes())
    choices = put(
        directory / "choices",
        {
            "schema": "atlas.support-choices/v1",
            "batch_pin": pin,
            "decisions": [
                {
                    "request_id": row["request"]["request_id"],
                    "decision": "accept" if row["request"]["request_id"] in accept else "defer",
                }
                for row in batch["items"]
                if row["status"] == "IN_REVIEW"
            ],
        },
    )
    return {
        "root": root,
        "store": tmp_path / "private register",
        "pin": pin,
        "context": current,
        "choices": choices,
        "reviewer": "alex",
        "signature": put(directory / "choices.sig", sign(tmp_path / "alex", choices.read_bytes())),
    }


def replay(data, pin=None, out=None):
    return reg.receipt(data["root"], store=data["store"], pin=data["pin"], receipt_pin=pin, out=out)


def counts(store):
    with closing(sqlite3.connect(store / reg.DATABASE)) as con:
        return (
            con.execute("SELECT count(*) FROM approvals").fetchone()[0],
            con.execute("SELECT count(*) FROM drafts").fetchone()[0],
        )


def test_register_never_accepts_an_empty_or_ambiguous_roster(tmp_path):
    bad = [
        b"",
        b"# comment",
        b"alex",
        b"alex ssh-rsa dGVzdA==",
        b"* ssh-ed25519 dGVzdA==",
        b"alex ssh-ed25519 @@@",
        b"alex ssh-ed25519 YQ==",
        b"alex " + PLACEHOLDER + b"\nalex " + PLACEHOLDER,
        b"alex " + PLACEHOLDER + b"\nsam " + PLACEHOLDER,
    ]
    for content in bad:
        with pytest.raises(ValueError):
            reg.initialize(tmp_path / "reg", put(tmp_path / "signers", content), None)
        assert not (tmp_path / "reg").exists()


def test_no_verifier_fails_closed(tmp_path, monkeypatch):
    put(tmp_path / reg.ROSTER, b"alex " + PLACEHOLDER)
    monkeypatch.setattr(shutil, "which", lambda *a, **kw: None)
    with pytest.raises(ValueError, match="OpenSSH"):
        reg._authenticate(tmp_path, "alex", b"{}", b"x")


def test_admit_then_check_authorized_replay_and_export(tmp_path, keys):
    data = request(tmp_path)
    store = data["store"]
    assert reg.initialize(store, keys, None)["reviewers"] == 2
    with pytest.raises(FileExistsError):
        reg.initialize(store, keys, None)
    with pytest.raises(ValueError, match="no signed"):
        replay(data)
    saved = reg.admit(**data)
    digest = saved["receipt_pin"]
    assert saved["counts"] == {"blocked": 5, "accept": 1, "reject": 0, "defer": 2}
    assert saved["signed_bytes_sha256"] == sha256_bytes(data["choices"].read_bytes())
    assert counts(store) == (1, 1)
    with pytest.raises(ValueError, match="already recorded"):
        reg.admit(**data)
    assert not replay(data)["pinned"]
    out = tmp_path / "result"
    for pin in (None, "wrong"):
        with pytest.raises(ValueError, match="pin"):
            replay(data, pin, out)
        assert not out.exists()
    check = replay(data, digest, out)
    assert check == {"integrity": "verified", "pinned": True, **saved}
    assert sha256_json(json.loads((out / "receipt.json").read_bytes())) == digest
    assert (out / "choices.json.sig").read_bytes() == data["signature"].read_bytes()
    assert (
        files.verify(data["root"], pin=data["pin"], result=out, result_pin=saved["result_pin"])["integrity"]
        == "verified"
    )
    with pytest.raises(FileExistsError):
        replay(data, digest, out)
    put(store / reg.ROSTER, keys.read_bytes().splitlines()[1])
    with pytest.raises(ValueError, match="absent"):
        replay(data, digest)


@pytest.mark.parametrize(
    "change", ["choices", "wrong-key", "missing", "role", "namespace", "proof", "scope", "unknown"]
)
def test_reject_bad_proof_or_scope_without_consuming_the_batch(tmp_path, keys, change):
    data = request(tmp_path)
    reg.initialize(data["store"], keys, "support-east" if change == "scope" else None)
    if change == "choices":
        put(data["choices"], data["choices"].read_bytes().replace(b"accept", b"reject"))
    if change == "wrong-key":
        put(data["signature"], sign(tmp_path / "sam", data["choices"].read_bytes()))
    if change == "missing":
        data["reviewer"] = "unlisted"
    if change == "role":
        data["reviewer"] = "sam"
    if change == "namespace":
        put(data["signature"], sign(tmp_path / "alex", data["choices"].read_bytes(), "other"))
    if change == "proof":
        put(data["signature"], b"bad")
    if change == "unknown":
        data["store"] = tmp_path / "uninitialized"
        data["store"].mkdir()
        shutil.copy(keys, data["store"] / reg.ROSTER)
    with pytest.raises(ValueError):
        reg.admit(**data)
    if change == "unknown":
        assert not (data["store"] / reg.DATABASE).exists()
    else:
        assert counts(data["store"]) == (0, 0)


def test_real_snapshot_refreshed_at_admission_and_ordinary_scope_checked(tmp_path, keys, monkeypatch):
    monkeypatch.setattr(files, "_today", lambda: example.DAY)
    data = request(tmp_path, demo=False)
    reg.initialize(data["store"], keys, "support-east")
    wrong = tmp_path / "wrong"
    reg.initialize(wrong, keys, "support-west")
    with pytest.raises(ValueError, match="workspace"):
        reg.admit(**{**data, "store": wrong})
    with pytest.raises(ValueError, match="fresh"):
        reg.admit(**{**data, "context": data["root"] / "context.json"})
    current = json.loads(data["context"].read_bytes())
    current["sources"][0]["status"] = "revoked"
    put(data["context"], current)
    with pytest.raises(ValueError, match="changed"):
        reg.admit(**data)
    assert counts(data["store"]) == (0, 0)
    current["sources"][0]["status"] = "approved"
    put(data["context"], current)
    assert reg.admit(**data)["basis"] == "provided"


def test_one_duplicate_rolls_back_every_draft_including_the_earlier_one(tmp_path, keys):
    first = request(tmp_path, accept=("update-04",))
    reg.initialize(first["store"], keys, None)
    reg.admit(**first)
    both = request(tmp_path, style="responses", label="calls", accept=("update-01", "update-04"))
    with pytest.raises(ValueError, match="already recorded"):
        reg.admit(**both)
    assert counts(first["store"]) == (1, 1)
    with pytest.raises(ValueError, match="no signed"):
        replay(both)
    fresh = request(tmp_path, style="messages", label="new", accept=("update-01",))
    assert reg.admit(**fresh)["counts"]["accept"] == 1
    assert counts(first["store"]) == (2, 2)


def test_concurrent_operators_record_batch_once(tmp_path, keys):
    data = request(tmp_path)
    reg.initialize(data["store"], keys, None)

    def attempt(_):
        try:
            return reg.admit(**data)["counts"]["accept"]
        except ValueError as exc:
            assert "already recorded" in str(exc)
            return 0

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(attempt, range(4))) == 1
    assert counts(data["store"]) == (1, 1)


@pytest.mark.parametrize(
    "edit",
    [
        "DELETE FROM drafts",
        "UPDATE approvals SET receipt_pin='changed'",
        "UPDATE approvals SET signature=x'01'",
        "UPDATE approvals SET choices=x'01'",
    ],
)
def test_altered_register_is_refused(tmp_path, keys, edit):
    data = request(tmp_path)
    reg.initialize(data["store"], keys, None)
    digest = reg.admit(**data)["receipt_pin"]
    with closing(sqlite3.connect(data["store"] / reg.DATABASE)) as db, db:
        db.execute(edit)
    with pytest.raises(ValueError):
        replay(data, digest, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_optional_signed_cli_in_portable_package(tmp_path, keys):
    data = request(tmp_path, accept=())
    package = tmp_path / "atlas.pyz"
    subprocess.run(
        [sys.executable, "-IS", str(REPO / "scripts/build_review.py"), "--out", str(package)], check=True
    )

    def run(*args, code=0):
        result = subprocess.run(
            [sys.executable, "-IS", str(package), "guard", *map(str, args)], cwd=tmp_path, capture_output=True
        )
        assert result.returncode == code, result.stderr
        return json.loads(result.stdout) if not code else result.stderr

    store = data["store"]
    run("init-register", "--signers", keys, "--demo", "--out", store)
    flags = (data["root"], "--pin", data["pin"], "--register", store)
    args = (
        "admit",
        *flags,
        "--reviewer",
        "alex",
        "--signature",
        data["signature"],
        "--context",
        data["context"],
        "--choices",
        data["choices"],
    )
    info = run(*args)
    assert info["counts"]["accept"] == 0
    assert b"already recorded" in run(*args, code=2)
    saved = run("receipt", *flags, "--receipt-pin", info["receipt_pin"], "--out", tmp_path / "out")
    assert saved["pinned"] and counts(store) == (1, 0)
