"""Synchronous CI and support client. No retries with fresh identities and no redirects."""

import hashlib
import os
import re
import secrets
import ssl
import stat
from datetime import UTC, datetime
from uuid import UUID

import httpx

from .config import parse_origin
from .engine.canonical import canonical_bytes, sha256_bytes, sha256_json
from .engine.guard import calls, policy
from .engine.review import actions
from .engine.review.contract import decode
from .proofs import IntegrityError, check, unseal
from .rules import Refusal, digest, file_bytes, identifier, require


def artifact_digest(path):
    """Stream a regular build artifact and reject replacement during hashing."""
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_size > 0, "Use a nonempty regular artifact file.")
    with path.open("rb") as stream:
        result = hashlib.file_digest(stream, "sha256")
        for current in (os.fstat(stream.fileno()), path.lstat()):
            require(
                os.path.samestat(before, current)
                and before.st_mtime_ns == current.st_mtime_ns
                and before.st_size == current.st_size,
                "The artifact changed during hashing.",
            )
    return "sha256:" + result.hexdigest()


def _fresh(body, nonce):
    check(body["nonce"] == nonce)
    timestamp = datetime.fromisoformat(body["at"])
    check(abs((datetime.now(UTC) - timestamp).total_seconds()) <= 30)


def _exact(body, values):
    check(all(body[key] == expected for key, expected in values.items()))


def _uuid(value):
    require(isinstance(value, (str, UUID)), "Provide a canonical UUID.")
    key = str(value)
    require(str(UUID(key)) == key, "Provide a canonical UUID.")
    return key


class Client:
    """Supply a public key provisioned independently of the service connection."""

    def __init__(self, origin, token, trusted, *, cafile=None, transport=None):
        self.origin = parse_origin(origin)[0]
        require(
            isinstance(token, str) and re.fullmatch(r"ata_[a-zA-Z0-9_-]{43}", token),
            "Provide an ATLAS service credential.",
        )
        self.token = token
        self.trusted = trusted
        self.ssl = ssl.create_default_context(cafile=cafile)
        self.transport = transport

    def _post(self, endpoint, data, idempotency=None):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        if idempotency is not None:
            headers["Idempotency-Key"] = identifier(idempotency, "idempotency key")
        try:
            with (
                httpx.Client(
                    trust_env=False,
                    timeout=30,
                    follow_redirects=False,
                    verify=self.ssl,
                    transport=self.transport,
                ) as client,
                client.stream(
                    "POST",
                    self.origin + "/api/v1/" + endpoint,
                    content=canonical_bytes(data),
                    headers=headers,
                ) as response,
            ):
                trace = response.headers.get("X-Request-Id", "")
                if response.status_code not in (200, 201):
                    trace = trace if re.fullmatch("[a-f0-9]{24}", trace) else "unknown"
                    raise Refusal(
                        f"ATLAS refused the request (HTTP {response.status_code}, request {trace}). No release authorized."
                    )
                require(
                    response.headers.get("Content-Type", "").split(";")[0] == "application/json",
                    "Unexpected response type.",
                )
                raw = bytearray()
                for block in response.iter_bytes(16384):
                    raw.extend(block)
                    check(len(raw) <= 4 * 1024 * 1024)
                return decode(bytes(raw))
        except httpx.HTTPError as exc:
            raise Refusal(
                "Cannot verify the ATLAS response. Preserve the idempotency key for retries."
            ) from exc

    def submit(self, *, suite_id, suite_pin, build, model, artifact, answers_csv, idempotency):
        values = dict(
            suite_id=_uuid(suite_id),
            suite_pin=digest(suite_pin),
            build=identifier(build),
            model=identifier(model),
            artifact=digest(artifact),
        )
        raw = file_bytes(answers_csv)
        # Apply the exact scorer's data boundary before transmitting CSV data.
        actions._parse(raw, key=False)
        request = {**values, "answers_sha256": sha256_bytes(raw)}
        response = self._post("runs", {**values, "answers_csv": answers_csv}, idempotency)
        receipt = response["receipt"]
        event = unseal(receipt, self.trusted)
        check(event["kind"] == "run.submitted")
        _exact(event["data"], {**values, "request_sha256": sha256_json(request)})
        check(event["data"]["result"]["status"] in ("HOLD", "PENDING"))
        return receipt

    def gate(self, *, run_id, artifact, build, suite_pin):
        nonce = "g" + secrets.token_hex(24)
        expected = dict(artifact=digest(artifact), build=identifier(build), suite_pin=digest(suite_pin))
        response = self._post("gate", {**expected, "run_id": _uuid(run_id), "nonce": nonce})
        body = unseal(response, self.trusted, "atlas.audit/gate/v1")
        _fresh(body, nonce)
        _exact(body, {**expected, "run": str(run_id)})
        check(type(body["allowed"]) is bool and type(body["example"]) is bool)
        check(body["allowed"] == (body["status"] == "APPROVED" and not body["example"]))
        if body["allowed"]:
            digest(body["decision_pin"])
            check(datetime.fromisoformat(body["valid_until"]) > datetime.now(UTC))
        return response

    def require_release(self, *, run_id, artifact, build, suite_pin):
        """Return verified permission for this artifact or raise. Never deploy on an exception."""
        receipt = self.gate(run_id=run_id, artifact=artifact, build=build, suite_pin=suite_pin)
        require(receipt["body"]["allowed"] is True, "This build has no active release approval.")
        return receipt

    def screen(self, *, catalog_pin, proposals, idempotency):
        # Reject free-text payloads and incomplete calls on the caller's host.
        if isinstance(proposals, dict) and proposals.get("schema") == calls.SCHEMA:
            incoming = calls.project(proposals, limit=policy.MAX_ROWS)
        else:
            require(
                isinstance(proposals, dict)
                and set(proposals) == {"schema", "requests"}
                and proposals["schema"] == "atlas.support-requests/v1",
                "Use a supported proposal batch.",
            )
            incoming = proposals["requests"]
        policy._rows(incoming, policy.REQUEST, "request")
        raw = {"catalog_pin": digest(catalog_pin), "proposals": proposals}
        response = self._post("screenings", raw, idempotency)
        body = unseal(response["receipt"], self.trusted)
        check(body["kind"] == "screening.checked")
        _exact(body["data"], {"catalog_pin": catalog_pin, "request_sha256": sha256_json(proposals)})
        check(body["data"]["result"]["outcomes_sha256"] == sha256_json(response["outcomes"]))
        if body["data"]["as_of"] != datetime.now(UTC).date().isoformat():
            raise IntegrityError("Screening has expired.")
        return {"receipt": response["receipt"], "outcomes": response["outcomes"]}

    def drafts(self, *, screening_id, catalog_pin):
        nonce = "d" + secrets.token_hex(24)
        response = self._post(
            "drafts",
            {"screening_id": _uuid(screening_id), "catalog_pin": digest(catalog_pin), "nonce": nonce},
        )
        body = unseal(response, self.trusted, "atlas.audit/drafts/v1")
        _fresh(body, nonce)
        _exact(body, {"screening": str(screening_id), "catalog_pin": catalog_pin})
        check(body["at"][:10] == datetime.now(UTC).date().isoformat())
        check(not body["references"] or (body["status"] == "REVIEWED" and body["example"] is False))
        return response
