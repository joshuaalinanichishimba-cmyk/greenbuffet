"""Protection against someone else getting into an account.

    python -m pytest tests/test_signin_protection.py

Covers: one network address trying many accounts is stopped; a sign-in from
a new device emails the person (with a "not me" link), and the owners when
the account is a sensitive one; the "not me" link shuts every session, needs
a new password and works once; a locked account emails the owners; a sign-in
straight after wrong tries is flagged; trusted devices skip the code but
never the password, and stop on a password change; the owners' sign-in
policy; email can go through Brevo's web API; and in testing every email can
be sent to one inbox, but never in production.

The test server runs with EMAIL_MODE=file. Test database only.
"""
import email as email_lib
import email.policy
import re
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.database import SessionLocal
from app.models.access import LoginAttempt, User
from test_email import MAIL, api, login
from testenv import OWNER, temporary_password


def _verify(email_):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email_))
        u.email_verified_at = u.email_verified_at or datetime.now(timezone.utc)
        db.commit()


def _new_person(owner_token, role="cashier"):
    email_ = f"guard-{uuid.uuid4().hex[:6]}@test.zm"
    r = api("POST", "/admin/users", owner_token, json={"name": "Guard Test", "email": email_, "role_id": role})
    assert r.status_code in (200, 201), r.text
    temp = temporary_password(r.json(), owner_token)
    token = login(email_, temp)["token"]
    password = "Kp-" + uuid.uuid4().hex[:12]
    r = api("POST", "/auth/change-password", token, json={"current_password": temp, "new_password": password})
    assert r.status_code == 200, r.text
    _verify(email_)
    return email_, password


def _mails_to(address):
    out = []
    for path in sorted(MAIL.glob("*.eml"), reverse=True):
        msg = email_lib.message_from_bytes(path.read_bytes(), policy=email_lib.policy.default)
        if msg["To"] == address:
            out.append((msg["Subject"], msg.get_body(preferencelist=("plain",)).get_content()))
    return out


def _sign_in_as(email_, password, agent):
    import requests
    from testenv import BASE
    r = requests.post(BASE + "/auth/login", json={"email": email_, "password": password},
                      headers={"User-Agent": agent}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()["token"]


PHONE = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36"
LAPTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36 Edg/126.0"


@pytest.fixture()
def owner_token():
    # Fresh for each test: "not me" in an earlier test ends the owner's
    # other sessions, which a module-wide token would not survive.
    _verify(OWNER["email"])
    return login(OWNER["email"], OWNER["password"])["token"]


def test_a_cashier_on_a_new_device_is_not_reported_to_the_owners(owner_token):
    person, password = _new_person(owner_token, "cashier")
    _sign_in_as(person, password, LAPTOP)
    before_owner = len(_mails_to(OWNER["email"]))
    _sign_in_as(person, password, PHONE)
    assert _mails_to(person)[0][0] == "New sign-in to your Green Buffet account"
    assert "owners have been told" not in _mails_to(person)[0][1]
    assert len(_mails_to(OWNER["email"])) == before_owner


def test_a_new_device_emails_the_person_and_the_owners_and_not_me_shuts_it_out(owner_token):
    person, password = _new_person(owner_token, "manager")
    first = _sign_in_as(person, password, LAPTOP)
    before_owner = len(_mails_to(OWNER["email"]))
    stranger = _sign_in_as(person, password, PHONE)
    subject, body = _mails_to(person)[0]
    assert subject == "New sign-in to your Green Buffet account"
    assert "Android" in body and "not-me#token=" in body and "Lusaka time" in body
    owner_mail = _mails_to(OWNER["email"])
    assert len(owner_mail) > before_owner and "Guard Test signed in on a new device" in owner_mail[0][0]

    token = re.search(r"not-me#token=(\S+)", body).group(1)
    r = api("POST", "/auth/not-me", json={"token": token})
    assert r.status_code == 200, r.text
    assert r.json()["ended"] >= 2 and r.json()["reset_sent"]
    # Both the stranger's session and the person's own are gone.
    for t in (first, stranger):
        assert api("GET", "/auth/me", t).status_code == 401
    # The link works once.
    assert api("POST", "/auth/not-me", json={"token": token}).status_code == 400
    # A reset link went to the person, and a new password is required.
    assert any("Reset your Green Buffet password" == s for s, _ in _mails_to(person)[:3])
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == person)).must_change_password
    assert api("POST", "/auth/not-me", json={"token": "x" * 40}).status_code == 400


def test_the_same_device_again_sends_nothing(owner_token):
    person, password = _new_person(owner_token)
    _sign_in_as(person, password, LAPTOP)
    count = len(_mails_to(person))
    _sign_in_as(person, password, LAPTOP)
    assert len(_mails_to(person)) == count


