import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from fixtures import KEY, OK, WorkspaceCase

from atlas_audit import access, billing, config, operations, payments, proofs, reviews, rules
from atlas_audit.models import Event


def signed_statement(case):
    # Record real service events in a completed historical UTC month.
    with patch("django.utils.timezone.now", return_value=datetime(2024, 2, 29, 23, 59, tzinfo=UTC)):
        ws = access.create_workspace(case.owner, "order", "Service")
        access.set_member(ws.pk, case.owner, "auditor", "auditor")
        suite = reviews.register(ws.pk, case.owner, name="key-v2", reference=KEY)
        for _ in range(2):
            reviews.submit(
                ws.pk,
                case.owner,
                suite_id=suite.id,
                suite_pin=suite.event.digest,
                model="local",
                artifact=case.artifact,
                build="b1",
                idempotency="req-001",
                answers=OK,
            )
    return ws, operations.statement(ws.pk, case.auditor, "2024-02")


def terms(ws):
    return {
        "schema": billing.ORDER,
        "workspace": str(ws.pk),
        "key": proofs.fingerprint(settings.PUBLIC_KEY),
        "customer": "cus_TestAccount",
        "purchase_order": "PO-123",
        "currency": "USD",
        "monthly_cents": 1000,
        "unit_cents": 8,
        "included_units": 2,
        "monthly_cap_cents": 1045,
        "start": "2024-02",
        "end": "2024-04",
    }


class MeterTests(WorkspaceCase):
    def test_closed_month_remains_stable_and_excludes_identifiers(self):
        ws, report = signed_statement(self)
        self.assertEqual(report, operations.statement(ws.pk, self.owner, "2024-02"))
        data = billing.verify_usage(report, settings.PUBLIC_KEY)
        self.assertEqual((data["builds"], data["cases"], data["units"]), (1, 12, 12))
        for value in ("ticket-01", "req-001", "owner", "user:", "Service", self.artifact, "key-v2"):
            self.assertNotIn(value, json.dumps(data))
        with self.assertRaises(PermissionDenied):
            operations.statement(ws.pk, self.engineer, "2024-02")
        with self.assertRaises(rules.Refusal):
            operations.statement(ws.pk, self.owner, "2024-01")
        amounts = billing.invoice(terms(ws), report, settings.PUBLIC_KEY)
        self.assertEqual(amounts["subtotal_cents"], 1045)
        self.assertEqual([line["amount"] for line in amounts["lines"]], [1000, 45])
        flat = billing.invoice({**terms(ws), "included_units": 999}, report, settings.PUBLIC_KEY)
        self.assertEqual(flat["subtotal_cents"], 1000)
        self.assertEqual(flat["id"], amounts["id"])
        report["body"]["units"] = 10218
        with self.assertRaises(proofs.IntegrityError):
            billing.verify_usage(report, settings.PUBLIC_KEY)

    def test_refuse_different_installation_period_and_invalid_prices(self):
        ws, report = signed_statement(self)
        for extra in (
            dict(monthly_cents=True),
            dict(unit_cents=0.001),
            dict(monthly_cap_cents=0),
            dict(start="2024-03"),
            dict(end="2023-12"),
            dict(workspace=str(self.ws.pk)),
            dict(key=proofs.BEGIN),
            dict(currency="EUR"),
            dict(included_units=-10),
        ):
            with self.subTest(values=extra), self.assertRaises(rules.Refusal):
                billing.invoice({**terms(ws), **extra}, report, settings.PUBLIC_KEY)
        for period in ("2024-1", "2024-00", "2024-14", "1/2024", ""):
            with self.assertRaises(rules.Refusal):
                billing.month(period)
        self.assertEqual(billing.month("2024-12")[1], datetime(2025, 1, 1, tzinfo=UTC))

    def test_estimate_only_for_examples_and_open_periods(self):
        ws, report = signed_statement(self)
        for update in (dict(closed=False), dict(example=True, units=0)):
            statement = proofs.seal({**report["body"], **update}, settings.SIGNER)
            with self.assertRaises(rules.Refusal):
                billing.invoice(terms(ws), statement, settings.PUBLIC_KEY)
            self.assertTrue(
                billing.invoice(terms(ws), statement, settings.PUBLIC_KEY, preview=True)["preview"]
            )
        inconsistent = proofs.seal({**report["body"], "units": 10}, settings.SIGNER)
        with self.assertRaises(proofs.IntegrityError):
            billing.verify_usage(inconsistent, settings.PUBLIC_KEY)


class StripeDraftTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        ws, report = signed_statement(self)
        self.subtotal = billing.invoice(terms(ws), report, settings.PUBLIC_KEY)
        self.buyer = ws
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.register = Path(directory.name) / "orders.db"
        self.secret = Path(directory.name) / "secret"
        config.store_secret(self.secret, ("rk_" + "test_" + secrets.token_hex(24)).encode())
        self.requests = []
        self.fail = False
        self.subtotal_mismatch = False

    def invoice_details(self):
        return {
            "metadata": {
                "atlas_invoice": self.subtotal["id"],
                "purchase_order": self.subtotal["purchase_order"],
                "usage_sha256": self.subtotal["statement"],
            },
            "lines": {
                "has_more": False,
                "data": [
                    dict(line, invoice="in_12345", livemode=False, currency="usd")
                    for line in self.subtotal["lines"]
                ],
            },
            "total": 1045,
            "amount_due": 1045,
            "amount_remaining": 1045,
            "amount_paid": 0,
            "pre_payment_credit_notes_amount": 0,
            "post_payment_credit_notes_amount": 0,
            "starting_balance": 0,
            "amount_overpaid": 0,
            "discounts": [],
        }

    def send(self, request):
        self.assertEqual(request.url.host, "api.stripe.com")
        self.assertEqual(request.url.scheme, "https")
        self.assertEqual(request.headers["stripe-version"], payments.API_VERSION)
        self.assertEqual(request.headers["authorization"], "Bearer " + self.secret.read_text())
        self.requests.append((request.url.path, request.headers.get("idempotency-key")))
        data = parse_qs(request.content.decode())
        draft = dict(
            customer="cus_TestAccount",
            status="draft",
            auto_advance=False,
            collection_method="send_invoice",
            livemode=False,
            currency="usd",
            id="in_12345",
        )
        if request.method == "GET":
            self.assertEqual(request.url.path, "/v1/invoices/in_12345")
            return httpx.Response(
                200,
                json={
                    **draft,
                    **self.invoice_details(),
                    "subtotal": 1044 if self.subtotal_mismatch else 1045,
                },
            )
        self.assertTrue(request.headers["idempotency-key"])
        if request.url.path == "/v1/invoices":
            self.assertEqual(data["auto_advance"], ["false"])
            self.assertEqual(data["collection_method"], ["send_invoice"])
            self.assertEqual(data["pending_invoice_items_behavior"], ["exclude"])
            self.assertNotIn("payment_method", data)
            return httpx.Response(200, json=draft)
        self.assertEqual(request.url.path, "/v1/invoiceitems")
        if self.fail:
            return httpx.Response(503, text="transaction interrupted")
        return httpx.Response(
            200,
            json=dict(
                invoice=data["invoice"][0],
                amount=int(data["amount"][0]),
                customer=data["customer"][0],
                currency="usd",
            ),
        )

    def draft(self, live=False):
        return payments.stripe_draft(
            self.subtotal, self.secret, self.register, live=live, transport=httpx.MockTransport(self.send)
        )

    def test_draft_only_once_and_preserve_order(self):
        self.assertEqual(self.draft(), dict(stripe_invoice="in_12345", mode="test", created=True))
        self.assertFalse(self.draft()["created"])
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.register.stat().st_mode & 0o077, 0)
        self.assertNotIn(self.secret.read_bytes(), self.register.read_bytes())
        self.subtotal["subtotal_cents"] += 1
        with self.assertRaises(rules.Refusal):
            self.draft()
        self.assertEqual(len(self.requests), 4)

    def test_ambiguous_response_reuses_same_keys_for_limited_time(self):
        self.fail = True
        with self.assertRaises(rules.Refusal):
            self.draft()
        self.fail = False
        self.assertTrue(self.draft()["created"])
        self.assertEqual(self.requests[:2], self.requests[2:4])
        self.assertNotEqual(self.requests[3][1], self.requests[4][1])

    def test_disallow_unsafe_resubmission(self):
        self.subtotal_mismatch = True
        with self.assertRaises(rules.Refusal):
            self.draft()
        with patch("atlas_audit.payments.time.time", return_value=10**10), self.assertRaises(rules.Refusal):
            self.draft()
        self.assertEqual(len(self.requests), 4)

    def test_requires_correct_mode_and_rejects_preview(self):
        with self.assertRaises(rules.Refusal):
            self.draft(live=True)
        self.subtotal["preview"] = True
        with self.assertRaises(rules.Refusal):
            self.draft()
        self.assertFalse(self.requests)

    def prepare_notice(self, **override):
        def lookup(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/v1/invoices/in_12345")
            return httpx.Response(
                200,
                json={
                    **self.invoice_details(),
                    "id": "in_12345",
                    "customer": self.subtotal["customer"],
                    "currency": "usd",
                    "livemode": False,
                    "collection_method": "send_invoice",
                    "status": "open",
                    "total": 1045,
                    "subtotal": 1045,
                    "amount_due": 1045,
                    "amount_paid": 0,
                    "amount_remaining": 1045,
                    "metadata": {
                        "atlas_invoice": self.subtotal["id"],
                        "purchase_order": "PO-123",
                        "usage_sha256": self.subtotal["statement"],
                    },
                    "hosted_invoice_url": "https://invoice.stripe.com/i/acct_Test/test_Example?s=ap",
                    **override,
                },
            )

        return payments.stripe_notice(
            self.subtotal, self.secret, self.register, self.seller, transport=httpx.MockTransport(lookup)
        )

    def test_post_finalization_checkout_checks_terms_signature_and_permissions(self):
        self.draft()
        root = self.register.parent / "seller"
        config.seller_keys(root)
        self.seller = proofs.private_key(config.secret_file(root / "seller.pem"))
        with self.assertRaises(rules.Refusal):
            self.prepare_notice(status="draft")
        with self.assertRaises(rules.Refusal):
            self.prepare_notice(amount_remaining=1044)
        with self.assertRaises(proofs.IntegrityError):
            self.prepare_notice(hosted_invoice_url="https://invoice.stripe.com.evil.example/i/acct/Test")
        notice = self.prepare_notice()
        offer = notice["body"]["url"]
        self.assertEqual(billing.verify_notice(notice, self.seller.public_key(), self.subtotal)["url"], offer)
        with self.assertRaises(proofs.IntegrityError):
            billing.verify_notice(notice, settings.PUBLIC_KEY, self.subtotal)
        paid = self.prepare_notice(status="paid", amount_paid=1045, amount_remaining=0)
        self.assertEqual(paid["body"]["url"], "")
        with override_settings(BASE_DIR=root):

            def check_notice(data, amount=1000):
                original = {**terms(self.buyer), "monthly_cents": amount}
                return self.client.post(
                    "/w/order/usage/",
                    {
                        "period": "2024-02",
                        "operation": "check-invoice",
                        "order": SimpleUploadedFile("order.json", json.dumps(original).encode()),
                        "notice": SimpleUploadedFile("notice.json", json.dumps(data).encode()),
                    },
                )

            self.client.force_login(self.auditor)
            self.assertEqual(check_notice(notice).status_code, 403)
            self.client.force_login(self.owner)
            confirmed = check_notice(notice)
            self.assertContains(confirmed, offer)
            self.assertContains(confirmed, "$10.45")
            self.assertContains(confirmed, "Stripe test mode")
            self.assertNotContains(check_notice(paid), offer)
            self.assertEqual(check_notice(notice, 999).status_code, 302)
            notice["body"]["url"] = "https://bad.example/"
            self.assertEqual(check_notice(notice).status_code, 302)
            logs = Event.objects.filter(kind="invoice.verified")
            self.assertEqual(logs.count(), 2)
            self.assertNotIn("stripe.com", str([e.receipt for e in logs]))

    def test_seller_cannot_link_other_period_redirect_or_stale_offer(self):
        self.draft()
        root = self.register.parent / "seller"
        config.seller_keys(root)
        self.seller = proofs.private_key(config.secret_file(root / "seller.pem"))
        valid = self.prepare_notice()["body"]
        for change in (
            {"checked_at": 0},
            {"period": "2024-03"},
            {"amount_cents": 1050},
            {"url": "http://invoice.stripe.com/i/c/i"},
            {"url": "https://example.test/pay"},
            {"url": "https://invoice.stripe.com/i/a/b?redirect=outside"},
            {"url": "https://invoice.stripe.com@untrusted.test/i/a/b"},
            {"status": "void"},
        ):
            forged = proofs.seal({**valid, **change}, self.seller)
            with self.subTest(change=change), self.assertRaises(proofs.IntegrityError):
                billing.verify_notice(forged, self.seller.public_key(), self.subtotal)

    def fixed(self):
        root = self.register.parent / "service"
        config.seller_keys(root)
        self.enterContext(override_settings(BASE_DIR=root))
        self.seller = proofs.private_key(config.secret_file(root / "seller.pem"))
        active = datetime.now(UTC).strftime("%Y-%m")
        raw = {
            k: v
            for k, v in terms(self.ws).items()
            if k not in ("unit_cents", "included_units", "monthly_cap_cents")
        }
        order = dict(raw, schema=billing.SERVICE, monthly_cents=1045, live=False, start=active, end=active)
        offer = billing.sign_offer(order, settings.PUBLIC_KEY, self.seller)
        return active, order, offer

    def test_service_offer_open_month_through_payment_confirmation(self):
        month, order, offer = self.fixed()
        with self.assertRaises(PermissionDenied):
            operations.request_invoice(self.ws.pk, self.auditor, month, offer, confirm=True)
        self.assertEqual(operations.request_invoice(self.ws.pk, self.owner, month, offer), order)
        self.assertFalse(Event.objects.filter(kind="service.requested").exists())
        request = operations.request_invoice(self.ws.pk, self.owner, month, offer, confirm=True)
        data = billing.verify_request(request, settings.PUBLIC_KEY)
        self.assertNotIn("units", data)
        self.assertNotIn("customer", data)
        self.assertNotIn("cases", data)
        self.assertEqual(offer["sha256"], data["order"])
        self.submit()
        self.assertEqual(
            operations.request_invoice(self.ws.pk, self.owner, month, offer, confirm=True), request
        )
        self.assertEqual(Event.objects.filter(kind="service.requested").count(), 1)
        self.subtotal = billing.invoice(order, request, settings.PUBLIC_KEY)
        self.assertIsNone(self.subtotal["units"])
        self.assertEqual(self.subtotal["subtotal_cents"], 1045)
        self.assertEqual(len(self.subtotal["lines"]), 1)
        with self.assertRaises(rules.Refusal):
            self.draft(live=True)
        self.assertFalse(self.requests)
        self.assertTrue(self.draft()["created"])
        notice = self.prepare_notice()
        self.assertEqual(
            operations.statement(self.ws.pk, self.owner, month, purchase=(offer, notice))["status"], "open"
        )
        paid = self.prepare_notice(status="paid", amount_paid=1045, amount_remaining=0)
        for _ in range(2):
            self.assertEqual(
                operations.statement(self.ws.pk, self.owner, month, purchase=(offer, paid))["status"], "paid"
            )
        self.assertEqual(operations.invoice_state(self.ws, month)["status"], "paid")
        with self.assertRaises(rules.Refusal):
            operations.statement(self.ws.pk, self.owner, month, purchase=(offer, notice))
        self.assertEqual(Event.objects.filter(kind="invoice.verified").count(), 2)
        self.assertEqual(operations.inspect_workspace(self.ws.pk)["slug"], "acme")

    def test_fixed_fee_binds_one_mode_order_seller_and_installation(self):
        month, order, offer = self.fixed()
        request = operations.request_invoice(self.ws.pk, self.owner, month, offer, confirm=True)
        altered = dict(order, monthly_cents=500)
        replacement = billing.sign_offer(altered, settings.PUBLIC_KEY, self.seller)
        with self.assertRaises(access.Conflict):
            operations.request_invoice(self.ws.pk, self.owner, month, replacement, confirm=True)
        with self.assertRaises(rules.Refusal):
            operations.request_invoice(self.other.pk, self.outsider, month, offer, confirm=True)
        with self.assertRaises(rules.Refusal):
            billing.invoice(altered, request, settings.PUBLIC_KEY)
        with self.assertRaises(rules.Refusal):
            billing.sign_offer({**order, "live": True}, settings.PUBLIC_KEY, self.seller)
        with self.assertRaises(rules.Refusal):
            billing.sign_offer(order, settings.PUBLIC_KEY, settings.SIGNER)
        with self.assertRaises(rules.Refusal):
            operations.request_invoice(self.ws.pk, self.owner, month, {**offer, "body": altered})
        self.subtotal = billing.invoice(order, request, settings.PUBLIC_KEY)
        self.assertFalse(self.subtotal["live"])
        self.draft()
        notice = self.prepare_notice()
        with self.assertRaises(proofs.IntegrityError):
            billing.verify_notice(
                proofs.seal({**notice["body"], "live": True}, self.seller),
                self.seller.public_key(),
                self.subtotal,
            )
        self.seller = settings.SIGNER
        with self.assertRaises(rules.Refusal):
            self.prepare_notice()

    def test_example_cannot_request_invoice_or_replay_another_users_offer(self):
        month, order, offer = self.fixed()
        demo = access.create_workspace(self.owner, "training", "Example", demo=True)
        example = billing.sign_offer(dict(order, workspace=str(demo.id)), settings.PUBLIC_KEY, self.seller)
        with self.assertRaises(rules.Refusal):
            operations.request_invoice(demo.pk, self.owner, month, example, confirm=True)
        self.client.force_login(self.owner)
        response = self.client.post(
            "/w/acme/usage/",
            {
                "period": month,
                "operation": "offer",
                "offer": SimpleUploadedFile("offer.json", json.dumps(offer).encode()),
            },
        )
        self.assertContains(response, "Download signed request")
        token = response.context["intent"]
        access.set_member(self.ws.pk, self.owner, "engineer", "owner")
        self.client.force_login(self.engineer)
        self.assertEqual(
            self.client.post(
                "/w/acme/usage/", {"period": month, "operation": "request", "intent": token}
            ).status_code,
            302,
        )
        self.assertFalse(Event.objects.filter(kind="service.requested").exists())

    def test_pending_draft_reconciliation_is_two_step_and_get_only(self):
        self.subtotal_mismatch = True
        with self.assertRaises(rules.Refusal):
            self.draft()
        self.requests.clear()

        def repair(**kwargs):
            return payments.stripe_reconcile(
                self.subtotal,
                self.secret,
                self.register,
                "in_12345",
                transport=httpx.MockTransport(self.send),
                **kwargs,
            )

        with self.assertRaises(rules.Refusal):
            repair()
        self.subtotal_mismatch = False
        preview = repair()
        self.assertFalse(preview["recorded"])
        with self.assertRaises(rules.Refusal):
            repair(confirm=proofs.BEGIN, ticket="INC-8")
        with self.assertRaises(rules.Refusal):
            repair(confirm=preview["match"])
        self.assertTrue(repair(confirm=preview["match"], ticket="INC-8")["recorded"])
        with self.assertRaises(rules.Refusal):
            repair()
        self.assertFalse(self.draft()["created"])
        self.assertEqual(self.requests, [("/v1/invoices/in_12345", None)] * 4)

    def test_notice_rejects_credits_and_replaced_lines_even_at_matching_total(self):
        self.draft()
        directory = self.register.parent / "seller"
        config.seller_keys(directory)
        self.seller = proofs.private_key(config.secret_file(directory / "seller.pem"))
        lines = self.invoice_details()["lines"]
        lines["data"][0]["description"] = "Different contract"
        for change in (
            dict(lines=lines),
            dict(lines={"has_more": True, "data": []}),
            dict(post_payment_credit_notes_amount=1),
            dict(amount_overpaid=1),
            dict(starting_balance=45),
            dict(amount_due=1045.0),
            dict(discounts=["discount"]),
        ):
            with self.subTest(change=change), self.assertRaises(rules.Refusal):
                self.prepare_notice(**change)
