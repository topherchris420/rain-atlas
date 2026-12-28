"""Workspace incident pauses and preservation holds live in the signed log.

All transitions and enforcement use the same workspace lock as the operation
they protect. Each matter remains in force until its own release is countersigned.
"""

from dataclasses import dataclass
from uuid import uuid4

from . import access, journal, rules
from .models import Event, Member
from .proofs import check

NAMES = {"pause": "Release pause", "preserve": "Evidence hold"}
PLACERS = {
    "pause": {access.Role.OWNER, access.Role.REVIEWER},
    "preserve": {access.Role.OWNER, access.Role.AUDITOR},
}
REVIEW = {access.Role.REVIEWER}
KINDS = ("control.placed", "control.requested", "control.cancelled", "control.cleared")


@dataclass
class Matter:
    category: str
    ticket: str
    placed: Event
    change: Event | None = None

    @property
    def title(self):
        return NAMES[self.category]

    @property
    def pin(self):
        return (self.change or self.placed).digest

    @property
    def pending(self):
        return self.change is not None and self.change.kind == "control.requested"

    @property
    def request_ticket(self):
        return self.change.receipt["body"]["data"]["ticket"] if self.pending else ""


def active(ws):
    matters = {}
    events = Event.objects.filter(workspace=ws, kind__in=KINDS, number__lte=ws.sequence)
    for event in events.order_by("number").iterator():
        data = journal.checked(event, workspace=ws)
        key = event.resource
        if event.kind == "control.placed":
            check(key not in matters and data["category"] in NAMES)
            matters[key] = Matter(data["category"], data["ticket"], event)
            continue
        check(key in matters)
        item = matters[key]
        check(data["previous"] == item.pin and data["category"] == item.category)
        check(item.pending == (event.kind != "control.requested"))
        if event.kind == "control.cleared":
            check(event.actor != item.change.actor and data["ticket"] == item.request_ticket)
            del matters[key]
        else:
            item.change = event
    return list(matters.values())


def counts(ws):
    items = active(ws)
    return {k: sum(m.category == k for m in items) for k in NAMES}


def place(workspace_id, user, category, ticket):
    rules.require(category in NAMES, "Choose a workspace control.")
    rules.identifier(ticket, "matter ID")
    with journal.locked(workspace_id) as ws:
        actor = access.authorize(ws, user, PLACERS[category])
        if any(m.category == category and m.ticket == ticket for m in active(ws)):
            raise access.Conflict("This matter is already active.")
        return journal.record(
            ws, actor.actor, "control.placed", uuid4(), {"category": category, "ticket": ticket}
        )


def transition(workspace_id, user, operation, pin, ticket=""):
    rules.require(operation in ("request", "cancel", "clear"), "Choose a valid control action.")
    rules.digest(pin, "current control pin")
    with journal.locked(workspace_id) as ws:
        actor = access.authorize(ws, user, REVIEW if operation == "clear" else access.OWNER)
        item = next((m for m in active(ws) if m.pin == pin), None)
        if not item or item.pending != (operation != "request"):
            raise access.Conflict("This control changed. Refresh and check the current request.")
        if operation == "request":
            rules.identifier(ticket, "change ticket")
            kind = "control.requested"
        else:
            ticket = item.request_ticket
            kind = "control.cancelled"
            if operation == "clear":
                rules.require(
                    item.change.actor != actor.actor, "A different person must confirm this request."
                )
                # A revoked or demoted owner cannot leave behind an executable request.
                owner = Member.objects.filter(workspace=ws, role=access.Role.OWNER, user__is_active=True)
                sponsor = next((m for m in owner if access.person(m.user_id) == item.change.actor), None)
                rules.require(sponsor is not None, "An active owner must cancel and replace this request.")
                access.check_role(ws, sponsor.user_id, access.Role.OWNER)
                kind = "control.cleared"
        return journal.record(
            ws,
            actor.actor,
            kind,
            item.placed.resource,
            {"category": item.category, "ticket": ticket, "previous": pin},
        )
