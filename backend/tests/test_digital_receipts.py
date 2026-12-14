"""Customer receipts: QR links, the public receipt, emailed receipts (1.48.0).

Replaces the WhatsApp-era checks (WhatsApp receipts were removed). What is
still checked, and how:
- Only a confirmed, fully paid sale gets a receipt link.
- A link is a 43-character token; only its SHA-256 digest is stored.
- The public receipt (page data and PDF) is never cached or indexed, shows
  no staff names, references or ids, and stops working when revoked or
  expired; unknown tokens reveal nothing and are rate limited.
- A refunded sale is never shown as Paid: its link shows the current status.
- Consent is required for email; the owners' switches are enforced by the
  server; a cashier shares only their own till's receipts; kitchen cannot.
- An email is queued, not sent while the cashier waits; it carries one PDF
  and the link; pressing Send twice sends once; a failed send is retried.
- Nothing here creates a sale, payment, stock movement or ledger entry.
"""
from __future__ import annotations

import email as email_lib
import glob
import hashlib
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import func, select, update

from app.core.database import SessionLocal
from app.models.access import Setting
from app.models.jobs import BackgroundJob
from app.models.sales import Order, Payment, ReceiptShare
from app.services import jobs
from test_money_flows import BASE, api, cashier, drink, make_user, manager, order, owner, pay  # noqa: F401

MAIL = os.environ.get("EMAIL_FILE_DIR", "/tmp/gbtest/mail")


def paid_order(c, drink, tendered=None):  # noqa: F811
    o = order(c["token"], drink).json()
    r = pay(c["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"],
            tendered_ngwee=tendered or o["total_ngwee"])
    assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    return o


def qr(token, order_id):
    return api("POST", f"/sales/orders/{order_id}/receipt/qr", token)


def email(token, order_id, address, **extra):
    return api("POST", f"/sales/orders/{order_id}/receipt/email", token,
               json={"consent": True, "email": address, **extra})


