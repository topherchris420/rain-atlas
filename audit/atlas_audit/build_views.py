"""Release review console and suite management."""

from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import redirect
from django.utils import timezone

from . import access, api, guarding, journal, reviews, rules
from .models import Event, Member, Run, Screening, Suite
from .web import download, field, file, number, page, pagination, request_id, workspace

MUTABLE = ("GET", "POST")
STATES = {
    "APPROVED": "Approved",
    "PENDING": "In review",
    "HOLD": "On hold",
    "REJECTED": "Rejected",
    "REVOKED": "Revoked",
    "RETIRED": "Retired",
    "PURGED": "Purged",
    "BLOCKED": "Blocked",
    "EXPIRED": "Expired",
    "REVIEWED": "Reviewed",
}


def actors(ws):
    return {
        access.person(m.user_id): m.user.username
        for m in Member.objects.filter(workspace=ws).select_related("user")
    }


def events(ws, rows):
    users = actors(ws)
    for item in rows:
        journal.checked(item, workspace=ws)
        item.by = users.get(item.actor, item.actor)
    return rows


def describe(ws, runs):
    for run in runs:
        info = reviews.check_run(ws, run)
        run.summary = info["result"]
        run.metrics = run.summary["metrics"]
        run.correct = round(100 * run.metrics["correct"] / run.metrics["cases"], 1)
        run.state = reviews.effective(run)
        run.label = STATES[run.state]
        run.changes = run.summary["changes"]
    return runs


def queryset(ws):
    return Run.objects.filter(workspace=ws).select_related(*reviews.RUN_JOINS).order_by("-event__number")


def suite_list(ws):
    return Suite.objects.filter(workspace=ws).select_related(*reviews.SUITE_JOINS).order_by("-event__number")


def overview_data(ws):
    builds = queryset(ws)
    current = builds.filter(suite__retired=None, purged=None)
    counts = reviews.count_states(current)
    recent = list(describe(ws, builds[:6]))
    candidates = list(describe(ws, current.filter(status="PENDING")[:3]))
    latest = events(ws, Event.objects.filter(workspace=ws).order_by("-number")[:5])
    support = (
        Screening.objects.filter(
            workspace=ws, reviewed=None, catalog__replaced=None, purged=None, event__at__date=guarding.today()
        )
        .select_related("event", "catalog__event")
        .order_by("-event__number")
    )
    batch = next((item for item in support if guarding.status(item) == "PENDING"), None)
    if batch:
        guarding.checked(ws, batch)
    return {
        "runs": recent,
        "queue": candidates,
        "batch": batch,
        "latest": latest,
        "has_suite": suite_list(ws).filter(retired=None).exists(),
        "has_reviewers": Member.objects.filter(
            workspace=ws, role=access.Role.REVIEWER, user__is_active=True
        ).exists(),
        "total": sum(counts.values()),
        "pending": counts["PENDING"],
        "hold": counts["HOLD"],
        "approved": counts["APPROVED"],
        "closed": counts["REJECTED"] + counts["REVOKED"] + counts["EXPIRED"],
    }


@workspace("overview")
def overview(request, ws):
    return page(request, "overview", **overview_data(ws))


@workspace("builds")
def builds(request, ws):
    runs = queryset(ws)
    state = request.GET.get("state", "")
    search = request.GET.get("q", "").strip()[:64]
    if search:
        runs = runs.filter(
            Q(build__icontains=search) | Q(model__icontains=search) | Q(suite__name__icontains=search)
        )
    if state == "PURGED":
        runs = runs.filter(purged__isnull=False)
    elif state == "RETIRED":
        runs = runs.filter(suite__retired__isnull=False, purged=None)
    elif state == "EXPIRED":
        runs = runs.filter(
            status="APPROVED", valid_until__lte=timezone.now(), suite__retired=None, purged=None
        )
    elif state == "APPROVED":
        runs = runs.filter(
            status="APPROVED", valid_until__gt=timezone.now(), suite__retired=None, purged=None
        )
    elif state in STATES:
        runs = runs.filter(status=state, suite__retired=None, purged=None)
    context = pagination(request, runs, 20)
    rows = describe(ws, context["listing"].object_list)
    return page(
        request,
        "builds",
        runs=rows,
        state=state,
        search=search,
        choices=[(k, v) for k, v in STATES.items() if k not in {"BLOCKED", "REVIEWED"}],
        **context,
    )


@workspace("builds", roles=access.WRITE, methods=MUTABLE)
def submit(request, ws):
    options = suite_list(ws).filter(retired=None)
    if request.method == "POST":
        suite_id, _, pin = field(request, "suite").partition("/")
        run, _ = reviews.submit(
            ws.pk,
            request.user,
            suite_id=api.uuid(suite_id),
            suite_pin=pin,
            model=field(request, "model"),
            build=field(request, "build"),
            artifact=field(request, "artifact"),
            answers=file(request, "answers"),
            idempotency=field(request, "retry"),
        )
        return redirect("build", slug=ws.slug, run_id=run.pk)
    return page(request, "submit", options=options, selected=request.GET.get("suite"), retry=request_id())


