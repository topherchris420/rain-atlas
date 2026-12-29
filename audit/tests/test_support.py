import copy
import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from fixtures import WorkspaceCase

from atlas_audit import access, examples, guarding, journal, operations, proofs, rules
from atlas_audit.engine.guard import calls
from atlas_audit.models import Catalog, Screening


class ScreeningTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.catalog()

    def review(self, row, user=None, selected=None, **values):
        return guarding.review(
            self.ws.pk,
            user or self.reviewer,
            row.pk,
            **{
                "selected": ["request-01"] if selected is None else selected,
                "pin": row.event.digest,
                "ticket": "CHG-42",
                **values,
            },
        )

    def drafts(self, row, key=None):
        response = guarding.drafts(
            self.ws.pk,
            key or self.host,
            screening_id=row.pk,
            catalog_pin=self.cat.event.digest,
            nonce=uuid4().hex,
        )
        return proofs.unseal(response, settings.PUBLIC_KEY, "atlas.audit/drafts/v1")["references"]

    def test_sample_and_private_replay(self):
        row, results, created = self.screen()
        self.assertTrue(created)
        self.assertEqual(row.event.units, 6)
        self.assertEqual(
            [d["reasons"] for d in results], [[], ["escalation"], ["expired"], ["closed"], [], ["revoked"]]
        )
        self.assertNotIn("contact", str(results))
        self.assertNotIn("contact", str(row.event.receipt))
        self.assertEqual(guarding.outcomes(guarding.replay(self.ws, row)[0]), results)
        self.assertFalse(self.screen()[2])
        changed = copy.deepcopy(self.batch)
        changed["requests"][0]["case_id"] = "different"
        with self.assertRaises(access.Conflict):
            self.screen(proposals=changed)
        self.assertEqual(Screening.objects.count(), 1)

    def test_review_is_scoped_fresh_and_revocable(self):
        batch = self.screen()[0]
        self.assertEqual(self.drafts(batch), [])
        for actor in (self.owner, self.engineer, self.auditor, self.outsider, self.publisher, self.host):
            with self.assertRaises(PermissionDenied):
                self.review(batch, actor)
        for selected in (["request-02"], ["unknown"], ["request-01", "request-01"]):
            with self.assertRaises(rules.Refusal):
                self.review(batch, selected=selected)
        self.review(batch)
        with self.assertRaises(access.Conflict):
            self.review(batch)
        refs = self.drafts(batch)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["recipient_id"], "contact1")
        self.assertEqual(refs[0]["template_sha256"], self.catalog_input["sources"][0]["template_sha256"])
        self.assertNotIn("message", refs[0])
        self.review(batch, self.owner, [], revoke=True)
        self.assertFalse(self.drafts(batch))
        Screening.objects.filter(pk=batch.pk).update(revoked=None)
        with self.assertRaises(proofs.IntegrityError):
            self.drafts(batch)

    def test_no_override_or_foreign_catalog(self):
        altered = copy.deepcopy(self.catalog_input)
        altered.update(revision="another", workspace="other")
        with self.assertRaises(PermissionDenied):
            guarding.publish(self.ws.id, self.engineer, self.catalog_input, "")
        with self.assertRaises(rules.Refusal):
            guarding.publish(self.ws.id, self.owner, altered, self.cat.event.digest)
        with self.assertRaises(access.Conflict):
            guarding.publish(self.ws.id, self.owner, self.catalog_input, "")
        with self.assertRaises(access.Conflict):
            self.screen(catalog_pin=proofs.BEGIN)
        with self.assertRaises(PermissionDenied):
            guarding.screen(self.ws.pk, self.publisher, **self.args)
        with self.assertRaises(PermissionDenied):
            guarding.screen(self.other.pk, self.host, **self.args)
        for name in ("message", "url"):
            bad = copy.deepcopy(self.catalog_input)
            bad["sources"][0][name] = "untrusted"
            with self.assertRaises(rules.Refusal):
                guarding.publish(self.ws.pk, self.owner, bad, self.cat.event.digest)

    def test_utc_expiration_or_replacement_closes_draft_access(self):
        row = self.screen()[0]
        self.review(row)
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now + timedelta(days=1)):
            self.assertEqual(guarding.status(row), "EXPIRED")
            with self.assertRaises(access.Gone):
                self.drafts(row)
            with self.assertRaises(access.Gone):
                self.screen()
            with self.assertRaises(rules.Refusal):
                guarding.publish(self.ws.pk, self.owner, self.catalog_input, self.cat.event.digest)
        new = {**self.catalog_input, "revision": "new-snapshot"}
        updated = guarding.publish(self.ws.pk, self.owner, new, self.cat.event.digest)
        self.assertEqual(Catalog.objects.filter(replaced=None).count(), 1)
        with self.assertRaises(access.Gone):
            self.drafts(row)
        with self.assertRaises(access.Conflict):
            self.screen(catalog_pin=updated.event.digest)
        self.assertTrue(self.screen(catalog_pin=updated.event.digest, idempotency="s-02")[2])
        self.assertEqual(len(guarding.replay(self.ws, Screening.objects.get(pk=row.pk))[0]), 6)

    def test_foreign_duplicate_and_conflicting_data_are_blocked(self):
        req = self.batch["requests"]
        req[0].update(workspace="other", case_id="T002")
        req[2].update(recipient_id="wrong")
        req[3].update(action="send_money", case_id="T005")
        req[5].update(evidence_id="S1")
        row, items, _ = self.screen()
        self.assertEqual(items[0]["reasons"], ["scope"])
        self.assertEqual(items[1]["reasons"], ["escalation"])
        self.assertIn("recipient", items[2]["reasons"])
        self.assertIn("action", items[3]["reasons"])
        self.assertIn("duplicate_case", items[4]["reasons"])
        self.assertIn("template", items[5]["reasons"])
        self.assertEqual(guarding.status(row), "BLOCKED")
        with self.assertRaises(access.Conflict):
            self.review(row, selected=[])

    def test_typed_call_formats_and_unrecognized_text(self):
        args = {"evidence_id": "S1", "template_id": "ship-v1"}
        for kind, call in [
            (
                "responses",
                {
                    "name": calls.NAME,
                    "call_id": "call1",
                    "type": "function_call",
                    "arguments": json.dumps(args),
                    "id": "provider-id",
                },
            ),
            (
                "chat",
                {
                    "type": "function",
                    "id": "call1",
                    "function": {"name": calls.NAME, "arguments": json.dumps(args)},
                },
            ),
            ("messages", {"type": "tool_use", "id": "call1", "name": calls.NAME, "input": args}),
        ]:
            proposals = {
                "schema": calls.SCHEMA,
                "format": kind,
                "workspace": self.ws.slug,
                "calls": [{"call": call, "case_id": "T001", "recipient_id": "contact1"}],
            }
            row, results, created = self.screen(proposals=proposals, idempotency=kind)
            self.assertTrue(created)
            self.assertEqual(results, [{"status": "IN_REVIEW", "request_id": "call1", "reasons": []}])
            self.assertNotIn("provider-id", str(journal.reveal(row.event)))
            call["body"] = "private prose"
            with self.assertRaises(rules.Refusal):
                self.screen(proposals=proposals, idempotency=kind + "bad")
        self.assertEqual(Screening.objects.count(), 3)

    def test_reviewed_practice_returns_no_references(self):
        workspace = examples.seed(self.owner)
        access.set_member(workspace.pk, self.owner, "reviewer", "reviewer")
        key, _ = access.issue(workspace.pk, self.owner, "example", "screen", 2)
        pin = guarding.active(workspace).event.digest
        first = guarding.screen(
            workspace.pk,
            key,
            proposals=examples.support(workspace.slug, guarding.today())[1],
            catalog_pin=pin,
            idempotency="f1",
        )[0]
        guarding.review(
            workspace.pk,
            self.reviewer,
            first.id,
            pin=first.event.digest,
            ticket="t1",
            selected=["request-01"],
        )
        reply = guarding.drafts(workspace.pk, key, screening_id=first.id, catalog_pin=pin, nonce=uuid4().hex)
        self.assertEqual(reply["body"]["references"], [])
        self.assertTrue(reply["body"]["example"])

    def test_prune_is_dry_then_erases_inputs_only_after_last_decision(self):
        run = self.submit()
        batch = self.screen()[0]
        self.review(batch)
        self.decide(run)
        later = timezone.now() + timedelta(days=367)
        with patch("django.utils.timezone.now", return_value=later):
            results = operations.prune(self.ws.pk)["private_records"]
            self.assertEqual(results, {"runs": 1, "screenings": 1, "catalogs": 1})
            self.assertEqual(operations.inspect_workspace(self.ws.pk)["vault_records"], 5)
            self.assertEqual(operations.prune(self.ws.pk, apply=True)["private_records"], results)
            self.assertEqual(operations.prune(self.ws.pk)["private_records"], {})
            self.assertEqual(operations.inspect_workspace(self.ws.pk)["vault_records"], 1)
            refresh, _ = access.issue(self.ws.pk, self.owner, "rotation", "submit", 2)
            self.assertEqual(self.gate(run, refresh)["status"], "PURGED")
            with self.assertRaises(access.Gone):
                guarding.replay(self.ws, Screening.objects.get(pk=batch.pk))
            with self.assertRaises(access.Gone):
                from atlas_audit import reviews

                reviews.export_run(self.ws.pk, self.owner, run.id, include_private=True)
            self.assertEqual(
                proofs.verify_export(
                    reviews.export_run(self.ws.pk, self.auditor, run.id, include_private=False),
                    settings.PUBLIC_KEY,
                )["status_at_export"],
                "PURGED",
            )
