import copy
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from atlas_audit.engine.canonical import sha256_bytes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from fixtures import CANDIDATE, KEY, OLD, WorkspaceCase

from atlas_audit import access, examples, journal, operations, proofs, reviews, rules
from atlas_audit.models import AccessKey, Event, Member, Run, Suite, Vault
from atlas_audit.proofs import IntegrityError

THREE = "case_id,action,evidence_id\na,file,e1\nb,escalate,\nc,file,e3\n"


class ComparisonTests(SimpleTestCase):
    def test_omissions_count_and_source_identity_matters(self):
        spec = rules.suite_spec(name="v1", reference=THREE, baseline=None, excess=0, regressions=0)
        report, rows = rules.evaluate(
            spec,
            {"reference": THREE, "baseline": None},
            "case_id,action,evidence_id\nc,file,bad\nb,file,e1\n",
        )
        self.assertEqual(report["metrics"]["cases"], 3)
        self.assertEqual(
            [r["finding"] for r in rows], ["missing_answers", "missed_escalations", "wrong_citation"]
        )
        self.assertEqual(report["status"], "HOLD")
        self.assertIsNone(report["changes"])

    def test_adversarial_csv_is_never_a_valid_run(self):
        key = THREE.encode()
        for text in (
            THREE + "a,file,e1\n",
            THREE + "z,file,e1\n",
            THREE.replace("case_id", "id"),
            THREE.replace("e1", "=SUM()"),
            THREE.replace("file", "account note"),
            THREE.replace("a,file", "a,e1,extra"),
        ):
            with self.subTest(text=text), self.assertRaises(rules.Refusal):
                rules.compare(key, text.encode())
        for bad in [THREE.replace("escalate,", "escalate,citation"), THREE.replace("file,e1", "file,")]:
            with self.assertRaises(rules.Refusal):
                rules.compare(bad.encode(), bad.encode())
        with self.assertRaises(rules.Refusal):
            rules.file_bytes("a" * (2 * 1024 * 1024 + 1))

    def test_only_extra_escalations_are_budgetable(self):
        key = {"reference": THREE, "baseline": THREE}
        extra = THREE.replace("file,e1", "escalate,")

        def result(excess, new, answers=extra):
            spec = rules.suite_spec(name="v1", **key, excess=excess, regressions=new)
            return rules.evaluate(spec, key, answers)[0]

        self.assertEqual(result(1, 1)["status"], "PENDING")
        self.assertEqual(result(1, 0)["failed"], ["regression"])
        for answer in (
            THREE.replace("file,e1", "file,e2"),
            THREE.replace("escalate,", "file,e2"),
            THREE.replace("a,file,e1\n", ""),
            THREE.replace("file,e3", "send,e3"),
        ):
            self.assertEqual(result(2, 2, answer)["status"], "HOLD")
        for total, new in ((1, 2), (3, 1), (True, 0), (-1, 0)):
            with self.assertRaises(rules.Refusal):
                result(total, new)

    def test_equal_totals_do_not_mask_a_regression(self):
        key = {"reference": KEY, "baseline": OLD}
        spec = rules.suite_spec(name="v1", **key, excess=0, regressions=0)
        result, rows = rules.evaluate(spec, key, CANDIDATE)
        self.assertEqual(result["metrics"]["correct"], spec["baseline"]["correct"])
        self.assertEqual(result["changes"], dict(fixed=2, stable=6, regression=2, persistent=2))
        self.assertEqual(sha256_bytes(rules.findings_csv(rows)), result["outcomes_sha256"])


