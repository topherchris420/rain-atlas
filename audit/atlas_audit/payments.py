"""Optional seller workstation command. Never imported by the web service.

Create a non-advancing Stripe *draft* against an existing customer. There is
intentionally no endpoint to send, finalize, subscribe or charge a customer.
"""

import re
import sqlite3
import time
from contextlib import closing

import httpx

from . import config
from .billing import INVOICE, NOTICE, validate_notice
from .engine.canonical import sha256_json
from .proofs import fingerprint, seal
from .rules import Refusal, identifier, require

URL = "https://api.stripe.com/v1"
API_VERSION = "2026-09-30.endive"
RETRY_WINDOW = 20 * 3600  # Below the provider's 24-hour idempotency retention floor.


def _call(client, path, key=None, **data):
    try:
        if key:
            response = client.post(URL + path, data=data, headers={"Idempotency-Key": key})
        else:
            response = client.get(URL + path)
        response.raise_for_status()
        result = response.json()
        require(isinstance(result, dict), "Unexpected payment provider response.")
        return result
    except (httpx.HTTPError, ValueError, RecursionError) as exc:
        raise Refusal(
            "Stripe did not confirm the draft. Keep the register and reconcile before retrying."
        ) from exc


def _confirm(draft, customer, live):
    require(
        draft.get("customer") == customer
        and draft.get("status") == "draft"
        and draft.get("auto_advance") is False
        and draft.get("collection_method") == "send_invoice"
        and draft.get("livemode") is live
        and draft.get("currency") == "usd"
        and re.fullmatch(r"in_[a-zA-Z0-9]{1,128}", str(draft.get("id", ""))),
        "Provider did not confirm a manual USD draft for the expected account. Reconcile it in Stripe.",
    )


def _verify_terms(actual, invoice, invoice_id, live):
    """Check Stripe's complete line set. Equal totals alone cannot establish the order."""
    meta = actual.get("metadata")
    lines = actual.get("lines")
    expected = invoice["subtotal_cents"]
    reason = "Invoice contents differ from the agreed order. Reconcile in Stripe."
    require(
        actual.get("id") == invoice_id
        and actual.get("customer") == invoice["customer"]
        and actual.get("livemode") is live
        and actual.get("currency") == "usd"
        and actual.get("collection_method") == "send_invoice"
        and isinstance(meta, dict)
        and meta.get("atlas_invoice") == invoice["id"]
        and meta.get("usage_sha256") == invoice["statement"]
        and meta.get("purchase_order") == invoice["purchase_order"]
        and isinstance(lines, dict)
        and lines.get("has_more") is False
        and isinstance(lines.get("data"), list)
        and len(lines["data"]) == len(invoice["lines"])
        and actual.get("discounts") == [],
        reason,
    )
    for field in (
        "subtotal",
        "total",
        "amount_due",
        "amount_overpaid",
        "starting_balance",
        "post_payment_credit_notes_amount",
        "pre_payment_credit_notes_amount",
        "amount_paid",
        "amount_remaining",
    ):
        value = expected if field in ("subtotal", "total", "amount_due") else 0
        if field == "amount_paid" and actual.get("status") == "paid":
            value = expected
        if field == "amount_remaining" and actual.get("status") != "paid":
            value = expected
        require(type(actual.get(field)) is int and actual[field] == value, reason)
    remaining = [(line["amount"], line["description"]) for line in invoice["lines"]]
    for item in lines["data"]:
        require(
            isinstance(item, dict)
            and item.get("currency") == "usd"
            and item.get("livemode") is live
            and item.get("invoice") == invoice_id
            and type(item.get("amount")) is int,
            reason,
        )
        pair = (item["amount"], item.get("description"))
        require(pair in remaining, reason)
        remaining.remove(pair)


