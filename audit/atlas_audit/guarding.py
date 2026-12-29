"""Preflight proposed support updates against an operator's dated, identifier-only records."""

from collections import Counter
from datetime import date
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from . import access, controls, journal, proofs, reviews, rules
from .access import Conflict, Gone, Role, Scope, authorize
from .engine.canonical import sha256_json
from .engine.guard import calls, policy
from .engine.review import contract
from .models import Catalog, Event, Screening
from .proofs import check
from .rules import Refusal, require

CATALOG = "atlas.audit/catalog/v1"
CATALOG_JOINS = ("event", "replaced", "purged")
JOINS = ("event", "catalog__event", "catalog__replaced", "catalog__purged", "reviewed", "revoked", "purged")


def today():
    return timezone.now().date()


def context(ws, catalog, day):
    """Use a digest in place of message text. The host owns the template and never sends it here."""
    try:
        contract.fields(catalog, "schema workspace revision as_of cases sources", "catalog")
        require(
            catalog["schema"] == CATALOG and catalog["workspace"] == ws.slug,
            "Check the catalog schema and workspace.",
        )
        require(catalog["as_of"] == day.isoformat(), "Publish a catalog dated today in UTC.")
        require(isinstance(catalog["sources"], list), "Provide sources as a list.")
        sources = []
        for row in catalog["sources"]:
            contract.fields(row, policy.SOURCE.replace("message", "template_sha256"), "source")
            source = dict(row)
            source["message"] = rules.digest(source.pop("template_sha256"), "template digest")
            sources.append(source)
        current = {**catalog, "schema": "atlas.support-context/v1", "sources": sources}
        policy._context(current, day)
        return current
    except Refusal:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise Refusal(
            "Check the catalog fields, identifiers, states, validity dates and template digests."
        ) from exc


def publish(workspace_id, user, catalog, previous):
    with journal.locked(workspace_id) as ws:
        actor = authorize(ws, user, access.OWNER)
        day = today()
        current = context(ws, catalog, day)
        old = active(ws)
        if previous != (old.event.digest if old else ""):
            raise Conflict("The active catalog changed. Reload before replacing it.")
        if old and old.event.receipt["body"]["data"]["revision"] == current["revision"]:
            raise Conflict("Give the new catalog a distinct revision.")
        key = uuid4()
        event = journal.record(
            ws,
            actor.actor,
            "catalog.published",
            key,
            {
                "revision": current["revision"],
                "as_of": day.isoformat(),
                "cases": len(current["cases"]),
                "sources": len(current["sources"]),
                "catalog_sha256": sha256_json(catalog),
                "previous_pin": previous or None,
            },
        )
        journal.protect(event, catalog)
        if old:
            old.replaced = event
            old.save(update_fields=["replaced"])
        return Catalog.objects.create(workspace=ws, id=key, event=event)


def checked_catalog(ws, catalog):
    data = journal.checked(catalog.event, workspace=ws, resource=catalog.pk, kind="catalog.published")
    check(catalog.workspace_id == ws.pk)
    if catalog.replaced_id:
        replacement = journal.checked(catalog.replaced, workspace=ws, kind="catalog.published")
        check(
            replacement["previous_pin"] == catalog.event.digest
            and catalog.replaced.number > catalog.event.number
        )
    if catalog.purged_id:
        info = journal.checked(catalog.purged, workspace=ws, resource=catalog.pk, kind="catalog.purged")
        check(info["catalog_pin"] == catalog.event.digest)
    reviews.timeline(ws, catalog, [catalog.event, catalog.purged])
    return data


def active(ws):
    item = Catalog.objects.select_related(*CATALOG_JOINS).filter(workspace=ws, replaced=None).first()
    latest = Event.objects.filter(workspace=ws, kind="catalog.published").order_by("-number").first()
    check((item.event_id if item else None) == (latest.pk if latest else None))
    if item:
        checked_catalog(ws, item)
    return item


def require_current(ws, catalog, pin):
    if (
        not catalog
        or catalog.purged_id
        or catalog.replaced_id
        or catalog.event.receipt["body"]["data"]["as_of"] != today().isoformat()
    ):
        raise Gone("This catalog is missing, expired or superseded. Ask an owner for today's revision.")
    rules.digest(pin, "catalog pin")
    if pin != catalog.event.digest:
        raise Conflict("The catalog pin changed. Review the current revision.")
    check(active(ws).pk == catalog.pk)


