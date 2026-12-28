import base64
import hashlib
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.test import override_settings
from fixtures import WorkspaceCase

from atlas_audit import oidc, rules
from atlas_audit.models import Identity

ISSUER = "https://idp.example.test"
CFG = oidc.Provider(
    ISSUER, "client", "only-for-test", "https://app.example.test/sso/callback/", "mfa", ("idp.example.test",)
)


class SignInTests(WorkspaceCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.signer = generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        super().setUp()
        self.seen = []
        self.custom = {}
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.signer.public_key(), as_dict=True)
        self.transport = httpx.MockTransport(self.provider)
        self.session = SessionStore()
        self.discovery = {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/authorize",
            "token_endpoint": ISSUER + "/token",
            "jwks_uri": ISSUER + "/keys",
        }

    def provider(self, request):
        self.assertEqual(request.url.host, "idp.example.test")
        self.seen.append(request.url.path)
        if self.seen[-1] == "/.well-known/openid-configuration":
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, json=self.discovery)
        if self.seen[-1] == "/keys":
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, json={"keys": [{**self.jwk, "kid": "current", "use": "sig"}]})
        self.assertEqual(self.seen[-1], "/token")
        self.assertEqual(request.method, "POST")
        self.assertTrue(request.headers["authorization"].startswith("Basic "))
        params = parse_qs(request.content.decode())
        self.assertEqual(params["code"], ["valid-code"])
        verifier = params["code_verifier"][0]
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(self.query["code_challenge"], [expected])
        self.assertEqual(params["redirect_uri"], [CFG.redirect])
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": "subject-1",
            "aud": CFG.client_id,
            "nonce": self.query["nonce"][0],
            "iat": now,
            "exp": now + 120,
            "acr": "mfa",
            "email": "owner@example.test",
            **self.custom,
        }
        token = jwt.encode(claims, self.signer, algorithm="RS256", headers={"kid": "current"})
        return httpx.Response(200, json={"id_token": token, "access_token": "not-retained"})

    def begin(self):
        url = oidc.begin(self.session, CFG, transport=self.transport)
        self.query = parse_qs(urlsplit(url).query)
        self.assertNotIn(CFG.secret, url)
        self.assertNotIn("verifier", url)
        self.assertEqual(self.query["code_challenge_method"], ["S256"])
        self.assertEqual(self.query["scope"], ["openid"])
        return self.query["state"][0]

    def finish(self, state):
        return oidc.finish(self.session, CFG, state, "valid-code", transport=self.transport)

    def test_real_signature_bound_to_issuer_audience_nonce_and_pkce(self):
        state = self.begin()
        self.assertEqual(self.finish(state), "subject-1")
        self.assertFalse(self.session.get("oidc_request"))
        self.assertNotIn("not-retained", str(dict(self.session)))
        with self.assertRaises(rules.Refusal):
            self.finish(state)

    def test_no_cross_origin_exchange_or_redirect_with_credentials(self):
        for url in (
            "http://idp.example.test/token",
            "https://outside.test/key",
            "https://user@idp.example.test/token",
            "https://idp.example.test/token?redirect=true",
        ):
            self.discovery["token_endpoint"] = url
            with self.subTest(url=url), self.assertRaises(rules.Refusal):
                self.begin()
        self.assertNotIn("/token", self.seen)

    def test_state_and_expired_challenges_fail_before_token_exchange(self):
        self.begin()
        with self.assertRaises(rules.Refusal):
            self.finish("different")
        state = self.begin()
        self.session["oidc_request"]["at"] -= 301
        with self.assertRaises(rules.Refusal):
            self.finish(state)
        self.assertNotIn("/token", self.seen)

    def test_invalid_claims_do_not_map_an_identity(self):
        for field, value in (
            ("iss", ISSUER + "/another"),
            ("aud", "another"),
            ("nonce", "another"),
            ("exp", 0),
            ("acr", "password"),
            ("azp", "another"),
            ("sub", ""),
            ("aud", [CFG.client_id, "other"]),
        ):
            self.custom = {field: value}
            state = self.begin()
            with self.subTest(claim=field), self.assertRaises(oidc.ERRORS):
                self.finish(state)

    @override_settings(LOGIN_MODE="oidc", OIDC=CFG)
    def test_no_auto_enrollment_or_binding_from_email(self):
        Identity.objects.create(user=self.reviewer, issuer=ISSUER, subject="operator-mapped")
        data = {"code": "valid-code", "state": "abc"}
        with patch("atlas_audit.oidc.finish", return_value=self.owner.username):
            self.assertEqual(self.client.get("/sso/callback/", data).status_code, 403)
            self.assertNotIn(SESSION_KEY, self.client.session)
        with patch("atlas_audit.oidc.finish", return_value="operator-mapped"):
            self.assertEqual(self.client.get("/sso/callback/", data).status_code, 302)
            self.assertEqual(self.client.session[SESSION_KEY], str(self.reviewer.pk))
            self.assertEqual(self.client.get("/password/").status_code, 403)
        with override_settings(LOGIN_MODE="local", OIDC=None):
            self.client.get("/")
            self.assertNotIn(SESSION_KEY, self.client.session)
