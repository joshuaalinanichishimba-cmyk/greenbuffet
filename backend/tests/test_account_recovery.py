"""Changing an email address (resend, cancel) and recovering one that the
person can no longer open (1.36.0). Test database only.

- An email change sends a code to both addresses; each side can be resent
  (with the usual wait) and the whole change can be cancelled, after which
  neither code works and nothing has changed.
- Lost access to the old mailbox: only an owner may replace a staff
  member's address, recording how identity was checked. The new address is
  not confirmed by this, every session ends, and IT or a manager cannot do it.
- An owner's address is never moved by one owner alone: it becomes a request
  the other owner approves.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import requests
from sqlalchemy import select, update

from app.core.database import SessionLocal
from app.models.access import EmailChallenge, User
from app.services.email import _hash

from testenv import BASE, OWNER, OWNER2  # noqa: E402


def api(method, path, token=None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, BASE + path, headers=headers, timeout=20, **kw)


def login(email, password):
    r = api("POST", "/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def owner_token():
    return login(OWNER["email"], OWNER["password"])["token"]


def make_user(owner, role="cashier"):
    email = f"{role}-{uuid.uuid4().hex[:6]}@test.zm"
    r = api("POST", "/admin/users", owner, json={"name": f"Test {role} {uuid.uuid4().hex[:4]}", "email": email,
                                                 "role_id": role})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    password = "Recover-" + uuid.uuid4().hex[:10]
    t = login(email, body["temporary_password"])["token"]
    assert api("POST", "/auth/change-password", t, json={"current_password": body["temporary_password"],
                                                  "new_password": password}).status_code == 200
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == body["id"]).values(email_verified_at=datetime.now(timezone.utc)))
        db.commit()
    return {"id": body["id"], "email": email, "password": password, "token": login(email, password)["token"]}


def _set_code(group, purpose, code):
    """Puts a known code on one side of a change (the real one went by email)."""
    with SessionLocal() as db:
        db.execute(update(EmailChallenge).where(
            EmailChallenge.group_id == group, EmailChallenge.purpose == purpose,
            EmailChallenge.used_at.is_(None), EmailChallenge.cancelled_at.is_(None)).values(code_hash=_hash(code)))
        db.commit()


def test_an_email_change_can_be_cancelled_and_then_changes_nothing():
    u = make_user(owner_token())
    new = f"new-{uuid.uuid4().hex[:6]}@test.zm"
    started = api("POST", "/auth/email/change/start", u["token"], json={"password": u["password"], "new_email": new})
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["needs_old"] and body["code_seconds"] == 300 and body["resend_after_seconds"] == 60
    _set_code(body["group"], "change_old", "111111")
    _set_code(body["group"], "change_new", "222222")
    assert api("POST", "/auth/email/change/cancel", u["token"], json={"group": body["group"]}).json()["cancelled"] == 2
    done = api("POST", "/auth/email/change/confirm", u["token"],
               json={"group": body["group"], "old_code": "111111", "new_code": "222222"})
    assert done.status_code == 400
    assert api("GET", "/auth/me", u["token"]).json()["user"]["email"] == u["email"]


def test_a_resend_waits_and_replaces_only_that_side():
    u = make_user(owner_token())
    new = f"new-{uuid.uuid4().hex[:6]}@test.zm"
    body = api("POST", "/auth/email/change/start", u["token"], json={"password": u["password"], "new_email": new}).json()
    too_soon = api("POST", "/auth/email/change/resend", u["token"], json={"group": body["group"], "which": "new"})
    assert too_soon.status_code == 429
    with SessionLocal() as db:
        db.execute(update(EmailChallenge).where(EmailChallenge.group_id == body["group"]).values(
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)))
        db.commit()
    again = api("POST", "/auth/email/change/resend", u["token"], json={"group": body["group"], "which": "new"})
    assert again.status_code == 200, again.text
    with SessionLocal() as db:
        open_ = db.scalars(select(EmailChallenge).where(
            EmailChallenge.group_id == body["group"], EmailChallenge.used_at.is_(None),
            EmailChallenge.cancelled_at.is_(None))).all()
    assert sorted(c.purpose for c in open_) == ["change_new", "change_old"]   # one open code per side


def test_only_an_owner_recovers_a_lost_email_and_the_new_address_is_not_trusted():
    owner = owner_token()
    u = make_user(owner)
    manager = make_user(owner, "manager")
    new = f"recovered-{uuid.uuid4().hex[:6]}@test.zm"
    payload = {"new_email": new, "identity_check": "Seen in person with their NRC at the till",
               "reason": "Old mailbox closed by previous employer"}
    assert api("POST", f"/team/{u['id']}/email-recovery", manager["token"], json=payload).status_code == 403
    r = api("POST", f"/team/{u['id']}/email-recovery", owner, json=payload)
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        t = db.get(User, u["id"])
        assert t.email == new and t.email_verified_at is None
    # Every session of the account ended.
    assert api("GET", "/auth/me", u["token"]).status_code == 401
    # No reset link goes to the unconfirmed address.
    with SessionLocal() as db:
        before = db.scalar(select(EmailChallenge.id).where(EmailChallenge.user_id == u["id"],
                                                           EmailChallenge.purpose == "reset"))
    api("POST", "/auth/password/forgot", json={"email": new})
    with SessionLocal() as db:
        after = db.scalar(select(EmailChallenge.id).where(EmailChallenge.user_id == u["id"],
                                                          EmailChallenge.purpose == "reset"))
    assert before == after


def test_one_owner_cannot_move_the_other_owners_email_alone():
    owner = owner_token()
    with SessionLocal() as db:
        other = db.scalar(select(User).where(User.email == OWNER2["email"]))
        before = other.email
    r = api("POST", f"/team/{other.id}/email-recovery", owner,
            json={"new_email": f"o2-{uuid.uuid4().hex[:6]}@test.zm", "identity_check": "Phoned them on their known number",
                  "reason": "Lost access to mailbox"})
    assert r.status_code == 202, r.text                     # a request, not a change
    with SessionLocal() as db:
        assert db.scalar(select(User.email).where(User.id == other.id)) == before
    # The asking owner cannot approve their own request.
    req = r.json()["pending_request"]["id"]
    assert api("POST", f"/owner/requests/{req}/approve", owner).status_code == 403
    api("POST", f"/owner/requests/{req}/cancel", owner)
