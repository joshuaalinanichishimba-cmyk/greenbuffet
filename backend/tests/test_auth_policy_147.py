"""Sign-in policy, role permissions, promotion and access-code activation
(1.47.0). Fictional people only, against the isolated test server.

The test database normally runs in "test sign-in mode", where mandatory
two-step is relaxed for convenience. These tests switch that off for their
own duration (and put it back), so the real production rules are what is
exercised.
"""
from __future__ import annotations

import email
import email.policy
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import Setting, User
from app.models.people import Employee
from app.models.staffauth import AuthChallenge
from testenv import BASE, OWNER, temporary_password

MAIL = Path(os.environ.get("EMAIL_FILE_DIR", "/tmp/gbtest/mail"))
MANAGEMENT = ("manager", "accountant", "analyst", "it")


def api(method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.request(method, BASE + path, headers=headers, timeout=60, **kw)


def strong() -> str:
    return "Kp-" + uuid.uuid4().hex[:12]


def code_in(to: str) -> str:
    for path in sorted(MAIL.glob("*.eml"), reverse=True):
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        if msg["To"] == to:
            found = re.search(r"Your code is: (\d{6})", msg.get_body(preferencelist=("plain",)).get_content())
            if found:
                return found.group(1)
    raise AssertionError(f"No code emailed to {to}")


@pytest.fixture(scope="module")
def owner():
    """The test owner with email two-step on, and test sign-in mode OFF for
    this module, so mandatory two-step is enforced as in production.

    The owner signs in first, while test sign-in mode is still on, so no
    emailed code is needed (a burst of codes would hit the rate limit). Then
    the stricter settings are applied, and always put back afterwards, even
    if something fails half-way."""
    r = api("POST", "/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    if r.json().get("needs_code"):
        r = api("POST", "/auth/login/code", json={"ticket": r.json()["ticket"], "code": code_in(OWNER["email"])})
    assert r.status_code == 200 and r.json().get("token"), r.text
    token = r.json()["token"]
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == OWNER["email"]))
        before_user = (u.two_step_method, u.email_verified_at)
        mode = db.get(Setting, "signin.fill_passwords")
        before_mode = mode.value if mode else None
    try:
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.email == OWNER["email"]))
            u.two_step_method, u.email_verified_at = "email", u.email_verified_at or datetime.now(timezone.utc)
            mode = db.get(Setting, "signin.fill_passwords")
            if mode:
                mode.value = "false"
            db.commit()
        yield token
    finally:
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.email == OWNER["email"]))
            u.two_step_method, u.email_verified_at = before_user
            mode = db.get(Setting, "signin.fill_passwords")
            if mode and before_mode is not None:
                mode.value = before_mode
            db.commit()

def no_email_staff(owner, role="cashier", **extra):
    username = f"{role[:4]}{uuid.uuid4().hex[:8]}"
    r = api("POST", "/admin/users", owner, json={"name": f"Fictional {role} {username[-4:]}", "username": username,
                                                 "role_id": role, **extra})
    assert r.status_code == 201, r.text
    return r.json(), username


def activate(account, code, password=None, pin=None):
    password = password or strong()
    r = api("POST", "/auth/activate", json={"account": account, "code": code, "new_password": password,
                                            **({"pin": pin} if pin else {})})
    return r, password


def give_code(owner, user_id):
    r = api("POST", f"/staff-auth/people/{user_id}/access-code", owner, json={"identity_check": "seen in person"})
    assert r.status_code == 200, r.text
    return r.json()["code"]


# ---- management roles sign in with email, like the owner ---------------------------

@pytest.mark.parametrize("role", MANAGEMENT)
def test_management_roles_need_their_own_email(owner, role):
    r = api("POST", "/admin/users", owner, json={"name": f"No Email {role}", "username": f"x{uuid.uuid4().hex[:8]}",
                                                 "role_id": role})
    assert r.status_code == 422 and "email" in r.json()["detail"].lower(), r.text


