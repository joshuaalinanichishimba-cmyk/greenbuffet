"""Connectivity and owner access (1.41.0).

- While the server is still starting (or start-up failed), every API call
  gets a clear 503 with server_state, health says why, and nothing signs in.
- An owner is invited by email: a single-use link to their own address; the
  inviting owner never sees a password; the link confirms the address and
  turns on email sign-in codes; the other owners are told; nobody else can
  invite an owner; the link cannot be reused; resending kills the old link.
- Owners never get a cashier PIN.

The gate is tested in-process (no network); the invitation against the
isolated test server and database, reading the email it writes to a folder.
"""
from __future__ import annotations

import email
import glob
import os
import re
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import unquote

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import readiness
from app.core.database import SessionLocal
from app.models.access import AuditLog, User

from testenv import BASE, OWNER  # noqa: E402

MAIL = os.environ.get("EMAIL_FILE_DIR", "/tmp/gbtest/mail")


def api(method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.request(method, BASE + path, headers=headers, timeout=60, **kw)


@pytest.fixture(scope="module")
def owner():
    """The seed owner, signed in, with email two-step marked on for these
    tests (owner actions require it) and put back afterwards."""
    r = api("POST", "/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == OWNER["email"]))
        before = (u.two_step_method, u.email_verified_at)
        u.two_step_method = "email"
        u.email_verified_at = u.email_verified_at or datetime.now(timezone.utc)
        db.commit()
    yield token
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == OWNER["email"]))
        u.two_step_method, u.email_verified_at = before
        db.commit()


# ---- the start-up gate -----------------------------------------------------------------

@pytest.fixture()
def client():
    from app.main import app
    yield TestClient(app)
    readiness.ready()


def test_starting_server_answers_clearly_instead_of_timing_out(client):
    readiness.starting()
    r = client.post("/api/v1/auth/login", json={"email": "x@y.zm", "password": "whatever-123"})
    assert r.status_code == 503
    assert r.json()["server_state"] == "starting"
    assert r.headers.get("Retry-After") == "5"
    h = client.get("/api/v1/health")
    assert h.status_code == 503 and h.json()["status"] == "starting"


