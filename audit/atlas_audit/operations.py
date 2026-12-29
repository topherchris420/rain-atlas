"""Customer-run verification, signed usage statements and explicit retention controls."""

from collections import Counter
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db.models import Q
from django.utils import timezone

from . import access, billing, config, controls, guarding, journal, proofs, reviews
from .engine.canonical import sha256_json
from .models import Catalog, Event, Run, Screening, Suite, Throttle, Vault
from .proofs import check
from .rules import require


def counters():
    return dict(builds=0, cases=0, batches=0, requests=0, units=0)


def _add(counts, entry, demo):
    kind = entry["kind"]
    if kind == "run.submitted":
        value = entry["data"]["result"]["metrics"]["cases"]
        counts["builds"] += 1
        counts["cases"] += value
    elif kind == "screening.checked":
        value = entry["data"]["result"]["requests"]
        counts["batches"] += 1
        counts["requests"] += value
    else:
        value = 0
    check(entry["units"] == (0 if demo else value))
    counts["units"] += entry["units"]


def activity(ws, period):
    start, end = billing.month(period)
    totals = counters()
    daily = {}
    events = Event.objects.filter(
        workspace=ws, at__gte=start, at__lt=end, kind__in=["run.submitted", "screening.checked"]
    ).order_by("number")
    for event in events.iterator():
        journal.checked(event, workspace=ws)
        entry = event.receipt["body"]
        day = entry["at"][:10]
        _add(totals, entry, ws.demo)
        _add(daily.setdefault(day, counters()), entry, ws.demo)
    return totals, daily


def _seller():
    return proofs.public_key(config.secret_file(settings.BASE_DIR / "seller-public.pem"))


def _latest(ws, kind, period, live):
    last = (
        Event.objects.filter(
            workspace=ws,
            kind=kind,
            receipt__body__data__period=period,
            receipt__body__data__live=live,
        )
        .order_by("-number")
        .first()
    )
    return journal.checked(last, workspace=ws, kind=kind) if last else None


def invoice_state(ws, period):
    return _latest(ws, "invoice.verified", period, True) or _latest(ws, "invoice.verified", period, False)


def _request(ws, period, offer, seller):
    start, end = billing.month(period)
    require(
        not ws.demo and ws.created_at < end and start <= timezone.now(),
        "Choose an existing month in a non-practice workspace.",
    )
    return billing.service_request(offer, settings.PUBLIC_KEY, seller, str(ws.pk), period)


