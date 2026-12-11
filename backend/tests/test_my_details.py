"""My details (1.42.0) and switching off the demo accounts.

- Anyone can change their own name, phone and personal details (address,
  town, date of birth, second phone, emergency contact), and nothing else:
  role, pay and staff number cannot be sent; job title and department only
  by someone who manages staff. Each change is in the audit log.
- Those who look after staff see the details (for the emergency contact);
  a cashier does not see another person's.
- With no demo switched on, retire_demo switches off and archives the
  made-up demo accounts and never touches a real one; nothing is deleted.
"""
from __future__ import annotations

import uuid

import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import AuditLog, User

from testenv import BASE, OWNER  # noqa: E402


def api(method, path, token=None, **kw):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, BASE + path, headers=h, timeout=30, **kw)


def login(email, password):
    r = api("POST", "/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def cashier(owner_token):
    email = f"cash-{uuid.uuid4().hex[:6]}@test.zm"
    r = api("POST", "/admin/users", owner_token, json={"name": "Detail Tester", "email": email, "role_id": "cashier"})
    assert r.status_code == 201, r.text
    temp = r.json()["temporary_password"]
    token = login(email, temp)
    pw = "Kp-" + uuid.uuid4().hex[:12]
    r = api("POST", "/auth/change-password", token, json={"current_password": temp, "new_password": pw})
    return r.json()["token"], r.json()["user"]["id"] if "user" in r.json() else None, email


def test_anyone_edits_all_their_own_details():
    owner = login(OWNER["email"], OWNER["password"])
    token, _, email = cashier(owner)
    body = {"name": "  Detail   Tester Banda ", "phone": "0977 123 456",
            "details": {"preferred_name": "DT", "alt_phone": "0966-111-222", "address": "12 Freedom Avenue",
                        "town": "Kitwe", "date_of_birth": "1998-04-02", "emergency_name": "Mary Banda",
                        "emergency_phone": "0955 000 111", "emergency_relation": "Mother", "unknown": "ignored"}}
    r = api("PUT", "/profile/me", token, json=body)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["name"] == "Detail Tester Banda"
    assert p["phone"] == "0977 123 456"
    d = p["details"]
    assert d["address"] == "12 Freedom Avenue" and d["emergency_name"] == "Mary Banda"
    assert d["alt_phone"] == "0966111222" and "unknown" not in d
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        assert u.name == "Detail Tester Banda"
        rows = db.scalars(select(AuditLog).where(AuditLog.reference == u.id, AuditLog.action == "Own profile changed")).all()
        assert rows, "the change is in the audit log"


def test_limits_on_my_details():
    owner = login(OWNER["email"], OWNER["password"])
    token, _, _ = cashier(owner)
    assert api("PUT", "/profile/me", token, json={"name": "Al"}).status_code == 422
    assert api("PUT", "/profile/me", token, json={"details": {"date_of_birth": "2999-01-01"}}).status_code == 422
    assert api("PUT", "/profile/me", token, json={"details": {"date_of_birth": "not a date"}}).status_code == 422
    # A cashier cannot change their own job title.
    assert api("PUT", "/profile/me", token, json={"job_title": "Head chef"}).status_code == 403
    # Role and pay are not fields at all: sending them changes nothing.
    r = api("PUT", "/profile/me", token, json={"role_id": "owner", "basic_ngwee": 1})
    assert r.status_code == 200 and r.json()["role_id"] == "cashier"


def test_owner_sees_details_cashier_does_not_see_others():
    owner = login(OWNER["email"], OWNER["password"])
    token, _, email = cashier(owner)
    api("PUT", "/profile/me", token, json={"details": {"emergency_name": "Someone"}})
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
    seen = api("GET", f"/team/{uid}", owner)
    assert seen.status_code == 200 and seen.json()["details"]["emergency_name"] == "Someone"
    other, _, _ = cashier(owner)
    r = api("GET", f"/team/{uid}", other)
    assert r.status_code == 403 or "details" not in r.json()


def test_demo_accounts_are_switched_off_and_kept():
    from app import retire_demo
    from app.core.config import settings
    assert not settings.demo_on, "the test system runs without a demo"
    tag = uuid.uuid4().hex[:6]
    domain = (settings.EMAIL_TEST_DOMAINS.split(",")[0].strip() or "test.zm")
    with SessionLocal() as db:
        any_role = db.scalar(select(User.role_id).where(User.role_id == "cashier"))
        demo = User(name=f"Demo Person {tag}", email=f"demo-{tag}@{domain}", role_id=any_role or "cashier",
                    password_hash="x", must_change_password=False, created_by="demo")
        real = User(name=f"Real Person {tag}", email=f"real-{tag}@gmail.com", role_id=any_role or "cashier",
                    password_hash="x", must_change_password=False, created_by="demo")
        person = User(name=f"Made By Owner {tag}", email=f"made-{tag}@{domain}", role_id=any_role or "cashier",
                      password_hash="x", must_change_password=False, created_by="Owner")
        db.add_all([demo, real, person])
        db.commit()
        ids = demo.id, real.id, person.id
    retire_demo.run(only_ids=ids)
    with SessionLocal() as db:
        d, r, p = (db.get(User, i) for i in ids)
        assert d is not None and d.is_active is False and d.archived_at is not None
        assert r.is_active is True, "a real email domain is never touched"
        assert p.is_active is True, "an account made by a person is never touched"
        for u in (d, r, p):
            u.is_active = False
        db.commit()
