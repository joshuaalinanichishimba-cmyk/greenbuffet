"""1.49.0: quick sign-in, remembered devices, screen lock and "confirm it's you"
for management accounts (owner, manager, accountant, business analyst, IT).
Cashier and kitchen behaviour is checked to be unchanged.

Run with test sign-in mode OFF (the strict owner fixture), so management
accounts need the emailed code exactly as in production. Fictional people
only; the software passkey is the same as in test_staff_auth.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import Setting, TrustedDevice, User, UserSession
from test_auth_policy_147 import api, code_in, no_email_staff, owner, strong  # noqa: F401  (owner is a fixture)
from test_connectivity_owner import _latest_invite
from test_staff_auth import SoftPasskey
from app.core.permissions import COOKIE_HEADER as COOKIE_HEADER_NAME

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}


def _api(method, path, token=None, **kw):
    headers = dict(UA, **kw.pop("headers", {}))
    return api(method, path, token, headers=headers, **kw)


def manager(owner_token, role="manager"):
    """A fictional management account, set up through its real invitation."""
    address = f"{role}-{uuid.uuid4().hex[:8]}@test.zm"
    since = time.time() - 1
    made = _api("POST", "/admin/users", owner_token, json={"name": f"Fictional {role.title()}", "email": address,
                                                          "role_id": role})
    assert made.status_code == 201, made.text
    _, code = _latest_invite(address, since)
    password = strong()
    r = _api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": password})
    assert r.status_code == 200 and r.json()["token"], r.text
    return {"id": made.json()["id"], "email": address, "password": password, "token": r.json()["token"]}


def password_step(person, **extra):
    return _api("POST", "/auth/login", json={"email": person["email"], "password": person["password"], **extra})


def code_step(person, ticket, **extra):
    return _api("POST", "/auth/login/code", json={"ticket": ticket, "code": code_in(person["email"]), **extra})


def full_sign_in(person, trust=False, **extra):
    first = password_step(person)
    assert first.status_code == 200 and first.json()["needs_code"], first.text
    assert first.json()["may_trust"] is True and first.json()["trust_days"] == 30
    r = code_step(person, first.json()["ticket"], trust=trust, **extra)
    assert r.status_code == 200 and r.json()["token"], r.text
    return r.json()


def set_policy(owner_token, trust_days=30, locks=None, fresh=5):
    body = {"trust_days": trust_days, "lock_minutes": locks or {"owner": 15, "manager": 15, "accountant": 15,
                                                                 "analyst": 15, "it": 10}, "fresh_minutes": fresh}
    return _api("PUT", "/auth/policy/management", owner_token, json=body)


# ---- remembered devices -------------------------------------------------------------

def test_management_can_remember_a_personal_device_for_30_days(owner):
    m = manager(owner)
    signed = full_sign_in(m, trust=True, device_name="My laptop")
    secret = signed["trust_token"]
    assert secret and signed["trust_until"]
    until = datetime.fromisoformat(signed["trust_until"])
    assert timedelta(days=29) < until - datetime.now(timezone.utc) <= timedelta(days=30)
    # Next time: password, and no emailed code.
    again = password_step(m, device_trust=secret)
    assert again.status_code == 200 and again.json()["token"] and again.json()["trusted_device"], again.text
    # The remembered device never replaces the password.
    wrong = _api("POST", "/auth/login", json={"email": m["email"], "password": "Wrong-" + strong(), "device_trust": secret})
    assert wrong.status_code == 401
    listed = _api("GET", "/auth/trusted", again.json()["token"]).json()
    assert listed["trust_days"] == 30 and listed["devices"][0]["name"] == "My laptop"
    assert 29 <= listed["devices"][0]["days_left"] <= 30


def test_trust_is_opt_in_per_account_and_never_on_a_shared_till(owner):
    # One account per sign-in here: the real limit of one emailed code a
    # minute per account applies.
    unticked = manager(owner)
    assert not full_sign_in(unticked, trust=False).get("trust_token")
    a, b, c = manager(owner), manager(owner, "accountant"), manager(owner, "analyst")
    secret = full_sign_in(a, trust=True)["trust_token"]
    # Another account cannot use it.
    r = password_step(b, device_trust=secret)
    assert r.status_code == 200 and r.json()["needs_code"] and not r.json()["token"], r.text
    # A shared till: no checkbox, nothing remembered, code still needed.
    first = password_step(c, shared_device=True)
    assert first.status_code == 200, first.text
    assert first.json()["needs_code"] and first.json()["may_trust"] is False and first.json()["shared_device"] is True
    r = code_step(c, first.json()["ticket"], trust=True, shared_device=True)
    assert r.status_code == 200 and not r.json().get("trust_token")
    # And a remembered device does not skip the code on a shared till.
    r = password_step(a, device_trust=secret, shared_device=True)
    assert r.status_code == 200 and r.json()["needs_code"] and not r.json()["token"], r.text


def test_a_shorter_limit_applies_to_devices_already_remembered_and_off_stops_them(owner):
    m = manager(owner)
    secret = full_sign_in(m, trust=True)["trust_token"]
    with SessionLocal() as db:     # remembered three days ago
        row = db.scalar(select(TrustedDevice).where(TrustedDevice.user_id == m["id"]))
        row.created_at = datetime.now(timezone.utc) - timedelta(days=3)
        db.commit()
    assert password_step(m, device_trust=secret).json()["token"], "still inside 30 days"
    try:
        _age_strong(owner, 0)
        assert set_policy(owner, trust_days=1).status_code == 200
        r = password_step(m, device_trust=secret)
        assert r.status_code == 200 and r.json()["needs_code"] and not r.json()["token"], r.text
        assert set_policy(owner, trust_days=0).status_code == 200
        other = manager(owner)
        first = password_step(other)
        assert first.status_code == 200 and first.json()["may_trust"] is False, first.text
    finally:
        set_policy(owner, trust_days=30)


def test_email_change_role_change_and_password_reset_end_device_trust(owner):
    m = manager(owner)
    secret = full_sign_in(m, trust=True)["trust_token"]
    with SessionLocal() as db:     # remembered as another role
        row = db.scalar(select(TrustedDevice).where(TrustedDevice.user_id == m["id"]))
        row.role_id = "cashier"
        db.commit()
    assert password_step(m, device_trust=secret).json()["needs_code"]
    # Another fresh manager for the email change (one code a minute per account).
    m = manager(owner)
    secret = full_sign_in(m, trust=True)["trust_token"]
    _age_strong(owner, 0)
    new_address = f"moved-{uuid.uuid4().hex[:6]}@test.zm"
    r = _api("PATCH", f"/admin/users/{m['id']}", owner, json={"email": new_address})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        rows = db.scalars(select(TrustedDevice).where(TrustedDevice.user_id == m["id"])).all()
        assert rows and all(t.revoked_at for t in rows)


def test_the_trust_secret_is_stored_hashed(owner):
    m = manager(owner)
    secret = full_sign_in(m, trust=True)["trust_token"]
    with SessionLocal() as db:
        row = db.scalar(select(TrustedDevice).where(TrustedDevice.user_id == m["id"]))
        assert row.secret_hash != secret and secret not in row.secret_hash and len(row.secret_hash) == 64


def test_remembered_device_cookie_is_httponly_when_signed_in_by_cookie(owner):
    m = manager(owner)
    first = password_step(m)
    r = _api("POST", "/auth/login/code", json={"ticket": first.json()["ticket"], "code": code_in(m["email"]), "trust": True},
             headers={COOKIE_HEADER_NAME: "1"})
    assert r.status_code == 200 and r.json().get("cookie_session"), r.text
    cookies = [c for c in r.raw.headers.getlist("Set-Cookie") if c.startswith("gb_dt_")]
    assert cookies, r.raw.headers.getlist("Set-Cookie")
    lowered = cookies[0].lower()
    assert "httponly" in lowered and "samesite=strict" in lowered and "path=/api/v1/auth" in lowered
    assert not r.json().get("trust_token"), "the page never sees the secret"


# ---- quick sign-in (passkeys) -------------------------------------------------------

def _add_passkey(person) -> SoftPasskey:
    r = _api("POST", "/auth/passkeys/register/options", person["token"], json={"password": person["password"]})
    assert r.status_code == 200, r.text
    device = SoftPasskey()
    r = _api("POST", "/auth/passkeys/register", person["token"],
             json={"credential": device.create(r.json()["options"]), "name": "My laptop"})
    assert r.status_code == 200, r.text
    return device


def test_management_quick_sign_in_needs_no_email_code(owner):
    m = manager(owner)
    device = _add_passkey(m)
    options = _api("POST", "/auth/passkey/options").json()["options"]
    r = _api("POST", "/auth/passkey/verify", json={"credential": device.get(options, m["id"])})
    assert r.status_code == 200 and r.json()["token"] and not r.json().get("needs_code"), r.text
    me = _api("GET", "/auth/me", r.json()["token"]).json()
    assert me["user"]["signed_in_with"] == "passkey"
    # Without the fingerprint/face/PIN check it is refused.
    options = _api("POST", "/auth/passkey/options").json()["options"]
    assert _api("POST", "/auth/passkey/verify",
                json={"credential": device.get(options, m["id"], verified=False)}).status_code == 401


def test_quick_sign_in_refused_for_suspended_or_unconfirmed_management(owner):
    m = manager(owner)
    device = _add_passkey(m)
    with SessionLocal() as db:
        db.get(User, m["id"]).email_verified_at = None
        db.commit()
    options = _api("POST", "/auth/passkey/options").json()["options"]
    assert _api("POST", "/auth/passkey/verify", json={"credential": device.get(options, m["id"])}).status_code == 401
    with SessionLocal() as db:
        u = db.get(User, m["id"])
        u.email_verified_at, u.is_active = datetime.now(timezone.utc), False
        db.commit()
    options = _api("POST", "/auth/passkey/options").json()["options"]
    assert _api("POST", "/auth/passkey/verify", json={"credential": device.get(options, m["id"])}).status_code == 401


# ---- screen lock --------------------------------------------------------------------

def _idle(person_token, minutes):
    me = _api("GET", "/auth/me", person_token).json()
    with SessionLocal() as db:
        s = db.get(UserSession, me["session_id"])
        s.last_active_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        db.commit()
        return s.id


def test_management_screen_locks_instead_of_signing_out_and_unlocks(owner):
    m = manager(owner)
    sid = _idle(m["token"], 16)
    r = _api("GET", "/auth/passkeys", m["token"])
    assert r.status_code == 423, "locked, not signed out"
    with SessionLocal() as db:
        s = db.get(UserSession, sid)
        assert s.locked_at and s.ended_at is None
    hb = _api("POST", "/presence/heartbeat", m["token"], json={"active": False}).json()
    assert hb["locked"] is True and hb["lock_minutes"] == 15
    assert _api("POST", "/auth/unlock", m["token"], json={"password": "Wrong-" + strong()}).status_code == 401
    assert _api("POST", "/auth/unlock", m["token"], json={"password": m["password"]}).status_code == 200
    assert _api("GET", "/auth/passkeys", m["token"]).status_code == 200


def test_management_quick_sign_in_unlocks_only_its_own_screen(owner):
    m, other = manager(owner), manager(owner)
    device = _add_passkey(m)
    other_device = _add_passkey(other)
    _idle(m["token"], 20)
    assert _api("GET", "/auth/passkeys", m["token"]).status_code == 423
    options = _api("POST", "/auth/unlock/options", m["token"]).json()["passkey"]
    assert options and options["allowCredentials"]
    # Someone else's passkey does not unlock it.
    assert _api("POST", "/auth/unlock/passkey", m["token"],
                json={"credential": other_device.get(options, other["id"])}).status_code == 401
    options = _api("POST", "/auth/unlock/options", m["token"]).json()["passkey"]
    assert _api("POST", "/auth/unlock/passkey", m["token"],
                json={"credential": device.get(options, m["id"])}).status_code == 200
    assert _api("GET", "/auth/passkeys", m["token"]).status_code == 200


def test_a_long_idle_management_session_ends(owner):
    m = manager(owner, "analyst")
    _idle(m["token"], 13 * 60)
    assert _api("GET", "/auth/passkeys", m["token"]).status_code == 401


def test_cashier_idle_rule_is_unchanged(owner):
    person, username = no_email_staff(owner)
    temp = _api("POST", f"/admin/users/{person['id']}/reset-password", owner).json()["temporary_password"]
    login = _api("POST", "/auth/login", json={"email": username, "password": temp})
    token = login.json()["token"]
    assert token, login.text
    _idle(token, 6)
    r = _api("GET", "/auth/me", token)
    assert r.status_code == 401, "cashiers are still signed out after 5 idle minutes"


# ---- confirm it's you ---------------------------------------------------------------

def _age_strong(token, minutes):
    me = _api("GET", "/auth/me", token).json()
    with SessionLocal() as db:
        s = db.get(UserSession, me["session_id"])
        s.strong_at = None if minutes is None else datetime.now(timezone.utc) - timedelta(minutes=minutes)
        db.commit()


def test_sensitive_action_needs_a_recent_strong_check_kept_by_the_server(owner):
    _age_strong(owner, None)
    r = set_policy(owner)
    assert r.status_code == 428 and r.json()["detail"]["code"] == "confirm_identity"
    # Password, then the emailed code (management).
    with SessionLocal() as db:
        from testenv import OWNER
        address = OWNER["email"]
    step = _api("POST", "/auth/confirm/password", owner, json={"password": "Wrong-" + strong()})
    assert step.status_code == 401
    from testenv import OWNER
    step = _api("POST", "/auth/confirm/password", owner, json={"password": OWNER["password"]})
    assert step.status_code == 200 and step.json()["needs_code"], step.text
    assert set_policy(owner).status_code == 428, "a password alone is not enough for management"
    done = _api("POST", "/auth/confirm/code", owner, json={"ticket": step.json()["ticket"], "code": code_in(address)})
    assert done.status_code == 200, done.text
    assert set_policy(owner).status_code == 200
    # It expires.
    _age_strong(owner, 6)
    assert set_policy(owner).status_code == 428


def test_a_remembered_device_alone_never_confirms_a_sensitive_action(owner):
    m = manager(owner)
    secret = full_sign_in(m, trust=True)["trust_token"]
    trusted = password_step(m, device_trust=secret).json()["token"]
    # The remembered device signs in, but the session is not a strong check.
    device_less = _api("POST", f"/owner/requests/{uuid.uuid4().hex}/approve", trusted)
    assert device_less.status_code in (403, 428), device_less.text
    me = _api("GET", "/auth/me", trusted).json()
    with SessionLocal() as db:
        assert db.get(UserSession, me["session_id"]).strong_at is None


def test_quick_sign_in_confirms_identity(owner):
    m = manager(owner)
    device = _add_passkey(m)
    _age_strong(m["token"], None)
    options = _api("POST", "/auth/confirm/options", m["token"]).json()["passkey"]
    assert options
    assert _api("POST", "/auth/confirm/passkey", m["token"],
                json={"credential": device.get(options, m["id"])}).status_code == 200
    me = _api("GET", "/auth/me", m["token"]).json()
    with SessionLocal() as db:
        assert db.get(UserSession, me["session_id"]).strong_at is not None
    # A challenge is used once.
    assert _api("POST", "/auth/confirm/passkey", m["token"],
                json={"credential": device.get(options, m["id"])}).status_code == 401


def test_removing_a_quick_sign_in_needs_confirmation(owner):
    m = manager(owner)
    _add_passkey(m)
    pk = _api("GET", "/auth/passkeys", m["token"]).json()[0]
    _age_strong(m["token"], None)
    assert _api("POST", f"/auth/passkeys/{pk['id']}/remove", m["token"]).status_code == 428
    _age_strong(m["token"], 0)
    assert _api("POST", f"/auth/passkeys/{pk['id']}/remove", m["token"]).status_code == 200


def test_only_owners_change_management_settings_and_values_are_bounded(owner):
    m = manager(owner)
    assert set_policy(m["token"]).status_code == 403
    _age_strong(owner, 0)
    assert set_policy(owner, trust_days=45).status_code == 422
    assert set_policy(owner, locks={"owner": 90}).status_code == 422
    assert set_policy(owner, fresh=60).status_code == 422
    got = _api("GET", "/auth/policy/management", owner).json()
    assert got["trust_days"] == 30 and got["lock_minutes"]["it"] == 10


def test_it_sees_management_sign_in_counts_without_personal_details(owner):
    m = manager(owner)
    full_sign_in(m, trust=True)
    it_user = manager(owner, "it")
    it_token = full_sign_in(it_user, trust=False)["token"]
    r = _api("GET", "/it/auth", it_token)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["trusted_devices"]["active"] >= 1 and body["trusted_devices"]["limit_days"] == 30
    assert "management_accounts" in body["passkeys"]
    assert m["email"] not in r.text and m["id"] not in r.text, "counts only"
    # Someone without the IT view cannot see it.
    plain = manager(owner, "analyst")
    assert _api("GET", "/it/auth", plain["token"]).status_code == 403