def _decision(request, ws, run_id):
    op = field(request, "operation")
    if op in ("private", "summary", "packet"):
        data = reviews.export_run(ws.pk, request.user, run_id, include_private=op == "private")
        if op == "packet":
            from . import packet

            return download(packet.create(data, settings.SIGNER), f"atlas-{run_id}-review.zip")
        return download(data, f"atlas-{run_id}-{op}.json")
    if op == "csv":
        with journal.locked(ws.pk) as locked:
            user = access.authorize(locked, request.user, access.DETAIL)
            item = queryset(locked).get(pk=run_id)
            _, rows = reviews.private_replay(locked, item)
            journal.record(locked, user.actor, "findings.exported", uuid4(), {"run_pin": item.event.digest})
            return download(rules.findings_csv(rows), f"atlas-{run_id}-findings.csv")
    run = reviews.decide(
        ws.pk,
        request.user,
        run_id,
        run_pin=field(request, "pin"),
        action=op,
        reason=field(request, "reason"),
        ticket=field(request, "ticket"),
    )
    messages.success(request, f"Decision recorded. {run.build} is now {STATES[run.status].lower()}.")
    return redirect("build", slug=ws.slug, run_id=run.pk)


@workspace("builds", methods=MUTABLE)
def build(request, ws, run_id):
    if request.method == "POST":
        return _decision(request, ws, run_id)
    run = describe(ws, [queryset(ws).get(pk=run_id)])[0]
    info = run.event.receipt["body"]["data"]
    spec = run.suite.event.receipt["body"]["data"]["spec"]
    search = request.GET.get("q", "").strip()[:64]
    finding = request.GET.get("finding", "")
    change = request.GET.get("change", "")
    private = request.panel["can_detail"] and run.state != "PURGED"
    rows = []
    if private:
        _, rows = reviews.private_replay(ws, run)
        if finding in rules.FINDINGS:
            rows = [row for row in rows if row["finding"] == finding]
        if change in rules.TRANSITIONS:
            rows = [row for row in rows if row["change"] == change]
        if search:
            rows = [row for row in rows if search.casefold() in row["case_id"].casefold()]
        for row in rows:
            row["label"] = rules.FINDINGS[row["finding"]]
            row["transition"] = rules.TRANSITIONS.get(row["change"], "")
    users = actors(ws)
    decisions = []
    for item in [run.decision, run.revoked]:
        if item:
            data = item.receipt["body"]["data"]
            decisions.append(
                {
                    "action": item.kind.split(".")[-1].title(),
                    "at": item.at,
                    "person": users.get(item.actor, item.actor),
                    "reason": reviews.REASONS[data["reason"]],
                    "ticket": data["ticket"],
                }
            )
    can_review = request.panel["is_reviewer"] and request.panel["subject"] not in (
        run.event.actor,
        info["sponsor"],
    )
    return page(
        request,
        "build",
        run=run,
        info=info,
        spec=spec,
        search=search,
        finding=finding,
        change=change,
        can_review=can_review,
        approval_hours=settings.APPROVAL_HOURS,
        private=private,
        decisions=decisions,
        author=users.get(run.event.actor, run.event.actor),
        reasons=[(k, v) for k, v in reviews.REASONS.items() if k != "accepted"],
        metrics=[(k, v, run.metrics[k]) for k, v in rules.FINDINGS.items() if k != "correct"],
        findings=rules.FINDINGS.items(),
        transitions=rules.TRANSITIONS.items(),
        failures=[{**rules.FINDINGS, "regression": "New errors"}[x] for x in run.summary["failed"]],
        **pagination(request, rows),
    )


@workspace("suites", methods=MUTABLE)
def suites(request, ws):
    if request.method == "POST":
        if not request.panel["is_owner"]:
            raise PermissionDenied
        item = reviews.register(
            ws.pk,
            request.user,
            name=field(request, "name"),
            reference=file(request, "reference"),
            baseline=file(request, "baseline", optional=True),
            excess=number(request, "excess"),
            regressions=number(request, "regressions"),
        )
        messages.success(request, "Suite registered. Pin this revision in the submitting application.")
        return redirect("suite", slug=ws.slug, suite_id=item.pk)
    context = pagination(request, suite_list(ws))
    for item in context["listing"].object_list:
        item.spec = reviews.check_suite(ws, item)
    return page(request, "suites", **context)


@workspace("suites", methods=MUTABLE)
def suite(request, ws, suite_id):
    item = suite_list(ws).get(pk=suite_id)
    spec = reviews.check_suite(ws, item)
    if request.method == "POST":
        reviews.retire(ws.pk, request.user, suite_id, field(request, "pin"), field(request, "reason"))
        messages.success(request, "Suite retired. All its release gates are closed.")
        return redirect("suite", slug=ws.slug, suite_id=suite_id)
    return page(
        request,
        "suite",
        suite=item,
        spec=spec,
        runs=describe(ws, queryset(ws).filter(suite=item)[:6]),
        reasons=[(k, v) for k, v in reviews.REASONS.items() if k != "accepted"],
    )
