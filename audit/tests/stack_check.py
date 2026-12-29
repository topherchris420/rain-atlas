"""Exercise the production roles and disaster recovery in new, randomly named Compose projects."""

import json
import os
import secrets
import socket
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
ATLAS = Path(os.environ.get("ATLAS_CHECK_WRAPPER", ROOT / "deploy" / "atlas")).absolute()


def port():
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return str(stream.getsockname()[1])


def run(command, env, *, raw=None, capture=False):
    return subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        check=True,
        input=raw,
        stdout=subprocess.PIPE if capture else None,
        timeout=300,
    ).stdout


def refused(command, env, raw=b""):
    outcome = subprocess.run(command, cwd=ROOT, env=env, input=raw, capture_output=True, timeout=90)
    assert outcome.returncode != 0, "Unexpected success from " + command[1]


def check(tmp):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ATLAS_AUDIT_", "ATLAS_STACK", "ATLAS_QA_ORIGIN"))
    }
    env["ATLAS_STACK"] = "qa-" + secrets.token_hex(10)
    env["ATLAS_HTTP_PORT"] = port()
    backup = tmp / "backup"
    identity = tmp / "recovery.identity"
    public = tmp / "verification.pem"
    accounts = tmp / "accounts"
    accounts.mkdir(mode=0o700)
    credentials = {
        user: secrets.token_urlsafe(30).encode() for user in ("jordan", "olivia", "cameron", "leah")
    }
    for user, password in credentials.items():
        (accounts / user).write_bytes(password)
    second = {**env, "ATLAS_STACK": "qa-" + secrets.token_hex(10), "ATLAS_HTTP_PORT": port()}
    try:
        run(
            [ATLAS, "install", "--example", "--username", "jordan", "--password-file", "-"],
            env,
            raw=credentials["jordan"],
        )
        for name in ("olivia", "cameron", "leah"):
            run(
                [ATLAS, "account", "add", "--username", name, "--password-file", "-"],
                env,
                raw=credentials[name],
            )
        public.write_bytes(run([ATLAS, "public-key"], env, capture=True))
        url = "http://127.0.0.1:" + env["ATLAS_HTTP_PORT"]
        with urlopen(url + "/health/ready", timeout=10) as response:
            assert json.load(response) == {"status": "ready"}
        run(
            ["node", "tests/browser.cjs"],
            {
                **env,
                "ATLAS_QA_ORIGIN": url,
                "ATLAS_QA_PUBLIC_KEY": str(public),
                "ATLAS_QA_ACCOUNTS": str(accounts),
            },
        )
        check_sql = (
            "select has_table_privilege('atlas_app','atlas_audit_event','UPDATE,DELETE,TRUNCATE'),"
            "has_table_privilege('atlas_app','atlas_audit_event','INSERT'),"
            "has_schema_privilege('atlas_app','public','CREATE')"
        )
        output = run(
            [
                "docker",
                "compose",
                "--env-file",
                "/dev/null",
                "--project-name",
                env["ATLAS_STACK"],
                "-f",
                "deploy/compose.yaml",
                "exec",
                "-T",
                "db",
                "psql",
                "-U",
                "atlas_owner",
                "-d",
                "atlas",
                "-XAtc",
                check_sql,
            ],
            env,
            capture=True,
        )
        assert output.strip() == b"f|t|f"
        before = json.loads(run([ATLAS, "doctor"], env, capture=True))["workspaces"]
        recipient = (
            run([ATLAS, "recovery-key", identity], env, capture=True).decode().strip().splitlines()[-1]
        )
        assert recipient.startswith("age1") and len(recipient) == 62
        assert identity.stat().st_mode & 0o077 == 0
        refused([ATLAS, "recovery-key", identity], env)
        point = tmp / "offsite.json"
        refused([ATLAS, "production-check"], env)
        run([ATLAS, "backup", backup, recipient, point], env)
        assert (
            json.loads(point.read_bytes())["body"]["state"]
            == json.loads(run([ATLAS, "checkpoint"], env, capture=True))["body"]["state"]
        )
        assert len(list(backup.iterdir())) == 6
        assert all(item.read_bytes().startswith(b"age-encryption.org/v1\n") for item in backup.glob("*.age"))
        run([ATLAS, "verify-backup", backup, public], env)
        data = backup / "private.json.age"
        original = data.read_bytes()
        data.write_bytes(original[:-1])
        refused([ATLAS, "verify-backup", backup, public], env)
        data.write_bytes(original)
        rejected = tmp / "other.pem"
        rejected.write_bytes(b"wrong public key")
        refused([ATLAS, "verify-backup", backup, rejected], env)
        refused([ATLAS, "restore", backup, identity, public], env)
        run([ATLAS, "migrate"], env)
        assert json.loads(run([ATLAS, "doctor"], env, capture=True))["workspaces"] == before
        run([ATLAS, "restore", backup, identity, public], second)
        offline = json.loads(run([ATLAS, "recovery-check"], second, capture=True))
        assert offline["recovery_pending"] and offline["workspaces"] == before
        refused([ATLAS, "account", "disable", "--username", "olivia"], second)
        refused([ATLAS, "prune", "--workspace", "practice", "--apply"], second)
        refused([ATLAS, "start"], second)
        accept = [ATLAS, "accept-restore", "--ticket", "DR-101"]
        altered = json.loads(point.read_bytes())
        altered["body"]["state"] = "sha256:" + "0" * 64
        refused(accept, second, raw=json.dumps(altered).encode())
        run([ATLAS, "stop"], env)
        result = json.loads(run(accept, second, raw=point.read_bytes(), capture=True))
        assert result["paused_workspaces"] == 1 and result["revoked_keys"] >= 1
        refused(accept, second, raw=point.read_bytes())
        run([ATLAS, "start"], second)
        after = json.loads(run([ATLAS, "doctor"], second, capture=True))["workspaces"]
        assert len(before) == len(after)
        for old, new in zip(before, after, strict=True):
            assert old["workspace"] == new["workspace"] and old["events"] < new["events"]
            assert old["vault_records"] == new["vault_records"]
        assert run([ATLAS, "public-key"], second, capture=True) == public.read_bytes()
        locked = {
            **second,
            "ATLAS_AUDIT_ORIGIN": "https://audit.example.test",
            "ATLAS_AUDIT_TRUSTED_PROXY": "192.0.2.3",
            "ATLAS_AUDIT_LOGIN": "oidc",
            "ATLAS_AUDIT_OIDC_ISSUER": "https://identity.example.test",
            "ATLAS_AUDIT_OIDC_CLIENT_ID": "client",
            "ATLAS_AUDIT_OIDC_ACR": "mfa",
        }
        run([ATLAS, "oidc-secret"], second, raw=secrets.token_hex(32).encode())
        refused([ATLAS, "production-check"], locked)
        for name in ("jordan", "olivia"):
            run([ATLAS, "account", "bind", "--username", name, "--subject", name + "-subject"], locked)
        report = run([ATLAS, "production-check"], locked, capture=True)
        assert json.loads(report)["body"]["eligible"]
        policy = json.loads(
            run([ATLAS, "lock-production", "--ticket", "SEC-45"], locked, raw=report, capture=True)
        )
        assert policy["body"]["ticket"] == "SEC-45"
        refused([ATLAS, "start"], second)
        run([ATLAS, "start"], locked)
        verified = json.loads(run([ATLAS, "production-check"], locked, capture=True))
        assert verified["body"]["current_policy"] == policy["sha256"]
        print(
            "Recovery quarantine, role restrictions, external restore point, policy lock and rejection of local fallback verified."
        )
        print(
            "Container permissions, migration, full replay, encrypted recovery and signing identity verified."
        )
    finally:
        # Only the disposable test projects created above. Never accept an external stack name.
        for project in (env, second):
            run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    "/dev/null",
                    "--project-name",
                    project["ATLAS_STACK"],
                    "--file",
                    "deploy/compose.yaml",
                    "down",
                    "--volumes",
                ],
                project,
            )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions are required for this check.")
    os.umask(0o077)
    with TemporaryDirectory() as directory:
        check(Path(directory))
