"""Keep the exported OpenAPI contract aligned with authenticated responses from the installed wheel."""

import json
from uuid import uuid4

from fixtures import OK, WorkspaceCase
from jsonschema import Draft202012Validator

from atlas_audit import access, guarding, openapi, proofs, urls
from atlas_audit.models import Run


class ContractTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.doc = openapi.document()

    def validator(self, schema):
        return Draft202012Validator(
            {"components": self.doc["components"], **schema},
            format_checker=Draft202012Validator.FORMAT_CHECKER,
        )

    def request(self, path, token, payload=None, status=200, retry=None):
        path = "/api/v1/" + path
        operation = self.doc["paths"][path]["get" if payload is None else "post"]
        headers = {"HTTP_AUTHORIZATION": "Bearer " + token}
        if retry:
            self.assertEqual(operation["parameters"][0]["name"], "Idempotency-Key")
            headers["HTTP_IDEMPOTENCY_KEY"] = retry
        if payload is not None:
            body = operation["requestBody"]["content"]["application/json"]
            validator = self.validator(body["schema"])
            validator.validate(payload)
            extra = {**payload, "private": "forbidden"}
            self.assertFalse(validator.is_valid(extra))
            refused = self.client.post(path, extra, content_type="application/json", **headers)
            self.assertEqual(refused.status_code, 400)
            self.validator(openapi.ref("Error")).validate(refused.json())
            result = self.client.post(path, payload, content_type="application/json", **headers)
        else:
            result = self.client.get(path, **headers)
        self.assertEqual(result.status_code, status, result.content[:100])
        media = result["Content-Type"].split(";")[0]
        response = operation["responses"][str(status)]
        data = result.json() if media == "application/json" else result.content.decode()
        self.validator(response["content"][media]["schema"]).validate(data)
        return data

    def test_download_is_versioned_and_does_not_include_installation_details(self):
        routes = {
            "/" + str(p.pattern) for p in urls.urlpatterns if str(p.pattern).startswith(("api/", "health/"))
        }
        self.assertEqual(set(self.doc["paths"]), routes)
        for name, schema in self.doc["components"]["schemas"].items():
            with self.subTest(name=name):
                Draft202012Validator.check_schema(schema)
        url = "/openapi.json"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.owner)
        response = self.client.get(url)
        self.assertEqual(response.content, openapi.export())
        self.assertEqual(response.json(), self.doc)
        self.assertNotIn(self.token.encode(), response.content)
        self.assertNotIn(str(self.ws.pk).encode(), response.content)
        self.assertNotIn(self.suite.event.digest.encode(), response.content)
        self.assertContains(self.client.get("/w/acme/integration/"), 'href="/openapi.json"')

    def test_submit_retry_and_gate(self):
        shared = dict(artifact=self.artifact, suite_pin=self.suite.event.digest, build="b11")
        payload = dict(**shared, suite_id=str(self.suite.pk), model="assistant", answers_csv=OK)
        created = self.request("runs", self.token, payload, 201, "attempt-1")
        retry = self.request("runs", self.token, payload, 200, "attempt-1")
        self.assertEqual(created["receipt"], retry["receipt"])
        run_id = retry["receipt"]["body"]["resource"]
        row = Run.objects.get(pk=run_id)
        for state in ("PENDING", "APPROVED"):
            if state == "APPROVED":
                self.decide(row)
            body = dict(**shared, run_id=run_id, nonce=uuid4().hex)
            self.assertEqual(self.request("gate", self.token, body)["body"]["status"], state)

    def test_proposals_and_host_bound_tool_formats(self):
        self.catalog()
        pin = self.cat.event.digest
        payload = dict(catalog_pin=pin, proposals=self.batch)
        screened = self.request("screenings", self.host_token, payload, 201, "s1")
        receipt = screened["receipt"]
        identity = receipt["body"]["resource"]
        guarding.review(
            self.ws.pk, self.reviewer, identity, pin=receipt["sha256"], ticket="T1", selected=["request-01"]
        )
        body = dict(catalog_pin=pin, screening_id=identity, nonce=uuid4().hex)
        self.assertEqual(len(self.request("drafts", self.host_token, body)["body"]["references"]), 1)
        args = {"evidence_id": "S5", "template_id": "ship-v5"}
        fn = dict(name="propose_support_update", arguments=json.dumps(args))
        for style, call in {
            "responses": dict(type="function_call", call_id="r", status="completed", id="optional-1", **fn),
            "chat": dict(type="function", id="r", function=fn),
            "messages": dict(type="tool_use", id="r", name=fn["name"], input=args),
        }.items():
            binding = dict(case_id="T005", recipient_id="contact5", call=call)
            batch = dict(
                schema="atlas.support-calls/v1", workspace=self.ws.slug, format=style, calls=[binding]
            )
            result = self.request(
                "screenings", self.host_token, dict(catalog_pin=pin, proposals=batch), 201, style
            )
            self.assertEqual(result["outcomes"][0]["status"], "IN_REVIEW")
            binding["call"]["text"] = "private"
            self.assertFalse(self.validator(openapi.ref("Proposals")).is_valid(batch))

    def test_archive_metrics_and_health(self):
        _, archive = access.issue(self.ws.pk, self.owner, "events", "archive", 1)
        _, metrics = access.issue(self.ws.pk, self.owner, "monitor", "observe", 1)
        prefix = dict(workspace=str(self.ws.pk), after=0, through=0, previous=proofs.BEGIN, nonce=uuid4().hex)
        self.assertTrue(self.request("history", archive, prefix)["events"])
        self.assertIn("atlas_audit_events_total", self.request("metrics", metrics))
        for path in ("/health/live", "/health/ready"):
            result = self.client.get(path)
            self.assertEqual(result.status_code, 200)
            schema = self.doc["paths"][path]["get"]["responses"]["200"]["content"]["application/json"][
                "schema"
            ]
            self.validator(schema).validate(result.json())
