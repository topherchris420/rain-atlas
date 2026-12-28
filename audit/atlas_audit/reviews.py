"""Transactional run intake, two-person review, revocation and evidence replay."""

import secrets
from collections import Counter
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Count, F, Value, When
from django.utils import timezone

from . import access, controls, journal, proofs, rules
from .access import Conflict, Gone, Role, Scope, authorize
from .engine.canonical import sha256_bytes, sha256_json
from .models import AccessKey, Event, Run, Suite
from .proofs import check
from .rules import require

RUN_JOINS = ("event", "suite__event", "suite__retired", "suite__purged", "decision", "revoked", "purged")
SUITE_JOINS = ("event", "retired", "purged")
RESOLUTIONS = {"approve": "APPROVED", "reject": "REJECTED", "revoke": "REVOKED"}
REASONS = {
    "accepted": "Reference and evidence checked",
    "data": "Reference or input needs correction",
    "change": "Release changed",
    "risk": "Additional risk review required",
    "withdrawn": "Withdrawn by owner",
}


def register(workspace_id, user, *, name, reference, baseline=None, excess=0, regressions=0):
    """Register a fresh policy. No endpoint updates reference data in place."""
    with journal.locked(workspace_id) as ws:
        actor = authorize(ws, user, access.OWNER)
        spec = rules.suite_spec(
            name=name,
            reference=reference,
            baseline=baseline,
            excess=excess,
            regressions=regressions,
            example=ws.demo,
        )
        if Suite.objects.filter(workspace=ws, name=name).exists():
            raise Conflict("That suite name is already registered. Give a new revision its own name.")
        key = uuid4()
        event = journal.record(ws, actor.actor, "suite.created", key, {"spec": spec})
        journal.protect(event, {"reference": reference, "baseline": baseline})
        return Suite.objects.create(id=key, workspace=ws, name=name, event=event)


def timeline(ws, item, entries):
    # A restored or edited workflow pointer must not hide a later decision.
    expected = [e.digest for e in entries if e]
    observed = list(
        Event.objects.filter(workspace=ws, resource=item.pk)
        .order_by("number")
        .values_list("digest", flat=True)
    )
    check(expected == observed)


def check_suite(ws, suite):
    check(suite.workspace_id == ws.pk)
    spec = journal.checked(suite.event, workspace=ws, resource=suite.pk, kind="suite.created")["spec"]
    check(spec["name"] == suite.name and (spec["basis"] == "example") == ws.demo)
    if suite.retired_id:
        state = journal.checked(suite.retired, workspace=ws, resource=suite.pk, kind="suite.retired")
        check(state["suite_pin"] == suite.event.digest)
    if suite.purged_id:
        removal = journal.checked(suite.purged, workspace=ws, resource=suite.pk, kind="suite.purged")
        check(suite.retired_id and removal["suite_pin"] == suite.event.digest)
    timeline(ws, suite, [suite.event, suite.retired, suite.purged])
    return spec


def retire(workspace_id, user, suite_id, pin, reason):
    with journal.locked(workspace_id) as ws:
        subject = authorize(ws, user, access.OWNER)
        suite = Suite.objects.select_related(*SUITE_JOINS).get(workspace=ws, pk=suite_id)
        check_suite(ws, suite)
        require(pin == suite.event.digest, "Refresh this suite before retiring it.")
        require(reason in REASONS and reason != "accepted", "Choose why the suite is retiring.")
        if suite.retired_id:
            raise Conflict("This suite is already retired.")
        suite.retired = journal.record(
            ws, subject.actor, "suite.retired", suite.pk, {"suite_pin": pin, "reason": reason}
        )
        suite.save(update_fields=["retired"])
        return suite


def request_key(ws, subject, idempotency):
    rules.identifier(idempotency, "idempotency key")
    return sha256_json([str(ws.id), subject.actor, idempotency])


def pin_matches(given, existing):
    rules.digest(given, "suite pin")
    if given != existing:
        raise Conflict("The signed suite pin does not match. Check the suite revision with its owner.")


