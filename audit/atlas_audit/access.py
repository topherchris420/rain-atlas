"""Authorize both human sessions and scoped service credentials at transaction time."""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import journal
from .engine.canonical import sha256_json
from .models import AccessKey, Event, Member, Workspace
from .proofs import check
from .rules import Refusal, identifier, require

Role = Member.Role
Scope = AccessKey.Scope
OWNER = {Role.OWNER}
WRITE = {Role.OWNER, Role.ENGINEER}
DETAIL = {Role.OWNER, Role.REVIEWER}
ALL = {*DETAIL, *WRITE, Role.AUDITOR}


class Conflict(Refusal):
    """The prior state cannot be overwritten or a retry differed."""


class Gone(Refusal):
    """An operator has retired the requested data."""


@dataclass(frozen=True)
class Subject:
    actor: str
    sponsor: str
    permission: str


def person(uid):
    return f"user:{uid}"


def check_role(ws, uid, role):
    """An edited membership index alone cannot confer privileges."""
    target = person(uid)
    change = (
        Event.objects.filter(
            workspace=ws,
            resource=ws.pk,
            kind__in=("membership.changed", "account.disabled"),
            receipt__body__data__target=target,
        )
        .order_by("-number")
        .first()
    )
    if change:
        data = journal.checked(change, workspace=ws, resource=ws.pk)
        check(change.kind == "membership.changed" and data["target"] == target and data["role"] == role)
    else:
        creation = Event.objects.filter(workspace=ws, number=1).first()
        check(creation is not None)
        journal.checked(creation, workspace=ws, resource=ws.pk, kind="workspace.created")
        check(creation.actor == target and role == Role.OWNER)


def _key_record(key):
    return {
        "scope": key.scope,
        "expires_at": journal.stamp(key.expires_at),
        "binding": sha256_json([str(key.pk), key.name, key.secret_digest]),
    }


def check_key(ws, key):
    events = list(Event.objects.filter(workspace=ws, resource=key.pk).order_by("number"))
    check(len(events) == (2 if key.revoked_at else 1))
    issued = journal.checked(events[0], workspace=ws, resource=key.pk, kind="key.issued")
    check(events[0].actor == person(key.sponsor_id) and issued == _key_record(key))
    if key.revoked_at:
        journal.checked(events[1], workspace=ws, resource=key.pk, kind="key.revoked")


def inspect_access(ws):
    """Replay current workspace authorization against immutable changes, including removals."""
    roles = {}
    disabled = set()
    for entry in Event.objects.filter(workspace=ws, resource=ws.pk).order_by("number"):
        info = journal.checked(entry, workspace=ws)
        if entry.kind == "workspace.created":
            roles[entry.actor] = Role.OWNER
        elif entry.kind == "membership.changed":
            target = info["target"]
            check(roles.get(target) == info["previous"])
            if info["role"] == "remove":
                roles.pop(target)
            else:
                roles[target] = info["role"]
        elif entry.kind == "account.disabled":
            disabled.add(info["target"])
    actual = {person(m.user_id): m.role for m in Member.objects.filter(workspace=ws)}
    check(actual == roles)
    members = Member.objects.filter(workspace=ws, user__is_active=True)
    check(members.filter(role=Role.OWNER).exists())
    check(not disabled.intersection(person(m.user_id) for m in members))
    keys = AccessKey.objects.filter(workspace=ws)
    check(keys.count() == Event.objects.filter(workspace=ws, kind="key.issued").count())
    for key in keys:
        check_key(ws, key)


def authorize(ws, identity, roles=ALL, *, scope=None):
    if isinstance(identity, AccessKey):
        if not scope:
            raise PermissionDenied
        key = AccessKey.objects.filter(
            pk=identity.pk,
            workspace=ws,
            scope=scope,
            secret_digest=identity.secret_digest,
            revoked_at=None,
            expires_at__gt=timezone.now(),
            sponsor__is_active=True,
        ).first()
        if (
            key is None
            or not Member.objects.filter(workspace=ws, user_id=key.sponsor_id, role=Role.OWNER).exists()
        ):
            raise PermissionDenied
        check_key(ws, key)
        check_role(ws, key.sponsor_id, Role.OWNER)
        return Subject(f"key:{key.pk}", person(key.sponsor_id), key.scope)
    if not identity or not identity.is_authenticated:
        raise PermissionDenied
    membership = Member.objects.filter(workspace=ws, user_id=identity.pk, user__is_active=True).first()
    if not membership or membership.role not in roles:
        raise PermissionDenied
    check_role(ws, identity.pk, membership.role)
    actor = person(identity.pk)
    return Subject(actor, actor, membership.role)


