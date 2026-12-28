"""Offline verification. A reviewer must obtain the installation's public key independently."""

import base64
import binascii
import re

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .engine.canonical import canonical_bytes, sha256_bytes, sha256_json
from .engine.review.contract import decode
from .rules import evaluate

BEGIN = "sha256:" + "0" * 64
EVENT = "atlas.audit/event/v1"
CHECKPOINT = "atlas.audit/checkpoint/v1"
PAGE_SIZE = 128
MAX_EXPORT = 40 * 1024 * 1024


class IntegrityError(Exception):
    """Refuse to use unverified evidence."""


def check(ok):
    if not ok:
        raise IntegrityError("Evidence verification failed.")


def private_key(pem):
    key = serialization.load_pem_private_key(pem, password=None)
    check(isinstance(key, Ed25519PrivateKey))
    return key


def public_key(pem):
    key = serialization.load_pem_public_key(pem)
    check(isinstance(key, Ed25519PublicKey))
    return key


def public_pem(key):
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def fingerprint(key):
    return sha256_bytes(key.public_bytes_raw())


def seal(body, signer):
    raw = canonical_bytes(body)
    return {
        "body": body,
        "sha256": sha256_bytes(raw),
        "key": fingerprint(signer.public_key()),
        "signature": base64.b64encode(signer.sign(raw)).decode("ascii"),
    }


def unseal(envelope, trusted, schema=EVENT):
    try:
        check(isinstance(envelope, dict) and set(envelope) == {"body", "sha256", "key", "signature"})
        body = envelope["body"]
        check(body["schema"] == schema and envelope["key"] == fingerprint(trusted))
        raw = canonical_bytes(body)
        check(sha256_bytes(raw) == envelope["sha256"])
        sig = base64.b64decode(envelope["signature"], validate=True)
        trusted.verify(sig, raw)
        if schema == EVENT:
            check(
                set(body)
                == {
                    "schema",
                    "workspace",
                    "sequence",
                    "previous",
                    "at",
                    "actor",
                    "kind",
                    "resource",
                    "data",
                    "units",
                }
            )
            check(type(body["sequence"]) is int and body["sequence"] > 0)
            check(type(body["units"]) is int and body["units"] >= 0)
            check(bool(re.fullmatch(r"sha256:[0-9a-f]{64}", body["previous"])))
        return body
    except (InvalidSignature, KeyError, TypeError, ValueError, binascii.Error, RecursionError) as exc:
        raise IntegrityError("Invalid signature or evidence format.") from exc


def encrypt(data, seal_id, key):
    import os

    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, canonical_bytes(data), seal_id.encode("ascii"))


def decrypt(ciphertext, seal_id, key):
    try:
        return decode(AESGCM(key).decrypt(ciphertext[:12], ciphertext[12:], seal_id.encode("ascii")))
    except (InvalidTag, ValueError, TypeError, UnicodeError) as exc:
        raise IntegrityError("Cannot authenticate the private records.") from exc


def verify_next(receipt, trusted, workspace, count, previous, last):
    event = unseal(receipt, trusted)
    if count == 1:
        check(event["kind"] == "workspace.created" and event["resource"] == workspace)
    else:
        check(event["kind"] != "workspace.created" and event["at"] >= last)
    check(event["workspace"] == workspace and event["sequence"] == count and event["previous"] == previous)
    return receipt["sha256"], event["at"]


def verify_history(events, trusted, *, expected_head, workspace, visit=None):
    previous = BEGIN
    count = 0
    last = ""
    for count, receipt in enumerate(events, 1):
        previous, last = verify_next(receipt, trusted, workspace, count, previous, last)
        if visit is not None:
            visit(receipt["body"])
    check(count and previous == expected_head)
    return count


def verify_run(bundle, trusted):
    """Recreate the original gate and verify a separately signed disposition if present."""
    try:
        check(set(bundle) == {"schema", "suite", "run", "decision", "revocation", "private"})
        check(bundle["schema"] == "atlas.audit/run-export/v1")
        registered = unseal(bundle["suite"], trusted)
        submitted = unseal(bundle["run"], trusted)
        check(registered["kind"] == "suite.created" and submitted["kind"] == "run.submitted")
        details = submitted["data"]
        spec = registered["data"]["spec"]
        check(registered["resource"] == details["suite_id"])
        check(bundle["suite"]["sha256"] == details["suite_pin"])
        check(
            registered["workspace"] == submitted["workspace"]
            and registered["sequence"] < submitted["sequence"]
        )
        result = details["result"]
        check(result["policy_sha256"] == sha256_json(spec))
        check(result["metrics"]["cases"] == spec["cases"])
        if bundle["private"] is not None:
            private = bundle["private"]
            check(set(private) == {"key", "answers"})
            replay, _ = evaluate(spec, private["key"], private["answers"])
            check(sha256_json(result) == sha256_json(replay))
        status = result["status"]
        valid_until = None
        for action in ("decision", "revocation"):
            if bundle[action] is None:
                continue
            record = unseal(bundle[action], trusted)
            check(
                record["resource"] == submitted["resource"] and record["workspace"] == submitted["workspace"]
            )
            check(record["data"]["run_pin"] == bundle["run"]["sha256"])
            check(record["sequence"] > submitted["sequence"])
            if action == "decision":
                check(status == "PENDING" and record["kind"] in ("run.approved", "run.rejected"))
                check(record["actor"] != submitted["actor"] and record["actor"] != details["sponsor"])
                status = "APPROVED" if record["kind"] == "run.approved" else "REJECTED"
                if status == "APPROVED":
                    valid_until = record["data"]["valid_until"]
                    check(valid_until > record["at"])
            else:
                check(status == "APPROVED" and record["kind"] == "run.revoked")
                check(record["data"]["decision_pin"] == bundle["decision"]["sha256"])
                check(record["sequence"] > bundle["decision"]["body"]["sequence"])
                status = "REVOKED"
        return {
            "run": submitted["resource"],
            "workspace": submitted["workspace"],
            "status_at_export": status,
            "valid_until": valid_until,
            "artifact": details["artifact"],
            "replayed": bundle["private"] is not None,
            "run_pin": bundle["run"]["sha256"],
        }
    except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
        raise IntegrityError("Invalid run evidence.") from exc


def verify_export(payload, trusted):
    try:
        check(
            set(payload) == {"schema", "receipt", "evidence"}
            and payload["schema"] == "atlas.audit/evidence/v1"
        )
        receipt = unseal(payload["receipt"], trusted)
        check(receipt["kind"] == "evidence.exported")
        bundle = payload["evidence"]
        data = receipt["data"]
        check(sha256_json(bundle) == data["evidence_sha256"])
        summary = verify_run(bundle, trusted)
        check(receipt["workspace"] == summary["workspace"] and data["run_pin"] == summary["run_pin"])
        check(data["private"] == summary["replayed"])
        check(
            all(
                receipt["sequence"] > r["body"]["sequence"]
                for r in (bundle["run"], bundle["decision"], bundle["revocation"])
                if r
            )
        )
        if data["state"] == "EXPIRED":
            check(summary["status_at_export"] == "APPROVED" and summary["valid_until"] <= receipt["at"])
        else:
            check(data["state"] in (summary["status_at_export"], "RETIRED", "PURGED"))
            if data["state"] == "APPROVED":
                check(summary["valid_until"] > receipt["at"])
        return {**summary, "status_at_export": data["state"], "exported_at": receipt["at"]}
    except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
        raise IntegrityError("Invalid evidence export.") from exc
