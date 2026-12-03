"""TWO_STEP_PAUSED on the hosted test system: while emailed codes cannot be
delivered, the password alone signs in, and nobody is told to set up two-step
sign-in. Each person's set-up is kept for when the pause ends.

Runs the sign-in route in-process with the setting switched on, against the
isolated test database (the test server itself keeps two-step on)."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.main import app
from app.models.access import User
from test_money_flows import OWNER, api, make_user


def _with_email_codes(email):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        u.two_step_method = "email"
        u.email_verified_at = u.email_verified_at or datetime.now(timezone.utc)
        db.commit()


def test_the_password_alone_signs_in_while_paused_and_the_code_returns_after(monkeypatch):
    owner = api("POST", "/auth/login", json=OWNER).json()["token"]
    person = make_user(owner, "manager")
    _with_email_codes(person["email"])
    body = {"email": person["email"], "password": person["password"]}
    client = TestClient(app)

    monkeypatch.setattr(settings, "TWO_STEP_PAUSED", True)
    r = client.post("/api/v1/auth/login", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["token"] and not r.json().get("needs_code")
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['token']}"})
    assert me.status_code == 200
    wrong = client.post("/api/v1/auth/login", json={**body, "password": "not-the-password-1"})
    assert wrong.status_code == 401

    monkeypatch.setattr(settings, "TWO_STEP_PAUSED", False)
    again = client.post("/api/v1/auth/login", json=body)
    assert again.status_code == 200 and again.json().get("needs_code") and not again.json()["token"]
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == person["email"])).two_step_method == "email"