def submit(workspace_id, identity, *, suite_id, suite_pin, build, model, artifact, answers, idempotency):
    """Only a trusted owner can issue the reference. A machine can supply answers only."""
    rules.identifier(build, "build ID")
    rules.identifier(model, "model ID")
    rules.digest(artifact, "artifact digest")
    request = {
        "suite_id": str(suite_id),
        "suite_pin": suite_pin,
        "build": build,
        "model": model,
        "artifact": artifact,
        "answers_sha256": sha256_bytes(rules.file_bytes(answers)),
    }
    with journal.locked(workspace_id) as ws:
        subject = authorize(ws, identity, access.WRITE, scope=Scope.SUBMIT)
        request_id = request_key(ws, subject, idempotency)
        existing = Run.objects.select_related(*RUN_JOINS).filter(workspace=ws, idempotency=request_id).first()
        if existing:
            data = check_run(ws, existing)
            if data["request_sha256"] != sha256_json(request) or existing.event.actor != subject.actor:
                raise Conflict("Idempotency key already used with different input.")
            return existing, False
        suite = Suite.objects.select_related(*SUITE_JOINS).get(workspace=ws, pk=suite_id)
        spec = check_suite(ws, suite)
        pin_matches(suite_pin, suite.event.digest)
        if suite.retired_id:
            raise Gone("This suite has retired. Request a new revision.")
        if Run.objects.filter(workspace=ws, suite=suite, build=build).exists():
            raise Conflict("This suite already has a run for this build. Use a new build ID.")
        result, _ = rules.evaluate(spec, journal.reveal(suite.event), answers)
        run_id = uuid4()
        event = journal.record(
            ws,
            subject.actor,
            "run.submitted",
            run_id,
            {
                "suite_id": str(suite.pk),
                "suite_pin": suite_pin,
                "build": build,
                "model": model,
                "artifact": artifact,
                "request_sha256": sha256_json(request),
                "sponsor": subject.sponsor,
                "idempotency": request_id,
                "result": result,
            },
            units=0 if ws.demo else spec["cases"],
        )
        journal.protect(event, {"answers": answers})
        run = Run.objects.create(
            id=run_id,
            workspace=ws,
            suite=suite,
            build=build,
            model=model,
            event=event,
            idempotency=request_id,
            status=result["status"],
        )
        return run, True


def _bundle(run, private=None):
    return {
        "schema": "atlas.audit/run-export/v1",
        "suite": run.suite.event.receipt,
        "run": run.event.receipt,
        "decision": run.decision.receipt if run.decision_id else None,
        "revocation": run.revoked.receipt if run.revoked_id else None,
        "private": private,
    }


def check_run(ws, run):
    check(run.workspace_id == ws.pk)
    spec = check_suite(ws, run.suite)
    data = journal.checked(run.event, workspace=ws, resource=run.pk, kind="run.submitted")
    check(
        data["build"] == run.build and data["model"] == run.model and data["idempotency"] == run.idempotency
    )
    check(run.event.units == (0 if ws.demo else spec["cases"]))
    for event in (run.decision, run.revoked):
        if event:
            journal.checked(event, workspace=ws, resource=run.pk)
    if run.purged_id:
        info = journal.checked(run.purged, workspace=ws, kind="run.purged", resource=run.pk)
        check(info["run_pin"] == run.event.digest)
    timeline(ws, run, [run.event, run.decision, run.revoked, run.purged])
    verified = proofs.verify_run(_bundle(run), settings.PUBLIC_KEY)
    check(verified["status_at_export"] == run.status)
    check(verified["valid_until"] == (journal.stamp(run.valid_until) if run.valid_until else None))
    return data


def effective(run):
    if run.purged_id or run.suite.purged_id:
        return "PURGED"
    if run.suite.retired_id:
        return "RETIRED"
    if run.status == "APPROVED" and (not run.valid_until or run.valid_until <= timezone.now()):
        return "EXPIRED"
    return run.status


def count_states(runs):
    current = Case(
        When(status="APPROVED", valid_until__lte=timezone.now(), then=Value("EXPIRED")), default=F("status")
    )
    rows = runs.order_by().annotate(current=current).values("current").annotate(n=Count("pk"))
    return Counter({r["current"]: r["n"] for r in rows})


def private_replay(ws, run):
    data = check_run(ws, run)
    if run.purged_id or run.suite.purged_id:
        raise Gone("These private records have been removed under the retention policy.")
    key = journal.reveal(run.suite.event)
    answers = journal.reveal(run.event)["answers"]
    result, rows = rules.evaluate(run.suite.event.receipt["body"]["data"]["spec"], key, answers)
    check(sha256_json(data["result"]) == sha256_json(result))
    return {"key": key, "answers": answers}, rows


