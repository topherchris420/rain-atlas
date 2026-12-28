from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from atlas_audit.engine.canonical import canonical_bytes
from atlas_audit.engine.review.contract import decode
from django.conf import settings
from django.db import connections
from fixtures import WorkspaceCase

from atlas_audit import access, archive, config, proofs, sdk
from atlas_audit.wsgi import application


class ArchiveTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(connections["default"], "close_if_unusable_or_obsolete"))
        self.credential, token = access.issue(self.ws.id, self.owner, "archive", "archive", 30)
        self.api = self.connection(token)
        self.first = self.root / "first"
        self.second = self.root / "second"
        self.since = self.first / "checkpoint.json"
        self.ws.refresh_from_db()

    def connection(self, token):
        return sdk.Client(
            settings.ORIGIN, token, settings.PUBLIC_KEY, transport=httpx.WSGITransport(app=application)
        )

    def pull(self, location, since=None):
        return archive.pull(self.api, location, workspace=self.ws.pk, since=since)

    def verify(self, location, since=None):
        return archive.verify(location, settings.PUBLIC_KEY, workspace=self.ws.pk, since=since)

    def test_checkpoint_holds_during_writes_and_future_pulls_only_return_new_events(self):
        start = self.ws.sequence
        original = self.api._post
        pages = []

        def ingest(path, data):
            response = original(path, data)
            pages.append(len(response["events"]))
            if len(pages) == 1:
                self.submit()
            return response

        with patch.object(proofs, "PAGE_SIZE", 3), patch.object(self.api, "_post", ingest):
            first = self.pull(self.first)
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(pages), start)
        self.assertEqual(first["through"], start)
        self.assertEqual(self.verify(self.first), first)
        second = self.pull(self.second, self.since)
        self.assertEqual(second["events"], 1)
        self.assertEqual(second["after"], start)
        self.assertEqual(self.verify(self.second, self.since), second)
        self.assertNotIn("ticket-01", (self.second / "events.jsonl").read_text())
        with self.assertRaises(proofs.IntegrityError):
            self.verify(self.second)
        latest = self.second / "checkpoint.json"
        third = self.root / "unchanged"
        final = self.pull(third, latest)
        self.assertEqual(final["events"], 0)
        self.assertEqual(self.verify(third, latest), final)
        with self.assertRaises(sdk.Refusal):
            self.pull(self.first)

    def test_independent_checkpoint_rejects_rollback_or_divergent_history(self):
        self.pull(self.first)
        original = decode(self.since.read_bytes())["body"]
        for i, change in enumerate([{"sequence": self.ws.sequence + 2}, {"head": proofs.BEGIN}]):
            other = self.root / str(i)
            config.store_secret(other, canonical_bytes(proofs.seal({**original, **change}, settings.SIGNER)))
            with self.assertRaisesRegex(sdk.Refusal, "409"):
                self.pull(self.second, other)
            self.assertFalse(self.second.exists())

    def test_scope_and_workspace_and_revocation(self):
        for token in (self.token, access.issue(self.ws.pk, self.owner, "metrics", "observe", 30)[1]):
            with self.assertRaisesRegex(sdk.Refusal, "403"):
                archive.pull(self.connection(token), self.first, workspace=self.ws.pk)
        with self.assertRaisesRegex(sdk.Refusal, "409"):
            archive.pull(self.api, self.first, workspace=self.other.pk)
        access.revoke_key(self.ws.pk, self.owner, self.credential.pk)
        with self.assertRaisesRegex(sdk.Refusal, "401"):
            self.pull(self.first)
        self.assertFalse(self.first.exists())

    def test_modified_truncated_and_reordered_archives_do_not_verify(self):
        self.pull(self.first)
        file = self.first / "events.jsonl"
        events = file.read_bytes().splitlines(keepends=True)
        for changed in (events[:-1], events[::-1], events[1:], events + events[:1]):
            file.write_bytes(b"".join(changed))
            with self.assertRaises(proofs.IntegrityError):
                self.verify(self.first)

    def test_tampering_or_incomplete_page_never_publishes_a_directory(self):
        post = self.api._post
        for case in ("nonce", "truncated", "event"):

            def corrupt(path, data, case=case):
                page = post(path, data)
                if case == "nonce":
                    other = {**page["checkpoint"]["body"], "nonce": "wrong"}
                    page["checkpoint"] = proofs.seal(other, settings.SIGNER)
                elif case == "truncated":
                    page["events"].pop()
                else:
                    page["events"][0]["body"]["units"] = 100000
                return page

            with patch.object(self.api, "_post", corrupt), self.assertRaises(proofs.IntegrityError):
                self.pull(self.first)
            self.assertEqual(list(self.root.iterdir()), [])
