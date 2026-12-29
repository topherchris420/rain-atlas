"""Support review, governance, activity and workspace controls."""

from datetime import UTC, datetime
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.http import StreamingHttpResponse
from django.shortcuts import redirect
from django.utils import timezone

from . import access, api, billing, controls, guarding, journal, operations, proofs, rules
from .build_views import MUTABLE, STATES, events
from .engine.guard import policy
from .models import AccessKey, Event, Member, Screening
from .web import download, field, file, number, page, pagination, request_id, workspace


@workspace("support", methods=MUTABLE)
def support(request, ws):
    if request.method == "POST":
        pin = field(request, "pin")
        if field(request, "operation") == "publish":
            if not request.panel["is_owner"]:
                raise PermissionDenied
            guarding.publish(ws.pk, request.user, file(request, "catalog", as_json=True), pin)
            messages.success(request, "Catalog published. Older draft references are now unavailable.")
            return redirect("support", slug=ws.slug)
        if not request.panel["can_submit"]:
            raise PermissionDenied
        item, _, _ = guarding.screen(
            ws.pk,
            request.user,
            catalog_pin=pin,
            proposals=file(request, "proposals", as_json=True),
            idempotency=field(request, "retry"),
        )
        return redirect("screening", slug=ws.slug, screening_id=item.pk)
    active = guarding.active(ws)
    data = active.event.receipt["body"]["data"] if active else None
    rows = Screening.objects.filter(workspace=ws).select_related(*guarding.JOINS).order_by("-event__number")
    context = pagination(request, rows)
    for row in context["listing"].object_list:
        row.result = guarding.checked(ws, row)["result"]
        row.eligible = row.result["requests"] - row.result["blocked"]
        row.state = guarding.status(row)
        row.label = STATES[row.state]
    current = active and not active.purged_id and data["as_of"] == guarding.today().isoformat()
    return page(request, "support", active=active, info=data, current=current, retry=request_id(), **context)


@workspace("support", methods=MUTABLE)
def screening(request, ws, screening_id):
    if request.method == "POST":
        rules.require(field(request, "operation") in ("review", "revoke"), "Choose a valid decision.")
        guarding.review(
            ws.pk,
            request.user,
            screening_id,
            pin=field(request, "pin"),
            selected=request.POST.getlist("selected"),
            ticket=field(request, "ticket"),
            revoke=field(request, "operation") == "revoke",
        )
        messages.success(request, "Review recorded. No messages were sent.")
        return redirect("screening", slug=ws.slug, screening_id=screening_id)
    batch = Screening.objects.select_related(*guarding.JOINS).get(pk=screening_id, workspace=ws)
    info = guarding.checked(ws, batch)
    state = guarding.status(batch)
    result = info["result"]
    private = request.panel["can_detail"] and state != "PURGED"
    rows = []
    if private:
        rows, ids = guarding.replay(ws, batch)
        for row in rows:
            row["chosen"] = row["request"]["request_id"] in ids
            row["problems"] = [policy.REASONS[r] for r in row["reasons"]]
    allowed = (
        state == "PENDING"
        and request.panel["is_reviewer"]
        and request.panel["subject"] not in (batch.event.actor, info["sponsor"])
    )
    return page(
        request,
        "screening",
        batch=batch,
        info=info,
        rows=rows,
        can_review=allowed,
        private=private,
        reasons=[(policy.REASONS[k], n) for k, n in result["reasons"].items()],
        state=state,
        label=STATES[state],
        eligible=result["requests"] - result["blocked"],
    )


@workspace("team", roles=access.OWNER, methods=MUTABLE)
def team(request, ws):
    raw = None
    if request.method == "POST":
        op = field(request, "operation")
        if op == "member":
            access.set_member(ws.pk, request.user, field(request, "username"), field(request, "role"))
            messages.success(request, "Membership updated.")
            return (
                redirect("workspaces")
                if field(request, "username") == request.user.username
                else redirect("team", slug=ws.slug)
            )
        if op == "issue":
            try:
                issued = signing.loads(field(request, "intent"), salt="atlas.credential", max_age=1800)
            except signing.BadSignature as exc:
                raise rules.Refusal("Reload Access to issue a new credential.") from exc
            rules.require(
                issued[:2] == [ws.slug, request.user.pk], "Return to this workspace to issue a credential."
            )
            _, raw = access.issue(
                ws.pk,
                request.user,
                field(request, "name"),
                field(request, "scope"),
                number(request, "days"),
                key_id=api.uuid(issued[2]),
            )
        elif op == "revoke":
            access.revoke_key(ws.pk, request.user, api.uuid(field(request, "key")))
            messages.success(request, "Credential revoked.")
            return redirect("team", slug=ws.slug)
        else:
            raise rules.Refusal("Choose an access operation.")
    people = Member.objects.filter(workspace=ws).select_related("user").order_by("user__username")
    tokens = AccessKey.objects.filter(workspace=ws).select_related("sponsor").order_by("-created_at")
    return page(
        request,
        "team",
        raw=raw,
        intent=signing.dumps([ws.slug, request.user.pk, str(uuid4())], salt="atlas.credential"),
        people=people,
        roles=Member.Role.choices,
        scopes=AccessKey.Scope.choices,
        now=timezone.now(),
        **pagination(request, tokens),
    )


