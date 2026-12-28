import runpy
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.test import override_settings
from fixtures import WorkspaceCase

from atlas_audit import access, controls, deployment, oidc, proofs, rules
from atlas_audit.models import Event, Identity, Installation

provider = oidc.Provider(
    "https://login.example.test",
    "app",
    "secret-for-test",
    "https://audit.example.test/sso/callback/",
    "mfa",
    ("login.example.test",),
)


class Recovery(WorkspaceCase):
    def test_quarantine_protects_even_authenticated_requests(self):
        self.client.force_login(self.owner)
        Installation.objects.update(recovering=True)
        for path in ["/health/ready", "/w/acme/", "/api/v1/gate", "/login/"]:
            self.assertEqual(self.client.get(path).status_code, 503)
        self.assertEqual(self.client.get("/health/ready").json(), {"status": "unavailable"})
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        with self.assertRaises(rules.Refusal):
            deployment.checkpoint()

    def test_cannot_accept_changed_access_ledger_or_bad_proof(self):
        point = deployment.checkpoint()
        self.submit()
        newer = deployment.checkpoint()
        Identity.objects.create(user=self.owner, issuer=provider.issuer, subject="fresh")
        Installation.objects.update(recovering=True)
        for receipt in (point, newer):
            with self.assertRaisesRegex(rules.Refusal, "differs"):
                deployment.accept_restore(receipt, "DR-200")
        forged = deepcopy(newer)
        forged["body"]["state"] = proofs.BEGIN
        with self.assertRaises(proofs.IntegrityError):
            deployment.accept_restore(forged, "DR-200")
        self.assertTrue(Installation.objects.get().recovering)
        self.assertIsNotNone(access.credential(self.token))

    def test_requires_new_keys_and_new_human_decisions(self):
        row = self.decide(self.submit())
        self.assertTrue(self.gate(row)["allowed"])
        controls.place(self.ws.id, self.auditor, "preserve", "CASE-82")
        receipt = deployment.checkpoint()
        self.assertNotIn("owner", str(receipt))
        with self.assertRaises(rules.Refusal):
            deployment.accept_restore(receipt, "DR-200")
        Installation.objects.update(recovering=True)
        result = deployment.accept_restore(receipt, "DR-200")
        self.assertEqual(result["paused_workspaces"], 2)
        self.assertIsNone(access.credential(self.token))
        with self.assertRaises(PermissionDenied):
            self.gate(row)
        rotated, _ = access.issue(self.ws.pk, self.owner, "new-key", "submit", 3)
        self.assertEqual(self.gate(row, key=rotated)["status"], "PAUSED")
        self.ws.refresh_from_db()
        self.assertEqual(controls.counts(self.ws), dict(preserve=1, pause=1))
        with self.assertRaises(rules.Refusal):
            deployment.accept_restore(receipt, "DR-200")