def test_a_locked_account_emails_the_owners(owner_token):
    person, _ = _new_person(owner_token)
    before = len(_mails_to(OWNER["email"]))
    for _ in range(5):
        api("POST", "/auth/login", json={"email": person, "password": "wrong-" + uuid.uuid4().hex})
    owner_mail = _mails_to(OWNER["email"])
    assert len(owner_mail) > before and "sign-in locked" in owner_mail[0][0]


def test_one_address_trying_many_accounts_is_stopped(monkeypatch):
    """In-process, so the address is not the loopback the other tests use."""
    from app.api.v1 import auth
    from app.main import app
    monkeypatch.setattr(auth, "NETWORK_FAILURES", 6)
    with SessionLocal() as db:
        db.execute(delete(LoginAttempt).where(LoginAttempt.ip == "testclient"))
        db.commit()
    client = TestClient(app)
    for i in range(6):
        r = client.post("/api/v1/auth/login", json={"email": f"nobody{i}-{uuid.uuid4().hex[:4]}@test.zm", "password": "x" * 12})
        assert r.status_code == 401
    # Now even a right password from that address waits.
    r = client.post("/api/v1/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    assert r.status_code == 429 and "this network" in r.json()["detail"]
    with SessionLocal() as db:
        db.execute(delete(LoginAttempt).where(LoginAttempt.ip == "testclient"))
        db.commit()


def test_unknown_and_known_emails_get_the_same_answer(owner_token):
    # A fresh account, so repeated runs never lock the shared test owner.
    known, _ = _new_person(owner_token)
    a = api("POST", "/auth/login", json={"email": f"nobody-{uuid.uuid4().hex[:6]}@test.zm", "password": "x" * 12})
    b = api("POST", "/auth/login", json={"email": known, "password": "definitely-wrong-" + uuid.uuid4().hex[:4]})
    assert a.status_code == b.status_code == 401 and a.json()["detail"] == b.json()["detail"]


def test_brevo_sends_over_https_and_redirect_marks_the_real_recipient(monkeypatch):
    """In-process: Brevo's address is stood in for, nothing leaves the machine."""
    import httpx

    from app.core.config import settings
    from app.services import email as mail
    sent = {}

    def fake_post(url, **kw):
        sent.update(url=url, **kw)
        return httpx.Response(201, json={"messageId": "<x@relay>"})
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(settings, "EMAIL_MODE", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "xkeysib-" + "a" * 40)
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", True)
    monkeypatch.setattr(settings, "EMAIL_TEST_RECIPIENT", "tester@example.com")
    assert mail.configured()
    with SessionLocal() as db:
        mail.send(db, "manager@greenbuffet.zm", "123456 is your Green Buffet code", "Your code is 123456", "sign_in")
        db.rollback()
    assert sent["url"] == mail.BREVO_URL
    assert sent["headers"]["api-key"].startswith("xkeysib-")
    assert sent["json"]["to"] == [{"email": "tester@example.com"}]
    assert sent["json"]["subject"].startswith("[SANDBOX TEST for manager@greenbuffet.zm]")
    assert "SANDBOX TEST EMAIL" in sent["json"]["htmlContent"] and "Event: sign in" in sent["json"]["htmlContent"]
    # A refusal from Brevo is a failed send, never a silent success.
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(401, json={"message": "Key not found"}))
    with SessionLocal() as db, pytest.raises(mail.EmailNotSent):
        mail.send(db, "a@b.zm", "Test", "x", "test")
    # Production never redirects.
    from app.core.config import Settings, UnsafeSettings
    with pytest.raises((ValueError, UnsafeSettings)):
        Settings(ENVIRONMENT="production", JWT_SECRET="r" * 20 + uuid.uuid4().hex + uuid.uuid4().hex,
                 DATABASE_URL="postgresql+psycopg://u:p@db.example.com:5432/greenbuffet",
                 APP_URL="https://app.example.co.zm", EMAIL_MODE="brevo", EMAIL_TEST_MODE=True,
                 EMAIL_TEST_RECIPIENT="x@y.zm")
    # Off unless switched on, even with a recipient written down.
    monkeypatch.setattr(settings, "EMAIL_TEST_MODE", False)
    assert settings.email_test_recipient == ""


# ---- suspicious sign-ins, trusted devices and the owners' policy ----------------

def _code_from(address):
    for subject, body in _mails_to(address):
        # The code is only ever in the body (never the subject, since 1.36.0).
        assert not re.search(r"\b\d{6}\b", subject), subject
        m = re.search(r"Your code is: (\d{6})", body)
        if m:
            return m.group(1)
    raise AssertionError("no code emailed")


