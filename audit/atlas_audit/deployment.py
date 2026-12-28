"""Enforce a deployment policy and keep restored databases offline until reconciled."""

import json
import sys
import time
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.utils import timezone

from . import access, journal, operations, proofs, rules
from .engine.canonical import sha256_bytes, sha256_json
from .models import AccessKey, Identity, Installation, Member, Workspace
from .rules import require

POLICY = "atlas.audit/production-policy/v1"
READINESS = "atlas.audit/production-check/v1"
SNAPSHOT = "atlas.audit/restore-point/v1"


def _policy(record):
    if record.policy is None:
        return None
    return proofs.unseal(record.policy, settings.PUBLIC_KEY, POLICY)


def _configuration():
    cfg = settings.OIDC
    trust = None
    if cfg and cfg.tls is not True:
        trust = sha256_json(sorted(sha256_bytes(c) for c in cfg.tls.get_ca_certs(binary_form=True)))
    return sha256_json(
        {
            "origin": settings.ORIGIN,
            "proxy": settings.TRUSTED_PROXY,
            "login": settings.LOGIN_MODE,
            "oidc": cfg.session_policy if cfg else None,
            "private_issuer_trust": trust,
            "approval_hours": settings.APPROVAL_HOURS,
            "session_seconds": settings.SESSION_COOKIE_AGE,
            "retention_days": settings.RETENTION_DAYS,
            "requests_per_minute": settings.API_RATE,
        }
    )


def _runtime():
    if connection.vendor != "postgresql":
        return False
    with connection.cursor() as cursor:
        cursor.execute("""
          SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
            AND NOT has_schema_privilege('public', 'CREATE')
            AND NOT has_table_privilege('atlas_audit_event','UPDATE,DELETE,TRUNCATE')
            AND NOT has_table_privilege('atlas_audit_installation','INSERT,UPDATE,DELETE,TRUNCATE')
            AND NOT has_column_privilege('auth_user','is_staff','UPDATE')
            AND NOT has_column_privilege('auth_user','is_active','UPDATE')
            AND NOT has_table_privilege('atlas_audit_identity','INSERT,UPDATE,DELETE,TRUNCATE')
            AND has_table_privilege('atlas_audit_event','INSERT')
          FROM pg_roles WHERE rolname=current_user
        """)
        rights = cursor.fetchone()[0]
    pg = connection.settings_dict
    mode = pg["OPTIONS"].get("sslmode")
    return rights and (
        mode == "verify-full" or (mode == "disable" and pg["HOST"] == "db" and pg["USER"] == "atlas_app")
    )


def enforce(*, startup=False):
    row = Installation.objects.get(pk=1)
    require(not row.recovering, "Recovery is pending. Verify the external checkpoint before starting.")
    policy = _policy(row)
    if policy:
        require(policy["configuration"] == _configuration(), "Restore the sealed production settings.")
        if startup:
            require(_runtime(), "The service requires a restricted PostgreSQL runtime role.")


def _people():
    workspaces = Workspace.objects.filter(demo=False)
    bound = (
        Identity.objects.filter(issuer=settings.OIDC.issuer, user__is_active=True).values_list(
            "user_id", flat=True
        )
        if settings.OIDC
        else []
    )
    accounts = set(bound)
    staff = get_user_model().objects.filter(is_staff=True, is_active=True).values_list("pk", flat=True)
    roles = {w: {} for w in workspaces.values_list("pk", flat=True)}
    for w, r, uid in Member.objects.filter(workspace__demo=False, user__is_active=True).values_list(
        "workspace_id", "role", "user_id"
    ):
        roles[w].setdefault(r, set()).add(uid)
    coverage = {access.Role.OWNER, access.Role.REVIEWER}
    return {
        "bound_operator": bool(accounts.intersection(staff)),
        "non_practice_workspace": bool(roles),
        "owners_and_reviewers_bound": bool(roles)
        and all(people.get(r) and people[r] <= accounts for people in roles.values() for r in coverage),
    }


def production_check():
    from .administration import doctor

    doctor()
    row = Installation.objects.get(pk=1)
    policy = _policy(row)
    configuration = _configuration()
    checks = {
        "out_of_recovery": not row.recovering,
        "restricted_postgres": _runtime(),
        "https_proxy": bool(settings.HTTPS and settings.TRUSTED_PROXY),
        "oidc_only": settings.LOGIN_MODE == "oidc" and settings.OIDC is not None,
        "required_authentication_context": bool(settings.OIDC and settings.OIDC.acr.strip()),
        **_people(),
    }
    return proofs.seal(
        {
            "schema": READINESS,
            "checked_at": int(time.time()),
            "checks": checks,
            "configuration": configuration,
            "current_policy": row.policy["sha256"] if policy else None,
            "settings_match": policy is None or policy["configuration"] == configuration,
            "eligible": all(checks.values()),
        },
        settings.SIGNER,
    )


