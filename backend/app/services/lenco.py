"""Talking to Lenco, and deciding what Lenco's answers mean.

Simple version: this file sends the request that makes the customer's phone
ask them to approve a payment, asks Lenco how that request is going, and
checks that a message claiming to come from Lenco really does. A sale is
marked paid only when Lenco's own status answer, fetched by this server,
says "successful" for our reference and the exact amount. A message posted
to the webhook is only ever a prompt to go and ask; it is never believed by
itself, and neither is anything the till's screen says.

Technical version:

- Endpoints used, from Lenco's v2 reference: POST /collections/mobile-money
  and GET /collections/status/{reference}, with a Bearer token.
- Webhook signature: X-Lenco-Signature is the hex HMAC-SHA512 of the raw
  body, keyed with the hex SHA-256 of the API token. Compared in constant
  time.
- Money: the order's amount is whole ngwee. Lenco's amount comes back as a
  decimal string and is converted with Decimal, never with floats, before
  it is compared to the ngwee.
- Everything here is off unless LENCO_MODE is sandbox or live (see
  core/config.py, which refuses unsafe combinations at start-up).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.access import User
from app.models.lenco import LencoCollection
from app.models.sales import Payment
from app.services.accounts import notify, people_who_can
from app.services.audit import record

OPERATORS = ("airtel", "mtn", "zamtel")
# Tests replace this with an httpx.MockTransport, so no test can reach Lenco.
TRANSPORT: httpx.BaseTransport | None = None


class LencoError(Exception):
    """Lenco could not be reached, or answered with something unusable. The
    message is safe to show staff; it never holds the token."""


def enabled() -> bool:
    return settings.lenco_enabled


def _client() -> httpx.Client:
    if not enabled():
        raise LencoError("Lenco payments are not switched on.")
    return httpx.Client(base_url=settings.LENCO_BASE_URL, timeout=20.0, transport=TRANSPORT,
                        headers={"Authorization": f"Bearer {settings.LENCO_API_TOKEN}",
                                 "Accept": "application/json"})


def _data(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        raise LencoError(f"Lenco answered {response.status_code} with something that is not JSON.")
    if response.status_code >= 400 or not body.get("status"):
        raise LencoError(str(body.get("message") or f"Lenco answered {response.status_code}.")[:200])
    data = body.get("data")
    if not isinstance(data, dict):
        raise LencoError("Lenco's answer had no data.")
    return data


def kwacha_text(ngwee: int) -> str:
    return f"{ngwee // 100}.{ngwee % 100:02d}"


def to_ngwee(amount) -> int | None:
    """Lenco's amount ("25.50") as whole ngwee, or None when it is not an
    exact amount of ngwee."""
    try:
        value = Decimal(str(amount)) * 100
    except (InvalidOperation, ValueError):
        return None
    return int(value) if value == value.to_integral_value() else None


def clean_phone(phone: str) -> str:
    digits = re.sub(r"[\s\-()+]", "", phone or "")
    if not re.fullmatch(r"(0\d{9}|260\d{9})", digits):
        raise HTTPException(422, "Type the customer's number as 0971234567 or 260971234567.")
    return digits


# Zambian mobile numbers by network: 097 and 077 are Airtel, 096 and 076
# MTN, 095 and 075 Zamtel.
PREFIXES = {"97": "airtel", "77": "airtel", "96": "mtn", "76": "mtn", "95": "zamtel", "75": "zamtel"}
NETWORK_NAMES = {"airtel": "Airtel Money", "mtn": "MTN MoMo", "zamtel": "Zamtel Kwacha"}


def network_of(phone: str) -> str | None:
    """Which network a cleaned number belongs to, or None for a number that
    is not a Zambian mobile number."""
    local = phone[3:] if phone.startswith("260") else phone[1:]
    return PREFIXES.get(local[:2])


def initiate(reference: str, amount_ngwee: int, phone: str, operator: str) -> dict:
    # The amount goes as a JSON number, as Lenco's reference asks, built from
    # the exact decimal text of the ngwee.
    payload = {"amount": float(Decimal(kwacha_text(amount_ngwee))), "reference": reference, "phone": phone,
               "operator": operator, "country": "zm", "bearer": "merchant"}
    try:
        with _client() as c:
            return _data(c.post("/collections/mobile-money", json=payload))
    except httpx.HTTPError as problem:
        raise LencoError(f"Lenco could not be reached ({type(problem).__name__}).")


def fetch_status(reference: str) -> dict:
    try:
        with _client() as c:
            return _data(c.get(f"/collections/status/{reference}"))
    except httpx.HTTPError as problem:
        raise LencoError(f"Lenco could not be reached ({type(problem).__name__}).")


def signature_ok(raw_body: bytes, signature: str | None) -> bool:
    if not enabled() or not signature:
        return False
    key = hashlib.sha256(settings.LENCO_API_TOKEN.encode()).hexdigest()
    expected = hmac.new(key.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def _without_phone(data: dict) -> str:
    safe = json.loads(json.dumps(data, default=str))
    details = safe.get("mobileMoneyDetails")
    if isinstance(details, dict) and details.get("phone"):
        details["phone"] = "…" + str(details["phone"])[-4:]
    return json.dumps(safe)[:4000]


def _attention(db: Session, col: LencoCollection, why: str) -> None:
    col.status, col.reason = "needs_attention", why[:300]
    record(db, "Lenco", "money", "Mobile money needs attention", f"{col.reference}: {why}", col.reference)
    notify(db, people_who_can(db, "payments.confirm"), "money", "Mobile money needs attention",
           f"{col.reference}: {why}", link="/payments", level="warning", optional=False)


def apply(db: Session, collection_id: str, data: dict) -> LencoCollection:
    """Acts on Lenco's own status answer for one collection. Safe to call any
    number of times, from the webhook and from the till at once: the row is
    locked, a final state is never changed, and the payment is written under
    an idempotency key of its own."""
    from app.api.v1.sales import settle_verified_lenco_payment
    from app.schemas.sales import PaymentIn

    col = db.scalar(select(LencoCollection).where(LencoCollection.id == collection_id).with_for_update())
    if col is None or col.status in ("successful", "failed", "needs_attention"):
        return col
    # Another call is writing the payment right now. If it stopped half way
    # (the server restarted), a later check finishes it; the idempotency key
    # below makes that safe.
    if col.status == "applying" and col.last_checked_at and \
            (datetime.now(timezone.utc) - col.last_checked_at).total_seconds() < 120:
        return col
    col.last_checked_at = datetime.now(timezone.utc)
    col.last_answer = _without_phone(data)
    if str(data.get("reference", "")) != col.reference:
        _attention(db, col, "Lenco answered about a different reference.")
        db.commit()
        return col
    col.lenco_id = str(data.get("id") or col.lenco_id)[:80]
    col.lenco_reference = str(data.get("lencoReference") or col.lenco_reference)[:80]
    details = data.get("mobileMoneyDetails") or {}
    col.operator_transaction_id = str(details.get("operatorTransactionId") or col.operator_transaction_id)[:80]
    state = str(data.get("status", ""))

    if state in ("pending", "pay-offline"):
        # Still waiting on the customer. One the cashier stopped waiting for
        # stays stopped, so it does not block the till again.
        if col.status != "abandoned":
            col.status = state
        db.commit()
        return col
    if state == "failed":
        col.status, col.reason = "failed", str(data.get("reasonForFailure") or "Lenco says it did not go through.")[:300]
        record(db, "Lenco", "money", "Mobile money not paid", f"{col.reference}: {col.reason}", col.reference)
        db.commit()
        return col
    if state != "successful":
        _attention(db, col, f"Lenco gave a status this system does not know: {state or 'none'}.")
        db.commit()
        return col

    amount = to_ngwee(data.get("amount"))
    # A missing currency is not proof of ZMW, even for a successful status.
    currency = str(data.get("currency") or "").upper()
    if amount != col.amount_ngwee or currency != "ZMW":
        _attention(db, col, f"Lenco reports {data.get('amount')} {currency}; the request was "
                            f"K{kwacha_text(col.amount_ngwee)}. Not applied to the order.")
        db.commit()
        return col

    cashier = db.get(User, col.requested_by_id)
    reference = (col.operator_transaction_id or col.lenco_reference or col.reference)[:60]
    collection_id, order_id, amount_ngwee, operator = col.id, col.order_id, col.amount_ngwee, col.operator
    col.status = "applying"
    db.commit()  # keep what Lenco said even if the payment below is refused
    try:
        settle_verified_lenco_payment(order_id, PaymentIn(method=operator, amount_ngwee=amount_ngwee, reference=reference,
                                         note=f"Lenco {col.reference}", confirmed=True),
                     db=db, user=cashier, idempotency_key=f"lenco:{collection_id}")
    except HTTPException as refused:
        db.rollback()
        col = db.scalar(select(LencoCollection).where(LencoCollection.id == collection_id).with_for_update())
        _attention(db, col, f"Money arrived but could not be put on the order: {refused.detail}")
        db.commit()
        return col
    col = db.scalar(select(LencoCollection).where(LencoCollection.id == collection_id).with_for_update())
    payment = db.scalar(select(Payment).where(Payment.order_id == order_id, Payment.reference == reference,
                                              Payment.is_refund.is_(False)))
    col.status, col.payment_id = "successful", payment.id if payment else None
    record(db, "Lenco", "money", "Mobile money confirmed by Lenco",
           f"{col.reference}: K{kwacha_text(amount_ngwee)} {operator}", col.reference)
    db.commit()
    return col