def _create(client, invoice, live):
    prefix = "atlas-audit-v1-" + invoice["id"]
    customer = invoice["customer"]
    draft = _call(
        client,
        "/invoices",
        prefix,
        customer=customer,
        currency="usd",
        collection_method="send_invoice",
        auto_advance="false",
        pending_invoice_items_behavior="exclude",
        days_until_due="30",
        **{
            "metadata[atlas_invoice]": invoice["id"],
            "metadata[purchase_order]": invoice["purchase_order"],
            "metadata[usage_sha256]": invoice["statement"],
        },
    )
    _confirm(draft, customer, live)
    invoice_id = draft["id"]
    for i, line in enumerate(invoice["lines"]):
        item = _call(
            client,
            "/invoiceitems",
            prefix + "-" + str(i),
            customer=customer,
            invoice=invoice_id,
            currency="usd",
            amount=str(line["amount"]),
            description=line["description"],
        )
        require(
            item.get("invoice") == invoice_id
            and item.get("amount") == line["amount"]
            and item.get("customer") == customer
            and item.get("currency") == "usd",
            "Reconcile invoice items in Stripe before proceeding.",
        )
    latest = _call(client, "/invoices/" + invoice_id)
    _confirm(latest, customer, live)
    _verify_terms(latest, invoice, invoice_id, live)
    return invoice_id


def _credentials(invoice, secret_file, register, live, *, create=False):
    require(invoice.get("live", live) is live, "Check the requested service order payment mode.")
    require(
        invoice["schema"] == INVOICE and invoice["preview"] is False and invoice["subtotal_cents"] > 0,
        "Supply a positive, eligible invoice.",
    )
    require(
        re.fullmatch(r"cus_[A-Za-z0-9]{1,128}", invoice["customer"]),
        "The order must identify an existing Stripe customer.",
    )
    token = config.secret_file(secret_file).decode("ascii").strip()
    mode = "live" if live else "test"
    require(
        re.fullmatch(r"rk_" + mode + r"_[A-Za-z0-9]{10,256}", token),
        "Supply a restricted Stripe key for the selected mode.",
    )
    if create and not register.exists():
        try:
            config.store_secret(register, b"")
        except FileExistsError:
            # A competing seller process can create the same private register.
            pass
    if register.is_symlink() or not register.is_file() or register.stat().st_mode & 0o077:
        raise Refusal("Use a private regular register file (0600) on a persistent volume.")
    return token, mode, mode + "/" + invoice["id"]


def stripe_draft(invoice, secret_file, register, *, live=False, transport=None):
    """The caller must calculate the invoice afresh from a verified usage statement and order."""
    token, mode, identity = _credentials(invoice, secret_file, register, live, create=True)
    digest = sha256_json(invoice)
    with closing(sqlite3.connect(register, timeout=10, isolation_level=None)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS drafts (identity TEXT PRIMARY KEY, terms TEXT NOT NULL, started INTEGER NOT NULL, provider TEXT)"
        )
        # Commit the pending marker before the first network call, including on process failure.
        db.execute(
            "INSERT OR IGNORE INTO drafts VALUES (?, ?, ?, NULL)", (identity, digest, int(time.time()))
        )
        db.execute("BEGIN IMMEDIATE")
        terms, started, previous = db.execute(
            "SELECT terms, started, provider FROM drafts WHERE identity=?", (identity,)
        ).fetchone()
        require(
            digest == terms,
            "This workspace-month already has a different order or usage statement. Reconcile it manually.",
        )
        if previous:
            return {"stripe_invoice": previous, "mode": mode, "created": False}
        require(
            0 <= time.time() - started < RETRY_WINDOW,
            "The safe retry window expired. Check Stripe and reconcile the pending draft manually.",
        )
        with httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Stripe-Version": API_VERSION},
            timeout=10,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        ) as client:
            invoice_id = _create(client, invoice, live)
        db.execute("UPDATE drafts SET provider=? WHERE identity=?", (invoice_id, identity))
        db.commit()
        return {"stripe_invoice": invoice_id, "mode": mode, "created": True}


