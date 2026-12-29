from uuid import uuid4

from atlas_audit.engine.canonical import sha256_bytes
from django.contrib.auth import get_user_model
from django.test import TestCase

from atlas_audit import access, examples, guarding, reviews
from atlas_audit.engine.review import actions

KEY, OLD, OK = (part.decode() for part in actions.examples())
CANDIDATE = actions.sample_update().decode()
PASSWORD = "fictional-test-operator-only"


class WorkspaceCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model().objects.create_user
        cls.owner = user("owner", password=PASSWORD, is_staff=True)
        cls.reviewer = user("reviewer", password=PASSWORD)
        cls.engineer = user("engineer", password=PASSWORD)
        cls.auditor = user("auditor", password=PASSWORD)
        cls.outsider = user("outsider", password=PASSWORD, is_staff=True)
        cls.ws = access.create_workspace(cls.owner, "acme", "Acme")
        cls.other = access.create_workspace(cls.outsider, "other", "Other")
        for role in ("reviewer", "engineer", "auditor"):
            access.set_member(cls.ws.id, cls.owner, role, role)
        cls.publisher, cls.token = access.issue(cls.ws.id, cls.owner, "ci", "submit", 10)
        cls.suite = reviews.register(cls.ws.id, cls.owner, name="support-v1", reference=KEY, baseline=OLD)
        cls.artifact = sha256_bytes(b"release")
        cls.ws.refresh_from_db()

    def setUp(self):
        self.client.defaults.update(HTTP_HOST="127.0.0.1:8765", SERVER_PORT="8765", SERVER_NAME="127.0.0.1")

    def submit(self, user=None, **values):
        args = dict(
            build="rel-1",
            model="model-v1",
            suite_id=self.suite.pk,
            suite_pin=self.suite.event.digest,
            answers=OK,
            artifact=self.artifact,
            idempotency="new-1",
        )
        return reviews.submit(self.ws.pk, user or self.publisher, **{**args, **values})[0]

    def decide(self, row, user=None, action="approve", **values):
        args = dict(
            run_pin=row.event.digest,
            action=action,
            reason="accepted" if action == "approve" else "risk",
            ticket="CHG-104",
        )
        return reviews.decide(self.ws.pk, user or self.reviewer, row.pk, **{**args, **values})

    def gate(self, row, key=None, **values):
        args = dict(
            artifact=self.artifact,
            run_id=row.pk,
            build=row.build,
            suite_pin=self.suite.event.digest,
            nonce=uuid4().hex,
        )
        return reviews.gate(self.ws.pk, key or self.publisher, **{**args, **values})["body"]

    def catalog(self):
        self.catalog_input, self.batch = examples.support(self.ws.slug, guarding.today())
        self.cat = guarding.publish(self.ws.pk, self.owner, self.catalog_input, "")
        self.host, self.host_token = access.issue(self.ws.pk, self.owner, "agent", "screen", 3)
        self.args = dict(proposals=self.batch, catalog_pin=self.cat.event.digest, idempotency="s-01")

    def screen(self, **values):
        return guarding.screen(self.ws.pk, self.host, **{**self.args, **values})