def _email_two_step(email_):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email_))
        u.two_step_method = "email"
        db.commit()


def _clear_failures(email_):
    with SessionLocal() as db:   # test database only
        db.execute(delete(LoginAttempt).where(LoginAttempt.email == email_, LoginAttempt.succeeded.is_(False)))
        db.commit()


def test_a_right_password_after_wrong_ones_is_flagged(owner_token):
    person, password = _new_person(owner_token, "cashier")
    _sign_in_as(person, password, LAPTOP)
    before_owner = len(_mails_to(OWNER["email"]))
    for _ in range(3):
        api("POST", "/auth/login", json={"email": person, "password": "wrong-" + uuid.uuid4().hex})
    _sign_in_as(person, password, LAPTOP)
    subject, body = _mails_to(person)[0]
    assert subject == "Sign-in to your Green Buffet account" and "3 wrong tries" in body
    assert any("after several wrong tries" in s for s, _ in _mails_to(OWNER["email"])[:3])
    assert len(_mails_to(OWNER["email"])) > before_owner
    # Reported once: the next sign-in is ordinary again.
    count = len(_mails_to(person))
    _sign_in_as(person, password, LAPTOP)
    assert len(_mails_to(person)) == count
    owner = api("GET", "/it/security?show=all", owner_token)
    if owner.status_code == 200:
        assert any(e.get("kind") == "suspicious_sign_in" for e in owner.json())


def test_a_trusted_device_skips_the_code_but_never_the_password(owner_token):
    person, password = _new_person(owner_token, "cashier")
    _email_two_step(person)
    first = api("POST", "/auth/login", json={"email": person, "password": password}, headers={"User-Agent": LAPTOP})
    assert first.status_code == 200 and first.json()["needs_code"] and first.json()["may_trust"]
    assert first.json()["code_seconds"] == 300
    done = api("POST", "/auth/login/code", json={"ticket": first.json()["ticket"], "code": _code_from(person),
                                                 "trust": True}, headers={"User-Agent": LAPTOP})
    assert done.status_code == 200, done.text
    secret = done.json()["trust_token"]
    assert secret and done.json()["trust_until"]
    # Next time on the same browser: password only.
    again = api("POST", "/auth/login", json={"email": person, "password": password, "device_trust": secret},
                headers={"User-Agent": LAPTOP})
    assert again.status_code == 200 and again.json()["token"] and again.json()["trusted_device"]
    # The password is still needed.
    wrong = api("POST", "/auth/login", json={"email": person, "password": "nope-" + uuid.uuid4().hex,
                                             "device_trust": secret}, headers={"User-Agent": LAPTOP})
    assert wrong.status_code == 401
    # With a wrong try just now, the code is asked for again.
    held = api("POST", "/auth/login", json={"email": person, "password": password, "device_trust": secret},
               headers={"User-Agent": LAPTOP})
    assert held.json().get("needs_code"), held.text
    _clear_failures(person)
    # Copied to another kind of device, the secret does not count.
    other = api("POST", "/auth/login", json={"email": person, "password": password, "device_trust": secret},
                headers={"User-Agent": PHONE})
    # (Either a new code is asked for, or the person waits out the resend gap; never a session.)
    assert not other.json().get("token") and (other.json().get("needs_code") or other.status_code == 429)
    # The person sees it and can remove it.
    token = again.json()["token"]
    listed = api("GET", "/auth/trusted", token).json()
    assert len(listed["devices"]) == 1 and listed["trust_days"] == 7
    # A password change ends every trust.
    new_password = "Kp-" + uuid.uuid4().hex[:12]
    assert api("POST", "/auth/change-password", token,
               json={"current_password": password, "new_password": new_password}).status_code == 200
    after = api("POST", "/auth/login", json={"email": person, "password": new_password, "device_trust": secret},
                headers={"User-Agent": LAPTOP})
    assert not after.json().get("token") and (after.json().get("needs_code") or after.status_code == 429)


def test_removing_a_trusted_device(owner_token):
    person, password = _new_person(owner_token, "cashier")
    _email_two_step(person)
    first = api("POST", "/auth/login", json={"email": person, "password": password}, headers={"User-Agent": LAPTOP})
    done = api("POST", "/auth/login/code", json={"ticket": first.json()["ticket"], "code": _code_from(person),
                                                 "trust": True}, headers={"User-Agent": LAPTOP}).json()
    listed = api("GET", "/auth/trusted", done["token"]).json()["devices"]
    assert api("POST", f"/auth/trusted/{listed[0]['id']}/revoke", done["token"]).json()["devices"] == []
    again = api("POST", "/auth/login", json={"email": person, "password": password,
                                             "device_trust": done["trust_token"]}, headers={"User-Agent": LAPTOP})
    assert again.json()["needs_code"]


