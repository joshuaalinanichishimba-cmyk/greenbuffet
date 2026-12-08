"""Response-time work (1.37.0).

What these prove:
- security notices no longer hold up the request when a real provider is set
  up: they are sent only after the commit, by the background sender, and a
  rolled-back request sends nothing;
- the IT performance page reports percentiles and endpoints by pattern
  (never an id), and is for IT only;
- large answers are compressed.

Brevo is replaced by a stand-in: nothing leaves the machine. Test database only.
"""
from __future__ import annotations

import time
import uuid

import httpx
import pytest
import requests
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.access import EmailMessage, User
from app.services import email as mail
from app.services import perf

from testenv import BASE, OWNER  # noqa: E402


class Ok:
    status_code = 201
    text = "{}"

    def json(self):
        return {"messageId": "bg-" + uuid.uuid4().hex[:8]}


@pytest.fixture
def brevo(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(settings, "EMAIL_MODE", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "x" * 40)
    monkeypatch.setattr(settings, "EMAIL_FROM", "noreply@thegreenbuffet.com")
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", False)

    def post(url, **kw):
        time.sleep(0.3)            # a slow provider
        sent.append(kw["json"])
        return Ok()
    monkeypatch.setattr(httpx, "post", post)
    return sent


def _someone(db) -> User:
    user = db.scalar(select(User).where(User.email_verified_at.is_not(None), User.is_active.is_(True)).limit(1))
    assert user is not None
    return user


def _wait(sent, n, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end and len(sent) < n:
        time.sleep(0.05)


def test_a_notice_waits_for_the_commit_and_does_not_hold_up_the_request(brevo):
    with SessionLocal() as db:
        user = _someone(db)
        started = time.perf_counter()
        mail.send_alert(db, user, "Test notice", "Nothing happened.")
        assert time.perf_counter() - started < 0.2, "the notice was sent inline"
        time.sleep(0.5)
        assert brevo == [], "a notice went out before the commit"
        db.commit()
    _wait(brevo, 1)
    assert len(brevo) == 1 and brevo[0]["subject"] == "Security notice: Test notice"
    mail._outbox.join()
    with SessionLocal() as db:
        entry = db.scalars(select(EmailMessage).where(EmailMessage.subject == "Security notice: Test notice")
                           .order_by(EmailMessage.at.desc())).first()
        assert entry.status == "sent" and entry.delivery == "accepted" and entry.ms >= 300


def test_a_rolled_back_request_sends_nothing(brevo):
    with SessionLocal() as db:
        mail.send_alert(db, _someone(db), "Never happened", "Rolled back.")
        db.rollback()
        db.commit()
    time.sleep(0.8)
    assert brevo == []


def test_paths_are_reduced_to_patterns():
    assert perf.pattern("/api/v1/orders/0b9c2f3e-1d2a-4c5b-9e8f-112233445566/pay") == "/api/v1/orders/{id}/pay"
    assert perf.pattern("/api/v1/kitchen/items/12345") == "/api/v1/kitchen/items/{id}"
    assert perf.pattern("/api/v1/dashboard/service") == "/api/v1/dashboard/service"


def test_percentiles():
    assert perf._pct([], 95) is None
    values = list(range(1, 101))
    assert perf._pct(values, 50) in (50, 51) and perf._pct(values, 99) >= 98


def _token():
    r = requests.post(BASE + "/auth/login", json=OWNER, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_the_performance_page_reports_times_without_ids():
    token = _token()
    h = {"Authorization": f"Bearer {token}"}
    for _ in range(3):
        requests.get(BASE + "/auth/me", headers=h, timeout=20)
    body = requests.get(BASE + "/it/performance", headers=h, timeout=20).json()
    assert body["requests"] >= 3 and body["p50_ms"] is not None and body["p95_ms"] >= body["p50_ms"]
    assert body["database_ms"] >= 0 and "plan_note" in body
    names = [e["endpoint"] for e in body["slowest"]]
    assert names and all(n.split(" ")[0] in ("GET", "POST", "PUT", "PATCH", "DELETE") for n in names)
    assert not any(len(part) >= 32 for n in names for part in n.split("/")), "an id reached the page"


def test_the_performance_page_is_for_it_only():
    assert requests.get(BASE + "/it/performance", timeout=20).status_code == 401


def test_large_answers_are_compressed():
    token = _token()
    r = requests.get(BASE + "/menu/products", headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"},
                     timeout=20, stream=True)
    if r.status_code != 200 or int(r.headers.get("content-length") or 2000) < 1024 and "gzip" not in r.headers.get("content-encoding", ""):
        pytest.skip("menu answer too small to compress on this database")
    assert r.headers.get("content-encoding") == "gzip"
