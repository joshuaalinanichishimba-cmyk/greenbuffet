"""Email delivery evidence (1.36.0).

What these prove:
- a code never appears in an email's subject, so it is never in Brevo's logs;
- "accepted" (Brevo said yes) and "delivered" (Brevo's own event) are kept
  apart, and delivery is never claimed without an event;
- a failure is recorded with a category, a correlation id and the number of
  attempts, and a network failure is tried once more;
- sandbox redirection only touches made-up addresses, never a real person's;
- the IT summary and the limited test email.

The Brevo calls are replaced by stand-ins: nothing leaves the machine.
Test database only.
"""
from __future__ import annotations

import uuid

import httpx
import pytest
import requests
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.access import EmailMessage
from app.services import email as mail

from testenv import BASE, OWNER  # noqa: E402


class FakeResponse:
    def __init__(self, status_code: int, body: dict | str):
        self.status_code = status_code
        self._body = body
        self.text = body if isinstance(body, str) else str(body)

    def json(self):
        if isinstance(self._body, dict):
            return self._body
        raise ValueError("not json")


@pytest.fixture
def brevo(monkeypatch):
    """Email set to Brevo with a dummy key; returns the list of posted payloads."""
    monkeypatch.setattr(settings, "EMAIL_MODE", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "x" * 40)
    monkeypatch.setattr(settings, "EMAIL_FROM", "noreply@thegreenbuffet.com")
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", False)
    monkeypatch.setattr(mail.time, "sleep", lambda _s: None)
    sent: list[dict] = []
    return sent


def _send(db, to="person@realmail.zm", purpose="sign_in", subject="Your sign-in code"):
    mail.send(db, to, subject, "Hello,\n\nYour code is: 123456", purpose)
    return db.query(EmailMessage).order_by(EmailMessage.at.desc()).first()


def test_accepted_is_not_delivered_and_the_message_id_is_kept(brevo, monkeypatch):
    def post(url, **kw):
        brevo.append(kw["json"])
        return FakeResponse(201, {"messageId": "<abc123@smtp-relay.brevo.com>"})
    monkeypatch.setattr(httpx, "post", post)
    with SessionLocal() as db:
        entry = _send(db)
        assert entry.status == "sent" and entry.delivery == "accepted"
        assert entry.message_id == "<abc123@smtp-relay.brevo.com>"
        assert entry.attempts == 1 and len(entry.correlation_id) == 12
        assert brevo[0]["headers"]["X-Correlation-ID"] == entry.correlation_id
        db.rollback()


def test_the_code_is_never_in_the_subject_or_the_log(brevo, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, **kw: brevo.append(kw["json"]) or FakeResponse(201, {"messageId": "m1"}))
    with SessionLocal() as db:
        from app.models.access import User
        from sqlalchemy import select
        user = db.scalar(select(User).where(User.email == OWNER["email"]))
        mail.send_code(db, user, "sign_in", "person@realmail.zm", "654321")
        assert "654321" not in brevo[-1]["subject"]
        assert "654321" in brevo[-1]["textContent"]       # the person still gets it
        entry = db.query(EmailMessage).order_by(EmailMessage.at.desc()).first()
        assert "654321" not in entry.subject + entry.error
        db.rollback()


def test_delivery_is_only_claimed_from_brevo_events(brevo, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, **kw: FakeResponse(201, {"messageId": "m2"}))
    with SessionLocal() as db:
        entry = _send(db)
        monkeypatch.setattr(httpx, "get", lambda url, **kw: FakeResponse(200, {"events": [{"event": "requests"}]}))
        mail.check_delivery(db, entry, force=True)
        assert entry.delivery == "accepted"                # still only accepted
        monkeypatch.setattr(httpx, "get", lambda url, **kw: FakeResponse(
            200, {"events": [{"event": "requests"}, {"event": "delivered"}]}))
        mail.check_delivery(db, entry, force=True)
        assert entry.delivery == "delivered"
        db.rollback()


def test_a_bounce_beats_a_request_and_is_categorised(brevo, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, **kw: FakeResponse(201, {"messageId": "m3"}))
    monkeypatch.setattr(httpx, "get", lambda url, **kw: FakeResponse(
        200, {"events": [{"event": "requests"}, {"event": "hardBounces"}]}))
    with SessionLocal() as db:
        entry = _send(db)
        mail.check_delivery(db, entry, force=True)
        assert entry.delivery == "bounced" and entry.failure == "bounced"
        db.rollback()


@pytest.mark.parametrize("code,body,category", [
    (401, '{"code":"unauthorized","message":"Key not found"}', "provider_auth"),
    (400, '{"code":"invalid_parameter","message":"sender is not valid"}', "sender_not_valid"),
    (429, "slow down", "rate_limited"),
    (400, '{"message":"bad"}', "provider_rejected"),
])
def test_a_refusal_is_recorded_with_its_category(brevo, monkeypatch, code, body, category):
    monkeypatch.setattr(httpx, "post", lambda url, **kw: FakeResponse(code, body))
    with SessionLocal() as db:
        with pytest.raises(mail.EmailNotSent):
            _send(db)
        entry = db.query(EmailMessage).order_by(EmailMessage.at.desc()).first()
        assert entry.status == "failed" and entry.delivery == "failed" and entry.failure == category
        assert "x" * 40 not in entry.error                 # the key never reaches the log
        db.rollback()