@pytest.mark.parametrize("role", ("manager", "accountant", "analyst"))
def test_management_sign_in_is_email_password_then_emailed_code(owner, role):
    address = f"{role}-{uuid.uuid4().hex[:6]}@test.zm"
    username = f"m{uuid.uuid4().hex[:8]}"
    made = api("POST", "/admin/users", owner, json={"name": f"Fictional {role}", "email": address,
                                                    "username": username, "role_id": role})
    assert made.status_code == 201, made.text
    # Invited by email (1.47.2); the owner's Reset password gives a temporary one.
    assert made.json()["temporary_password"] is None
    temp = temporary_password(made.json(), owner)
    # Username or staff number alone is refused for this role.
    assert api("POST", "/auth/login", json={"email": username, "password": temp}).status_code == 403
    # Email not yet confirmed: only a setup session, no business access.
    first = api("POST", "/auth/login", json={"email": address, "password": temp})
    assert first.status_code == 200 and first.json()["token"], first.text
    setup = first.json()["token"]
    assert api("GET", "/admin/roles", setup).status_code == 428
    password = strong()
    setup = api("POST", "/auth/change-password", setup,
                json={"current_password": temp, "new_password": password}).json()["token"]
    assert api("GET", "/admin/roles", setup).status_code == 428
    assert api("POST", "/auth/email/verify/start", setup).status_code == 200
    assert api("POST", "/auth/email/verify/confirm", setup, json={"code": code_in(address)}).status_code == 200
    # From now on: password, then the emailed code; no session before it.
    r = api("POST", "/auth/login", json={"email": address, "password": password})
    assert r.status_code == 200 and r.json()["needs_code"] and r.json()["code_by"] == "email" and not r.json()["token"]
    bad = api("POST", "/auth/login/code", json={"ticket": r.json()["ticket"], "code": "000000"})
    assert bad.status_code in (400, 401)
    ok = api("POST", "/auth/login/code", json={"ticket": r.json()["ticket"], "code": code_in(address)})
    assert ok.status_code == 200 and ok.json()["token"], ok.text
    token = ok.json()["token"]
    perms = set(ok.json()["permissions"])
    assert "roles.manage" not in perms and "staff.manage" not in perms        # not owner powers
    assert api("GET", "/auth/me", token).json()["user"]["role_id"] == role
    # Mandatory: the owner cannot take these roles out of the two-step list.
    policy = api("GET", "/auth/policy", owner).json()
    assert set(MANAGEMENT) | {"owner"} <= set(policy["always_two_step"])


def test_mandatory_roles_cannot_be_removed_from_the_policy(owner):
    before = api("GET", "/auth/policy", owner).json()
    try:
        r = api("PUT", "/auth/policy", owner, json={"password": OWNER["password"], "two_step_roles": [],
                                                    "trust_days": before["trust_days"],
                                                    "owner_alerts": before["owner_alerts"]})
        assert r.status_code == 200, r.text
        assert set(MANAGEMENT) | {"owner"} <= set(r.json()["two_step_roles"])
    finally:
        optional = [x for x in before["two_step_roles"] if x in before["optional_roles"]]
        api("PUT", "/auth/policy", owner, json={"password": OWNER["password"], "two_step_roles": optional,
                                                "trust_days": before["trust_days"], "owner_alerts": before["owner_alerts"]})


def test_management_roles_never_get_a_pin_or_extra_role(owner):
    person, _ = no_email_staff(owner)
    assert api("PUT", f"/admin/users/{person['id']}/extra-roles", owner,
               json={"role_ids": ["manager"]}).status_code == 409
    roles = {r["id"]: r for r in api("GET", "/admin/roles", owner).json()}
    for role in MANAGEMENT:
        assert roles[role]["privileged"] is True


def test_an_access_code_never_skips_the_email_step_for_management(owner):
    address = f"mgr-{uuid.uuid4().hex[:6]}@test.zm"
    made = api("POST", "/admin/users", owner, json={"name": "Fictional Manager", "email": address,
                                                    "role_id": "manager"}).json()
    with SessionLocal() as db:
        u = db.get(User, made["id"])
        u.email_verified_at, u.two_step_method = datetime.now(timezone.utc), "email"
        db.commit()
    code = give_code(owner, made["id"])
    r, _ = activate(address, code)
    assert r.status_code == 200 and r.json()["needs_code"] and not r.json()["token"], r.text


# ---- the cashier role: ordinary permissions need no email ------------------------------