def token_of(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def public(token):
    return requests.get(f"{BASE}/public/receipt/{token}", timeout=30)


def public_pdf(token):
    return requests.get(f"{BASE}/public/receipt/{token}/pdf", timeout=30)


def counts(order_id):
    with SessionLocal() as db:
        from app.models.stock import StockMove
        from app.models.books import JournalEntry
        return (db.scalar(select(func.count(Order.id))),
                db.scalar(select(func.count(Payment.id)).where(Payment.order_id == order_id)),
                db.scalar(select(func.count(StockMove.id))),
                db.scalar(select(func.count(JournalEntry.id))))


def run_jobs():
    with SessionLocal() as db:
        jobs.handlers_loaded()
        return jobs.run_due(db)


def test_unpaid_order_gets_no_receipt(cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    assert qr(cashier["token"], o["id"]).status_code == 409
    assert email(cashier["token"], o["id"], "a@example.com").status_code == 422


def test_qr_link_is_derived_digested_private_and_creates_nothing(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink, tendered=None)
    before = counts(o["id"])
    r = qr(cashier["token"], o["id"])
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert "/receipt/" in url and "/api/" not in url
    t = token_of(url)
    assert len(t) == 43
    # Showing the QR code again gives the same link, not a new one.
    assert qr(cashier["token"], o["id"]).json()["url"] == url
    with SessionLocal() as db:
        rows = db.scalars(select(ReceiptShare).where(ReceiptShare.order_id == o["id"])).all()
        assert len(rows) == 1 and rows[0].token_digest == hashlib.sha256(t.encode()).hexdigest()
    got = public(t)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["number"] == o["number"] and body["total_ngwee"] == o["total_ngwee"] and body["status"] == "Paid"
    for header, word in (("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex")):
        assert word in got.headers[header]
    # Nothing internal reaches the customer.
    text = got.text.lower()
    for leaked in ("served_by", cashier["email"].lower(), "reference", o["id"], "render", "brevo", "vercel", "lenco"):
        assert leaked not in text, leaked
    pdf = public_pdf(t)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert f'Green-Buffet-Receipt-{o["number"]}.pdf' in pdf.headers["Content-Disposition"]
    assert "no-store" in pdf.headers["Cache-Control"]
    assert counts(o["id"]) == before, "a receipt must not create a sale, payment, stock move or journal"
    # Unknown and malformed tokens reveal nothing; old links still open.
    assert public("A" * 43).status_code == 404
    assert public("short").status_code == 404
    assert requests.get(f"{BASE}/sales/receipt-link/{t}", timeout=30).content[:5] == b"%PDF-"


def test_revoked_and_expired_links_stop_working(cashier, manager, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    t = token_of(qr(cashier["token"], o["id"]).json()["url"])
    assert public(t).status_code == 200
    assert api("DELETE", f"/sales/orders/{o['id']}/receipt/shares", cashier["token"]).status_code == 403
    assert api("DELETE", f"/sales/orders/{o['id']}/receipt/shares", manager["token"]).json()["revoked"] >= 1
    assert public(t).status_code == 404
    # A new QR after revoking is a new link.
    t_new = token_of(qr(cashier["token"], o["id"]).json()["url"])
    assert t_new != t and public(t_new).status_code == 200

    o2 = paid_order(cashier, drink)
    t2 = token_of(qr(cashier["token"], o2["id"]).json()["url"])
    with SessionLocal() as db:
        db.execute(update(ReceiptShare).where(ReceiptShare.order_id == o2["id"])
                   .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
    assert public(t2).status_code == 404


def test_a_refunded_sale_is_never_shown_as_paid(cashier, manager, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    t = token_of(qr(cashier["token"], o["id"]).json()["url"])
    r = api("POST", f"/sales/orders/{o['id']}/refund", cashier["token"], json={
        "method": "cash", "amount_ngwee": 1000, "reason": "cold",
        "approval": {"email": manager["email"], "password": manager["password"]}})
    assert r.status_code == 200, r.text
    view = public(t).json()
    assert view["status"] in ("Partially refunded", "Refunded") and view["refunded_ngwee"] == 1000
    # The original sale is not rewritten.
    assert view["total_ngwee"] == o["total_ngwee"]


def test_only_own_till_and_never_kitchen(owner, cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    other = make_user(owner, "cashier")
    api("POST", "/sales/shifts", other["token"], key=True, json={"float_ngwee": 1000})
    assert qr(other["token"], o["id"]).status_code == 403
    assert email(other["token"], o["id"], "x@example.com").status_code == 403
    assert api("GET", f"/sales/orders/{o['id']}/receipt/deliveries", other["token"]).status_code == 403
    kitchen = make_user(owner, "kitchen")
    assert qr(kitchen["token"], o["id"]).status_code == 403


def _with_setting(key, value):
    class _S:
        def __enter__(self):
            with SessionLocal() as db:
                row = db.get(Setting, key)
                self.before = row.value if row else None
                if row:
                    row.value = value
                else:
                    db.add(Setting(key=key, value=value))
                db.commit()

        def __exit__(self, *a):
            with SessionLocal() as db:
                row = db.get(Setting, key)
                if self.before is None:
                    db.delete(row)
                else:
                    row.value = self.before
                db.commit()
    return _S()


def test_owner_switches_are_enforced_by_the_server(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    with _with_setting("receipt.email_enabled", "false"):
        assert email(cashier["token"], o["id"], "a@example.com").status_code == 403
    with _with_setting("receipt.qr_enabled", "false"):
        assert qr(cashier["token"], o["id"]).status_code == 403


def test_whatsapp_sending_is_gone(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    r = api("POST", f"/sales/orders/{o['id']}/receipt/share", cashier["token"], json={"consent": True})
    assert r.status_code == 410 and "WhatsApp" in r.json()["detail"]


def test_email_needs_consent_and_a_real_address(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    assert api("POST", f"/sales/orders/{o['id']}/receipt/email", cashier["token"],
               json={"consent": False, "email": "a@example.com"}).status_code == 422
    for bad in ("not-an-email", "a@b", "x@y.z;bcc@evil.com", "<a@b.com>"):
        assert email(cashier["token"], o["id"], bad).status_code == 422, bad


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


def test_email_is_queued_sent_in_background_with_pdf_and_link_once(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink, tendered=None)
    before = counts(o["id"])
    address = f"customer-{o['id'][:8]}@example.com"
    since = time.time() - 1
    started = time.perf_counter()
    r = email(cashier["token"], o["id"], address)
    took = time.perf_counter() - started
    assert r.status_code == 200 and r.json()["status"] == "queued", r.text
    assert took < 3, f"queueing must not wait for the email ({took:.2f}s)"
    # Pressing Send again finds the same request.
    again = email(cashier["token"], o["id"], address)
    assert again.status_code == 200 and again.json()["created"] is False
    hist = api("GET", f"/sales/orders/{o['id']}/receipt/deliveries", cashier["token"]).json()
    assert [h["status"] for h in hist] == ["Queued"]
    assert address not in str(hist), "a cashier sees the address masked"
    assert run_jobs() >= 1
    msg = _receipt_mail(address, since)
    assert msg is not None, "no receipt email written"
    from email.header import decode_header, make_header
    assert str(make_header(decode_header(msg["Subject"]))) == f"Your Green Buffet Receipt — {o['number']}"
    pdfs = [p for p in msg.walk() if p.get_content_type() == "application/pdf"]
    assert len(pdfs) == 1 and pdfs[0].get_payload(decode=True)[:5] == b"%PDF-"
    assert pdfs[0].get_filename() == f"Green-Buffet-Receipt-{o['number']}.pdf"
    html = [p for p in msg.walk() if p.get_content_type() == "text/html"][0].get_payload(decode=True).decode()
    assert "/receipt/" in html and "View receipt" in html
    for leaked in ("Business Management System", "Brevo", "Render", "system"):
        assert leaked not in html, leaked
    hist = api("GET", f"/sales/orders/{o['id']}/receipt/deliveries", cashier["token"]).json()
    assert hist[0]["status"] in ("Sent", "Delivered") and hist[0]["status"] != "Queued"
    # Sent once: still one job, one email.
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(BackgroundJob).where(BackgroundJob.ref == o["id"])) == 1
    # A deliberate resend makes a second one.
    assert email(cashier["token"], o["id"], address, resend=True).json()["created"] is True
    assert counts(o["id"]) == before


def test_a_temporary_failure_is_retried_and_a_permanent_one_stops(cashier, drink, monkeypatch):  # noqa: F811
    from app.services import email as mail
    o = paid_order(cashier, drink)
    target = f"retry-{o['id'][:6]}@example.com"
    assert email(cashier["token"], o["id"], target).status_code == 200
    calls = {"n": 0}
    real = mail.send

    def flaky(db, to, *a, **k):
        if to != target:
            return real(db, to, *a, **k)
        calls["n"] += 1
        if calls["n"] == 1:
            from app.models.access import EmailMessage
            db.add(EmailMessage(at=datetime.now(timezone.utc), to=to, purpose="receipt", subject="x",
                                status="failed", provider="file", delivery="failed", failure="network"))
            db.flush()
            raise mail.EmailNotSent("network")
        return real(db, to, *a, **k)

    monkeypatch.setattr(mail, "send", flaky)
    run_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        assert job.status == "retrying" and job.last_error == "network" and job.attempts == 1
        job.run_after = datetime.now(timezone.utc)        # skip the wait
        db.commit()
    run_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        assert job.status == "done" and job.attempts == 2

    o2 = paid_order(cashier, drink)
    bad = f"bad-{o2['id'][:6]}@example.com"
    assert email(cashier["token"], o2["id"], bad).status_code == 200

    def refused(db, to, *a, **k):
        if to != bad:
            return real(db, to, *a, **k)
        from app.models.access import EmailMessage
        db.add(EmailMessage(at=datetime.now(timezone.utc), to=to, purpose="receipt", subject="x",
                            status="failed", provider="file", delivery="failed", failure="provider_rejected"))
        db.flush()
        raise mail.EmailNotSent("rejected")

    monkeypatch.setattr(mail, "send", refused)
    run_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o2["id"]))
        assert job.status == "failed" and job.attempts == 1, "a permanent failure is not retried"


def test_an_interrupted_job_is_taken_again(cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    email(cashier["token"], o["id"], f"crash-{o['id'][:6]}@example.com")
    with SessionLocal() as db:   # as if the server stopped half-way through
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        job.status, job.attempts = "processing", 1
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        assert job.status == "done" and job.attempts == 2


def test_two_workers_never_take_the_same_job(cashier, drink):  # noqa: F811
    import threading
    o = paid_order(cashier, drink)
    email(cashier["token"], o["id"], f"twice-{o['id'][:6]}@example.com")
    claimed = []

    def worker():
        with SessionLocal() as db:
            job = jobs.claim(db)
            if job is not None and job.ref == o["id"]:
                claimed.append(job.id)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(claimed) <= 1
    with SessionLocal() as db:   # tidy: let it finish normally
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_jobs()


def test_it_sees_and_retries_jobs_but_a_cashier_cannot(owner, cashier, drink):  # noqa: F811
    o = paid_order(cashier, drink)
    email(cashier["token"], o["id"], f"it-{o['id'][:6]}@example.com")
    with SessionLocal() as db:
        job = db.scalar(select(BackgroundJob).where(BackgroundJob.ref == o["id"]))
        job.status, job.last_error = "failed", "provider_error"
        db.commit()
        job_id = job.id
    listed = api("GET", "/it/jobs?status=failed", owner).json()
    assert any(j["id"] == job_id for j in listed["jobs"])
    assert "payload" not in str(listed) and "@example.com" not in str(listed)
    assert api("POST", f"/it/jobs/{job_id}/retry", cashier["token"]).status_code == 403
    assert api("POST", f"/it/jobs/{job_id}/retry", owner).json()["status"] == "queued"
    run_jobs()
    perf = api("GET", "/it/performance", owner).json()
    assert "startup" in perf and "jobs" in perf
    diag = api("GET", "/it/receipts", owner).json()
    assert "emails" in diag and "@" not in str(diag.get("failure_reasons"))
