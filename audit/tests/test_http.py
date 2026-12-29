import copy
import io
import json
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.db import connections
from django.test import Client as Browser
from django.test import override_settings
from fixtures import CANDIDATE, OK, PASSWORD, WorkspaceCase

from atlas_audit import access, client, guarding, journal, proofs, rules
from atlas_audit.models import Event, Run
from atlas_audit.wsgi import application


class RequestTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.url = "/api/v1/runs"
        self.data = dict(
            suite_id=str(self.suite.id),
            suite_pin=self.suite.event.digest,
            build="build-01",
            model="routing",
            answers_csv=OK,
            artifact=self.artifact,
        )
        self.headers = {"HTTP_AUTHORIZATION": "Bearer " + self.token, "HTTP_IDEMPOTENCY_KEY": "retry-1"}

    def post(self, data=None, **headers):
        return self.client.post(
            self.url,
            self.data if data is None else data,
            content_type="application/json",
            **{**self.headers, **headers},
        )

    def test_live_and_ready_have_minimal_content(self):
        self.assertEqual(self.client.get("/health/live").json(), {"status": "live"})
        self.assertEqual(self.client.get("/health/ready").json(), {"status": "ready"})
        with override_settings(DATA_KEY=b"x" * 32):
            self.assertEqual(self.client.get("/health/ready").status_code, 503)
            self.assertEqual(self.client.get("/health/live").status_code, 200)

    def test_malformed_or_unexpected_body_never_commits(self):
        for raw in [
            b'{"model":1,"model":2}',
            b"{}",
            b"{",
            b"[]",
            b'{"x":NaN}',
            b'{"x":1e9999}',
            {**self.data, "allow": True},
            {**self.data, "suite_id": []},
            {**self.data, "artifact": None},
            {**self.data, "answers_csv": {}},
            {**self.data, "answers_csv": "case_id,action,evidence_id\nx,=2+2,\n"},
        ]:
            with self.subTest(payload=type(raw)):
                self.assertEqual(self.post(raw).status_code, 400)
        self.assertEqual(self.post(HTTP_IDEMPOTENCY_KEY="").status_code, 400)
        self.assertEqual(
            self.client.post(self.url, b"{}", content_type="text/plain", **self.headers).status_code, 415
        )
        self.assertEqual(self.post(HTTP_CONTENT_ENCODING="gzip").status_code, 415)
        self.assertEqual(self.post(HTTP_ORIGIN=settings.ORIGIN).status_code, 403)
        self.assertEqual(self.post(b" " * (8 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.client.get(self.url, **self.headers).status_code, 405)
        self.assertFalse(Run.objects.exists())

    def test_machine_bearer_does_not_trust_session_or_request_workspace(self):
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.post(self.url, self.data, content_type="application/json").status_code, 401
        )
        bad_key, foreign = access.issue(self.other.pk, self.outsider, "robot", "submit", 2)
        self.assertEqual(self.post(HTTP_AUTHORIZATION="Bearer " + foreign).status_code, 404)
        _, observer = access.issue(self.ws.pk, self.owner, "meter", "observe", 2)
        self.assertEqual(self.post(HTTP_AUTHORIZATION="Bearer " + observer).status_code, 403)
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["created"])
        self.assertEqual(self.post().status_code, 200)
        self.assertFalse(self.post().json()["created"])
        self.assertEqual(self.post({**self.data, "build": "build-02"}).status_code, 409)
        self.assertEqual(self.client.get("/api/v1/metrics", **self.headers).status_code, 403)
        metrics = self.client.get("/api/v1/metrics", HTTP_AUTHORIZATION="Bearer " + observer)
        self.assertContains(metrics, "atlas_audit_units_total 12")
        self.assertNotContains(metrics, "routing")
        self.assertNotIn("ticket-", response.content.decode())
        self.assertNotIn(self.token, response.content.decode())
        self.assertEqual(bad_key.workspace_id, self.other.pk)

    def test_no_cookies_keys_arguments_or_private_content_in_access_logs(self):
        output = io.StringIO()
        with redirect_stderr(output):
            result = self.post()
            self.client.get("/sso/callback/?code=confidential-code&state=bad")
            with patch("atlas_audit.reviews.submit", side_effect=proofs.IntegrityError("redacted-exception")):
                refused = self.post()
        self.assertEqual(refused.status_code, 503)
        self.assertIn(result.headers["X-Request-Id"], output.getvalue())
        self.assertIn("IntegrityError", output.getvalue())
        for term in (self.token, "ticket-", "confidential-code", "redacted-exception", "routing"):
            self.assertNotIn(term, output.getvalue())
            self.assertNotIn(term, refused.content.decode())
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.assertEqual(result.headers["X-Frame-Options"], "DENY")
        self.assertNotIn("unsafe-", result.headers["Content-Security-Policy"])

    @override_settings(API_RATE=1)
    def test_scoped_throttles_are_shared_by_workers(self):
        self.assertEqual(self.post().status_code, 201)
        peer = Browser(**self.client.defaults)
        response = peer.post(self.url, self.data, content_type="application/json", **self.headers)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(Run.objects.count(), 1)