class WorkflowTests(WorkspaceCase):
    @override_settings(APPROVAL_HOURS=2)
    def test_signed_approval_expires_even_if_operator_extends_future_policy(self):
        run = self.submit()
        row = self.decide(run)
        self.assertTrue(self.gate(run)["allowed"])
        with (
            patch("django.utils.timezone.now", return_value=row.valid_until),
            override_settings(APPROVAL_HOURS=48),
        ):
            self.assertFalse(self.gate(run)["allowed"])
            self.assertEqual(self.gate(run)["status"], "EXPIRED")
            self.assertEqual(reviews.count_states(Run.objects.all())["EXPIRED"], 1)
            exported = reviews.export_run(self.ws.pk, self.auditor, run.id, include_private=False)
            self.assertEqual(
                proofs.verify_export(exported, settings.PUBLIC_KEY)["status_at_export"], "EXPIRED"
            )
            Run.objects.filter(pk=run.pk).update(valid_until=row.valid_until + timedelta(days=365))
            with self.assertRaises(IntegrityError):
                self.gate(run)

    def test_release_requires_independent_decision_and_current_bytes(self):
        run = self.submit()
        self.assertEqual(run.status, "PENDING")
        self.assertFalse(self.gate(run)["allowed"])
        for user in (self.owner, self.engineer, self.auditor, self.publisher, self.outsider):
            with self.assertRaises(PermissionDenied):
                self.decide(run, user)
        self.decide(run)
        self.assertTrue(self.gate(run)["allowed"])
        for change in (
            {"build": "new"},
            {"artifact": sha256_bytes(b"other")},
            {"suite_pin": sha256_bytes(b"new")},
        ):
            with self.assertRaises(access.Conflict):
                self.gate(run, **change)
        with self.assertRaises(access.Conflict):
            self.decide(run)
        self.decide(run, self.owner, "revoke")
        self.assertFalse(self.gate(run)["allowed"])
        with self.assertRaises(access.Conflict):
            self.decide(run)
        self.assertEqual(operations.inspect_workspace(self.ws.pk)["vault_records"], 2)

    def test_demotion_cannot_enable_self_approval_and_revokes_keys(self):
        run = self.submit()
        access.set_member(self.ws.pk, self.owner, "engineer", "owner")
        access.set_member(self.ws.pk, self.engineer, "owner", "reviewer")
        with self.assertRaises(PermissionDenied):
            self.decide(run, self.owner)
        self.assertIsNone(access.credential(self.token))
        with self.assertRaises(PermissionDenied):
            self.gate(run)
        with self.assertRaises(rules.Refusal):
            access.set_member(self.ws.pk, self.engineer, "engineer", "remove")

    def test_no_activation_by_role_switch_or_web_submission(self):
        run = self.submit(self.engineer)
        access.set_member(self.ws.pk, self.owner, "engineer", "reviewer")
        with self.assertRaises(PermissionDenied):
            self.decide(run, self.engineer)
        self.decide(run)
        with self.assertRaises(PermissionDenied):
            self.gate(run)

    def test_hold_rejection_and_retirement_are_terminal(self):
        held = self.submit(answers=CANDIDATE)
        with self.assertRaises(access.Conflict):
            self.decide(held)
        second = self.submit(build="r2", idempotency="r2")
        self.decide(second, action="reject")
        self.assertEqual(self.gate(second)["status"], "REJECTED")
        third = self.submit(build="r3", idempotency="r3")
        self.decide(third)
        reviews.retire(self.ws.pk, self.owner, self.suite.pk, self.suite.event.digest, "data")
        self.assertEqual(self.gate(third)["status"], "RETIRED")
        with self.assertRaises(access.Gone):
            self.submit(build="r4", idempotency="r4")

    def test_idempotent_retries_have_one_event_and_one_charge(self):
        run = self.submit()
        self.assertEqual(run.id, self.submit().id)
        self.assertEqual(Event.objects.filter(kind="run.submitted").count(), 1)
        self.assertEqual(run.event.units, 12)
        for kwargs in ({"model": "new"}, {"answers": CANDIDATE}, {"idempotency": "another"}, {"build": "r2"}):
            with self.assertRaises(access.Conflict):
                self.submit(**kwargs)
        self.assertEqual(Run.objects.count(), 1)

    def test_scope_and_workspace_are_rechecked(self):
        key, _ = access.issue(self.other.pk, self.outsider, "pipeline", "submit", 1)
        screen, _ = access.issue(self.ws.pk, self.owner, "support", "screen", 1)
        for user in [self.auditor, self.reviewer, self.outsider, key, screen]:
            with self.assertRaises(PermissionDenied):
                self.submit(user)
        with self.assertRaises(PermissionDenied):
            reviews.register(self.ws.pk, self.engineer, name="bad", reference=KEY)
        with self.assertRaises(Suite.DoesNotExist):
            self.submit(suite_id=uuid4())

    def test_rotation_requires_original_sponsor_and_active_role(self):
        row = self.submit()
        self.decide(row)
        access.set_member(self.ws.id, self.owner, "engineer", "owner")
        new, secret = access.issue(self.ws.pk, self.owner, "replacement", "submit", 1)
        other, _ = access.issue(self.ws.pk, self.engineer, "other", "submit", 5)
        self.assertEqual(access.credential(secret).pk, new.pk)
        self.assertFalse(AccessKey.objects.filter(secret_digest=secret).exists())
        access.revoke_key(self.ws.pk, self.owner, self.publisher.id)
        self.assertIsNone(access.credential(self.token))
        self.assertTrue(self.gate(row, new)["allowed"])
        with self.assertRaises(PermissionDenied):
            self.gate(row, other)
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=2)):
            self.assertIsNone(access.credential(secret))
            with self.assertRaises(PermissionDenied):
                self.gate(row, new)
        access.disable_account(self.owner)
        self.assertIsNone(access.credential(secret))
        with self.assertRaises(PermissionDenied):
            self.gate(row, new)

    def test_practice_has_no_deployments_or_metering(self):
        self.ws = examples.seed(self.owner)
        access.set_member(self.ws.pk, self.owner, "reviewer", "reviewer")
        self.suite = Suite.objects.get(workspace=self.ws)
        self.publisher, _ = access.issue(self.ws.pk, self.owner, "ci", "submit", 10)
        run = self.submit()
        self.decide(run)
        self.assertEqual(self.gate(run)["status"], "APPROVED")
        self.assertFalse(self.gate(run)["allowed"])
        self.assertFalse(Event.objects.filter(workspace=self.ws, units__gt=0).exists())

    def test_atomic_write_rollback(self):
        n = Event.objects.count()
        with patch("atlas_audit.journal.protect", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.submit()
        self.assertEqual(n, Event.objects.count())
        self.assertFalse(Run.objects.exists())
        self.assertEqual(journal.verify(self.ws), self.ws.sequence)


class EvidenceTests(WorkspaceCase):
    def test_role_edits_and_restored_credentials_never_grant_access(self):
        Member.objects.filter(user=self.auditor, workspace=self.ws).update(role="owner")
        with self.assertRaises(IntegrityError):
            access.issue(self.ws.pk, self.auditor, "new", "submit", 10)
        with self.assertRaises(IntegrityError):
            operations.inspect_workspace(self.ws.pk)
        Member.objects.filter(user=self.auditor, workspace=self.ws).update(role="auditor")
        access.revoke_key(self.ws.pk, self.owner, self.publisher.pk)
        AccessKey.objects.filter(pk=self.publisher.pk).update(revoked_at=None)
        with self.assertRaises(IntegrityError):
            self.submit()

    def test_key_issue_refuses_duplicate_form(self):
        self.client.force_login(self.owner)
        path = "/w/acme/access/"
        form = {
            "operation": "issue",
            "name": "ci-copy",
            "scope": "submit",
            "days": 2,
            "intent": self.client.get(path).context["intent"],
        }
        response = self.client.post(path, form)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, response.context["raw"])
        self.assertEqual(self.client.post(path, form).status_code, 302)
        self.assertEqual(AccessKey.objects.filter(name="ci-copy").count(), 1)
        self.assertNotContains(self.client.get(path), response.context["raw"])

    def test_external_key_replay_and_redaction(self):
        run = self.submit()
        self.decide(run)
        payload = reviews.export_run(self.ws.id, self.reviewer, run.id, include_private=True)
        summary = proofs.verify_export(payload, settings.PUBLIC_KEY)
        self.assertTrue(summary["replayed"])
        self.assertEqual(summary["status_at_export"], "APPROVED")
        for user in (self.auditor, self.engineer, self.outsider, self.publisher):
            with self.assertRaises(PermissionDenied):
                reviews.export_run(self.ws.id, user, run.id, include_private=True)
        redacted = reviews.export_run(self.ws.id, self.auditor, run.id, include_private=False)
        self.assertNotIn("ticket-01", str(redacted))
        self.assertFalse(proofs.verify_export(redacted, settings.PUBLIC_KEY)["replayed"])
        with self.assertRaises(IntegrityError):
            proofs.verify_export(payload, Ed25519PrivateKey.generate().public_key())
        for change in ["decision", "suite", "run", "private"]:
            bad = copy.deepcopy(payload)
            bad["evidence"][change] = None
            with self.assertRaises(IntegrityError):
                proofs.verify_export(bad, settings.PUBLIC_KEY)
        payload["evidence"]["private"]["answers"] = CANDIDATE
        with self.assertRaises(IntegrityError):
            proofs.verify_run(payload["evidence"], settings.PUBLIC_KEY)

    def test_snapshot_cannot_hide_revocation(self):
        run = self.submit()
        self.decide(run)
        self.decide(run, action="revoke")
        exported = reviews.export_run(self.ws.pk, self.owner, run.pk, include_private=False)
        self.assertEqual(proofs.verify_export(exported, settings.PUBLIC_KEY)["status_at_export"], "REVOKED")
        exported["evidence"]["revocation"] = None
        with self.assertRaises(IntegrityError):
            proofs.verify_export(exported, settings.PUBLIC_KEY)
        Run.objects.filter(pk=run.pk).update(revoked=None, status="APPROVED")
        with self.assertRaises(IntegrityError):
            self.gate(run)

    def test_signed_chain_and_independent_checkpoint(self):
        self.submit()
        current = operations.export_history(self.ws.id, self.auditor)
        events = list(journal.history(current))

        def verify(rows):
            return proofs.verify_history(
                rows, settings.PUBLIC_KEY, expected_head=current.head, workspace=str(current.pk)
            )

        self.assertEqual(verify(events), current.sequence)
        for invalid in [events[:-1], events[1:], [], list(reversed(events)), events + [events[-1]]]:
            with self.assertRaises(IntegrityError):
                verify(invalid)
        events[1]["body"]["units"] += 1
        with self.assertRaises(IntegrityError):
            verify(events)

    def test_database_refuses_mutation(self):
        first = Event.objects.filter(workspace=self.ws, number=1)
        with self.assertRaises(DatabaseError), transaction.atomic():
            first.update(actor="user:500")
        with self.assertRaises(DatabaseError), transaction.atomic():
            first.delete()
        self.assertEqual(journal.verify(self.ws), self.ws.sequence)

    def test_ciphertext_swap_wrong_key_and_tampered_pointer_close_gate(self):
        run = self.submit()
        self.decide(run)
        raw = bytes(Vault.objects.get(event=run.event).ciphertext)
        self.assertNotIn(b"ticket-01", raw)
        with override_settings(DATA_KEY=b"\\0" * 32), self.assertRaises(IntegrityError):
            self.gate(run)
        Vault.objects.filter(event=run.event).update(
            ciphertext=Vault.objects.get(event=self.suite.event).ciphertext
        )
        with self.assertRaises(IntegrityError):
            self.gate(run)
        with self.assertRaises(IntegrityError):
            operations.inspect_workspace(self.ws.pk)
        Vault.objects.filter(event=run.event).update(ciphertext=raw)
        self.assertTrue(self.gate(run)["allowed"])
        Run.objects.filter(pk=run.pk).update(build="something-else")
        with self.assertRaises(IntegrityError):
            self.gate(run)
