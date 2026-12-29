"""Atomic, per-workspace audit history and encrypted private records."""

import hmac
from contextlib import contextmanager
from datetime import UTC
from uuid import UUID

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from .engine.canonical import canonical_bytes
from .models import Event, Vault, Workspace
from .proofs import BEGIN, EVENT, IntegrityError, check, decrypt, encrypt, seal, unseal, verify_history


def stamp(at):
    return at.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def checked(event, *, workspace=None, kind=None, resource=None):
    data = unseal(event.receipt, settings.PUBLIC_KEY)
    check(data["sequence"] == event.number and event.digest == event.receipt["sha256"])
    check(data["workspace"] == str(event.workspace_id) and data["at"] == stamp(event.at))
    check(data["actor"] == event.actor and data["kind"] == event.kind and data["units"] == event.units)
    check(data["resource"] == str(event.resource))
    if workspace is not None:
        check(workspace.pk == event.workspace_id)
    if kind is not None:
        check(kind == event.kind)
    if resource is not None:
        check(resource == event.resource)
    return data["data"]


def origin(workspace):
    # Fail closed on a database restored with a different vault key, even before a private read.
    context = b"atlas.audit/workspace/v1\0" + workspace.pk.bytes
    return {
        "slug": workspace.slug,
        "demo": workspace.demo,
        "vault": hmac.digest(settings.DATA_KEY, context, "sha256").hex(),
    }


def check_head(workspace):
    first = Event.objects.filter(workspace=workspace, number=1).first()
    check(first is not None)
    data = checked(first, workspace=workspace, kind="workspace.created", resource=workspace.pk)
    check(data == origin(workspace) and first.receipt["body"]["previous"] == BEGIN)
    last = Event.objects.filter(workspace=workspace).order_by("-number").first()
    checked(last, workspace=workspace)
    check(last.number == workspace.sequence and last.digest == workspace.head)


@contextmanager
def locked(workspace_id):
    # Immediate writer transactions for SQLite, row locks per workspace for PostgreSQL.
    with transaction.atomic():
        workspace = Workspace.objects.select_for_update().get(pk=workspace_id)
        check_head(workspace)
        yield workspace


def record(workspace, actor, kind, resource, data, *, units=0):
    if not connection.in_atomic_block:
        raise RuntimeError("Audit entries must share a transaction with the business operation")
    now = timezone.now()
    if workspace.sequence:
        previous = Event.objects.only("at").get(workspace=workspace, number=workspace.sequence)
        check(now >= previous.at)
    resource = UUID(str(resource))
    number = workspace.sequence + 1
    body = {
        "schema": EVENT,
        "workspace": str(workspace.pk),
        "sequence": number,
        "previous": workspace.head,
        "at": stamp(now),
        "kind": kind,
        "actor": actor,
        "resource": str(resource),
        "data": data,
        "units": units,
    }
    receipt = seal(body, settings.SIGNER)
    event = Event.objects.create(
        workspace=workspace,
        number=number,
        at=now,
        kind=kind,
        actor=actor,
        resource=resource,
        units=units,
        digest=receipt["sha256"],
        receipt=receipt,
    )
    workspace.head = event.digest
    workspace.sequence = number
    workspace.save(update_fields=["head", "sequence"])
    return event


def protect(event, private):
    Vault.objects.create(event=event, ciphertext=encrypt(private, event.digest, settings.DATA_KEY))


def reveal(event):
    try:
        blob = Vault.objects.get(event=event)
    except Vault.DoesNotExist as exc:
        raise IntegrityError("Expected private records were not found.") from exc
    return decrypt(bytes(blob.ciphertext), event.digest, settings.DATA_KEY)


def history(workspace):
    # Take a fixed prefix. A concurrent append can never change any event in this export.
    events = Event.objects.filter(workspace=workspace, number__lte=workspace.sequence).order_by("number")
    for event in events.iterator(chunk_size=200):
        checked(event, workspace=workspace)
        yield event.receipt


def verify(workspace):
    check_head(workspace)
    return verify_history(
        history(workspace), settings.PUBLIC_KEY, expected_head=workspace.head, workspace=str(workspace.pk)
    )


def export_lines(workspace):
    for receipt in history(workspace):
        yield canonical_bytes(receipt) + b"\n"
