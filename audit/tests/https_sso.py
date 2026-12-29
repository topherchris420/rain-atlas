"""Local integration test for a TLS proxy, a private OIDC issuer and a real Waitress process.

No external provider, password, internet connection or system trust-store modification is needed.
"""

import base64
import hashlib
import http.client
import ipaddress
import json
import os
import runpy
import secrets
import socket
import ssl
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def certificates(root):
    now = datetime.now(UTC)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ATLAS ephemeral test CA")])
    authority = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def certificate(subject, key, ca):
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1))
            .public_key(key.public_key())
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(authority.public_key()),
                critical=False,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=not ca,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=ca,
                    crl_sign=ca,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
        )
        if not ca:
            builder = builder.add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]
                ),
                critical=False,
            )
        return builder.sign(authority, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    ca = root / "issuer.pem"
    ca.write_bytes(certificate(issuer, authority, True))
    cert = root / "server.pem"
    cert.write_bytes(
        certificate(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]), server, False)
    )
    key = root / "server.key"
    key.write_bytes(
        server.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context, ca


@contextmanager
def listener(handler, context):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(5)


@contextmanager
def service(env, port, errors):
    with errors.open("ab") as log:
        proc = subprocess.Popen(["atlas-audit", "serve", "--port", str(port)], env=env, stderr=log)
        try:
            for _ in range(150):
                assert proc.poll() is None, "Waitress failed to start"
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise AssertionError("Waitress did not become available")
            yield
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


class Silent(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass


def test(root):
    tls, ca = certificates(root)
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(signing.public_key(), as_dict=True)
    tokens = {}
    secret = secrets.token_urlsafe(32)
    secret_path = root / "client.secret"
    secret_path.write_text(secret)
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        web = candidate.getsockname()[1]

    class Provider(Silent):
        def data(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert "Cookie" not in self.headers and "Authorization" not in self.headers
            url = urlsplit(self.path)
            if url.path == "/tenant/.well-known/openid-configuration":
                return self.data(
                    {
                        "issuer": issuer,
                        "authorization_endpoint": issuer + "/authorize",
                        "token_endpoint": issuer + "/token",
                        "jwks_uri": issuer + "/keys",
                    }
                )
            if url.path == "/tenant/keys":
                return self.data({"keys": [{**jwk, "kid": "first", "use": "sig"}]})
            assert url.path == "/tenant/authorize"
            fields = parse_qs(url.query, strict_parsing=True)
            assert fields["redirect_uri"] == [origin + "/sso/callback/"]
            assert fields["code_challenge_method"] == ["S256"]
            assert fields["acr_values"] == ["mfa"]
            assert fields["scope"] == ["openid"]
            code = secrets.token_urlsafe(24)
            tokens[code] = fields
            self.send_response(302)
            self.send_header(
                "Location",
                origin + "/sso/callback/?" + urlencode({"state": fields["state"][0], "code": code}),
            )
            self.end_headers()

        def do_POST(self):
            assert self.path == "/tenant/token"
            assert (
                self.headers["Authorization"]
                == "Basic " + base64.b64encode(("local:" + secret).encode()).decode()
            )
            form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            challenge = tokens.pop(form["code"][0])
            verifier = form["code_verifier"][0]
            assert challenge["code_challenge"] == [
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            ]
            assert form["redirect_uri"] == challenge["redirect_uri"]
            now = int(time.time())
            token = jwt.encode(
                {
                    "iss": issuer,
                    "iat": now,
                    "exp": now + 120,
                    "aud": "local",
                    "sub": "external-42",
                    "acr": "mfa",
                    "nonce": challenge["nonce"][0],
                },
                signing,
                algorithm="RS256",
                headers={"kid": "first"},
            )
            self.data({"id_token": token, "token_type": "Bearer"})

    class Proxy(Silent):
        def forward(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            headers = {
                name: self.headers[name]
                for name in ("Host", "Cookie", "Origin", "Content-Type")
                if name in self.headers
            }
            headers.update({"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.11"})
            upstream = http.client.HTTPConnection("127.0.0.1", web, timeout=10)
            try:
                upstream.request(self.command, self.path, body=data, headers=headers)
                response = upstream.getresponse()
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in {"connection", "server", "date", "transfer-encoding"}:
                        self.send_header(name, value)
                self.end_headers()
                self.wfile.write(response.read())
            finally:
                upstream.close()

        do_GET = do_POST = forward

    with listener(Provider, tls) as provider, listener(Proxy, tls) as proxy:
        origin = f"https://localhost:{proxy}"
        issuer = f"https://127.0.0.1:{provider}/tenant"
        env = {k: v for k, v in os.environ.items() if not k.startswith("ATLAS_AUDIT_")}
        env.update(
            ATLAS_AUDIT_HOME=str(root / "installation"),
            ATLAS_AUDIT_ORIGIN=origin,
            ATLAS_AUDIT_TRUSTED_PROXY="127.0.0.1",
            ATLAS_AUDIT_LOGIN="oidc",
            ATLAS_AUDIT_OIDC_ISSUER=issuer,
            ATLAS_AUDIT_OIDC_CLIENT_ID="local",
            ATLAS_AUDIT_OIDC_SECRET_FILE=str(secret_path),
            ATLAS_AUDIT_OIDC_ACR="mfa",
        )
        for arguments in (
            ["init", "--username", "owner", "--sso-only", "--example"],
            ["account", "bind", "--username", "owner", "--subject", "external-42"],
        ):
            subprocess.run(["atlas-audit", *arguments], check=True, env=env, timeout=40, capture_output=True)
        errors = root / "server.log"
        with httpx.Client(
            base_url=origin, timeout=12, verify=ssl.create_default_context(cafile=ca), trust_env=False
        ) as browser:
            with service(env, web, errors):
                assert browser.get("/sso/").status_code == 503, "Private issuer should require pinned trust"
            env["ATLAS_AUDIT_OIDC_CA_FILE"] = str(ca)
            with service(env, web, errors):
                assert browser.get("/health/ready").status_code == 200
                assert browser.get("/login/", headers={"Host": "wrong.example.org"}).status_code == 400
                probe = runpy.run_path(str(Path(__file__).resolve().parents[1] / "deploy/check_site.py"))
                probe["inspect_identity"](
                    origin, issuer + "/authorize", "local", "mfa", ssl.create_default_context(cafile=ca)
                )
                try:
                    probe["inspect_identity"](
                        origin,
                        issuer + "/authorize",
                        "local",
                        "other-context",
                        ssl.create_default_context(cafile=ca),
                    )
                except probe["rules"].Refusal:
                    pass
                else:
                    raise AssertionError("Site check accepted the wrong authentication context")
                login = browser.get("/login/")
                assert "Continue with single sign-on" in login.text
                assert 'name="password"' not in login.text
                assert login.headers["strict-transport-security"] == "max-age=31536000"
                first = browser.get("/sso/")
                assert first.status_code == 302
                assert all(
                    attr in first.headers["set-cookie"]
                    for attr in ("__Host-atlas-session=", "Secure", "HttpOnly", "SameSite=Lax")
                )
                authorized = browser.get(first.headers["location"])
                callback = authorized.headers["location"]
                completed = browser.get(callback)
                assert completed.status_code == 302
                assert completed.headers["referrer-policy"] == "no-referrer"
                assert not tokens
                assert "Northstar Support" in browser.get("/w/practice/").text
                csrf = browser.cookies["__Host-atlas-csrf"]
                assert (
                    browser.post(
                        "/logout/",
                        data={"csrfmiddlewaretoken": csrf},
                        headers={"Origin": "https://unrelated.example.org"},
                    ).status_code
                    == 403
                )
                assert browser.get("/w/practice/").status_code == 200
            with service({**env, "ATLAS_AUDIT_OIDC_ACR": "stronger"}, web, errors):
                assert browser.get("/w/practice/").status_code == 302
                assert "__Host-atlas-session" not in browser.cookies
        logs = errors.read_text()
        for sensitive in (secret, urlsplit(callback).query, csrf, "external-42"):
            assert sensitive not in logs
        print(
            "Private CA, TLS proxy, OIDC discovery, S256, RS256, secure sessions, CSRF and policy change passed."
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be active")
    os.umask(0o077)
    with TemporaryDirectory() as work:
        test(Path(work))
