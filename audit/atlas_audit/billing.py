"""Offline verification and invoice calculation. No prices, tax assumptions or network calls."""

import re
from datetime import UTC, datetime
from uuid import UUID

from .engine.canonical import sha256_json
from .engine.review.contract import fields
from .proofs import check, fingerprint, unseal
from .rules import Refusal, digest, identifier, require

USAGE = "atlas.audit/usage/v1"
METER = "atlas.audit/cases-plus-proposals/v1"
ORDER = "atlas.audit/order/v1"
SERVICE = "atlas.audit/service-order/v1"
REQUEST = "atlas.audit/invoice-request/v1"
INVOICE = "atlas.audit/invoice-preview/v1"
NOTICE = "atlas.audit/stripe-notice/v1"
HOSTED = re.compile(r"https://invoice\.stripe\.com/i/[a-zA-Z0-9_-]+/[a-zA-Z0-9._~-]+(?:\?s=[a-z]{1,12})?")


def month(value):
    require(
        isinstance(value, str) and re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", value),
        "Use a month in YYYY-MM format.",
    )
    year, n = map(int, value.split("-"))
    return datetime(year, n, 1, tzinfo=UTC), datetime(year + (n == 12), n % 12 + 1, 1, tzinfo=UTC)


def _nonnegative(value, upper=2**53 - 1):
    return type(value) is int and 0 <= value <= upper


def verify_usage(statement, trusted):
    data = unseal(statement, trusted, USAGE)
    fields(
        data,
        "schema workspace period example closed head sequence meter builds cases batches requests units",
        "usage",
    )
    _, end = month(data["period"])
    check(data["meter"] == METER)
    check(type(data["example"]) is bool and type(data["closed"]) is bool)
    check(not data["closed"] or end <= datetime.now(UTC))
    check(isinstance(data["workspace"], str) and str(UUID(data["workspace"])) == data["workspace"])
    digest(data["head"])
    for key in ("builds", "cases", "batches", "requests", "units", "sequence"):
        check(_nonnegative(data[key]))
    check(data["sequence"] >= data["builds"] + data["batches"] + 1)
    check(data["builds"] <= data["cases"] <= data["builds"] * 4096)
    check(data["batches"] <= data["requests"] <= data["batches"] * 2048)
    check(data["units"] == (0 if data["example"] else data["cases"] + data["requests"]))
    return data


def _terms(order, trusted):
    fixed = order.get("schema") == SERVICE
    names = "schema customer purchase_order workspace key start end currency monthly_cents"
    fields(order, names + (" live" if fixed else " included_units unit_cents monthly_cap_cents"), "order")
    require(order["schema"] in (ORDER, SERVICE) and order["currency"] == "USD", "Use a v1 USD order.")
    identifier(order["customer"], "account identifier")
    identifier(order["purchase_order"], "purchase order")
    workspace = order["workspace"]
    require(
        isinstance(workspace, str) and str(UUID(workspace)) == workspace, "Use a canonical workspace UUID."
    )
    require(order["key"] == fingerprint(trusted), "The installation key differs from this order.")
    start = month(order["start"])[0]
    end = month(order["end"])[1]
    require(start < end, "Choose an inclusive order term.")
    if fixed:
        require(type(order["live"]) is bool, "Choose test or live for this order.")
        require(
            _nonnegative(order["monthly_cents"], 99_999_999) and order["monthly_cents"] > 0,
            "A service order requires a positive monthly fee in cents.",
        )
    return start, end


def sign_offer(order, buyer, seller, *, live=False):
    from .proofs import seal

    _terms(order, buyer)
    require(order["schema"] == SERVICE and order["live"] is live, "Check service order and payment mode.")
    require(fingerprint(seller.public_key()) != fingerprint(buyer), "Use a separate seller identity.")
    return seal(order, seller)


def service_request(offer, buyer, seller, workspace, period):
    """Validate a seller quote before asking the owner to export a fixed-fee invoice request."""
    order = unseal(offer, seller, SERVICE)
    start, end = _terms(order, buyer)
    check(fingerprint(seller) != fingerprint(buyer))
    require(order["workspace"] == workspace, "The service offer belongs to a different workspace.")
    require(start <= month(period)[0] < end, "This month falls outside the order's inclusive term.")
    return {
        "schema": REQUEST,
        "workspace": workspace,
        "period": period,
        "order": offer["sha256"],
        "seller": fingerprint(seller),
        "live": order["live"],
    }