def test_original_cashier_permission_error_is_gone(owner):
    """The reported case: a role with several people who have no email, and an
    owner adding ordinary permissions. No email may be demanded."""
    r = api("POST", "/admin/roles", owner, json={"label": f"Cashier copy {uuid.uuid4().hex[:5]}",
                                                 "permissions": ["pos.use", "orders.view"]})
    assert r.status_code == 201, r.text
    role_id = r.json()["id"]
    people = [no_email_staff(owner, "cashier")[0] for _ in range(3)]
    for p in people:
        assert api("PATCH", f"/admin/users/{p['id']}", owner, json={"role_id": role_id}).status_code == 200
    ordinary = ["pos.use", "orders.view", "orders.update", "kitchen.view", "attendance.clock", "safety.record",
                "inventory.view", "support.report"]
    from app.core.permissions import ALL_PERMISSIONS
    ordinary = [p for p in ordinary if p in ALL_PERMISSIONS]
    saved = api("PUT", f"/admin/roles/{role_id}", owner, json={"permissions": ordinary})
    assert saved.status_code == 200, saved.text
    assert set(saved.json()["permissions"]) == set(ordinary)
    # Removing works too.
    assert api("PUT", f"/admin/roles/{role_id}", owner, json={"permissions": ordinary[:2]}).status_code == 200


def test_high_trust_permissions_name_the_people_without_email(owner):
    r = api("POST", "/admin/roles", owner, json={"label": f"Floor lead {uuid.uuid4().hex[:5]}",
                                                 "permissions": ["pos.use"]})
    role_id = r.json()["id"]
    person, _ = no_email_staff(owner)
    api("PATCH", f"/admin/users/{person['id']}", owner, json={"role_id": role_id})
    refused = api("PUT", f"/admin/roles/{role_id}", owner, json={"permissions": ["pos.use", "payroll.manage"]})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "payroll.manage" in detail and person["name"] in detail and "email" in detail


def test_extra_role_holders_count_for_high_trust_permissions(owner):
    r = api("POST", "/admin/roles", owner, json={"label": f"Helper {uuid.uuid4().hex[:5]}", "permissions": ["kitchen.view"]})
    role_id = r.json()["id"]
    person, _ = no_email_staff(owner)
    assert api("PUT", f"/admin/users/{person['id']}/extra-roles", owner, json={"role_ids": [role_id]}).status_code == 200
    refused = api("PUT", f"/admin/roles/{role_id}", owner, json={"permissions": ["kitchen.view", "books.edit"]})
    assert refused.status_code == 409 and person["name"] in refused.json()["detail"]


# ---- promotion keeps the person --------------------------------------------------------

def test_promoting_a_cashier_to_manager_keeps_record_and_number(owner):
    person, username = no_email_staff(owner)
    code = give_code(owner, person["id"])
    r, password = activate(username, code, pin="583920")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        rec = db.scalar(select(Employee).where(Employee.user_id == person["id"]))
        number, rec_id = rec.number, rec.id
    # No email: refused with a plain reason, nothing changed.
    no = api("PATCH", f"/admin/users/{person['id']}", owner, json={"role_id": "manager"})
    assert no.status_code == 409 and "email" in no.json()["detail"]
    address = f"promoted-{uuid.uuid4().hex[:6]}@test.zm"
    taken = api("PATCH", f"/admin/users/{person['id']}", owner, json={"role_id": "manager", "email": OWNER["email"]})
    assert taken.status_code == 409
    ok = api("PATCH", f"/admin/users/{person['id']}", owner, json={"role_id": "manager", "email": address})
    assert ok.status_code == 200, ok.text
    with SessionLocal() as db:
        u = db.get(User, person["id"])
        rec = db.scalar(select(Employee).where(Employee.user_id == person["id"]))
        assert u.role_id == "manager" and not u.pin_hash and u.email_verified_at is None
        assert rec.id == rec_id and rec.number == number and rec.department == "Management"
    # The old session is gone; sign-in now needs the email, and gives only setup until it is confirmed.
    assert api("POST", "/auth/login", json={"email": username, "password": password}).status_code == 403
    first = api("POST", "/auth/login", json={"email": address, "password": password})
    assert first.status_code == 200
    assert api("GET", "/admin/roles", first.json()["token"]).status_code == 428


# ---- access codes ------------------------------------------------------------------------

