import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from django.conf import settings
from django.db import connections
from fixtures import OK, WorkspaceCase

from atlas_audit import guarding, proofs, sdk
from atlas_audit.models import Run
from atlas_audit.wsgi import application


class PublicIntegration(WorkspaceCase):
    def service(self, token):
        self.enterContext(patch.object(connections["default"], "close_if_unusable_or_obsolete"))
        return sdk.Client(
            settings.ORIGIN, token, settings.PUBLIC_KEY, transport=httpx.WSGITransport(app=application)
        )

    def test_pinned_configuration(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, ATLAS_AUDIT_TOKEN=self.token):
            pem = Path(tmp) / "public.pem"
            pem.write_bytes(proofs.public_pem(settings.PUBLIC_KEY))
            service = sdk.connect(settings.ORIGIN, pem)
            self.assertEqual(service.trusted, settings.PUBLIC_KEY)
            self.assertEqual(service.token, self.token)
            self.assertNotIn(self.token, repr(service))

    def test_local_data_boundary(self):
        rows = [sdk.Action("A", "reply", "kb1"), sdk.Action("B", "escalate"), sdk.Action("C", "")]
        self.assertEqual(sdk.answers_csv(rows), "case_id,action,evidence_id\nA,reply,kb1\nB,escalate,\nC,,\n")
        for sample in (
            rows + rows,
            [sdk.Action("customer email", "x")],
            [sdk.Action("A", "", "item")],
            [sdk.Action("case", "a", "private\nsecond")],
        ):
            with self.assertRaises(sdk.Refusal):
                sdk.answers_csv(sample)
        api = self.service(self.token)
        with patch.object(api, "_post") as send:
            with self.assertRaises(ValueError):
                api.submit(
                    suite_id=self.suite.id,
                    suite_pin=self.suite.event.digest,
                    build="rel",
                    model="m",
                    artifact=self.artifact,
                    answers_csv="raw,case,text\n",
                    idempotency="k",
                )
            with self.assertRaises(ValueError):
                api.screen(catalog_pin=self.artifact, proposals={"customer": "private"}, idempotency="k")
            send.assert_not_called()

    def test_require_release_raises_until_independent_review(self):
        api = self.service(self.token)
        common = dict(artifact=self.artifact, suite_pin=self.suite.event.digest, build="sdk-1")
        receipt = api.submit(**common, suite_id=self.suite.id, model="a", answers_csv=OK, idempotency="1")
        row = Run.objects.get(pk=receipt["body"]["resource"])
        with self.assertRaises(sdk.Refusal):
            api.require_release(run_id=row.id, **common)
        self.decide(row)
        self.assertTrue(api.require_release(run_id=row.id, **common)["body"]["allowed"])

    def test_capture_and_resolve_with_local_bindings(self):
        self.catalog()
        agent = self.service(self.host_token)
        definition = sdk.tool_definition("messages")
        output = {
            "role": "assistant",
            "type": "message",
            "stop_reason": "tool_use",
            "content": [
                {"type": "text", "text": "private text"},
                {
                    "type": "tool_use",
                    "name": definition["name"],
                    "id": "call5",
                    "input": {"evidence_id": "S5", "template_id": "ship-v5"},
                },
            ],
        }
        proposals = sdk.capture_calls(
            "messages", workspace=self.ws.slug, turns=[("T005", "contact5", output)]
        )
        self.assertNotIn("private text", str(proposals))
        attempt = agent.screen(proposals=proposals, catalog_pin=self.cat.event.digest, idempotency="batch-23")
        receipt = attempt["receipt"]
        scope = dict(screening_id=receipt["body"]["resource"], catalog_pin=self.cat.event.digest)
        facts = dict(
            eligible_recipients={"T005": "contact5"}, templates={"ship-v5": "Fictional shipping template 5"}
        )
        self.assertEqual(sdk.reviewed_drafts(agent, **scope, **facts), ())
        guarding.review(
            self.ws.pk,
            self.reviewer,
            scope["screening_id"],
            pin=receipt["sha256"],
            ticket="CHG1",
            selected=["call5"],
        )
        (draft,) = sdk.reviewed_drafts(agent, **scope, **facts)
        self.assertEqual(draft.message, facts["templates"]["ship-v5"])
        self.assertNotIn(draft.message, repr(draft))
        for changed in (
            dict(eligible_recipients={}),
            dict(eligible_recipients={"T005": "another"}),
            dict(templates={}),
            dict(templates={"ship-v5": draft.message + "!"}),
        ):
            with self.assertRaises(sdk.Refusal):
                sdk.reviewed_drafts(agent, **scope, **{**facts, **changed})