@transaction.atomic
def activate(report, ticket, replace=None):
    rules.identifier(ticket, "change ticket")
    row = Installation.objects.select_for_update().get(pk=1)
    previous = row.policy["sha256"] if _policy(row) else None
    require(previous == replace, "Pin the current production policy digest when replacing it.")
    body = proofs.unseal(report, settings.PUBLIC_KEY, READINESS)
    require(
        not row.recovering and body["eligible"] is True and all(_people().values()),
        "Complete all production checks before locking.",
    )
    require(
        body["current_policy"] == previous
        and body["configuration"] == _configuration()
        and 0 <= time.time() - body["checked_at"] <= 600,
        "Run the check against these settings again.",
    )
    row.policy = proofs.seal(
        {
            "schema": POLICY,
            "previous": previous,
            "configuration": body["configuration"],
            "ticket": ticket,
            "check": report["sha256"],
            "at": journal.stamp(timezone.now()),
        },
        settings.SIGNER,
    )
    row.save(update_fields=["policy"])
    Session.objects.all().delete()
    for key in Workspace.objects.order_by("pk").values_list("pk", flat=True):
        with journal.locked(key) as ws:
            journal.record(
                ws, "operator", "production.locked", ws.pk, {"policy": row.policy["sha256"], "ticket": ticket}
            )
    return row.policy


def _state(row):
    policy = _policy(row)
    # Digest only. Never export passwords, subjects or names in a restore point.
    auth = list(
        get_user_model()
        .objects.order_by("pk")
        .values_list("pk", "username", "password", "is_staff", "is_active")
    )
    identities = list(Identity.objects.order_by("user_id").values_list("user_id", "issuer", "subject"))
    heads = list(Workspace.objects.order_by("pk").values_list("id", "head", "sequence"))
    return sha256_json(
        {
            "heads": [[str(pk), head, seq] for pk, head, seq in heads],
            "access": [auth, identities],
            "policy": row.policy["sha256"] if policy else None,
        }
    )


def checkpoint(*, snapshot=False):
    # The dump imports this transaction's view. Appends during a long dump do
    # not shift the recovery point or force a maintenance window.
    with transaction.atomic():
        if snapshot:
            require(connection.vendor == "postgresql" and not sys.stdin.isatty(), "Use the backup wrapper.")
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL idle_in_transaction_session_timeout='30min'")
                cursor.execute("SELECT pg_export_snapshot()")
                name = cursor.fetchone()[0]
        row = Installation.objects.get(pk=1)
        require(
            not row.recovering, "Use the independently retained checkpoint from the primary installation."
        )
        receipt = proofs.seal(
            {"schema": SNAPSHOT, "at": journal.stamp(timezone.now()), "state": _state(row)}, settings.SIGNER
        )
        if snapshot:
            print(name, flush=True)
            print(json.dumps(receipt, sort_keys=True), flush=True)
            require(sys.stdin.buffer.readline(16) == b"done\n", "Database dump did not finish.")
            return None
        return receipt


@transaction.atomic
def accept_restore(receipt, ticket):
    """One transaction verifies all heads, withdraws old credentials and pauses live workspaces."""
    rules.identifier(ticket, "incident ticket")
    row = Installation.objects.select_for_update().get(pk=1)
    require(row.recovering, "This installation is not waiting for recovery.")
    original = proofs.unseal(receipt, settings.PUBLIC_KEY, SNAPSHOT)
    require(
        original["state"] == _state(row),
        "Recovery state differs from the external checkpoint. Keep this stack offline.",
    )
    count = paused = 0
    for pk in Workspace.objects.order_by("pk").values_list("pk", flat=True):
        operations.inspect_workspace(pk)
        with journal.locked(pk) as ws:
            for key in AccessKey.objects.filter(workspace=ws, revoked_at=None):
                access._revoke(ws, "operator", key)
                count += 1
            journal.record(
                ws,
                "operator",
                "recovery.accepted",
                ws.pk,
                {"ticket": ticket, "checkpoint": receipt["sha256"]},
            )
            if not ws.demo:
                journal.record(
                    ws, "operator", "control.placed", uuid4(), {"ticket": ticket, "category": "pause"}
                )
                paused += 1
    Session.objects.all().delete()
    row.recovering = False
    row.save(update_fields=["recovering"])
    return {"revoked_keys": count, "paused_workspaces": paused, "checkpoint": receipt["sha256"]}
