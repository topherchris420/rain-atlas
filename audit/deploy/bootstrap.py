"""Private entry point for the Compose operator container. Never exposed over HTTP."""

import base64
import http.client
import os
import secrets
import ssl
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pyrage
from atlas_audit.engine.canonical import canonical_bytes
from atlas_audit.engine.review.contract import decode
from psycopg import sql

from atlas_audit import config, proofs

ROOT = config.home()
APP_PASSWORD = ROOT / "postgres.password"
OWNER_PASSWORD = Path("/var/lib/atlas-installer/password")
ARCHIVE = "atlas.audit/private-recovery/v1"


def grant():
    """The PostgreSQL runtime login cannot update history, change grants or administer users."""
    password = config.secret_file(OWNER_PASSWORD).decode()
    with psycopg.connect(
        host="db", dbname="atlas", user="atlas_owner", password=password, sslmode="disable", connect_timeout=8
    ) as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='atlas_app'").fetchone():
            # Use PostgreSQL's own client library so no plain password appears in SQL.
            verifier = db.pgconn.encrypt_password(
                config.secret_file(APP_PASSWORD), b"atlas_app", b"scram-sha-256"
            )
            db.execute(
                sql.SQL(
                    "CREATE ROLE atlas_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}"
                ).format(sql.Literal(verifier.decode()))
            )
        db.execute("""
          REVOKE ALL ON DATABASE atlas FROM PUBLIC;
          REVOKE ALL ON SCHEMA public FROM PUBLIC;
          REVOKE ALL ON ALL TABLES IN SCHEMA public FROM atlas_app;
          REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM atlas_app;
          GRANT CONNECT ON DATABASE atlas TO atlas_app;
          GRANT USAGE ON SCHEMA public TO atlas_app;
          GRANT SELECT ON django_migrations, django_content_type, auth_user, atlas_audit_identity, atlas_audit_installation TO atlas_app;
          GRANT UPDATE (last_login, password) ON auth_user TO atlas_app;
          GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO atlas_app;
          GRANT SELECT, INSERT, UPDATE, DELETE ON django_session, atlas_audit_member, atlas_audit_throttle TO atlas_app;
          GRANT SELECT, INSERT, DELETE ON atlas_audit_vault TO atlas_app;
          GRANT SELECT, INSERT ON atlas_audit_event, atlas_audit_workspace, atlas_audit_accesskey,
            atlas_audit_suite, atlas_audit_run, atlas_audit_catalog, atlas_audit_screening TO atlas_app;
          GRANT UPDATE (head, sequence) ON atlas_audit_workspace TO atlas_app;
          GRANT UPDATE (revoked_at) ON atlas_audit_accesskey TO atlas_app;
          GRANT UPDATE (retired_id, purged_id) ON atlas_audit_suite TO atlas_app;
          GRANT UPDATE (decision_id, revoked_id, purged_id, status, valid_until) ON atlas_audit_run TO atlas_app;
          GRANT UPDATE (replaced_id, purged_id) ON atlas_audit_catalog TO atlas_app;
          GRANT UPDATE (reviewed_id, revoked_id, purged_id) ON atlas_audit_screening TO atlas_app;
        """)


def private_backup(recipient):
    signer, encryption, _ = config.load_keys(ROOT)
    data = {
        "schema": ARCHIVE,
        "signing": base64.b64encode(config.secret_file(ROOT / "signing.pem")).decode(),
        "vault": base64.b64encode(encryption).decode(),
    }
    key = pyrage.x25519.Recipient.from_str(recipient)
    sys.stdout.buffer.write(pyrage.encrypt(canonical_bytes(proofs.seal(data, signer)), [key]))


def private_restore():
    payload = decode(sys.stdin.buffer.read(16385))
    signing = base64.b64decode(payload["body"]["signing"], validate=True)
    signer = proofs.private_key(signing)
    body = proofs.unseal(payload, signer.public_key(), ARCHIVE)
    data_key = base64.b64decode(body["vault"], validate=True)
    proofs.check(len(data_key) == 32)
    config.store_secret(ROOT / "signing.pem", signing)
    config.store_secret(ROOT / "data.key", data_key)
    # Rotate the session key and both database passwords at restore.
    config.store_secret(ROOT / "session.key", secrets.token_urlsafe(64).encode())
    with psycopg.connect(
        host="db",
        dbname="atlas",
        user="atlas_owner",
        sslmode="disable",
        password=config.secret_file(OWNER_PASSWORD).decode(),
    ) as db:
        if db.execute("UPDATE atlas_audit_installation SET recovering=true WHERE id=1").rowcount != 1:
            raise ValueError("Missing installation. Restore with the matching release.")
        db.execute("DELETE FROM django_session")
    grant()


def main():
    os.umask(0o077)
    command, *args = sys.argv[1:]
    if command == "probe":
        conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=4)
        conn.request("GET", "/health/ready", headers={"Host": urlsplit(config.origin_config()[0]).netloc})
        return 0 if conn.getresponse().status == 200 else 1
    if command == "prepare":
        for path in (APP_PASSWORD, OWNER_PASSWORD):
            if not path.exists():
                config.store_secret(path, secrets.token_urlsafe(48).encode())
            else:
                config.secret_file(path)
    elif command == "backup-keys":
        if sys.stdout.isatty():
            raise ValueError("Use the backup wrapper.")
        private_backup(*args)
    elif command == "restore-keys":
        private_restore()
    elif command in ("oidc-secret", "oidc-ca"):
        is_ca = command == "oidc-ca"
        limit = 1024 * 1024 if is_ca else 16384
        value = sys.stdin.buffer.read(limit + 1)
        if not value.strip() or len(value) > limit:
            raise ValueError("Empty or oversized identity provider input.")
        if is_ca:
            if b"PRIVATE KEY" in value:
                raise ValueError("Supply the public trust bundle only.")
            ssl.create_default_context(cadata=value.decode("ascii"))
        elif not value.strip().isascii() or not value.strip().decode("ascii").isprintable():
            raise ValueError("Supply the provider secret as one printable ASCII value.")
        temp = ROOT / ("oidc-" + secrets.token_hex(12))
        config.store_secret(temp, value.strip() + (b"\n" if is_ca else b""))
        temp.replace(ROOT / ("oidc-ca.pem" if is_ca else "oidc.secret"))
    elif command in (
        "init",
        "migrate",
        "account",
        "prune",
        "cleanup",
        "trust-seller",
        "lock-production",
        "accept-restore",
        "checkpoint",
        "doctor",
    ):
        status = subprocess.run(["atlas-audit", command, *args], check=False).returncode
        if status:
            return status
        if command in ("init", "migrate"):
            grant()
    else:
        raise ValueError("Unknown operator command.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