class LoginTests(WorkspaceCase):
    def test_host_csrf_cookie_and_tenant_boundary(self):
        secure = Browser(enforce_csrf_checks=True, **self.client.defaults)
        self.assertEqual(secure.get("/login/", HTTP_HOST="another.example").status_code, 400)
        self.assertEqual(secure.get("/login/", HTTP_HOST="127.0.0.1:8989").status_code, 400)
        self.assertEqual(secure.get("/login/").status_code, 200)
        csrf = secure.cookies[settings.CSRF_COOKIE_NAME].value
        data = {"username": "owner", "password": PASSWORD}
        self.assertEqual(secure.post("/login/", data).status_code, 403)
        data["csrfmiddlewaretoken"] = csrf
        self.assertEqual(
            secure.post("/login/", data, HTTP_ORIGIN="https://untrusted.example").status_code, 403
        )
        self.assertEqual(secure.post("/login/", data, HTTP_ORIGIN=settings.ORIGIN).status_code, 302)
        self.assertIn(SESSION_KEY, secure.session)
        self.assertTrue(secure.cookies[settings.SESSION_COOKIE_NAME]["httponly"])
        self.assertEqual(secure.get("/w/other/").status_code, 404)
        self.assertEqual(secure.post("/w/acme/access/", {"operation": "member"}).status_code, 403)
        self.assertEqual(secure.get("/logout/").status_code, 405)
        self.assertEqual(
            secure.post(
                "/logout/", HTTP_X_CSRFTOKEN=secure.cookies[settings.CSRF_COOKIE_NAME].value
            ).status_code,
            302,
        )
        self.assertNotIn(SESSION_KEY, secure.session)

    def test_password_change_cannot_keep_other_sessions(self):
        other = Browser(**self.client.defaults)
        for browser in (other, self.client):
            self.assertTrue(browser.login(username="owner", password=PASSWORD))
        value = "second-fixture-secret-value"
        response = self.client.post(
            "/password/", {"old_password": PASSWORD, "new_password1": value, "new_password2": value}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/w/acme/").status_code, 200)
        self.assertEqual(other.get("/w/acme/").status_code, 302)

    def test_signin_throttle_and_restriction(self):
        for _ in range(8):
            self.assertEqual(
                self.client.post("/login/", {"username": "owner", "password": "bad"}).status_code, 401
            )
        self.assertEqual(
            self.client.post("/login/", {"username": "owner", "password": PASSWORD}).status_code, 429
        )
        self.client.force_login(self.owner)
        with override_settings(LOGIN_MODE="oidc"):
            self.assertEqual(self.client.get("/w/acme/").status_code, 302)
            self.assertEqual(
                self.client.post("/login/", {"username": "owner", "password": PASSWORD}).status_code, 403
            )

    def test_direct_object_references_and_case_data_are_restricted(self):
        row = self.submit(answers=CANDIDATE)
        path = f"/w/acme/builds/{row.pk}/"
        for user in (self.engineer, self.auditor):
            self.client.force_login(user)
            self.assertNotContains(self.client.get(path), "ticket-01")
            self.assertEqual(self.client.post(path, {"operation": "csv"}).status_code, 403)
            self.assertEqual(self.client.post(path, {"operation": "private"}).status_code, 403)
            self.assertEqual(self.client.get("/w/acme/access/").status_code, 403)
            self.assertEqual(self.client.get("/w/acme/examples/reference.csv").status_code, 404)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(path.replace("/acme/", "/other/")).status_code, 404)
        self.assertEqual(self.client.post(path, {"operation": "summary"}).status_code, 404)
        self.client.force_login(self.reviewer)
        self.assertContains(self.client.get(path), "ticket-01")
        self.assertEqual(self.client.get("/w/acme/builds/new/").status_code, 403)


