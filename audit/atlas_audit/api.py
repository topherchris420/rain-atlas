"""Machine-only HTTP endpoints. No ambient browser credentials or release on HTTP status alone."""

from functools import wraps
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

from . import access, controls, guarding, journal, proofs, reviews, rules
from .engine.review import contract
from .middleware import budget, problem
from .models import Event, Run, Workspace


def parse_object(raw, fields=None):
    try:
        obj = contract.decode(raw)
        if fields:
            contract.fields(obj, fields, "request")
        return obj
    except (ValueError, RecursionError) as exc:
        raise rules.Refusal("Use one UTF-8 JSON object with exactly the documented fields.") from exc


def uuid(value):
    if isinstance(value, str):
        try:
            result = UUID(value)
            if str(result) == value:
                return result
        except ValueError:
            pass
    raise rules.Refusal("Provide a canonical lowercase UUID.")


def machine(scope, fields=None, *, maximum=8 * 1024 * 1024):
    """The credential identifies a single workspace, scope and human sponsor."""

    def wrapper(fn):
        @csrf_exempt
        @wraps(fn)
        def view(request, **kwargs):
            method = "POST" if fields else "GET"
            if request.method != method:
                response = problem(request, 405, "method", f"Use {method}.")
                response["Allow"] = method
                return response
            auth = request.headers.get("Authorization", "")
            key = access.credential(auth[7:]) if auth.startswith("Bearer ") else None
            if key is None:
                budget("auth", request.META.get("REMOTE_ADDR", ""), 40, 60)
                response = problem(request, 401, "unauthorized", "Use an active installation credential.")
                response["WWW-Authenticate"] = 'Bearer realm="ATLAS Audit"'
                return response
            budget("machine", str(key.pk), settings.API_RATE, 60)
            access.authorize(key.workspace, key, set(), scope=scope)
            if request.GET:
                raise rules.Refusal("Query parameters are not supported.")
            if fields:
                if request.content_type != "application/json" or "Content-Encoding" in request.headers:
                    return problem(request, 415, "media_type", "Use uncompressed application/json.")
                if len(request.body) > maximum:
                    return problem(request, 413, "too_large", "The request is too large.")
                return fn(request, key, parse_object(request.body, fields), **kwargs)
            return fn(request, key, **kwargs)

        return view

    return wrapper


@machine(access.Scope.SUBMIT, "suite_id suite_pin model build artifact answers_csv")
def submit(request, key, data):
    item, created = reviews.submit(
        key.workspace_id,
        key,
        suite_id=uuid(data["suite_id"]),
        suite_pin=data["suite_pin"],
        model=data["model"],
        build=data["build"],
        artifact=data["artifact"],
        answers=data["answers_csv"],
        idempotency=request.headers.get("Idempotency-Key", ""),
    )
    return JsonResponse({"receipt": item.event.receipt, "created": created}, status=201 if created else 200)


@machine(access.Scope.SUBMIT, "run_id artifact build suite_pin nonce", maximum=4096)
def gate(request, key, data):
    data["run_id"] = uuid(data["run_id"])
    return JsonResponse(reviews.gate(key.workspace_id, key, **data))


@machine(access.Scope.SCREEN, "catalog_pin proposals")
def screen(request, key, data):
    row, outcomes, created = guarding.screen(
        key.workspace_id, key, **data, idempotency=request.headers.get("Idempotency-Key", "")
    )
    return JsonResponse(
        {"receipt": row.event.receipt, "outcomes": outcomes, "created": created},
        status=201 if created else 200,
    )


@machine(access.Scope.SCREEN, "screening_id catalog_pin nonce", maximum=4096)
def drafts(request, key, data):
    data["screening_id"] = uuid(data["screening_id"])
    return JsonResponse(guarding.drafts(key.workspace_id, key, **data))