@workspace("log", methods=MUTABLE)
def log(request, ws):
    if request.method == "POST":
        if field(request, "operation") == "report":
            period = field(request, "period")
            raw, event = operations.monthly_review(ws.pk, request.user, period)
            response = download(raw, f"atlas-{ws.slug}-{period}-{event.resource}.html")
            response["X-Atlas-Head"] = event.digest
            response["X-Atlas-Report"] = str(event.resource)
            return response
        if field(request, "operation") == "verify":
            with journal.locked(ws.pk) as current:
                access.authorize(current, request.user)
                count = journal.verify(current)
            messages.success(request, f"Verified {count} signed events through {current.head}.")
            return redirect("log", slug=ws.slug)
        rules.require(field(request, "operation") == "export", "Choose a valid export.")
        current = operations.export_history(ws.pk, request.user)
        response = StreamingHttpResponse(
            journal.export_lines(current), content_type="application/octet-stream"
        )
        response["Content-Disposition"] = (
            f'attachment; filename="atlas-{ws.slug}-{current.sequence}-{current.head[7:19]}.jsonl"'
        )
        response["X-Atlas-Head"] = current.head
        response["X-Atlas-Workspace"] = str(ws.pk)
        return response
    rows = Event.objects.filter(workspace=ws, number__lte=ws.sequence).order_by("-number")
    kinds = list(rows.order_by("kind").values_list("kind", flat=True).distinct())
    kind = request.GET.get("kind")
    if kind:
        rows = rows.filter(kind=kind)
    context = pagination(request, rows)
    events(ws, context["listing"].object_list)
    return page(
        request,
        "log",
        kind=kind,
        kinds=kinds,
        fingerprint=proofs.fingerprint(settings.PUBLIC_KEY),
        retention=settings.RETENTION_DAYS,
        **context,
    )


def service_offer(request, ws, period, operation):
    if not request.panel["is_owner"] or ws.demo or not (settings.BASE_DIR / "seller-public.pem").is_file():
        raise PermissionDenied
    context = [str(ws.pk), request.user.pk, period]
    if operation == "request":
        try:
            payload = signing.loads(field(request, "intent", 8192), salt="atlas.service-offer", max_age=600)
        except signing.BadSignature as exc:
            raise rules.Refusal("Review the service offer again before downloading a request.") from exc
        rules.require(payload[:3] == context, "Review this offer in the original workspace and month.")
        statement = operations.request_invoice(ws.pk, request.user, period, payload[3], confirm=True)
        return download(statement, f"atlas-{ws.slug}-{period}-request.json")
    offer = file(request, "offer", as_json=True)
    terms = operations.request_invoice(ws.pk, request.user, period, offer)
    cents = terms["monthly_cents"]
    return page(
        request,
        "offer",
        terms=terms,
        period=period,
        usd=f"{cents // 100:,}.{cents % 100:02}",
        intent=signing.dumps([*context, offer], salt="atlas.service-offer"),
        seller_key=offer["key"],
        order_pin=offer["sha256"],
    )


@workspace("usage", roles={access.Role.OWNER, access.Role.AUDITOR}, methods=MUTABLE)
def usage(request, ws):
    now = datetime.now(UTC)
    if request.method == "POST":
        period = field(request, "period")
        operation = field(request, "operation")
        if operation in ("offer", "request"):
            return service_offer(request, ws, period, operation)
        if operation == "check-invoice":
            if not request.panel["is_owner"] or not (settings.BASE_DIR / "seller-public.pem").is_file():
                raise PermissionDenied
            result = operations.statement(
                ws.pk,
                request.user,
                period,
                purchase=(file(request, "order", as_json=True), file(request, "notice", as_json=True)),
            )
            cents = result["amount_cents"]
            return page(
                request,
                "invoice",
                invoice=result,
                usd=f"{cents // 100:,}.{cents % 100:02}",
                checked_at=datetime.fromtimestamp(result["checked_at"], UTC),
            )
        rules.require(not operation, "Choose a supported billing operation.")
        report = operations.statement(ws.pk, request.user, period)
        return download(report, f"atlas-{ws.slug}-{period}-usage.json")
    period = request.GET.get("period") or now.strftime("%Y-%m")
    start, end = billing.month(period)
    rules.require(start <= now and end > ws.created_at, "Choose a month since this workspace was created.")
    totals, daily = operations.activity(ws, period)
    return page(
        request,
        "usage",
        totals=totals,
        daily=daily,
        period=period,
        closed=end <= now,
        trusted=(settings.BASE_DIR / "seller-public.pem").is_file(),
        invoice_state=operations.invoice_state(ws, period),
        minimum=ws.created_at.strftime("%Y-%m"),
        maximum=now.strftime("%Y-%m"),
        key_id=proofs.fingerprint(settings.PUBLIC_KEY),
    )


@workspace("controls", methods=MUTABLE)
def control_panel(request, ws):
    if request.method == "POST":
        op = field(request, "operation")
        ticket = field(request, "ticket")
        if op == "place":
            controls.place(ws.pk, request.user, field(request, "category"), ticket)
        else:
            controls.transition(ws.pk, request.user, op, field(request, "pin"), ticket)
        messages.success(request, "Control recorded in the signed event log.")
        return redirect("controls", slug=ws.slug)
    role = request.panel["role"]
    return page(
        request,
        "controls",
        items=controls.active(ws),
        can_pause=role in controls.PLACERS["pause"],
        can_hold=role in controls.PLACERS["preserve"],
    )