class SDKTests(WorkspaceCase):
    def test_ci_and_support_in_process_with_no_network(self):
        # Django's TestCase owns a transaction. Like the Django test client,
        # prevent WSGI request-start/finish cleanup from closing its connection.
        self.enterContext(patch.object(connections["default"], "close_if_unusable_or_obsolete"))
        transport = httpx.WSGITransport(app=application)
        api = client.Client(settings.ORIGIN, self.token, settings.PUBLIC_KEY, transport=transport)
        common = dict(artifact=self.artifact, suite_pin=self.suite.event.digest, build="release-1")
        result = api.submit(
            suite_id=self.suite.id, model="agent", idempotency="req-1", answers_csv=OK, **common
        )
        row = Run.objects.get(pk=result["body"]["resource"])
        self.assertFalse(api.gate(run_id=row.pk, **common)["body"]["allowed"])
        self.decide(row)
        self.assertTrue(api.gate(run_id=row.pk, **common)["body"]["allowed"])
        self.assertEqual(Event.objects.filter(kind="gate.checked", units=0).count(), 2)
        self.catalog()
        host = client.Client(settings.ORIGIN, self.host_token, settings.PUBLIC_KEY, transport=transport)
        reply = host.screen(**self.args)
        item = reply["receipt"]["body"]["resource"]
        guarding.review(
            self.ws.pk,
            self.reviewer,
            item,
            pin=reply["receipt"]["sha256"],
            ticket="Q1",
            selected=["request-05"],
        )
        fresh = host.drafts(screening_id=item, catalog_pin=self.cat.event.digest)
        self.assertEqual(fresh["body"]["references"][0]["request_id"], "request-05")
        event = Event.objects.get(kind="drafts.checked")
        self.assertEqual(event.digest, fresh["body"]["head"])
        self.assertNotIn("contact5", str(event.receipt))

    def test_stale_unbound_or_modified_response_never_passes(self):
        row = self.submit()
        self.decide(row)
        sealed = copy.deepcopy(self.gate(row))
        args = dict(run_id=row.pk, build=row.build, suite_pin=self.suite.event.digest, artifact=self.artifact)
        for variant in ("old_nonce", "past", "future", "artifact", "tamper", "example"):

            def reply(request, variant=variant):
                body = sealed.copy()
                if variant != "old_nonce":
                    body["nonce"] = json.loads(request.content)["nonce"]
                if variant in ("past", "future"):
                    body["at"] = journal.stamp(
                        datetime.now(UTC) + timedelta(minutes=2 if variant == "future" else -2)
                    )
                if variant == "artifact":
                    body["artifact"] = proofs.BEGIN
                if variant == "example":
                    body["example"] = True
                response = proofs.seal(body, settings.SIGNER)
                if variant == "tamper":
                    response["signature"] = "invalid"
                return httpx.Response(200, json=response)

            api = client.Client(
                settings.ORIGIN, self.token, settings.PUBLIC_KEY, transport=httpx.MockTransport(reply)
            )
            with self.subTest(variant=variant), self.assertRaises(proofs.IntegrityError):
                api.gate(**args)

    def test_no_secret_delivery_on_redirect_or_insecure_origin(self):
        with self.assertRaises(ValueError):
            client.Client("http://customer.test", self.token, settings.PUBLIC_KEY)
        seen = []

        def reply(request):
            seen.append(request.url.host)
            return httpx.Response(307, headers={"Location": "https://elsewhere.test/api/v1/gate"})

        api = client.Client(
            settings.ORIGIN, self.token, settings.PUBLIC_KEY, transport=httpx.MockTransport(reply)
        )
        with self.assertRaises(rules.Refusal):
            api.gate(run_id=uuid4(), build="go", suite_pin=self.suite.event.digest, artifact=self.artifact)
        self.assertEqual(seen, ["127.0.0.1"])