def verify_request(statement, trusted):
    data = unseal(statement, trusted, REQUEST)
    fields(data, "schema workspace period order seller live", "invoice request")
    check(type(data["live"]) is bool and str(UUID(data["workspace"])) == data["workspace"])
    check(month(data["period"])[0] <= datetime.now(UTC))
    digest(data["order"])
    digest(data["seller"])
    check(data["seller"] != fingerprint(trusted))
    return data


def invoice(order, statement, trusted, *, preview=False):
    """Use only seller-held terms and the customer's separately pinned installation key."""
    start, end = _terms(order, trusted)
    fixed = order["schema"] == SERVICE
    if fixed:
        item = verify_request(statement, trusted)
        require(
            item["order"] == sha256_json(order) and item["live"] is order["live"],
            "The signed request does not match this service order.",
        )
        terms = dict(order, included_units=0, unit_cents=0, monthly_cap_cents=order["monthly_cents"])
    else:
        item = verify_usage(statement, trusted)
        if not preview and (not item["closed"] or item["example"]):
            raise Refusal(
                "Only a closed month from a non-example workspace is eligible for metered invoicing."
            )
        terms = order
    require(order["workspace"] == item["workspace"], "The workspace differs from this order.")
    require(start <= month(item["period"])[0] < end, "This month falls outside the order's inclusive term.")
    for key in ("monthly_cents", "unit_cents", "monthly_cap_cents", "included_units"):
        require(
            _nonnegative(terms[key], 99_999_999),
            "Use whole cents and whole included units between zero and 99,999,999.",
        )
    base = order["monthly_cents"]
    require(base <= terms["monthly_cap_cents"], "The cap must cover the monthly fee.")
    excess = max(0, item.get("units", 0) - terms["included_units"])
    overage = min(terms["monthly_cap_cents"] - base, excess * terms["unit_cents"])
    lines = []
    if base:
        lines.append({"description": f"ATLAS Audit service · {item['period']}", "amount": base})
    if overage:
        lines.append(
            {"description": f"Additional checks · {excess} units · capped per order", "amount": overage}
        )
    # A new signature or changed rate cannot create another bill for the same workspace-month.
    number = sha256_json([item["workspace"], item["period"]])[7:]
    return {
        "schema": INVOICE,
        "id": number,
        "preview": preview,
        "customer": order["customer"],
        "purchase_order": order["purchase_order"],
        "period": item["period"],
        "workspace": item["workspace"],
        "statement": statement["sha256"],
        "order": sha256_json(order),
        **({"seller": item["seller"], "live": order["live"]} if fixed else {}),
        "units": item.get("units"),
        "included_units": terms["included_units"],
        "additional_units": excess,
        "unit_cents": terms["unit_cents"],
        "cap_cents": terms["monthly_cap_cents"],
        "currency": "USD",
        "lines": lines,
        "subtotal_cents": base + overage,
    }


def validate_notice(body, proposal):
    """Bind one manually finalized invoice to the negotiated order and exact closed month."""
    fields(
        body,
        "schema checked_at invoice_id order statement workspace customer period purchase_order currency amount_cents status live url",
        "seller notice",
    )
    check(body["schema"] == NOTICE)
    for name in ("order", "statement", "workspace", "customer", "period", "purchase_order", "currency"):
        check(body[name] == proposal[name])
    check(not proposal["preview"] and _nonnegative(body["amount_cents"]))
    check(body["amount_cents"] == proposal["subtotal_cents"] > 0)
    check(isinstance(body["invoice_id"], str) and re.fullmatch(r"in_[a-zA-Z0-9]{1,128}", body["invoice_id"]))
    check(type(body["live"]) is bool and body["status"] in ("open", "paid"))
    if "live" in proposal:
        check(body["live"] is proposal["live"])
    check(type(body["checked_at"]) is int)
    check(-60 <= datetime.now(UTC).timestamp() - body["checked_at"] <= 7 * 86400)
    url = body["url"]
    if body["status"] == "paid":
        check(url == "")
    else:
        check(isinstance(url, str) and len(url) <= 2048 and HOSTED.fullmatch(url))
    return body


def verify_notice(notice, seller_key, proposal):
    if "seller" in proposal:
        check(proposal["seller"] == fingerprint(seller_key))
    return validate_notice(unseal(notice, seller_key, NOTICE), proposal)