def test_a_network_failure_is_tried_once_more(brevo, monkeypatch):
    calls = []

    def post(url, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("down")
        return FakeResponse(201, {"messageId": "m4"})
    monkeypatch.setattr(httpx, "post", post)
    with SessionLocal() as db:
        entry = _send(db)
        assert len(calls) == 2 and entry.attempts == 2 and entry.delivery == "accepted"
        db.rollback()


def test_two_network_failures_are_reported_as_network(brevo, monkeypatch):
    def post(url, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(httpx, "post", post)
    with SessionLocal() as db:
        with pytest.raises(mail.EmailNotSent):
            _send(db)
        entry = db.query(EmailMessage).order_by(EmailMessage.at.desc()).first()
        assert entry.failure == "network" and entry.attempts == 2
        db.rollback()


def test_sandbox_redirect_only_touches_made_up_addresses(brevo, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", True)
    monkeypatch.setattr(settings, "EMAIL_TEST_RECIPIENT", "tester@realmail.zm")
    monkeypatch.setattr(httpx, "post", lambda url, **kw: brevo.append(kw["json"]) or FakeResponse(201, {"messageId": "m5"}))
    with SessionLocal() as db:
        fake = _send(db, to="cashier@greenbuffet.zm")
        assert brevo[-1]["to"] == [{"email": "tester@realmail.zm"}] and fake.redirected
        assert brevo[-1]["subject"].startswith("[SANDBOX TEST for cashier@greenbuffet.zm]")
        real = _send(db, to="someone.real@gmail.com")
        assert brevo[-1]["to"] == [{"email": "someone.real@gmail.com"}] and not real.redirected
        db.rollback()


def test_sandbox_redirect_is_never_on_in_production(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", True)
    monkeypatch.setattr(settings, "EMAIL_TEST_RECIPIENT", "tester@realmail.zm")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert settings.email_test_recipient == ""


def test_the_it_summary_separates_accepted_from_delivered():
    r = requests.post(BASE + "/auth/login", json=OWNER, timeout=20)
    token = r.json()["token"]
    body = requests.get(BASE + "/it/email", headers={"Authorization": f"Bearer {token}"}, timeout=20).json()
    assert {"sent_7d", "delivered_7d", "awaiting_7d", "failed_7d", "reset_failures"} <= set(body["summary"])
    for m in body["messages"][:20]:
        assert m["delivery"] in ("queued", "accepted", "delivered", "bounced", "blocked", "spam", "deferred",
                                 "failed", "invalid", "skipped", "written")
        assert "@" not in m["message_id"] or m["message_id"].endswith("…")


def test_it_test_email_is_limited_to_three_in_ten_minutes():
    from datetime import datetime, timezone
    from sqlalchemy import update
    from app.models.access import User
    with SessionLocal() as db:
        before = db.scalar(select(User.email_verified_at).where(User.email == OWNER["email"]))
        db.execute(update(User).where(User.email == OWNER["email"]).values(
            email_verified_at=before or datetime.now(timezone.utc)))
        db.commit()
    try:
        r = requests.post(BASE + "/auth/login", json=OWNER, timeout=20)
        token = r.json()["token"]
        codes = [requests.post(BASE + "/it/email/test", headers={"Authorization": f"Bearer {token}"},
                               timeout=20).status_code for _ in range(5)]
        assert codes[-1] == 429 and codes[:3].count(429) == 0, codes
    finally:
        with SessionLocal() as db:
            db.execute(update(User).where(User.email == OWNER["email"]).values(email_verified_at=before))
            db.commit()


def test_provider_check_sends_nothing_and_never_returns_the_key(brevo, monkeypatch):
    seen = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: seen.append("post"))

    def get(url, **kw):
        seen.append(url)
        if url.endswith("/account"):
            return FakeResponse(200, {"email": "x"})
        return FakeResponse(200, {"senders": [{"email": "noreply@thegreenbuffet.com", "active": True}]})
    monkeypatch.setattr(httpx, "get", get)
    out = mail.provider_check()
    assert out["key_valid"] and out["sender_known"] and "post" not in seen
    assert "x" * 40 not in str(out)


def test_an_unconfigured_server_records_a_skipped_message(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_MODE", "off")
    with SessionLocal() as db:
        with pytest.raises(mail.EmailNotSent):
            mail.send(db, f"{uuid.uuid4().hex[:6]}@realmail.zm", "Hello", "Hi", "alert")
        entry = db.query(EmailMessage).order_by(EmailMessage.at.desc()).first()
        assert entry.delivery == "skipped" and entry.failure == "not_configured"
        db.rollback()