def _set_management_trust(value: str) -> None:
    from app.models.access import Setting
    with SessionLocal() as db:
        row = db.get(Setting, "security.trust_days_management")
        if row is None:
            db.add(Setting(key="security.trust_days_management", value=value))
        else:
            row.value = value
        db.commit()


def test_owners_and_it_trust_follows_the_owners_management_setting(owner_token):
    """1.49.0 replaced "owners and IT never get a trusted device": management
    accounts may now trust a device for the days the owners set (Off, 1, 7,
    14 or 30; never more than 30), and nothing when it is Off. Cashier and
    kitchen accounts keep their own setting, capped at 7 days."""
    from app.services.accounts import MANAGEMENT_TRUST_CHOICES, policy, trust_days
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == OWNER["email"]))
        assert trust_days(db, owner) in MANAGEMENT_TRUST_CHOICES and trust_days(db, owner) <= 30
        cashier = db.scalar(select(User).where(User.role_id == "cashier", User.is_active.is_(True)))
        if cashier:
            assert trust_days(db, cashier) <= 7
        kept = policy(db, "security.trust_days_management", "30")
    try:
        _set_management_trust("0")
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == OWNER["email"]))
            assert trust_days(db, owner) == 0
        first = api("POST", "/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
        if first.json().get("needs_code"):
            assert not first.json()["may_trust"]
    finally:
        _set_management_trust(kept)


def test_the_sign_in_policy_is_the_owners_and_needs_the_password(owner_token):
    policy = api("GET", "/auth/policy", owner_token).json()
    assert {"owner", "it"} <= set(policy["two_step_roles"]) and policy["owner_alerts"] == "privileged"
    cashier_email, cashier_password = _new_person(owner_token, "cashier")
    cashier = login(cashier_email, cashier_password)["token"]
    assert api("GET", "/auth/policy", cashier).status_code == 403
    body = {"two_step_roles": ["manager"], "trust_days": 3, "owner_alerts": "incidents", "password": "wrong"}
    assert api("PUT", "/auth/policy", owner_token, json=body).status_code == 403
    body["password"] = OWNER["password"]
    try:
        changed = api("PUT", "/auth/policy", owner_token, json=body).json()
        # The mandatory roles (owner, IT, manager, accountant, business
        # analyst since a1bc994) stay in, whatever is sent.
        assert set(changed["two_step_roles"]) == {"owner", "it", "manager", "accountant", "analyst"}
        assert changed["trust_days"] == 3 and changed["owner_alerts"] == "incidents"
        with SessionLocal() as db:
            from app.services.accounts import two_step_roles
            assert "manager" in two_step_roles(db) and "cashier" not in two_step_roles(db)
        assert api("PUT", "/auth/policy", owner_token, json={**body, "trust_days": 9}).status_code == 422
    finally:
        api("PUT", "/auth/policy", owner_token, json={"two_step_roles": [], "trust_days": 7,
                                                      "owner_alerts": "privileged", "password": OWNER["password"]})


def test_every_sign_in_email_is_off_until_asked_for(owner_token):
    person, password = _new_person(owner_token, "cashier")
    token = _sign_in_as(person, password, LAPTOP)
    count = len(_mails_to(person))
    _sign_in_as(person, password, LAPTOP)
    assert len(_mails_to(person)) == count
    with SessionLocal() as db:
        import json
        u = db.scalar(select(User).where(User.email == person))
        u.preferences = json.dumps({"notify": {"every_sign_in": True}})
        db.commit()
    _sign_in_as(person, password, LAPTOP)
    subject, body = _mails_to(person)[0]
    assert subject == "Sign-in to your Green Buffet account" and "every sign-in" in body


def test_sign_in_limits_are_shared_through_the_database():
    """Two server workers, or one restarted, see one count: the count lives in
    the database, not in a process. Here the process's memory limiter is
    emptied between calls, as a restart would, and the count still holds."""
    from app.services import ops
    key = f"test-shared-{uuid.uuid4().hex}"
    results = []
    for _ in range(5):
        ops.limiter._hits.clear()
        results.append(ops.shared_allow(key, 3, 60))
    assert results == [True, True, True, False, False]
    with SessionLocal() as db:
        from sqlalchemy import text
        assert db.execute(text("SELECT hits FROM rate_counts WHERE bucket LIKE :k"), {"k": key + "%"}).scalar() == 5
