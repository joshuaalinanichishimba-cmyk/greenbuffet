"""1.48.0 performance changes that can be checked automatically.

- /health/live answers without the database; /health/ready reports the
  database round trip and is 503 until start-up has finished.
- The start-up check for the shared test password no longer re-checks every
  account at every wake-up (about 1 s each on the hosted server): a password
  already checked is skipped until it changes, and a changed one is checked
  again, so the protection is unchanged.
- The stand-in password hash is made on first use, and an unknown account
  is still refused like a wrong password.
"""
from __future__ import annotations

import time

import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.access import Setting, User
from testenv import BASE


def test_live_and_ready_health_checks():
    started = time.perf_counter()
    live = requests.get(f"{BASE}/health/live", timeout=10)
    assert live.status_code == 200 and live.json() == {"status": "live"}
    assert time.perf_counter() - started < 2
    ready = requests.get(f"{BASE}/health/ready", timeout=10)
    assert ready.status_code == 200 and ready.json()["status"] == "ready"
    assert isinstance(ready.json()["database_ms"], (int, float))
    # Nothing about the configuration is given out.
    for word in ("postgres", "password", "secret", "DATABASE"):
        assert word not in ready.text


def test_starting_server_says_so_but_live_still_answers():
    from fastapi.testclient import TestClient
    from app.core import readiness
    from app.main import app
    readiness.starting()
    try:
        client = TestClient(app)
        assert client.get("/api/v1/health/live").status_code == 200
        r = client.get("/api/v1/health/ready")
        assert r.status_code == 503 and r.json()["status"] == "starting"
        assert client.get("/api/v1/menu/products").status_code == 503
    finally:
        readiness.ready()


def test_shared_password_check_skips_unchanged_passwords_and_rechecks_changed_ones(monkeypatch):
    from app import rotate_shared_password as rsp
    with SessionLocal() as db:
        ids = [u.id for u in db.scalars(select(User).where(User.is_active.is_(True)).limit(5)).all()]
        memo = db.get(Setting, "startup.shared_password_clear")
        if memo:
            db.delete(memo)
            db.commit()
    calls = {"n": 0}
    real = rsp.verify_password

    def counting(*a):
        calls["n"] += 1
        return real(*a)

    monkeypatch.setattr(rsp, "verify_password", counting)
    monkeypatch.setattr(rsp.settings, "ENVIRONMENT", "staging")
    rsp.rotate(ids)                      # first start: checks everyone
    first = calls["n"]
    assert first == len(ids)
    calls["n"] = 0
    rsp.rotate(ids)                      # next start: nothing changed, nothing re-checked
    assert calls["n"] == 0
    # A password that changes is checked again at the next start.
    with SessionLocal() as db:
        u = db.get(User, ids[0])
        before = u.password_hash
        u.password_hash = hash_password("Changed-" + str(time.time()))
        db.commit()
    try:
        calls["n"] = 0
        rsp.rotate(ids)
        assert calls["n"] == 1
    finally:
        with SessionLocal() as db:
            db.get(User, ids[0]).password_hash = before
            db.commit()


def test_unknown_account_is_still_refused_like_a_wrong_password():
    r = requests.post(f"{BASE}/auth/login", json={"email": f"nobody-{time.time()}@test.zm", "password": "Wrong-123456"},
                      timeout=30)
    assert r.status_code == 401
