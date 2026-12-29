"""Check an installed ATLAS site from the client network. Requires the matching client kit."""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

import httpx

from atlas_audit import archive, client, config, proofs, rules
from atlas_audit.engine.review import contract
from atlas_audit.rules import require


def verify_report(report, trusted, policy):
    body = proofs.unseal(report, trusted, "atlas.audit/production-check/v1")
    require(
        body["eligible"] is True
        and body["settings_match"] is True
        and body["current_policy"] == rules.digest(policy)
        and type(body["checked_at"]) is int
        and 0 <= time.time() - body["checked_at"] <= 600,
        "Obtain a fresh passing production-check for the independently approved policy.",
    )


def inspect_identity(origin, endpoint, client_id, acr, context):
    """Observe the first redirect only. Keep the archive token out of this client."""
    require(
        config.parse_origin(origin)[2] and endpoint.startswith("https://") and acr.strip(),
        "Use HTTPS and the required authentication context.",
    )
    with httpx.Client(
        base_url=origin, verify=context, timeout=12, trust_env=False, follow_redirects=False
    ) as web:
        ready = web.get("/health/ready")
        require(ready.status_code == 200 and ready.json() == {"status": "ready"}, "The site is not ready.")
        login = web.get("/login/")
        hsts = login.headers.get("strict-transport-security", "").split(";")[0].lower()
        require(
            login.status_code == 200
            and 'name="password"' not in login.text
            and re.fullmatch("max-age=[0-9]{1,10}", hsts)
            and int(hsts.split("=")[1]) >= 31536000
            and "no-store" in login.headers.get("cache-control", "").lower(),
            "Check the login policy, caching and HTTPS headers.",
        )
        response = web.get("/sso/")
        url, _, query = response.headers.get("location", "").partition("?")
        require(
            response.status_code == 302 and url == endpoint and "#" not in query,
            "Check the identity provider authorization endpoint.",
        )
        fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=24)
        expected = {
            "response_type": "code",
            "scope": "openid",
            "client_id": client_id,
            "redirect_uri": origin + "/sso/callback/",
            "code_challenge_method": "S256",
            "acr_values": acr,
        }
        require(
            all(fields.get(k) == [v] for k, v in expected.items())
            and all(
                len(fields.get(k, [])) == 1 and fields[k][0] for k in ("state", "nonce", "code_challenge")
            ),
            "Check the client ID, callback, PKCE and authentication context.",
        )
        cookies = [c for c in response.cookies.jar if c.name == "__Host-atlas-session"]
        require(
            len(cookies) == 1
            and cookies[0].secure
            and not cookies[0].domain_specified
            and cookies[0].path == "/"
            and cookies[0].has_nonstandard_attr("HttpOnly")
            and cookies[0].get_nonstandard_attr("SameSite") == "Lax",
            "Check secure host-only session cookie attributes.",
        )


def inspect_history(service, workspace, policy):
    """Check a nonce-bound prefix. Do not print individual events or case references."""
    current = None
    with TemporaryDirectory() as root:
        path = Path(root) / "history"
        summary = archive.pull(service, path, workspace=workspace)
        with (path / archive.EVENTS).open("rb") as stream:
            for line in stream:
                event = contract.decode(line)["body"]
                if event["sequence"] == 1:
                    require(
                        event["kind"] == "workspace.created" and event["data"]["demo"] is False,
                        "Use a real workspace covered by the lock.",
                    )
                if event["kind"] == "production.locked":
                    current = event["data"]["policy"]
        require(current == rules.digest(policy), "The workspace does not record the expected current policy.")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("origin", "authorization-endpoint", "client-id", "acr", "workspace", "policy"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--ca-file", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    stage = "signed production check"
    try:
        trusted = proofs.public_key(contract.read(args.public_key, 16384))
        report = contract.decode(contract.read(args.report, 65536))
        verify_report(report, trusted, args.policy)
        stage = "HTTPS and single sign-on"
        service = client.Client(
            args.origin, os.environ.get("ATLAS_AUDIT_TOKEN"), trusted, cafile=args.ca_file
        )
        inspect_identity(service.origin, args.authorization_endpoint, args.client_id, args.acr, service.ssl)
        stage = "signed workspace history"
        summary = inspect_history(service, args.workspace, args.policy)
        verify_report(report, trusted, args.policy)
        print(
            json.dumps(
                {
                    "site_checked": True,
                    "origin": service.origin,
                    "key": proofs.fingerprint(trusted),
                    "policy": args.policy,
                    "report": report["sha256"],
                    "history": summary,
                },
                sort_keys=True,
            )
        )
        return 0
    except rules.Refusal as exc:
        print(f"Site check failed during {stage}. {exc}", file=sys.stderr)
    except Exception:
        # Provider URLs, session state, event metadata and credentials must not enter logs.
        print(f"Site check failed during {stage}. Check the inputs, clock and service.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