def test_a_staff_record_number_that_is_someone_elses_sign_in_number_still_works(owner):
    """The root cause found in the December failures: since 1.44.0 a person's
    staff-record number (shown on their clocking card) could equal another
    person's sign-in staff number, and the code was checked against the wrong
    person. Simulated here as legacy data, which new checks no longer allow."""
    a, _ = no_email_staff(owner)
    b, _ = no_email_staff(owner)
    clash = f"ZZ{uuid.uuid4().hex[:5]}".upper()
    with SessionLocal() as db:
        db.get(User, a["id"]).employee_no = clash
        db.scalar(select(Employee).where(Employee.user_id == b["id"])).number = clash
        db.commit()
    code_b = give_code(owner, b["id"])
    r, password = activate(clash, code_b)
    assert r.status_code == 200, r.text
    assert api("GET", "/auth/me", r.json()["token"]).json()["user"]["id"] == b["id"]
    # And the password decides at sign-in.
    signed = api("POST", "/auth/login", json={"email": clash, "password": password})
    assert signed.status_code == 200 and signed.json()["user"]["id"] == b["id"]
    # The diagnosis names the clash.
    diag = api("GET", f"/staff-auth/people/{b['id']}/activation", owner).json()
    assert diag["conflicts"] and diag["conflicts"][0]["value"] == clash
    # New clashes are refused.
    c, _ = no_email_staff(owner)
    with SessionLocal() as db:
        taken = db.scalar(select(Employee.number).where(Employee.user_id == c["id"]))
    d = api("POST", "/admin/users", owner, json={"name": "Fictional D", "username": f"d{uuid.uuid4().hex[:6]}",
                                                 "employee_no": taken, "role_id": "cashier"})
    assert d.status_code == 409


def test_staff_record_number_activates_and_signs_in(owner):
    person, _ = no_email_staff(owner)
    with SessionLocal() as db:
        number = db.scalar(select(Employee.number).where(Employee.user_id == person["id"]))
    code = give_code(owner, person["id"])
    r, password = activate(f"  {number.lower()} ", code.lower().replace("-", " "))
    assert r.status_code == 200, r.text
    assert api("POST", "/auth/login", json={"email": number, "password": password}).status_code == 200


def test_typing_slips_do_not_burn_the_code(owner):
    person, username = no_email_staff(owner)
    code = give_code(owner, person["id"])
    for slip in ("O" + code[1:], code[:-2], "1" * 10):
        assert activate(username, slip)[0].status_code == 401
    with SessionLocal() as db:
        c = db.scalar(select(AuthChallenge).where(AuthChallenge.user_id == person["id"], AuthChallenge.purpose == "access",
                                                  AuthChallenge.used_at.is_(None)))
        assert c.tries == 0
    assert activate(f"@{username}", code)[0].status_code == 200


def test_a_weak_password_or_bad_pin_does_not_spend_the_code(owner):
    person, username = no_email_staff(owner)
    code = give_code(owner, person["id"])
    assert activate(username, code, password="short")[0].status_code == 422
    assert activate(username, code, pin="123456")[0].status_code == 422
    assert activate(username, code)[0].status_code == 200


def test_replaced_expired_and_used_codes_are_refused_and_diagnosed(owner):
    person, username = no_email_staff(owner)
    old = give_code(owner, person["id"])
    new = give_code(owner, person["id"])
    assert activate(username, old)[0].status_code == 401
    diag = api("GET", f"/staff-auth/people/{person['id']}/activation", owner).json()
    assert diag["code"]["state"] == "current" and diag["latest_failure"]
    with SessionLocal() as db:
        c = db.scalar(select(AuthChallenge).where(AuthChallenge.user_id == person["id"], AuthChallenge.purpose == "access",
                                                  AuthChallenge.used_at.is_(None)))
        c.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert activate(username, new)[0].status_code == 401
    assert api("GET", f"/staff-auth/people/{person['id']}/activation", owner).json()["code"]["state"] == "expired"
    fresh = give_code(owner, person["id"])
    assert activate(username, fresh)[0].status_code == 200
    assert activate(username, fresh)[0].status_code == 401          # once only


def test_suspended_and_archived_accounts_cannot_activate(owner):
    person, username = no_email_staff(owner)
    code = give_code(owner, person["id"])
    assert api("PATCH", f"/admin/users/{person['id']}", owner, json={"is_active": False}).status_code == 200
    assert activate(username, code)[0].status_code == 401


def test_two_simultaneous_activations_spend_the_code_once(owner):
    person, username = no_email_staff(owner)
    code = give_code(owner, person["id"])
    results = []

    def go():
        results.append(activate(username, code)[0].status_code)
    threads = [threading.Thread(target=go) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results).count(200) == 1, results


def test_only_managers_and_it_see_the_activation_diagnosis(owner):
    person, username = no_email_staff(owner)
    other, other_name = no_email_staff(owner)
    code = give_code(owner, other["id"])
    r, _ = activate(other_name, code)
    assert api("GET", f"/staff-auth/people/{person['id']}/activation", r.json()["token"]).status_code == 403
    body = api("GET", f"/staff-auth/people/{person['id']}/activation", owner).json()
    text = str(body)
    assert "value_hash" not in text and "password" not in text.lower()
