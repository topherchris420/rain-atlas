from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from fixtures import CANDIDATE, WorkspaceCase

from atlas_audit import packet, proofs, reviews


class PacketTests(WorkspaceCase):
    def test_downloadable_redacted_review_packet(self):
        row = self.submit(answers=CANDIDATE)
        self.client.force_login(self.auditor)
        result = self.client.post(f"/w/acme/builds/{row.id}/", {"operation": "packet"})
        self.assertEqual(result.status_code, 200)
        self.assertIn("review.zip", result["Content-Disposition"])
        verified, report = packet.verify(result.content, settings.PUBLIC_KEY)
        self.assertTrue(verified["report_verified"])
        self.assertFalse(verified["replayed"])
        self.assertIn(b"66.7%", report)
        self.assertIn(b"On hold", report)
        self.assertNotIn(b"ticket-01", report)
        self.assertNotIn(b"<script", report)
        self.assertNotIn(b"https://", report)
        self.assertNotIn(b"http://", report)

    def test_any_modified_member_or_extra_file_is_rejected(self):
        row = self.submit()
        self.decide(row)
        snapshot = reviews.export_run(self.ws.pk, self.auditor, row.id, include_private=False)
        raw = packet.create(snapshot, settings.SIGNER)
        self.assertIn(b"CHG-104", packet.verify(raw, settings.PUBLIC_KEY)[1])
        with ZipFile(BytesIO(raw)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        for name in ("review.html", "evidence.json", "manifest.json", "unexpected"):
            stream = BytesIO()
            with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                for key, value in {**files, name: b"replaced"}.items():
                    archive.writestr(key, value)
            with self.subTest(name=name), self.assertRaises(proofs.IntegrityError):
                packet.verify(stream.getvalue(), settings.PUBLIC_KEY)
        with self.assertRaises(proofs.IntegrityError):
            packet.verify(raw[:-90], settings.PUBLIC_KEY)
        private = reviews.export_run(self.ws.pk, self.owner, row.id, include_private=True)
        with self.assertRaises(proofs.IntegrityError):
            packet.create(private, settings.SIGNER)
