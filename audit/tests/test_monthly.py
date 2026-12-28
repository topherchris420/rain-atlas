from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from atlas_audit.engine.canonical import sha256_bytes
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from fixtures import CANDIDATE, WorkspaceCase

from atlas_audit import access, examples, journal, monthly, operations, proofs, rules
from atlas_audit.models import Event


class MonthlyReport(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.period = timezone.now().strftime("%Y-%m")

    def reproduce(self, source, event, **opts):
        self.ws.refresh_from_db()
        return monthly.reproduce(
            source,
            settings.PUBLIC_KEY,
            **{
                "head": self.ws.head,
                "workspace": str(self.ws.pk),
                "report_id": str(event.resource),
                **opts,
            },
        )

    def test_archive_reconstruction_after_subsequent_events(self):
        row = self.submit()
        self.gate(row)
        self.decide(row)
        self.gate(row)
        self.decide(row, action="revoke")
        self.gate(row)
        self.submit(build="held", answers=CANDIDATE, idempotency="another")
        self.catalog()
        self.screen()
        raw, event = operations.monthly_review(self.ws.pk, self.auditor, self.period)
        observed = event.receipt["body"]["data"]
        self.assertEqual(observed["report_sha256"], sha256_bytes(raw))
        self.assertIn(b"1 held by policy", raw)
        self.assertIn(b"2 denied", raw)
        self.assertIn(b"CHG-104", raw)
        self.assertNotIn(b"T001", raw)
        self.assertNotIn(b"contact1", raw)
        self.assertNotIn(b"request-01", raw)
        self.assertNotIn(self.token.encode(), raw)
        self.assertNotIn(b"<script", raw)
        self.gate(row)
        ws = operations.export_history(self.ws.pk, self.owner)
        lines = list(journal.history(ws))
        result, generated = self.reproduce(lambda: iter(lines), event)
        self.assertEqual(raw, generated)
        self.assertEqual(result["verified_events"], ws.sequence)
        self.assertLess(result["report_through"], ws.sequence)
        self.assertEqual(result["report_sha256"], observed["report_sha256"])
        for i in (0, event.number - 1, len(lines) - 1):
            bad = deepcopy(lines)
            bad[i]["body"]["actor"] = "someone-else"
            with self.assertRaises(proofs.IntegrityError):
                self.reproduce(lambda bad=bad: iter(bad), event)
        with self.assertRaises(proofs.IntegrityError):
            self.reproduce(lambda: iter(lines), event, head=proofs.BEGIN)
        with self.assertRaises(rules.Refusal):
            self.reproduce(lambda: iter(lines), event, report_id=str(uuid4()))
        with self.assertRaises(proofs.IntegrityError):
            self.reproduce(lambda: iter(lines), event, workspace=str(self.other.pk))
        with (
            patch.object(monthly, "render", return_value=b"edited"),
            self.assertRaises(proofs.IntegrityError),
        ):
            self.reproduce(lambda: iter(lines), event)
        # Never trust a second read of the source file just because the first one passed.
        reads = iter((iter(lines), iter(lines[1:])))
        with self.assertRaises(proofs.IntegrityError):
            self.reproduce(lambda: next(reads), event)

    def test_report_is_available_to_auditor_and_owner_only(self):
        url = "/w/acme/events/"
        payload = dict(operation="report", period=self.period)
        for user in (self.engineer, self.reviewer):
            self.client.force_login(user)
            self.assertNotContains(self.client.get(url), "Download report")
            self.assertEqual(self.client.post(url, payload).status_code, 403)
        self.assertFalse(Event.objects.filter(kind="report.exported").exists())
        for user in (self.auditor, self.owner):
            self.client.force_login(user)
            self.assertContains(self.client.get(url), "Download report")
            result = self.client.post(url, payload)
            self.assertEqual(result.status_code, 200)
            event = Event.objects.get(resource=result["X-Atlas-Report"])
            self.assertEqual(result["X-Atlas-Head"], event.digest)
            self.assertIn(b"Month in progress", result.content)
            self.assertIn(b"No release checks", result.content)
        for period in ("bad", "2001-01", "2099-12"):
            with self.assertRaises(rules.Refusal):
                operations.monthly_review(self.ws.pk, self.owner, period)

    def test_period_boundaries_and_practice_label(self):
        with patch("django.utils.timezone.now", return_value=datetime(2024, 2, 29, 23, 59, tzinfo=UTC)):
            ws = examples.seed(self.owner)
        with patch("django.utils.timezone.now", return_value=datetime(2024, 3, 1, tzinfo=UTC)):
            access.set_member(ws.pk, self.owner, "auditor", "auditor")
            february, _ = operations.monthly_review(ws.pk, self.owner, "2024-02")
            march, _ = operations.monthly_review(ws.pk, self.owner, "2024-03")
        self.assertIn(b"Practice workspace", february)
        self.assertIn(b"Closed month", february)
        self.assertIn(b"2 held by policy", february)
        self.assertIn(b"0 held by policy", march)
        self.assertIn(b"Month in progress", march)
        self.assertIn(b'<th scope="row">Role changes</th><td>1</td>', march)

    def test_revocation_during_report_refuses_the_download(self):
        real = monthly.render

        def demote(*args):
            data = real(*args)
            access.set_member(self.ws.pk, self.owner, "auditor", "engineer")
            return data

        with patch.object(monthly, "render", side_effect=demote), self.assertRaises(PermissionDenied):
            operations.monthly_review(self.ws.pk, self.auditor, self.period)
        self.assertFalse(Event.objects.filter(kind="report.exported").exists())

    def test_signing_fails_on_clock_rollback(self):
        with patch("django.utils.timezone.now", return_value=self.ws.created_at - timedelta(seconds=1)):
            with self.assertRaises((proofs.IntegrityError, rules.Refusal)):
                operations.monthly_review(self.ws.pk, self.owner, self.period)
        self.assertFalse(Event.objects.filter(kind="report.exported").exists())