@transaction.atomic
def create_workspace(user, slug, name, *, demo=False):
    if not user.is_active or not user.is_staff:
        raise PermissionDenied
    slug = slug.strip()
    name = name.strip()
    require(
        re.fullmatch(r"[a-z][a-z0-9-]{1,51}", slug),
        "The workspace ID must start with a lowercase letter and use 2 to 52 lowercase letters, numbers or hyphens.",
    )
    require(1 <= len(name) <= 80 and name.isprintable(), "Use a workspace name up to 80 characters.")
    if Workspace.objects.filter(slug=slug).exists():
        raise Conflict("Choose a different workspace ID.")
    ws = Workspace.objects.create(slug=slug, name=name, demo=demo)
    Member.objects.create(workspace=ws, user=user, role=Role.OWNER)
    journal.record(ws, person(user.pk), "workspace.created", ws.pk, journal.origin(ws))
    return ws


def set_member(workspace_id, admin, username, role):
    with journal.locked(workspace_id) as ws:
        operator = authorize(ws, admin, OWNER)
        require(role in [*Role.values, "remove"], "Choose a valid workspace role.")
        target = get_user_model().objects.filter(username=username, is_active=True).first()
        require(target is not None, "Use an active, locally provisioned account.")
        old = Member.objects.filter(workspace=ws, user=target).first()
        if old:
            check_role(ws, target.pk, old.role)
        before = old.role if old else None
        if before == role or (role == "remove" and old is None):
            raise Conflict("That change is already in effect.")
        if before == Role.OWNER:
            require(
                Member.objects.filter(workspace=ws, role=Role.OWNER, user__is_active=True)
                .exclude(user=target)
                .exists(),
                "Assign another active owner first.",
            )
            keys = AccessKey.objects.filter(workspace=ws, sponsor=target, revoked_at=None)
            for key in keys:
                _revoke(ws, operator.actor, key)
        if role == "remove":
            old.delete()
        else:
            Member.objects.update_or_create(workspace=ws, user=target, defaults={"role": role})
        return journal.record(
            ws,
            operator.actor,
            "membership.changed",
            ws.pk,
            {"target": person(target.pk), "previous": before, "role": role},
        )


def credential(raw):
    if not re.fullmatch(r"ata_[A-Za-z0-9_-]{43}", raw):
        return None
    digest = hashlib.sha256(raw.encode("ascii")).hexdigest()
    return AccessKey.objects.filter(
        secret_digest=digest, revoked_at=None, expires_at__gt=timezone.now(), sponsor__is_active=True
    ).first()


def issue(workspace_id, admin, name, scope, days, *, key_id=None):
    identifier(name, "key label")
    require(scope in Scope.values, "Choose a supported permission.")
    require(type(days) is int and 1 <= days <= 90, "Choose an expiration of 1 to 90 days.")
    with journal.locked(workspace_id) as ws:
        owner = authorize(ws, admin, OWNER)
        if key_id and AccessKey.objects.filter(pk=key_id).exists():
            raise Conflict("That credential was already issued. Revoke it if the original secret was lost.")
        raw = "ata_" + secrets.token_urlsafe(32)
        key = AccessKey.objects.create(
            id=key_id or uuid4(),
            name=name,
            workspace=ws,
            scope=scope,
            sponsor=admin,
            expires_at=timezone.now() + timedelta(days=days),
            secret_digest=hashlib.sha256(raw.encode("ascii")).hexdigest(),
        )
        journal.record(
            ws,
            owner.actor,
            "key.issued",
            key.pk,
            _key_record(key),
        )
        return key, raw


def _revoke(ws, actor, key):
    if key.revoked_at:
        raise Conflict("The key was already revoked.")
    check_key(ws, key)
    key.revoked_at = timezone.now()
    key.save(update_fields=["revoked_at"])
    return journal.record(ws, actor, "key.revoked", key.pk, {"scope": key.scope})


def revoke_key(workspace_id, admin, key_id):
    with journal.locked(workspace_id) as ws:
        owner = authorize(ws, admin, OWNER)
        key = AccessKey.objects.filter(workspace=ws, pk=key_id).first()
        if not key:
            raise PermissionDenied
        return _revoke(ws, owner.actor, key)


@transaction.atomic
def disable_account(user):
    if not user.is_active:
        raise Conflict("This account is already disabled.")
    if user.is_staff:
        require(
            get_user_model().objects.filter(is_active=True, is_staff=True).exclude(pk=user.pk).exists(),
            "Keep at least one active installation operator.",
        )
    # Lock in a stable order for operators with access to more than one workspace.
    for membership in list(Member.objects.filter(user=user).order_by("workspace_id")):
        with journal.locked(membership.workspace_id) as ws:
            if membership.role == Role.OWNER:
                require(
                    Member.objects.filter(workspace=ws, role=Role.OWNER, user__is_active=True)
                    .exclude(user=user)
                    .exists(),
                    "Transfer each workspace to another active owner first.",
                )
            for key in AccessKey.objects.filter(workspace=ws, sponsor=user, revoked_at=None):
                _revoke(ws, "operator", key)
            journal.record(ws, "operator", "account.disabled", ws.pk, {"target": person(user.pk)})
    user.is_active = False
    user.set_unusable_password()
    user.save(update_fields=["is_active", "password"])
