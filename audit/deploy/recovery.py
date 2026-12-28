"""Backup tools for the packaged container. Only the sign operation requires the service key."""

import os
import re
import sys
from datetime import UTC, datetime

import pyrage
from atlas_audit.engine.canonical import canonical_bytes, sha256_bytes
from atlas_audit.engine.review.contract import decode
from pyrage import x25519

from atlas_audit import config, proofs

MANIFEST = "atlas.audit/recovery-manifest/v1"
FILES = ("atlas.dump.age", "private.json.age", "before.json.age", "after.json.age")


def recipient(value):
    key = x25519.Recipient.from_str(value)
    proofs.check(str(key) == value)
    return key


def sign(destination):
    data = sys.stdin.buffer.read(4097)
    rows = data.decode("ascii").splitlines()
    proofs.check(len(rows) == len(FILES))
    for index, name in enumerate(FILES):
        proofs.check(re.fullmatch("[a-f0-9]{64}  " + re.escape(name), rows[index]))
    signer, _, _ = config.load_keys(config.home())
    record = {
        "schema": MANIFEST,
        "at": datetime.now(UTC).isoformat(),
        "recipient": str(recipient(destination)),
        "manifest": sha256_bytes(data),
    }
    sys.stdout.buffer.write(canonical_bytes(proofs.seal(record, signer)) + b"\n")


def verify(digest):
    sealed = decode(sys.stdin.buffer.readline(4097))
    key = proofs.public_key(sys.stdin.buffer.read(16385))
    record = proofs.unseal(sealed, key, MANIFEST)
    proofs.check(record["manifest"] == "sha256:" + digest)
    print("Verified backup", record["at"], "for", str(recipient(record["recipient"])))


def run(command, *args):
    os.umask(0o077)
    if command == "generate":
        if sys.stdout.isatty():
            raise ValueError("Use the protected operator wrapper.")
        identity = x25519.Identity.generate()
        print(str(identity.to_public()), file=sys.stderr)
        print(str(identity))
    elif command == "sign":
        sign(*args)
    elif command == "verify":
        verify(*args)
    elif command == "encrypt":
        pyrage.encrypt_io(sys.stdin.buffer, sys.stdout.buffer, [recipient(args[0])])
    elif command == "decrypt":
        line = sys.stdin.buffer.readline(128)
        proofs.check(len(line) == 75 and line.endswith(b"\n"))
        identity = x25519.Identity.from_str(line.strip().decode("ascii"))
        pyrage.decrypt_io(sys.stdin.buffer, sys.stdout.buffer, [identity])
    else:
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    try:
        run(*sys.argv[1:])
    except Exception as exc:
        # Native key parsing exceptions can include part of the input.
        print(
            f"Recovery operation failed ({type(exc).__name__}). Check the keys and signed backup.",
            file=sys.stderr,
        )
        sys.exit(2)
