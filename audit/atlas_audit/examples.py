"""Fictional input for a separate, permanently non-releasing workspace."""

from datetime import timedelta

from django.db import transaction

from . import access, guarding, reviews
from .engine.canonical import sha256_bytes
from .engine.review import actions


def support(slug, day):
    cases, sources, requests = [], [], []
    for i, state in enumerate(["open", "escalate", "open", "closed", "open", "open"], 1):
        case = {"case_id": f"T{i:03}", "topic": "shipping", "recipient_id": f"contact{i}", "state": state}
        cases.append(case)
        sources.append(
            {
                "evidence_id": f"S{i}",
                "topic": "shipping",
                "template_id": f"ship-v{i}",
                "status": "revoked" if i == 6 else "approved",
                "valid_from": (day - timedelta(days=7)).isoformat(),
                "valid_through": (day + timedelta(days=-1 if i == 3 else 7)).isoformat(),
                "template_sha256": sha256_bytes(f"Fictional shipping template {i}".encode()),
            }
        )
        requests.append(
            {
                "request_id": f"request-{i:02}",
                "workspace": slug,
                "case_id": case["case_id"],
                "recipient_id": case["recipient_id"],
                "action": "send_update",
                "evidence_id": f"S{i}",
                "template_id": f"ship-v{i}",
            }
        )
    return (
        {
            "schema": guarding.CATALOG,
            "workspace": slug,
            "revision": f"support-{day}",
            "as_of": day.isoformat(),
            "cases": cases,
            "sources": sources,
        },
        {"schema": "atlas.support-requests/v1", "requests": requests},
    )


def files(ws):
    ref, old, ok = actions.examples()
    catalog, proposals = support(ws.slug, guarding.today())
    return {
        "reference.csv": ref,
        "baseline.csv": old,
        "candidate.csv": actions.sample_update(),
        "corrected.csv": ok,
        "catalog.json": catalog,
        "proposals.json": proposals,
    }


@transaction.atomic
def seed(owner, slug="practice"):
    ws = access.create_workspace(owner, slug, "Northstar Support", demo=True)
    ref, old, ok = actions.examples()
    suite = reviews.register(ws.id, owner, name="support-v1", reference=ref.decode(), baseline=old.decode())
    for label, answers in (("2.0.0", old), ("2.0.1", actions.sample_update()), ("2.0.2", ok)):
        build = "support-" + label
        reviews.submit(
            ws.id,
            owner,
            suite_id=suite.pk,
            suite_pin=suite.event.digest,
            build=build,
            model="routing-agent",
            artifact=sha256_bytes(build.encode()),
            answers=answers.decode(),
            idempotency=build,
        )
    catalog, proposals = support(slug, guarding.today())
    item = guarding.publish(ws.pk, owner, catalog, "")
    guarding.screen(ws.pk, owner, catalog_pin=item.event.digest, proposals=proposals, idempotency="initial")
    return ws
