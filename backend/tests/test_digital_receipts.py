"""Digital receipts (WhatsApp link, email with PDF) — release checks.

- Only a fully paid, confirmed, unrefunded order gets a receipt link.
- The link is a 43-character random token; only its SHA-256 digest is kept.
- The public link returns the PDF with no-store / noindex headers, and stops
  working when revoked, expired or refunded.
- Consent is required; owners' switches are enforced by the server.
- A cashier shares only their own till's receipts; kitchen staff cannot.
- Email: one PDF attachment, and a second request within five minutes for
  the same order is refused (no duplicate email).
- Sharing never creates a sale, payment, stock movement or ledger entry.
"""
from __future__ import annotations

import email as email_lib
import glob
import hashlib
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app.core.database import SessionLocal
from app.models.sales import Order, Payment, ReceiptShare
from app.models.access import Setting
from test_money_flows import BASE, api, cashier, drink, make_user, manager, order, owner, pay  # noqa: F401

MAIL = os.environ.get("EMAIL_FILE_DIR", "/tmp/gbtest/mail")


def paid_order(c, drink):  # noqa: F811
    o = order(c["token"], drink).json()
    r = pay(c["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"], tendered_ngwee=o["total_ngwee"])
    assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    return o


def share(token, order_id, **body):
    return api("POST", f"/sales/orders/{order_id}/receipt/share", token, json={"consent": True, **body})


def token_of(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def public(token):
    import requests
    return requests.get(f"{BASE}/sales/receipt-link/{token}", timeout=30)


def counts(order_id):
    with SessionLocal() as db:
        from app.models.stock import StockMove
        return (db.scalar(select(func.count(Order.id))),
                db.scalar(select(func.count(Payment.id)).where(Payment.order_id == order_id)),
                db.scalar(select(func.count(StockMove.id))))


def test_unpaid_order_gets_no_receipt(cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    assert share(cashier["token"], o["id"]).status_code == 409


def test_consent_is_required(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    r = api("POST", f"/sales/orders/{o['id']}/receipt/share", cashier["token"], json={"consent": False})
    assert r.status_code == 422


def test_whatsapp_link_is_random_digested_private_and_creates_no_sale(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    before = counts(o["id"])
    r = share(cashier["token"], o["id"])
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    t = token_of(url)
    assert len(t) == 43
    with SessionLocal() as db:
        row = db.scalar(select(ReceiptShare).where(ReceiptShare.order_id == o["id"]))
        assert row.token_digest == hashlib.sha256(t.encode()).hexdigest()
        assert t not in (row.token_digest or "") and row.delivery_state == "prepared"
    got = public(t)
    assert got.status_code == 200 and got.content[:5] == b"%PDF-"
    assert "no-store" in got.headers["Cache-Control"]
    assert "noindex" in got.headers["X-Robots-Tag"]
    assert counts(o["id"]) == before, "sharing must not create a sale, payment or stock movement"
    # A wrong or malformed token reveals nothing.
    assert public("A" * 43).status_code == 404
    assert public("short").status_code == 404


def test_revoked_expired_and_refunded_links_stop_working(cashier, manager, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    t = token_of(share(cashier["token"], o["id"]).json()["url"])
    assert public(t).status_code == 200
    # A cashier cannot revoke; a manager can.
    assert api("DELETE", f"/sales/orders/{o['id']}/receipt/shares", cashier["token"]).status_code == 403
    assert api("DELETE", f"/sales/orders/{o['id']}/receipt/shares", manager["token"]).json()["revoked"] >= 1
    assert public(t).status_code == 404

    o2 = paid_order(cashier, drink)
    t2 = token_of(share(cashier["token"], o2["id"]).json()["url"])
    with SessionLocal() as db:
        db.execute(update(ReceiptShare).where(ReceiptShare.order_id == o2["id"])
                   .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
    assert public(t2).status_code == 404

    o3 = paid_order(cashier, drink)
    t3 = token_of(share(cashier["token"], o3["id"]).json()["url"])
    r = api("POST", f"/sales/orders/{o3['id']}/refund", cashier["token"], json={
        "method": "cash", "amount_ngwee": 1000, "reason": "cold",
        "approval": {"email": manager["email"], "password": manager["password"]}})
    assert r.status_code == 200, r.text
    assert public(t3).status_code == 404, "a refunded sale must not still show as paid"
    assert share(cashier["token"], o3["id"]).status_code == 409


def test_only_own_till_and_never_kitchen(owner, cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    other = make_user(owner, "cashier")
    api("POST", "/sales/shifts", other["token"], key=True, json={"float_ngwee": 1000})
    assert share(other["token"], o["id"]).status_code == 403
    assert api("GET", f"/sales/orders/{o['id']}/receipt/shares", other["token"]).status_code == 403
    kitchen = make_user(owner, "kitchen")
    assert share(kitchen["token"], o["id"]).status_code == 403
    assert api("GET", f"/sales/orders/{o['id']}/receipt/shares", kitchen["token"]).status_code == 403


def test_owner_switch_is_enforced_by_the_server(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    with SessionLocal() as db:
        row = db.get(Setting, "receipt.whatsapp_enabled")
        before = row.value if row else None
        if row:
            row.value = "false"
        else:
            db.add(Setting(key="receipt.whatsapp_enabled", value="false"))
        db.commit()
    try:
        assert share(cashier["token"], o["id"]).status_code == 403
    finally:
        with SessionLocal() as db:
            row = db.get(Setting, "receipt.whatsapp_enabled")
            if before is None:
                db.delete(row)
            else:
                row.value = before
            db.commit()


def _receipt_mail(address, since):
    for _ in range(40):
        for path in glob.glob(os.path.join(MAIL, "*.eml")):
            if os.path.getmtime(path) < since:
                continue
            msg = email_lib.message_from_bytes(open(path, "rb").read())
            if address in str(msg["To"]):
                return msg
        time.sleep(0.25)
    return None


def test_email_receipt_has_pdf_and_is_not_sent_twice(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    before = counts(o["id"])
    address = f"customer-{o['id'][:8]}@example.com"
    since = time.time() - 1
    r = share(cashier["token"], o["id"], email=address)
    assert r.status_code == 200, r.text
    assert r.json()["delivery"] in ("accepted", "sent", "delivered", "queued", "written")
    msg = _receipt_mail(address, since)
    assert msg is not None, "no receipt email written"
    pdfs = [p for p in msg.walk() if p.get_content_type() == "application/pdf"]
    assert len(pdfs) == 1 and pdfs[0].get_payload(decode=True)[:5] == b"%PDF-"
    again = share(cashier["token"], o["id"], email=address)
    assert again.status_code == 409
    history = api("GET", f"/sales/orders/{o['id']}/receipt/shares", cashier["token"]).json()
    assert len([h for h in history if h["channel"] == "email"]) == 1
    assert address not in str(history), "history masks the customer's address"
    assert counts(o["id"]) == before