def stripe_notice(invoice, secret_file, register, signer, *, live=False, transport=None):
    """Read a finalized invoice. Keep hosted URLs off stdout and out of the customer ledger."""
    if "seller" in invoice:
        require(invoice["seller"] == fingerprint(signer.public_key()), "Use the original seller identity.")
    token, _, identity = _credentials(invoice, secret_file, register, live)
    with closing(sqlite3.connect(register, timeout=10)) as db:
        row = db.execute("SELECT terms,provider FROM drafts WHERE identity=?", (identity,)).fetchone()
    require(
        row and row[0] == sha256_json(invoice) and row[1] and re.fullmatch(r"in_[a-zA-Z0-9]{1,128}", row[1]),
        "No matching draft in this seller register.",
    )
    with httpx.Client(
        headers={"Authorization": f"Bearer {token}", "Stripe-Version": API_VERSION},
        timeout=10,
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    ) as client:
        actual = _call(client, "/invoices/" + row[1])
    total = invoice["subtotal_cents"]
    status = actual.get("status")
    require(status in ("open", "paid"), "Review and finalize the draft in Stripe first.")
    _verify_terms(actual, invoice, row[1], live)
    body = {
        "schema": NOTICE,
        "invoice_id": row[1],
        "live": live,
        "status": status,
        "checked_at": int(time.time()),
        "amount_cents": total,
        "url": actual.get("hosted_invoice_url") if status == "open" else "",
        **{
            k: invoice[k]
            for k in ("order", "statement", "workspace", "customer", "period", "purchase_order", "currency")
        },
    }
    validate_notice(body, invoice)
    return seal(body, signer)


def stripe_reconcile(
    invoice, secret_file, register, invoice_id, *, live=False, confirm=None, ticket=None, transport=None
):
    """Recover a lost final response. Never create, edit, finalize or send an invoice."""
    require(bool(re.fullmatch(r"in_[A-Za-z0-9]{1,128}", invoice_id)), "Specify a Stripe invoice ID.")
    require(
        (confirm is None) == (ticket is None),
        "Supply both the match digest and the change ticket to record a match.",
    )
    if ticket is not None:
        identifier(ticket, "reconciliation ticket")
    token, mode, identity = _credentials(invoice, secret_file, register, live)
    digest = sha256_json(invoice)
    with closing(sqlite3.connect(register, timeout=10, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT terms,started,provider FROM drafts WHERE identity=?", (identity,)).fetchone()
        require(
            row and row[0] == digest and row[2] is None,
            "Use a pending entry with the original signed inputs.",
        )
        require(
            not db.execute("SELECT 1 FROM drafts WHERE provider=?", (invoice_id,)).fetchone(),
            "Invoice already linked.",
        )
        with httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Stripe-Version": API_VERSION},
            timeout=10,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        ) as client:
            item = _call(client, "/invoices/" + invoice_id)
        _confirm(item, invoice["customer"], live)
        _verify_terms(item, invoice, invoice_id, live)
        match = sha256_json([identity, row[1], digest, invoice_id])
        result = {
            "stripe_invoice": invoice_id,
            "customer": invoice["customer"],
            "purchase_order": invoice["purchase_order"],
            "period": invoice["period"],
            "subtotal_cents": invoice["subtotal_cents"],
            "match": match,
            "mode": mode,
            "recorded": False,
        }
        if confirm is not None:
            require(confirm == match, "Check the current match before confirming it.")
            db.execute(
                "CREATE TABLE IF NOT EXISTS reconciliations (identity TEXT PRIMARY KEY, provider TEXT NOT NULL UNIQUE, receipt TEXT NOT NULL, ticket TEXT NOT NULL, at INTEGER NOT NULL)"
            )
            db.execute(
                "INSERT INTO reconciliations VALUES (?,?,?,?,?)",
                (identity, invoice_id, match, ticket, int(time.time())),
            )
            cursor = db.execute(
                "UPDATE drafts SET provider=? WHERE identity=? AND provider IS NULL AND terms=?",
                (invoice_id, identity, digest),
            )
            require(cursor.rowcount == 1, "The draft register changed. Verify its status again.")
            db.commit()
            result["recorded"] = True
        return result