def decide(workspace_id, user, run_id, *, run_pin, action, reason, ticket):
    """No approval by a submitting account or a credential's human sponsor."""
    require(action in RESOLUTIONS, "Choose a review action.")
    require(
        reason in REASONS and (reason == "accepted") == (action == "approve"),
        "Choose a reason for the decision.",
    )
    rules.identifier(ticket, "change ticket ID")
    with journal.locked(workspace_id) as ws:
        allowed = {Role.REVIEWER, Role.OWNER} if action == "revoke" else {Role.REVIEWER}
        reviewer = authorize(ws, user, allowed)
        run = Run.objects.select_related(*RUN_JOINS).get(workspace=ws, pk=run_id)
        data = check_run(ws, run)
        if run.event.digest != run_pin or effective(run) != ("APPROVED" if action == "revoke" else "PENDING"):
            raise Conflict("Decision refused. Refresh the run to see its current review status.")
        record = {"run_pin": run_pin, "reason": reason, "ticket": ticket}
        if action == "revoke":
            record["decision_pin"] = run.decision.digest
            field = "revoked"
        else:
            if reviewer.actor in (run.event.actor, data["sponsor"]):
                raise PermissionDenied
            private_replay(ws, run)
            field = "decision"
            if action == "approve":
                run.valid_until = timezone.now() + timedelta(hours=settings.APPROVAL_HOURS)
                record["valid_until"] = journal.stamp(run.valid_until)
        run.status = RESOLUTIONS[action]
        event = journal.record(ws, reviewer.actor, "run." + run.status.lower(), run.pk, record)
        setattr(run, field, event)
        run.save(update_fields=[field, "status", "valid_until"])
        return run


def export_run(workspace_id, user, run_id, *, include_private):
    with journal.locked(workspace_id) as ws:
        person = authorize(ws, user, access.DETAIL if include_private else access.ALL)
        run = Run.objects.select_related(*RUN_JOINS).get(workspace=ws, pk=run_id)
        check_run(ws, run)
        raw = private_replay(ws, run)[0] if include_private else None
        bundle = _bundle(run, raw)
        event = journal.record(
            ws,
            person.actor,
            "evidence.exported",
            uuid4(),
            {
                "run_pin": run.event.digest,
                "private": include_private,
                "state": effective(run),
                "evidence_sha256": sha256_json(bundle),
            },
        )
        return {"schema": "atlas.audit/evidence/v1", "receipt": event.receipt, "evidence": bundle}


def gate(workspace_id, key, *, run_id, artifact, suite_pin, build, nonce):
    """Fresh, artifact-specific release check. A stored export is never sufficient."""
    rules.digest(artifact, "artifact digest")
    rules.identifier(build, "build ID")
    require(isinstance(nonce, str) and 16 <= len(nonce) <= 64, "Specify a fresh request nonce.")
    rules.identifier(nonce, "nonce")
    with journal.locked(workspace_id) as ws:
        subject = authorize(ws, key, set(), scope=Scope.SUBMIT)
        run = Run.objects.select_related(*RUN_JOINS).get(workspace=ws, pk=run_id)
        data = check_run(ws, run)
        if run.event.actor != subject.actor and isinstance(key, AccessKey):
            # Permit rotation under the same sponsor, never a different workspace or issuer.
            if data["sponsor"] != subject.sponsor or not run.event.actor.startswith("key:"):
                raise PermissionDenied
        pin_matches(suite_pin, data["suite_pin"])
        if not secrets.compare_digest(data["artifact"], artifact) or build != run.build:
            raise Conflict("This build and artifact do not match the signed submission.")
        state = effective(run)
        if state == "APPROVED":
            private_replay(ws, run)
            state = effective(run)
        if state == "APPROVED" and controls.counts(ws)["pause"]:
            state = "PAUSED"
        allowed = state == "APPROVED" and not ws.demo
        issued = journal.record(
            ws,
            subject.actor,
            "gate.checked",
            uuid4(),
            {
                "run_pin": run.event.digest,
                "nonce_sha256": sha256_json(nonce),
                "decision_pin": run.decision.digest if run.decision_id else None,
                "state": state,
                "allowed": allowed,
            },
        )
        check(not allowed or issued.at < run.valid_until)
        return proofs.seal(
            {
                "schema": "atlas.audit/gate/v1",
                "nonce": nonce,
                "workspace": str(ws.pk),
                "at": journal.stamp(issued.at),
                "run": str(run.id),
                "run_pin": run.event.digest,
                "build": run.build,
                "artifact": artifact,
                "suite_pin": suite_pin,
                "status": state,
                "allowed": allowed,
                "valid_until": journal.stamp(run.valid_until) if run.valid_until else None,
                "example": ws.demo,
                "head": ws.head,
                "decision_pin": run.decision.digest if run.decision_id else None,
            },
            settings.SIGNER,
        )