class Deployment(WorkspaceCase):
    def test_local_install_refuses_production_lock(self):
        report = deployment.production_check()
        body = proofs.unseal(report, settings.PUBLIC_KEY, deployment.READINESS)
        self.assertFalse(body["eligible"])
        self.assertFalse(body["checks"]["oidc_only"])
        self.assertNotIn("owner@", str(report))
        with self.assertRaises(rules.Refusal):
            deployment.activate(report, "SEC-2")

    def bind(self):
        access.set_member(self.other.id, self.outsider, "reviewer", "reviewer")
        for user in (self.owner, self.reviewer, self.outsider):
            Identity.objects.create(user=user, issuer=provider.issuer, subject=str(user.pk))

    @override_settings(HTTPS=True, TRUSTED_PROXY="127.0.0.1", LOGIN_MODE="oidc", OIDC=provider)
    def test_lock_is_signed_and_survives_restart_or_policy_drift(self):
        self.bind()
        with patch("atlas_audit.deployment._runtime", return_value=True):
            report = deployment.production_check()
            self.assertTrue(report["body"]["eligible"])
            with (
                patch("atlas_audit.deployment.time.time", return_value=report["body"]["checked_at"] + 601),
                self.assertRaises(rules.Refusal),
            ):
                deployment.activate(report, "CHG-8")
            policy = deployment.activate(report, "CHG-8")
            self.assertEqual(Event.objects.filter(kind="production.locked").count(), 2)
            deployment.enforce(startup=True)
            with self.assertRaises(rules.Refusal):
                deployment.activate(report, "CHG-8")
            for update in (
                dict(OIDC=None, LOGIN_MODE="local"),
                dict(OIDC=replace(provider, acr="")),
                dict(APPROVAL_HOURS=1),
                dict(TRUSTED_PROXY="192.0.2.8"),
            ):
                with self.settings(**update), self.assertRaises(rules.Refusal):
                    deployment.enforce()
            with self.settings(APPROVAL_HOURS=2):
                fresh = deployment.production_check()
                self.assertFalse(fresh["body"]["settings_match"])
                with self.assertRaises(rules.Refusal):
                    deployment.activate(fresh, "CHG-9", proofs.BEGIN)
                new = deployment.activate(fresh, "CHG-9", policy["sha256"])
                self.assertEqual(new["body"]["previous"], policy["sha256"])
                deployment.enforce(startup=True)
        with self.assertRaises(rules.Refusal):
            deployment.enforce()

    @override_settings(HTTPS=True, TRUSTED_PROXY="127.0.0.1", LOGIN_MODE="oidc", OIDC=provider)
    def test_eligibility_rejects_unbound_reviewers_and_weak_settings(self):
        with patch("atlas_audit.deployment._runtime", return_value=True):
            self.assertFalse(deployment.production_check()["body"]["eligible"])
            self.bind()
            with self.settings(OIDC=replace(provider, acr="")):
                self.assertFalse(deployment.production_check()["body"]["eligible"])
            fresh = deployment.production_check()
            Identity.objects.filter(user=self.reviewer).delete()
            with self.assertRaises(rules.Refusal):
                deployment.activate(fresh, "CHG-77")

    @override_settings(HTTPS=True, TRUSTED_PROXY="127.0.0.1", LOGIN_MODE="oidc", OIDC=provider)
    def test_client_requires_fresh_report_and_latest_workspace_lock(self):
        from atlas_audit.client import Client

        probe = runpy.run_path(str(Path(__file__).resolve().parents[1] / "deploy/check_site.py"))
        self.bind()
        _, token = access.issue(self.ws.pk, self.owner, "verify", "archive", 1)
        with patch("atlas_audit.deployment._runtime", return_value=True):
            first = deployment.activate(deployment.production_check(), "CHG-1")
            report = deployment.production_check()
            second = deployment.activate(report, "CHG-2", first["sha256"])
            applied = deployment.production_check()
            probe["verify_report"](applied, settings.PUBLIC_KEY, second["sha256"])
            with self.assertRaises(rules.Refusal):
                probe["verify_report"](report, settings.PUBLIC_KEY, second["sha256"])
            with (
                patch("time.time", return_value=applied["body"]["checked_at"] + 601),
                self.assertRaises(rules.Refusal),
            ):
                probe["verify_report"](applied, settings.PUBLIC_KEY, second["sha256"])

            def respond(request):
                response = self.client.post(
                    request.url.path,
                    request.content,
                    content_type="application/json",
                    HTTP_AUTHORIZATION=request.headers["Authorization"],
                    secure=True,
                )
                return httpx.Response(
                    response.status_code,
                    content=response.content,
                    headers={"content-type": "application/json"},
                )

            service = Client(
                "https://audit.example.test",
                token,
                settings.PUBLIC_KEY,
                transport=httpx.MockTransport(respond),
            )
            summary = probe["inspect_history"](service, str(self.ws.id), second["sha256"])
            self.assertEqual(summary["workspace"], str(self.ws.id))
            with self.assertRaisesRegex(rules.Refusal, "expected current policy"):
                probe["inspect_history"](service, str(self.ws.id), first["sha256"])