def test_failed_start_up_says_unavailable_and_never_signs_in(client):
    readiness.failed("migration stopped")
    r = client.post("/api/v1/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    assert r.status_code == 503 and r.json()["server_state"] == "failed"
    assert "token" not in r.json()
    # The reason for IT stays in the server log, not in what the public sees.
    h = client.get("/api/v1/health").json()
    assert h["status"] == "failed" and "migration" not in str(h)


def test_ready_server_answers_normally(client):
    readiness.ready()
    h = client.get("/api/v1/health")
    assert h.status_code == 200, h.text


# ---- owner invitation ------------------------------------------------------------------

def _latest_invite(address: str, since: float) -> tuple[str, str]:
    for _ in range(40):
        for path in sorted(glob.glob(os.path.join(MAIL, "*.eml")), reverse=True):
            if os.path.getmtime(path) < since:
                continue
            msg = email.message_from_bytes(open(path, "rb").read())
            if address not in (msg["To"] or "") and address not in str(msg):
                continue
            text = next(p.get_payload(decode=True).decode() for p in msg.walk()
                        if p.get_content_type() == "text/plain")
            m = re.search(r"/activate#account=([^&\s]+)&code=([A-Z0-9-]+)", text)
            if m:
                return unquote(m.group(1)), m.group(2)
        time.sleep(0.25)
    raise AssertionError("no invitation email written")


def activate_invited_owner(email_address: str, since: float) -> dict:
    """For other tests (1.41.0): an owner just invited to email_address
    takes the emailed link and chooses a password. Returns password and token."""
    _, code = _latest_invite(email_address, since)
    password = "Kp-" + uuid.uuid4().hex[:12]
    r = api("POST", "/auth/activate", json={"account": email_address, "code": code, "new_password": password})
    assert r.status_code == 200, r.text
    return {"password": password, "token": r.json()["token"]}


def _invite(owner, address):
    since = time.time() - 1
    r = api("POST", "/admin/users", owner, json={"name": "Second Owner Test", "email": address, "role_id": "owner"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["temporary_password"] is None and body["access_code"] is None
    return body, since


def test_owner_invitation_end_to_end(owner):
    address = f"owner{uuid.uuid4().hex[:8]}@test.zm"
    created, since = _invite(owner, address)
    account, code = _latest_invite(address, since)
    assert account == address

    # The invitation's account cannot sign in with any password before activation.
    password = "Ow-" + uuid.uuid4().hex[:14]
    r = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": password,
                                            "pin": "482913"})
    assert r.status_code == 422, "an owner must never be given a PIN"

    r = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": password})
    assert r.status_code == 200, r.text

    # Single use.
    again = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": password + "x"})
    assert again.status_code == 401

    with SessionLocal() as db:
        u = db.get(User, created["id"])
        assert u.email_verified_at is not None and u.two_step_method == "email"
        assert u.must_change_password is False and u.pin_hash in (None, "")
        logged = db.scalars(select(AuditLog).where(AuditLog.reference == u.id)).all()
        assert any("Owner account activated" in (a.action or "") for a in logged)
        # No password or code is in the audit log.
        assert not any(code.replace("-", "") in (a.detail or "").replace("-", "") for a in logged)

    # From now on a password alone is not enough: an emailed code is asked for.
    r = api("POST", "/auth/login", json={"email": address, "password": password})
    assert r.status_code == 200, r.text
    assert "token" not in r.json() or not r.json().get("token"), "owner sign-in must ask for the email code"


def test_resend_kills_the_earlier_link(owner):
    address = f"owner{uuid.uuid4().hex[:8]}@test.zm"
    created, since = _invite(owner, address)
    _, first = _latest_invite(address, since)
    time.sleep(1.1)
    since2 = time.time() - 0.5
    r = api("POST", f"/admin/users/{created['id']}/invite", owner, json={})
    assert r.status_code == 200, r.text
    assert "@" in r.json()["sent_to"] and address not in r.json()["sent_to"]
    _, second = _latest_invite(address, since2)
    assert second != first
    pw = "Ow-" + uuid.uuid4().hex[:14]
    assert api("POST", "/auth/activate", json={"account": address, "code": first, "new_password": pw}).status_code == 401
    assert api("POST", "/auth/activate", json={"account": address, "code": second, "new_password": pw}).status_code == 200
    # Once set up, there is nothing left to resend.
    assert api("POST", f"/admin/users/{created['id']}/invite", owner, json={}).status_code == 409


def test_owner_cannot_be_given_a_password_by_another_person(owner):
    r = api("POST", "/admin/users", owner, json={"name": "Chosen For Them", "role_id": "owner",
                                                  "email": f"o{uuid.uuid4().hex[:8]}@test.zm",
                                                  "password": "Chosen-by-someone-1"})
    assert r.status_code == 422


def test_only_an_owner_invites_an_owner():
    """IT can manage staff, but never create or invite an owner."""
    with SessionLocal() as db:
        it = db.scalar(select(User).where(User.role_id == "it", User.is_active.is_(True)))
    if it is None:
        pytest.skip("no IT account in the test database")
    from app.api.v1 import admin
    from app.schemas.access import UserCreateIn
    from fastapi import HTTPException
    with SessionLocal() as db:
        it = db.merge(it)
        if "staff.manage" not in it.role.permission_codes:
            pytest.skip("IT cannot manage staff here at all")
        with pytest.raises(HTTPException) as e:
            admin.create_user(UserCreateIn(name="IT Made Owner", email=f"x{uuid.uuid4().hex[:6]}@test.zm",
                                           role_id="owner"), db=db, user=it)
        assert e.value.status_code == 403
        db.rollback()