@machine(access.Scope.ARCHIVE, "workspace after previous through nonce", maximum=4096)
def history(request, key, data):
    """Read an anchored prefix in bounded pages. Syncing an idle log must not generate more events."""
    if uuid(data["workspace"]) != key.workspace_id:
        raise access.Conflict("This credential belongs to a different workspace.")
    after, through = data["after"], data["through"]
    rules.require(
        all(type(i) is int and 0 <= i < 2**53 for i in (after, through)),
        "Use nonnegative integer sequence numbers.",
    )
    previous = rules.digest(data["previous"])
    nonce = rules.identifier(data["nonce"], "nonce")
    rules.require(len(nonce) >= 16, "Specify a fresh nonce.")
    with journal.locked(key.workspace_id) as ws:
        access.authorize(ws, key, set(), scope=access.Scope.ARCHIVE)
        target = through or ws.sequence
        if not after <= target <= ws.sequence:
            raise access.Conflict("Archived checkpoint is ahead of this installation. Reconcile the history.")
        entries = Event.objects.filter(workspace=ws)
        anchor = proofs.BEGIN
        if after:
            source = entries.get(number=after)
            journal.checked(source, workspace=ws)
            anchor = source.digest
        if anchor != previous:
            raise access.Conflict("Previous checkpoint differs. Reconcile the history.")
        end = entries.get(number=target)
        journal.checked(end, workspace=ws)
        events = []
        for row in entries.filter(number__gt=after, number__lte=target).order_by("number")[
            : proofs.PAGE_SIZE
        ]:
            journal.checked(row, workspace=ws)
            proofs.check(row.number == after + len(events) + 1 and row.receipt["body"]["previous"] == anchor)
            events.append(row.receipt)
            anchor = row.digest
        proofs.check(len(events) == min(proofs.PAGE_SIZE, target - after))
        now = timezone.now()
        proofs.check(now >= end.at)
        checkpoint = proofs.seal(
            {
                "schema": proofs.CHECKPOINT,
                "workspace": str(ws.pk),
                "nonce": nonce,
                "at": journal.stamp(now),
                "sequence": target,
                "head": end.digest,
                "last_event": journal.stamp(end.at),
            },
            settings.SIGNER,
        )
    return JsonResponse({"events": events, "checkpoint": checkpoint})


@machine(access.Scope.OBSERVE)
def metrics(request, key):
    with journal.locked(key.workspace_id) as ws:
        access.authorize(ws, key, set(), scope=access.Scope.OBSERVE)
        limits = controls.counts(ws)
    snapshot = Event.objects.filter(workspace=ws, number__lte=ws.sequence)
    by_status = reviews.count_states(Run.objects.filter(workspace=ws, purged=None, suite__retired=None))
    lines = [
        "# HELP atlas_audit_events_total Signed events in the workspace.",
        "# TYPE atlas_audit_events_total counter",
        f"atlas_audit_events_total {ws.sequence}",
        "# HELP atlas_audit_units_total Metered cases and proposals.",
        "# TYPE atlas_audit_units_total counter",
        f"atlas_audit_units_total {snapshot.aggregate(n=Sum('units'))['n'] or 0}",
        "# HELP atlas_audit_controls Active workspace controls by purpose.",
        "# TYPE atlas_audit_controls gauge",
        *(f'atlas_audit_controls{{purpose="{k}"}} {v}' for k, v in limits.items()),
        "# HELP atlas_audit_builds Active suite runs by current status.",
        "# TYPE atlas_audit_builds gauge",
    ]
    for status in ["HOLD", "PENDING", "APPROVED", "REJECTED", "REVOKED", "EXPIRED"]:
        lines.append(f'atlas_audit_builds{{status="{status.lower()}"}} {by_status.get(status, 0)}')
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4; charset=utf-8")


@require_GET
def live(request):
    return JsonResponse({"status": "live"})


def ensure_ready():
    executor = MigrationExecutor(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise rules.Refusal("Apply migrations before starting the service.")
    if not get_user_model().objects.filter(is_active=True, is_staff=True).exists():
        raise rules.Refusal("Finish installation with an active operator.")
    # Check the binding to this installation. The operator's doctor command checks every workspace.
    first = Workspace.objects.order_by("created_at").first()
    if first:
        with journal.locked(first.pk):
            pass


@require_GET
def ready(request):
    try:
        ensure_ready()
    except Exception as exc:
        request.failure = type(exc).__name__
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ready"})
