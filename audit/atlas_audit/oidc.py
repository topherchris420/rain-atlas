"""OIDC code flow with PKCE and operator-bound issuer/subject pairs."""

import base64
import hashlib
import secrets
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from .config import option, secret_file
from .engine.canonical import sha256_json
from .engine.review.contract import decode
from .rules import Refusal, require


@dataclass(frozen=True)
class Provider:
    issuer: str
    client_id: str
    secret: str = field(repr=False)
    redirect: str
    acr: str
    authorities: tuple[str, ...]
    tls: bool | ssl.SSLContext = field(default=True, repr=False, compare=False)

    @property
    def session_policy(self):
        """Do not carry an existing login into a different audience or assurance policy."""
        return sha256_json([self.issuer, self.client_id, self.redirect, self.acr, self.authorities])


def _secure(url):
    require(isinstance(url, str) and len(url) <= 2048 and url.isascii(), "Invalid identity provider URL.")
    parts = urlsplit(url)
    require(
        parts.scheme == "https"
        and parts.hostname
        and not (
            parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or "\\" in url
            or any(ch.isspace() for ch in url)
        ),
        "Use HTTPS identity provider URLs.",
    )
    return parts.netloc


def provider(root, origin):
    issuer = option("OIDC_ISSUER")
    client_id = option("OIDC_CLIENT_ID")
    require(
        origin.startswith("https://") and 0 < len(issuer) <= 512 and client_id and client_id.isascii(),
        "Set HTTPS origin, OIDC issuer and client ID for single sign-on.",
    )
    authorities = (_secure(issuer), *(_secure(x) for x in option("OIDC_ENDPOINT_ORIGINS").split()))
    secret = secret_file(Path(option("OIDC_SECRET_FILE", str(root / "oidc.secret")))).decode("ascii").strip()
    require(secret, "Supply a nonempty provider secret.")
    ca_file = option("OIDC_CA_FILE")
    if not ca_file and (root / "oidc-ca.pem").exists():
        ca_file = str(root / "oidc-ca.pem")
    tls = ssl.create_default_context(cafile=ca_file) if ca_file else True
    return Provider(
        issuer, client_id, secret, origin + "/sso/callback/", option("OIDC_ACR"), authorities, tls
    )


def _json(client, method, url, **options):
    with client.stream(method, url, **options) as response:
        response.raise_for_status()
        value = bytearray()
        for block in response.iter_bytes(16384):
            value.extend(block)
            require(len(value) <= 512 * 1024, "Provider response is too large.")
        return decode(bytes(value))


def _client(cfg, transport):
    return httpx.Client(
        timeout=6, trust_env=False, follow_redirects=False, transport=transport, verify=cfg.tls
    )


def begin(session, cfg, *, transport=None):
    with _client(cfg, transport) as client:
        discovery = _json(client, "GET", cfg.issuer.rstrip("/") + "/.well-known/openid-configuration")
    require(discovery["issuer"] == cfg.issuer, "Unexpected issuer.")
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        require(_secure(discovery[name]) in cfg.authorities, "Set trusted endpoint origins explicitly.")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    session.cycle_key()
    session["oidc_request"] = {
        "at": int(time.time()),
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "issuer": cfg.issuer,
        "policy": cfg.session_policy,
        "token": discovery["token_endpoint"],
        "jwks": discovery["jwks_uri"],
    }
    query = urlencode(
        {
            "scope": "openid",
            "state": state,
            "nonce": nonce,
            "response_type": "code",
            "client_id": cfg.client_id,
            "redirect_uri": cfg.redirect,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **({"acr_values": cfg.acr} if cfg.acr else {}),
        }
    )
    return discovery["authorization_endpoint"] + "?" + query


def finish(session, cfg, state, code, *, transport=None):
    challenge = session.pop("oidc_request", None)
    # Consume the challenge even on failed exchange.
    session.save()
    require(
        challenge
        and 0 <= time.time() - challenge["at"] <= 300
        and challenge["issuer"] == cfg.issuer
        and challenge.get("policy") == cfg.session_policy
        and state.isascii()
        and secrets.compare_digest(challenge["state"], state)
        and code
        and len(code) <= 4096,
        "Sign-in request expired or does not match.",
    )
    with _client(cfg, transport) as client:
        result = _json(
            client,
            "POST",
            challenge["token"],
            auth=(cfg.client_id, cfg.secret),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": cfg.redirect,
                "code_verifier": challenge["verifier"],
            },
        )
        raw = result["id_token"]
        header = jwt.get_unverified_header(raw)
        require(
            header["alg"] == "RS256" and not header.get("crit") and isinstance(header["kid"], str),
            "Expected RS256.",
        )
        keys = _json(client, "GET", challenge["jwks"])["keys"]
        matches = [
            j
            for j in keys
            if j.get("kid") == header["kid"]
            and j.get("kty") == "RSA"
            and j.get("alg", "RS256") == "RS256"
            and j.get("use", "sig") == "sig"
        ]
        require(len(matches) == 1 and "d" not in matches[0], "Unknown signing key.")
        key = jwt.PyJWK.from_dict(matches[0], algorithm="RS256").key
        require(key.key_size >= 2048, "Provider signing key is too small.")
        claims = jwt.decode(
            raw,
            key,
            algorithms=["RS256"],
            audience=cfg.client_id,
            issuer=cfg.issuer,
            options={"require": ["iss", "sub", "aud", "exp", "iat", "nonce"]},
            leeway=15,
        )
    require(
        isinstance(claims["nonce"], str)
        and claims["nonce"].isascii()
        and secrets.compare_digest(claims["nonce"], challenge["nonce"]),
        "Unexpected identity nonce.",
    )
    require(
        type(claims["iat"]) is int and challenge["at"] - 60 <= claims["iat"] <= time.time() + 15,
        "Expired identity.",
    )
    if "azp" in claims or isinstance(claims["aud"], list) and len(claims["aud"]) > 1:
        require(claims.get("azp") == cfg.client_id, "Unexpected authorized party.")
    if cfg.acr:
        require(claims.get("acr") == cfg.acr, "Required authentication method was not used.")
    subject = claims["sub"]
    if not (
        isinstance(subject, str) and subject.isascii() and subject.isprintable() and 0 < len(subject) <= 255
    ):
        raise Refusal("Invalid subject.")
    return subject


ERRORS = (
    Refusal,
    httpx.HTTPError,
    jwt.PyJWTError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    OverflowError,
)
