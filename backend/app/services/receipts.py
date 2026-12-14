"""Customer receipts: QR links, the public receipt page and emailed receipts (1.48.0).

One source for every format. The receipt a customer sees on the public
page, in the PDF, in the email and on the till preview is built from the
same saved sale (``DigitalReceipt.snapshot``, made once from the order the
first time a receipt is shared), with only the payment status read live, so
a later refund shows as "Refunded" without rewriting the original sale.

Links. A receipt link is https://<site>/receipt/<token>. The token is an
HMAC of the share's random id under a key derived from the server secret:
it cannot be guessed or worked out from a receipt number, and only its
SHA-256 digest is stored, so the database alone does not give anyone the
links. Because it is derived, the till can show the same QR code again for
an existing link instead of minting a new one. Revoking a share kills its
link; making a new share gives a new one. Links made before 1.48.0 (random
tokens) still work through their digest.

What a customer never sees: staff names, ids, payment references, provider
names, delivery logs, the software or the hosting.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from html import escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.sales import DigitalReceipt, Order, ReceiptShare
from app.services import jobs

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
EMAIL_RE = re.compile(r"^[^\s@<>\"',;]+@[^\s@<>\"',;]+\.[A-Za-z]{2,}$")


def _key() -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"green-buffet",
                info=b"gb-receipt-link-v1").derive(settings.JWT_SECRET.encode())


def token_for(share_id: str) -> str:
    raw = hmac.new(_key(), f"receipt:{share_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def public_url(token: str) -> str:
    return settings.APP_URL.rstrip("/") + "/receipt/" + token


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---- eligibility and status ---------------------------------------------------

def sale_payments(order: Order):
    return [p for p in order.payments if not p.is_refund]


def eligible(order: Order) -> tuple[bool, str]:
    """A receipt is shared only for a sale that is really paid: every
    payment confirmed (an electronic payment only once the provider
    confirmed it), enough to cover the total, nothing on account."""
    pays = sale_payments(order)
    if order.status not in ("paid", "refunded") or not order.paid_at or not pays:
        return False, "This order is not paid yet."
    if any(p.status != "confirmed" for p in pays):
        return False, "The payment is not confirmed yet. The digital receipt is ready once it is."
    if any(p.method == "account" for p in pays):
        return False, "Sales on account get a printed receipt only."
    if sum(p.amount_ngwee for p in pays) < order.total_ngwee:
        return False, "This order is not fully paid."
    return True, ""


def status_label(order: Order) -> tuple[str, int]:
    """(Paid | Partially refunded | Refunded, refunded ngwee), read live."""
    refunded = sum(p.amount_ngwee for p in order.payments if p.is_refund and p.status == "confirmed")
    if refunded <= 0:
        return "Paid", 0
    if refunded >= order.total_ngwee:
        return "Refunded", refunded
    return "Partially refunded", refunded


# ---- the one receipt ------------------------------------------------------------

CUSTOMER_KEYS = ("business", "address", "phone", "email", "tpin", "vat_number", "number", "at", "order_type",
                 "lines", "subtotal_ngwee", "discount_ngwee", "vat_ngwee", "total_ngwee", "payments",
                 "change_ngwee", "received_ngwee", "footer", "thank_you")


def snapshot(db: Session, order: Order, made_by: str) -> dict:
    """The saved receipt for this sale, made once."""
    saved = db.get(DigitalReceipt, order.id)
    if saved is None:
        from app.api.v1.sales import _receipt_data
        data = _receipt_data(db, order)
        data["received_ngwee"] = sum((p.tendered_ngwee or p.amount_ngwee) for p in sale_payments(order)
                                     if p.method == "cash") or None
        saved = DigitalReceipt(order_id=order.id, snapshot=json.dumps(data), created_by=made_by[:80])
        db.add(saved)
        db.flush()
    return json.loads(saved.snapshot)


def customer_view(db: Session, order: Order, made_by: str = "system") -> dict:
    """What the customer is shown: the saved sale, the business details as
    set now, and the payment status as it is now. Staff names, payment
    references and notes are left out, even if an older snapshot has them."""
    from app.api.v1.settings_api import business_settings
    data = snapshot(db, order, made_by)
    biz = business_settings(db)
    out = {k: data.get(k) for k in CUSTOMER_KEYS}
    out["business"] = biz.get("business_name") or data.get("business") or settings.BUSINESS_NAME
    out["address"] = biz.get("business_address") or data.get("address") or ""
    out["phone"] = biz.get("business_phone") or data.get("phone") or ""
    out["email"] = biz.get("business_email") or ""
    out["tpin"] = biz.get("business_tpin") or data.get("tpin") or ""
    out["vat_number"] = (biz.get("business_vat_number") or data.get("vat_number") or "") if data.get("vat_ngwee") else ""
    out["lines"] = [{"name": l["name"], "quantity": l["quantity"], "each_ngwee": l["each_ngwee"],
                     "total_ngwee": l["total_ngwee"], "options": l.get("options", [])} for l in data["lines"]]
    out["payments"] = [{"label": p["label"], "amount_ngwee": p["amount_ngwee"]}
                       for p in data["payments"] if not p.get("is_refund")]
    if out.get("received_ngwee") is None:
        out["received_ngwee"] = (sum(p.get("amount_ngwee", 0) for p in data["payments"]
                                     if p.get("label") == "Cash" and not p.get("is_refund"))
                                 + (data.get("change_ngwee") or 0)) or None
    label, refunded = status_label(order)
    out["status"] = label
    out["refunded_ngwee"] = refunded
    out["thank_you"] = biz.get("receipt.thank_you") or "Thank you for choosing Green Buffet. We look forward to serving you again!"
    footer = (data.get("footer") or "").strip()
    out["footer"] = "" if footer.lower().startswith("thank you") and len(footer) < 40 and not data.get("vat_ngwee") else footer
    out["show_logo"] = biz.get("receipt.show_logo", "true") != "false"
    out["show_qr"] = biz.get("receipt.qr_enabled", "true") != "false"
    return out


def filename(view: dict) -> str:
    safe = re.sub(r"[^A-Za-z0-9-]", "-", str(view.get("number") or "receipt"))
    return f"Green-Buffet-Receipt-{safe}.pdf"


def pdf(view: dict, url: str = "") -> bytes:
    from app.services.digital_receipt_pdf import make_pdf
    return make_pdf(dict(view, qr_url=url if view.get("show_qr", True) else ""))


# ---- links ---------------------------------------------------------------------

def link_days(db: Session) -> int:
    from app.api.v1.settings_api import business_settings
    try:
        return max(1, min(365, int(business_settings(db)["receipt.link_days"])))
    except (KeyError, ValueError):
        return 90


def new_share(db: Session, order: Order, channel: str, actor_id: str | None, by: str) -> tuple[ReceiptShare, str]:
    share = ReceiptShare(order_id=order.id, token_digest=secrets.token_hex(32), expires_at=now() + timedelta(days=link_days(db)),
                         actor_id=actor_id, channel=channel, created_by=by[:80],
                         delivery_state="prepared" if channel == "qr" else "queued")
    db.add(share)
    db.flush()
    token = token_for(share.id)
    share.token_digest = digest(token)
    return share, token


def qr_link(db: Session, order: Order, actor_id: str | None, by: str) -> dict:
    """The QR link for this sale: the current one if it is still good for a
    day or more, else a new one. Showing the code again never multiplies links."""
    ok, why = eligible(order)
    if not ok:
        raise ValueError(why)
    snapshot(db, order, by)
    current = db.scalar(select(ReceiptShare).where(
        ReceiptShare.order_id == order.id, ReceiptShare.channel == "qr", ReceiptShare.revoked_at.is_(None),
        ReceiptShare.expires_at > now() + timedelta(days=1)).order_by(ReceiptShare.created_at.desc()).limit(1))
    if current is not None and current.token_digest == digest(token_for(current.id)):
        token = token_for(current.id)
        share = current
    else:
        share, token = new_share(db, order, "qr", actor_id, by)
    return {"url": public_url(token), "expires_at": share.expires_at}


def find_share(db: Session, token: str) -> ReceiptShare | None:
    if not TOKEN_RE.fullmatch(token or ""):
        return None
    return db.scalar(select(ReceiptShare).where(
        ReceiptShare.token_digest == digest(token), ReceiptShare.revoked_at.is_(None),
        ReceiptShare.expires_at > now()))


# ---- emailed receipts ------------------------------------------------------------

def clean_email(raw: str) -> str:
    address = (raw or "").strip()
    if len(address) > 160 or not EMAIL_RE.match(address):
        raise ValueError("Please enter a valid email address.")
    return address


def _email_key(order_id: str, address: str) -> str:
    return "rcpt:" + order_id + ":" + hashlib.sha256(address.lower().encode()).hexdigest()[:16]


def queue_email(db: Session, order: Order, address: str, by: str, *, resend: bool = False,
                actor_id: str | None = None) -> tuple[object, bool]:
    """Queues the receipt email. Returns (job, created). Pressing Send twice
    finds the same job; a deliberate resend makes a new one, a few times
    an hour at most."""
    ok, why = eligible(order)
    if not ok:
        raise ValueError(why)
    address = clean_email(address)
    from app.models.jobs import BackgroundJob
    base = _email_key(order.id, address)
    existing = db.scalar(select(BackgroundJob).where(
        BackgroundJob.kind == "receipt_email", BackgroundJob.idempotency_key.like(base + ":%"))
        .order_by(BackgroundJob.created_at.desc()).limit(1))
    if existing is not None and not resend and (existing.status in jobs.OPEN or existing.status == "done"):
        return existing, False
    recent = db.scalar(select(func.count()).select_from(BackgroundJob).where(
        BackgroundJob.kind == "receipt_email", BackgroundJob.ref == order.id,
        BackgroundJob.created_at >= now() - timedelta(hours=1))) or 0
    if recent >= 5:
        raise PermissionError("This receipt has been emailed several times in the last hour. Try again later.")
    snapshot(db, order, by)
    number = (db.scalar(select(func.count()).select_from(BackgroundJob).where(
        BackgroundJob.idempotency_key.like(base + ":%"))) or 0) + 1
    job = jobs.enqueue(db, "receipt_email", {"order_id": order.id, "email": address, "actor_id": actor_id},
                       ref=order.id,
                       priority=20, key=f"{base}:{number}", max_attempts=5, requested_by=by)
    return job, True


def _mask(address: str) -> str:
    name, _, domain = address.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


TEMPORARY = {"network", "rate_limited", "provider_error", "unknown", "smtp", "timeout"}


@jobs.handler("receipt_email")
def _send_receipt(db: Session, job, payload: dict) -> str | None:
    from app.services import email as mail
    from app.models.access import EmailMessage
    order = db.get(Order, payload.get("order_id", ""))
    address = payload.get("email", "")
    if order is None or "@" not in address or "***" in address or not payload.get("actor_id"):
        raise jobs.Permanent("nothing_to_send")
    ok, _why = eligible(order)
    if not ok:
        raise jobs.Permanent("sale_not_eligible")
    view = customer_view(db, order, job.requested_by or "system")
    share, token = new_share(db, order, "email", payload.get("actor_id"), job.requested_by or "system")
    url = public_url(token)
    attachment = (filename(view), pdf(view, url))
    subject = f"Your Green Buffet Receipt — {view['number']}"
    text, html = email_body(view, url)
    from app.api.v1.settings_api import business_settings
    reply_to = (business_settings(db).get("email.reply_to") or business_settings(db).get("business_email") or "").strip()
    try:
        entry = mail.send(db, address, subject, text, "receipt", attachment, html=html,
                          reply_to=reply_to if "@" in reply_to else "", footer="")
    except mail.EmailNotSent:
        db.flush()
        last = db.scalar(select(EmailMessage).where(EmailMessage.purpose == "receipt", EmailMessage.to == address[:160])
                         .order_by(EmailMessage.at.desc()).limit(1))
        category = (last.failure if last else "") or "unknown"
        share.revoked_at = now()
        share.delivery_state = "failed"
        # Keep the failed attempt in the email log for IT, then decide.
        job_db_commit_safe(db)
        if category in TEMPORARY:
            raise jobs.Retry(category)
        raise jobs.Permanent(category)
    share.email_message_id = entry.id
    share.delivery_state = "sent" if entry.delivery in ("accepted", "written", "queued", "") else entry.delivery
    # The address stays in the email log (who it went to); the job keeps a mask.
    job.payload = json.dumps({"order_id": order.id, "email": _mask(address), "actor_id": payload.get("actor_id")})
    return entry.id


def job_db_commit_safe(db: Session) -> None:
    try:
        db.commit()
    except Exception:
        db.rollback()


def email_body(view: dict, url: str) -> tuple[str, str]:
    def k(ngwee) -> str:
        n = int(ngwee or 0)
        return f"K{n // 100:,}.{n % 100:02d}"
    methods = " + ".join(p["label"] for p in view["payments"]) or "—"
    date = view.get("at", "")
    text = (f"Dear Customer,\n\nThank you for choosing {view['business']}.\n\n"
            f"Your payment has been received successfully.\n\n"
            f"Receipt Number: {view['number']}\nDate: {date}\nAmount Paid: {k(view['total_ngwee'])}\n"
            f"Payment Method: {methods}\n\n"
            "Please find your receipt attached. You can also view or download your receipt here:\n"
            f"{url}\n\nWe appreciate your support and look forward to serving you again.\n\n"
            f"Kind regards,\n{view['business']}\n")
    rows = "".join(
        f'<tr><td style="padding:4px 0;color:#52645a">{escape(a)}</td>'
        f'<td style="padding:4px 0;text-align:right;font-weight:bold">{escape(b)}</td></tr>'
        for a, b in (("Receipt number", view["number"]), ("Date", date), ("Amount paid", k(view["total_ngwee"])),
                     ("Payment method", methods)))
    href = escape(url, quote=True)
    contact = " · ".join(escape(x) for x in (view.get("address"), view.get("phone")) if x)
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;background:#f4f4f1;font-family:Arial,Helvetica,sans-serif;color:#1d2620">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:24px 12px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;'
        'border-radius:12px;border:1px solid #e2e2dc">'
        '<tr><td style="padding:24px 24px 8px;text-align:center">'
        f'<div style="font-size:22px;font-weight:bold;color:#14532d;letter-spacing:.5px">{escape(view["business"]).upper()}</div>'
        f'<div style="font-size:12px;color:#52645a;margin-top:4px">{contact}</div></td></tr>'
        '<tr><td style="padding:16px 24px;font-size:15px;line-height:1.6">'
        f'<p style="margin:0 0 12px">Dear Customer,</p><p style="margin:0 0 12px">Thank you for choosing {escape(view["business"])}. '
        'Your payment has been received successfully.</p>'
        f'<table role="presentation" width="100%" style="font-size:14px;border-top:1px solid #eee;border-bottom:1px solid #eee;margin:8px 0 16px">{rows}</table>'
        '<p style="margin:0 0 16px">Your receipt is attached. You can also view or download it here:</p>'
        f'<p style="margin:0 0 20px;text-align:center"><a href="{href}" style="display:inline-block;background:#14532d;color:#ffffff;'
        'padding:13px 26px;border-radius:8px;font-weight:bold;text-decoration:none">View receipt</a></p>'
        '<p style="margin:0">We appreciate your support and look forward to serving you again.</p>'
        f'<p style="margin:16px 0 0">Kind regards,<br>{escape(view["business"])}</p></td></tr>'
        '</table></td></tr></table></body></html>')
    return text, html