def request_invoice(workspace_id, user, period, offer, *, confirm=False):
    """A signed request is a download. The owner chooses whether to share it."""
    with journal.locked(workspace_id) as ws:
        actor = access.authorize(ws, user, access.OWNER)
        try:
            request = _request(ws, period, offer, _seller())
        except (proofs.IntegrityError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise access.Refusal("Check the service offer, month, workspace and trusted seller.") from exc
        old = _latest(ws, "service.requested", period, request["live"])
        existing = _latest(ws, "invoice.verified", period, request["live"])
        for item in (old, existing):
            if item and item["order"] != request["order"]:
                raise access.Conflict(
                    "Different terms already exist for this month. Reconcile them with the seller."
                )
        if not confirm:
            return offer["body"]
        statement = proofs.seal(request, settings.SIGNER)
        if not old:
            journal.record(
                ws,
                actor.actor,
                "service.requested",
                uuid4(),
                {
                    "period": period,
                    "order": request["order"],
                    "seller": request["seller"],
                    "live": request["live"],
                    "request_sha256": statement["sha256"],
                },
            )
        else:
            check(old["request_sha256"] == statement["sha256"])
        return statement


def _check_invoice(ws, actor, period, purchase, report):
    order, notice = purchase
    seller = _seller()
    try:
        if "signature" in order:
            request = _request(ws, period, order, seller)
            report = proofs.seal(request, settings.SIGNER)
            original = _latest(ws, "service.requested", period, request["live"])
            check(original and original["request_sha256"] == report["sha256"])
            order = order["body"]
        proposal = billing.invoice(order, report, settings.PUBLIC_KEY)
        confirmed = billing.verify_notice(notice, seller, proposal)
        last = _latest(ws, "invoice.verified", period, confirmed["live"])
        if last:
            check(last["order"] == confirmed["order"] and last["seller"] == proofs.fingerprint(seller))
            check(last["invoice_sha256"] == sha256_json(confirmed["invoice_id"]))
            check(last["checked_at"] <= confirmed["checked_at"])
            check(last["status"] != "paid" or confirmed["status"] == "paid")
        pending = _latest(ws, "service.requested", period, confirmed["live"])
        if pending:
            check(pending["order"] == confirmed["order"])
    except (proofs.IntegrityError, ValueError, TypeError, KeyError, RecursionError) as exc:
        raise access.Refusal(
            "Invoice verification failed. Check the original order, month, seller and notice age."
        ) from exc
    if not last or last["notice_sha256"] != notice["sha256"]:
        journal.record(
            ws,
            actor.actor,
            "invoice.verified",
            uuid4(),
            {
                "period": period,
                "seller": proofs.fingerprint(seller),
                "notice_sha256": notice["sha256"],
                "order": confirmed["order"],
                "invoice_sha256": sha256_json(confirmed["invoice_id"]),
                "status": confirmed["status"],
                "live": confirmed["live"],
                "checked_at": confirmed["checked_at"],
            },
        )
    return confirmed


def statement(workspace_id, user, period, *, purchase=None):
    """A stable digest for each closed UTC month. Never send usage automatically."""
    start, end = billing.month(period)
    with journal.locked(workspace_id) as ws:
        subject = access.authorize(ws, user, {access.Role.OWNER, access.Role.AUDITOR})
        now = timezone.now()
        require(start <= now and ws.created_at < end, "Choose a month since the workspace was created.")
        # Verify the complete prefix including non-usage events. The public report carries
        # aggregate counts, a workspace UUID and a checkpoint only.
        journal.verify(ws)
        totals, _ = activity(ws, period)
        head = Event.objects.filter(workspace=ws, at__lt=end).order_by("-number").first()
        check(head is not None)
        data = {
            "schema": billing.USAGE,
            "workspace": str(ws.pk),
            "period": period,
            "example": ws.demo,
            "closed": end <= now,
            "meter": billing.METER,
            "head": head.digest,
            "sequence": head.number,
            **totals,
        }
        report = proofs.seal(data, settings.SIGNER)
        if purchase:
            access.authorize(ws, user, access.OWNER)
            return _check_invoice(ws, subject, period, purchase, report)
        journal.record(
            ws,
            subject.actor,
            "usage.exported",
            uuid4(),
            {
                "period": period,
                "closed": data["closed"],
                "statement_sha256": report["sha256"],
            },
        )
        return report


def export_history(workspace_id, user):
    with journal.locked(workspace_id) as ws:
        subject = access.authorize(ws, user, {access.Role.OWNER, access.Role.AUDITOR})
        journal.verify(ws)
        journal.record(ws, subject.actor, "history.exported", uuid4(), {"previous_head": ws.head})
        return ws


def monthly_review(workspace_id, user, period):
    """Review a fixed prefix without blocking new submissions during signature verification."""
    from . import monthly
    from .engine.canonical import sha256_bytes

    roles = {access.Role.OWNER, access.Role.AUDITOR}
    with journal.locked(workspace_id) as ws:
        access.authorize(ws, user, roles)
        start, end = billing.month(period)
        now = timezone.now()
        require(start <= now and ws.created_at < end, "Choose a month since the workspace was created.")
        snapshot = {
            "schema": monthly.SCHEMA,
            "period": period,
            "through": ws.sequence,
            "head": ws.head,
            "as_of": journal.stamp(now),
        }
    report_id = uuid4()
    raw = monthly.render(journal.history(ws), settings.PUBLIC_KEY, str(ws.pk), str(report_id), snapshot)
    with journal.locked(workspace_id) as current:
        actor = access.authorize(current, user, roles)
        anchor = Event.objects.get(workspace=current, number=ws.sequence)
        journal.checked(anchor, workspace=current)
        check(anchor.digest == ws.head and current.sequence >= ws.sequence)
        event = journal.record(
            current,
            actor.actor,
            "report.exported",
            report_id,
            {**snapshot, "report_sha256": sha256_bytes(raw)},
        )
        check(event.at >= now)
    return raw, event


def _private_keys(ws, model, joins):
    return model.objects.filter(workspace=ws, purged=None).select_related(*joins).order_by("event_id")


def _remove(ws, row, kind, *events):
    for event in events:
        if event is not None:
            count, _ = Vault.objects.filter(event=event).delete()
            check(count == 1)
    row.purged = journal.record(
        ws,
        "operator",
        kind + ".purged",
        row.pk,
        {
            kind + "_pin": row.event.digest,
            "retention_days": settings.RETENTION_DAYS,
        },
    )
    row.save(update_fields=["purged"])


def prune(workspace_id, *, apply=False):
    """Dry run by default. Never remove signed events or a reference needed for an unexpired replay."""
    before = timezone.now() - timedelta(days=settings.RETENTION_DAYS)
    count = Counter()
    with journal.locked(workspace_id) as ws:
        journal.verify(ws)
        held = controls.counts(ws)["preserve"]
        require(not (apply and held), "Evidence hold active. Pruning is disabled for this workspace.")
        runs = (
            _private_keys(ws, Run, reviews.RUN_JOINS)
            .filter(event__at__lt=before)
            .exclude(Q(decision__at__gte=before) | Q(revoked__at__gte=before))
        )
        screenings = (
            _private_keys(ws, Screening, guarding.JOINS)
            .filter(event__at__lt=before)
            .exclude(Q(reviewed__at__gte=before) | Q(revoked__at__gte=before))
        )
        protected_suites = set(
            Run.objects.filter(workspace=ws, purged=None)
            .exclude(pk__in=runs.values("pk"))
            .values_list("suite_id", flat=True)
        )
        protected_catalogs = set(
            Screening.objects.filter(workspace=ws, purged=None)
            .exclude(pk__in=screenings.values("pk"))
            .values_list("catalog_id", flat=True)
        )
        for run in runs.iterator(chunk_size=50):
            count["runs"] += 1
            reviews.check_run(ws, run)
            if apply:
                _remove(ws, run, "run", run.event)
        for row in screenings.iterator(chunk_size=50):
            count["screenings"] += 1
            guarding.checked(ws, row)
            if apply:
                _remove(ws, row, "screening", row.event, row.reviewed)
        for suite in _private_keys(ws, Suite, reviews.SUITE_JOINS).filter(retired__at__lt=before):
            if suite.pk not in protected_suites:
                count["suites"] += 1
                reviews.check_suite(ws, suite)
                if apply:
                    _remove(ws, suite, "suite", suite.event)
        for catalog in _private_keys(ws, Catalog, guarding.CATALOG_JOINS).filter(event__at__lt=before):
            # A catalog is usable for one UTC day. The last expired pointer remains as a replacement pin.
            if catalog.pk not in protected_catalogs:
                count["catalogs"] += 1
                guarding.checked_catalog(ws, catalog)
                if apply:
                    _remove(ws, catalog, "catalog", catalog.event)
    return {"workspace": ws.slug, "applied": apply, "private_records": dict(count), "evidence_holds": held}


def clear_expired():
    now = timezone.now()
    return {
        "sessions": Session.objects.filter(expire_date__lt=now).delete()[0],
        "limit_windows": Throttle.objects.filter(expires_at__lt=now).delete()[0],
    }


def inspect_workspace(workspace_id):
    """A full operator check, including the mutable indexes and encrypted inputs."""
    with journal.locked(workspace_id) as ws:
        events = journal.verify(ws)
        access.inspect_access(ws)
        controls.active(ws)
        n = 0

        def check_index(model, kind):
            check(
                model.objects.filter(workspace=ws).count()
                == Event.objects.filter(workspace=ws, kind=kind).count()
            )

        check_index(Suite, "suite.created")
        check_index(Run, "run.submitted")
        check_index(Catalog, "catalog.published")
        check_index(Screening, "screening.checked")
        for suite in Suite.objects.filter(workspace=ws).select_related(*reviews.SUITE_JOINS):
            spec = reviews.check_suite(ws, suite)
            if not suite.purged_id:
                private = journal.reveal(suite.event)
                from . import rules

                rules.evaluate(spec, private, private["reference"])
                n += 1
        for run in (
            Run.objects.filter(workspace=ws).select_related(*reviews.RUN_JOINS).iterator(chunk_size=50)
        ):
            if run.purged_id:
                reviews.check_run(ws, run)
            else:
                reviews.private_replay(ws, run)
                n += 1
        guarding.active(ws)
        for item in Catalog.objects.filter(workspace=ws).select_related(*guarding.CATALOG_JOINS):
            data = guarding.checked_catalog(ws, item)
            if not item.purged_id:
                check(proofs.sha256_json(journal.reveal(item.event)) == data["catalog_sha256"])
                n += 1
        for item in (
            Screening.objects.filter(workspace=ws).select_related(*guarding.JOINS).iterator(chunk_size=50)
        ):
            if item.purged_id:
                guarding.checked(ws, item)
            else:
                guarding.replay(ws, item)
                n += 1 + bool(item.reviewed_id)
        check(n == Vault.objects.filter(event__workspace=ws).count())
        return {
            "workspace": str(ws.pk),
            "slug": ws.slug,
            "events": events,
            "head": ws.head,
            "vault_records": n,
        }