def _prepare(proposals):
    # Keep only the typed projection, discard provider IDs and the original argument encoding.
    if isinstance(proposals, dict) and proposals.get("schema") == calls.SCHEMA:
        return {
            "schema": "atlas.support-requests/v1",
            "requests": calls.project(proposals, limit=policy.MAX_ROWS),
        }
    return proposals


def _evaluate(ws, catalog, proposals):
    info = checked_catalog(ws, catalog)
    day = date.fromisoformat(info["as_of"])
    records = journal.reveal(catalog.event)
    check(info["catalog_sha256"] == sha256_json(records))
    trusted = context(ws, records, day)
    try:
        minimal = _prepare(proposals)
        result = policy.screen(trusted, minimal, day=day, synthetic=ws.demo)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise Refusal(
            "Check the request IDs and fields. Supply a complete batch of 1 to 2,048 supported calls or proposals."
        ) from exc
    return result["items"], minimal


def outcomes(items):
    return [
        {"request_id": row["request"]["request_id"], "status": row["status"], "reasons": row["reasons"]}
        for row in items
    ]


def summarize(items):
    rows = outcomes(items)
    return {
        "requests": len(rows),
        "blocked": sum(row["status"] == "BLOCKED" for row in rows),
        "reasons": dict(Counter(reason for row in rows for reason in row["reasons"])),
        "outcomes_sha256": sha256_json(rows),
    }


def screen(workspace_id, identity, *, catalog_pin, proposals, idempotency):
    with journal.locked(workspace_id) as ws:
        subject = authorize(ws, identity, access.WRITE, scope=Scope.SCREEN)
        catalog = active(ws)
        require_current(ws, catalog, catalog_pin)
        request_id = reviews.request_key(ws, subject, idempotency)
        items, minimal = _evaluate(ws, catalog, proposals)
        request_digest = sha256_json(proposals)
        old = Screening.objects.select_related(*JOINS).filter(workspace=ws, idempotency=request_id).first()
        if old:
            data = checked(ws, old)
            if old.purged_id:
                raise Gone("This screening was removed.")
            if (
                old.catalog_id != catalog.pk
                or data["request_sha256"] != request_digest
                or old.event.actor != subject.actor
            ):
                raise Conflict("Idempotency key already used with different input.")
            check(data["result"] == summarize(items))
            return old, outcomes(items), False
        key = uuid4()
        event = journal.record(
            ws,
            subject.actor,
            "screening.checked",
            key,
            {
                "catalog_pin": catalog_pin,
                "as_of": today().isoformat(),
                "sponsor": subject.sponsor,
                "request_sha256": request_digest,
                "projection_sha256": sha256_json(minimal),
                "idempotency": request_id,
                "result": summarize(items),
            },
            units=0 if ws.demo else len(items),
        )
        check(event.at.date().isoformat() == catalog.event.receipt["body"]["data"]["as_of"])
        journal.protect(event, minimal)
        row = Screening.objects.create(
            workspace=ws, id=key, event=event, catalog=catalog, idempotency=request_id
        )
        return row, outcomes(items), True


def checked(ws, row):
    check(row.workspace_id == ws.pk)
    catalog = checked_catalog(ws, row.catalog)
    data = journal.checked(row.event, workspace=ws, resource=row.pk, kind="screening.checked")
    check(data["catalog_pin"] == row.catalog.event.digest and data["as_of"] == catalog["as_of"])
    check(
        data["idempotency"] == row.idempotency
        and row.event.units == (0 if ws.demo else data["result"]["requests"])
    )
    for event, kind in [(row.reviewed, "reviewed"), (row.revoked, "revoked"), (row.purged, "purged")]:
        if event:
            info = journal.checked(event, workspace=ws, resource=row.pk, kind="screening." + kind)
            check(info["screening_pin"] == row.event.digest)
    if row.reviewed_id:
        check(row.reviewed.actor not in (row.event.actor, data["sponsor"]))
    if row.revoked_id:
        check(row.reviewed_id and row.revoked.receipt["body"]["data"]["review_pin"] == row.reviewed.digest)
    reviews.timeline(ws, row, [row.event, row.reviewed, row.revoked, row.purged])
    return data


def status(row):
    if row.purged_id or row.catalog.purged_id:
        return "PURGED"
    if row.revoked_id:
        return "REVOKED"
    if row.catalog.replaced_id or row.event.receipt["body"]["data"]["as_of"] != today().isoformat():
        return "EXPIRED"
    if row.reviewed_id:
        return "REVIEWED"
    totals = row.event.receipt["body"]["data"]["result"]
    return "BLOCKED" if totals["blocked"] == totals["requests"] else "PENDING"


