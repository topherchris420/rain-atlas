from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.utils import timezone
from fixtures import WorkspaceCase

from atlas_audit import access, controls, guarding, operations, proofs, rules
from atlas_audit.models import Vault


class Controls(WorkspaceCase):
    def place(self, user=None, category="pause", ticket="INC-10"):
        return controls.place(self.ws.pk, user or self.reviewer, category, ticket)

    def remove(self, row):
        request = controls.transition(self.ws.pk, self.owner, "request", row.digest, "CH-2")
        return controls.transition(self.ws.pk, self.reviewer, "clear", request.digest)

    def test_pause_stops_approved_release_and_reviewed_drafts(self):
        row = self.decide(self.submit())
        self.catalog()
        batch = self.screen()[0]
        guarding.review(
            self.ws.pk,
            self.reviewer,
            batch.pk,
            selected=["request-01"],
            pin=batch.event.digest,
            ticket="CHG-1",
        )

        def drafts():
            return guarding.drafts(
                self.ws.pk,
                self.host,
                screening_id=batch.pk,
                catalog_pin=self.cat.event.digest,
                nonce=uuid4().hex,
            )["body"]

        self.assertEqual(len(drafts()["references"]), 1)
        self.assertTrue(self.gate(row)["allowed"])
        first = self.place()
        second = self.place(self.owner, ticket="INC-12")
        self.assertEqual(self.gate(row)["status"], "PAUSED")
        self.assertFalse(self.gate(row)["allowed"])
        self.assertFalse(drafts()["references"])
        self.assertEqual(drafts()["status"], "PAUSED")
        self.remove(first)
        self.assertFalse(self.gate(row)["allowed"])
        self.assertFalse(controls.active(self.other))
        self.remove(second)
        self.assertTrue(self.gate(row)["allowed"])
        self.assertEqual(len(drafts()["references"]), 1)
        operations.inspect_workspace(self.ws.pk)

    def test_hold_blocks_prune_and_preserves_replay(self):
        self.submit()
        row = self.place(self.auditor, "preserve")
        before = Vault.objects.count()
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=3700)):
            self.assertEqual(operations.prune(self.ws.pk)["evidence_holds"], 1)
            with self.assertRaisesRegex(rules.Refusal, "Evidence hold"):
                operations.prune(self.ws.pk, apply=True)
            self.assertEqual(before, Vault.objects.count())
            self.remove(row)
            self.assertEqual(operations.prune(self.ws.pk, apply=True)["private_records"]["runs"], 1)
        operations.inspect_workspace(self.ws.pk)

    def test_scope_and_dual_control(self):
        for user in (self.auditor, self.engineer, self.outsider, self.publisher):
            with self.assertRaises(PermissionDenied):
                self.place(user)
        with self.assertRaises(PermissionDenied):
            self.place(self.reviewer, "preserve")
        with self.assertRaises(rules.Refusal):
            self.place(ticket="sensitive matter")
        item = self.place()
        with self.assertRaises(access.Conflict):
            self.place()
        with self.assertRaises(access.Conflict):
            controls.transition(self.other.id, self.outsider, "request", item.digest, "CH-1")
        req = controls.transition(self.ws.id, self.owner, "request", item.digest, "CH-1")
        with self.assertRaises(PermissionDenied):
            controls.transition(self.ws.id, self.owner, "clear", req.digest)
        access.set_member(self.ws.id, self.owner, "engineer", "owner")
        access.set_member(self.ws.id, self.engineer, "owner", "reviewer")
        with self.assertRaisesRegex(rules.Refusal, "different person"):
            controls.transition(self.ws.id, self.owner, "clear", req.digest)
        with self.assertRaisesRegex(rules.Refusal, "active owner"):
            controls.transition(self.ws.id, self.reviewer, "clear", req.digest)
        controls.transition(self.ws.id, self.engineer, "cancel", req.digest)
        with self.assertRaises(access.Conflict):
            controls.transition(self.ws.id, self.reviewer, "clear", req.digest)
        self.assertIsNone(access.credential(self.token))
        self.ws.refresh_from_db()
        self.assertEqual(controls.counts(self.ws)["pause"], 1)

    def test_signed_record_required(self):
        row = self.decide(self.submit())
        matter = self.place()
        # Simulate inconsistent storage on read without bypassing the immutable DB trigger.
        from atlas_audit import journal

        original = journal.checked

        def verify(entry, **kwargs):
            if entry.pk == matter.pk:
                entry.actor = "user:0"
            return original(entry, **kwargs)

        with patch.object(journal, "checked", side_effect=verify), self.assertRaises(proofs.IntegrityError):
            self.gate(row)

    def test_engineer_read_only_and_no_cross_workspace_access(self):
        self.client.force_login(self.engineer)
        self.assertNotContains(self.client.get("/w/acme/controls/"), "Pause releases and drafts")
        self.assertEqual(self.client.get("/w/other/controls/").status_code, 404)
        self.assertEqual(
            self.client.post(
                "/w/acme/controls/", {"operation": "place", "category": "pause", "ticket": "INC-1"}
            ).status_code,
            403,
        )
