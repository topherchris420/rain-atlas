"""Operator commands. Access to these functions implies local installation administrator privileges."""

import getpass
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction

from . import access, api, config, examples, journal, operations
from .models import Identity, Installation, Member, Workspace
from .rules import Refusal, identifier, require


def password(user, source):
    if source == "-":
        raw = sys.stdin.buffer.readline(2049)
        require(0 < len(raw) <= 2048, "Missing or excessively long password.")
        value = raw.decode("utf8").rstrip("\r\n")
    elif source:
        value = config.secret_file(Path(source)).decode("utf8").rstrip("\r\n")
    else:
        require(
            sys.stdin.isatty(),
            "Use an interactive terminal or --password-file followed by a private path or - for stdin.",
        )
        value = getpass.getpass("New password (14+ characters) ")
        require(value == getpass.getpass("Repeat new password "), "Passwords did not match.")
    require(len(value) <= 512, "Choose a password with at most 512 characters.")
    try:
        password_validation.validate_password(value, user)
    except ValidationError as exc:
        raise Refusal(" ".join(exc.messages)) from exc
    user.set_password(value)


def new_user(args, *, operator=False):
    user = get_user_model()(username=identifier(args.username, "username"), is_staff=operator)
    if args.sso_only:
        require(not args.password_file, "Choose either a password or SSO only.")
        user.set_unusable_password()
    else:
        password(user, args.password_file)
    return user


def migrate():
    call_command("migrate", interactive=False, verbosity=0)


def initialize(args):
    user = new_user(args, operator=True)
    migrate()
    with transaction.atomic():
        require(
            not get_user_model().objects.exists() and not Workspace.objects.exists(),
            "This database already has an operator or workspace. Use the original keys.",
        )
        user.save()
        if args.example:
            examples.seed(user)
    return {"operator": user.username, "origin": settings.ORIGIN, "practice": args.example}


def _record(user, kind):
    for member in Member.objects.filter(user=user).order_by("workspace_id"):
        with journal.locked(member.workspace_id) as ws:
            journal.record(ws, "operator", kind, ws.pk, {"target": access.person(user.pk)})


def account(args):
    model = get_user_model()
    name = identifier(args.username, "username")
    op = args.operation
    if op == "add":
        require(not model.objects.filter(username=name).exists(), "This account is already provisioned.")
        user = new_user(args, operator=args.operator)
        user.save()
    else:
        user = model.objects.filter(username=name, is_active=True).first()
        require(user is not None, "No active account by that name.")
        if op == "password":
            password(user, args.password_file)
            with transaction.atomic():
                user.save(update_fields=["password"])
                _record(user, "account.password_reset")
        if op == "disable":
            access.disable_account(user)
        if op == "bind":
            require(settings.OIDC, "Configure your OIDC provider first.")
            require(
                args.subject.isascii() and args.subject.isprintable() and 0 < len(args.subject) <= 255,
                "Provide the exact subject from your verified identity provider.",
            )
            with transaction.atomic():
                require(not Identity.objects.filter(user=user).exists(), "The account already has a binding.")
                require(
                    not Identity.objects.filter(issuer=settings.OIDC.issuer, subject=args.subject).exists(),
                    "Subject already in use.",
                )
                Identity.objects.create(user=user, issuer=settings.OIDC.issuer, subject=args.subject)
                _record(user, "account.sso_bound")
    return {"account": user.username, "id": access.person(user.pk), "operation": op}


def doctor(*, quick=False):
    api.ensure_ready()
    installation = Installation.objects.get(pk=1)
    result = []
    for pk in Workspace.objects.order_by("pk").values_list("pk", flat=True):
        if quick:
            with journal.locked(pk) as ws:
                result.append({"slug": ws.slug, "head": ws.head})
        else:
            result.append(operations.inspect_workspace(pk))
    return {
        "verified": "heads" if quick else "full",
        "recovery_pending": installation.recovering,
        "production_policy": installation.policy["sha256"] if installation.policy else None,
        "workspaces": result,
        "origin": settings.ORIGIN,
        "login": settings.LOGIN_MODE,
        "retention_days": settings.RETENTION_DAYS,
        "storage": "postgresql" if config.option("PGHOST") else "sqlite",
    }


def serve(args):
    from waitress import serve as run

    from .deployment import enforce
    from .wsgi import application

    doctor(quick=True)
    enforce(startup=True)
    options = {}
    if settings.TRUSTED_PROXY:
        options = {
            "trusted_proxy": settings.TRUSTED_PROXY,
            "trusted_proxy_count": 1,
            "trusted_proxy_headers": {"x-forwarded-proto", "x-forwarded-for"},
        }
    require(
        not settings.HTTPS or settings.TRUSTED_PROXY,
        "Specify ATLAS_AUDIT_TRUSTED_PROXY for the upstream HTTPS proxy.",
    )
    require(0 < args.port <= 65535, "Choose a valid port.")
    print(f"ATLAS Audit on {settings.ORIGIN}", file=sys.stderr, flush=True)
    run(
        application,
        host="0.0.0.0" if args.container else "127.0.0.1",
        port=args.port,
        threads=config.limit("THREADS", 6, 64),
        channel_timeout=60,
        connection_limit=128,
        max_request_header_size=32768,
        max_request_body_size=settings.DATA_UPLOAD_MAX_MEMORY_SIZE,
        expose_tracebacks=False,
        ident="ATLAS",
        clear_untrusted_proxy_headers=True,
        **options,
    )