def replay(ws, row):
    data = checked(ws, row)
    if row.purged_id or row.catalog.purged_id:
        raise Gone("These private records have been removed.")
    proposals = journal.reveal(row.event)
    check(sha256_json(proposals) == data["projection_sha256"])
    items, _ = _evaluate(ws, row.catalog, proposals)
    check(summarize(items) == data["result"])
    selected = []
    if row.reviewed_id:
        selected = journal.reveal(row.reviewed)["selected"]
        review = row.reviewed.receipt["body"]["data"]
        check(sha256_json(selected) == review["selected_sha256"] and review["selected"] == len(selected))
        check(set(selected) <= eligible(items))
    return items, selected


def eligible(items):
    return {r["request"]["request_id"] for r in items if r["status"] == "IN_REVIEW"}


def review(workspace_id, user, screening_id, *, pin, ticket, selected, revoke=False):
    rules.identifier(ticket, "ticket ID")
    with journal.locked(workspace_id) as ws:
        actor = authorize(ws, user, {Role.REVIEWER, Role.OWNER} if revoke else {Role.REVIEWER})
        row = Screening.objects.select_related(*JOINS).get(workspace=ws, pk=screening_id)
        data = checked(ws, row)
        if pin != row.event.digest or status(row) != ("REVIEWED" if revoke else "PENDING"):
            raise Conflict("This batch is no longer available for that decision.")
        require_current(ws, row.catalog, data["catalog_pin"])
        info = {"screening_pin": pin, "ticket": ticket}
        if revoke:
            info["review_pin"] = row.reviewed.digest
            field = "revoked"
        else:
            if actor.actor in (data["sponsor"], row.event.actor):
                raise PermissionDenied
            items, _ = replay(ws, row)
            require(
                len(set(selected)) == len(selected) and set(selected) <= eligible(items),
                "Choose only eligible requests.",
            )
            selected = sorted(selected)
            info.update(selected=len(selected), selected_sha256=sha256_json(selected))
            field = "reviewed"
        event = journal.record(ws, actor.actor, "screening." + field, row.pk, info)
        if not revoke:
            journal.protect(event, {"selected": selected})
        setattr(row, field, event)
        row.save(update_fields=[field])
        return row


def drafts(workspace_id, key, *, screening_id, catalog_pin, nonce):
    """Return fresh template references only. Never construct a destination, execute a tool or send a message."""
    rules.identifier(nonce, "nonce")
    require(len(nonce) >= 16, "Specify a fresh nonce.")
    with journal.locked(workspace_id) as ws:
        actor = authorize(ws, key, set(), scope=Scope.SCREEN)
        row = Screening.objects.select_related(*JOINS).get(workspace=ws, pk=screening_id)
        data = checked(ws, row)
        if actor.sponsor != data["sponsor"] or not row.event.actor.startswith("key:"):
            raise PermissionDenied
        require_current(ws, row.catalog, catalog_pin)
        state = status(row)
        refs = []
        if state == "REVIEWED" and controls.counts(ws)["pause"]:
            state = "PAUSED"
        if state == "REVIEWED" and not ws.demo:
            items, selected = replay(ws, row)
            for item in items:
                req = item["request"]
                if req["request_id"] in selected:
                    case, source = item["case"], item["source"]
                    refs.append(
                        {
                            "request_id": req["request_id"],
                            "case_id": case["case_id"],
                            "recipient_id": case["recipient_id"],
                            "template_id": source["template_id"],
                            "template_sha256": source["message"],
                            "evidence_id": source["evidence_id"],
                        }
                    )
        issued = journal.record(
            ws,
            actor.actor,
            "drafts.checked",
            uuid4(),
            {
                "screening_pin": row.event.digest,
                "nonce_sha256": sha256_json(nonce),
                "state": state,
                "returned": len(refs),
                "references_sha256": sha256_json(refs),
            },
        )
        check(issued.at.date().isoformat() == data["as_of"])
        return proofs.seal(
            {
                "schema": "atlas.audit/drafts/v1",
                "workspace": str(ws.pk),
                "nonce": nonce,
                "screening": str(row.pk),
                "screening_pin": row.event.digest,
                "catalog_pin": catalog_pin,
                "at": journal.stamp(issued.at),
                "head": ws.head,
                "status": state,
                "example": ws.demo,
                "references": refs,
            },
            settings.SIGNER,
        )
