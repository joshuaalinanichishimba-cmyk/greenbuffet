"""1.47.2: Manager, Accountant, Business Analyst and IT accounts are invited
by email, exactly like owners: nobody sees a password or code on screen, the
link works once, and using it is the email step. Fictional people only."""
from __future__ import annotations

import time
import uuid

import pytest

from test_auth_policy_147 import api, owner, strong  # noqa: F401  (owner is a fixture)
from test_connectivity_owner import _latest_invite

MANAGEMENT = ("manager", "accountant", "analyst", "it")


def invite(owner_token, role):
    address = f"{role}-{uuid.uuid4().hex[:6]}@test.zm"
    since = time.time() - 1
    r = api("POST", "/admin/users", owner_token, json={"name": f"Fictional {role.title()} Invitee", "email": address,
                                                      "role_id": role})
    return r, address, since


@pytest.mark.parametrize("role", MANAGEMENT)
def test_management_account_is_invited_by_email_and_activates_from_the_link(owner, role):
    r, address, since = invite(owner, role)
    assert r.status_code == 201, r.text
    body = r.json()
    # Nothing to read off the screen: no temporary password, no access code.
    assert body["temporary_password"] is None and body["access_code"] is None
    account, code = _latest_invite(address, since)
    assert account == address
    password = strong()
    a = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": password})
    # The link went only to their inbox, so using it is the email step.
    assert a.status_code == 200 and a.json()["token"], a.text
    me = api("GET", "/auth/me", a.json()["token"]).json()["user"]
    assert me["role_id"] == role and me["email_verified"] is True
    # Used once; the link cannot be reused.
    again = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": strong()})
    assert again.status_code == 401
    # Afterwards a normal sign-in is email + password + emailed code.
    s = api("POST", "/auth/login", json={"email": address, "password": password})
    assert s.status_code == 200 and s.json()["needs_code"] and not s.json()["token"], s.text


def test_a_password_cannot_be_set_for_an_invited_role(owner):
    r = api("POST", "/admin/users", owner, json={"name": "Fictional Accountant P",
                                                 "email": f"acc-{uuid.uuid4().hex[:6]}@test.zm",
                                                 "role_id": "accountant", "password": strong()})
    assert r.status_code == 422 and "invitation" in r.json()["detail"]


def test_resending_a_management_invitation_kills_the_old_link(owner):
    r, address, since = invite(owner, "manager")
    assert r.status_code == 201, r.text
    _, first = _latest_invite(address, since)
    since2 = time.time() - 0.5
    time.sleep(1)
    again = api("POST", f"/admin/users/{r.json()['id']}/invite", owner)
    assert again.status_code == 200, again.text
    _, second = _latest_invite(address, since2)
    assert second != first
    assert api("POST", "/auth/activate", json={"account": address, "code": first,
                                               "new_password": strong()}).status_code == 401
    assert api("POST", "/auth/activate", json={"account": address, "code": second,
                                               "new_password": strong()}).status_code == 200


def test_cashiers_are_not_invited(owner):
    address = f"cash-{uuid.uuid4().hex[:6]}@test.zm"
    r = api("POST", "/admin/users", owner, json={"name": "Fictional Cashier Mail", "email": address,
                                                 "role_id": "cashier"})
    assert r.status_code == 201 and r.json()["temporary_password"], r.text


# ---- 1.47.4: Reset password never shows a management password on screen -------------

def _set_up(token_owner, role):
    r, address, since = invite(token_owner, role)
    _, code = _latest_invite(address, since)
    a = api("POST", "/auth/activate", json={"account": address, "code": code, "new_password": strong()})
    assert a.status_code == 200, a.text
    return r.json()["id"], address


@pytest.mark.parametrize("role", MANAGEMENT)
def test_reset_for_management_emails_a_link_and_shows_nothing(owner, role):
    uid, address = _set_up(owner, role)
    r = api("POST", f"/admin/users/{uid}/reset-password", owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["temporary_password"] is None and body["sent"] == "reset link" and body["sent_to"]
    # The old password is switched off straight away.
    from app.core.database import SessionLocal
    from app.models.access import User
    with SessionLocal() as db:
        assert db.get(User, uid).must_change_password


def test_reset_for_management_never_set_up_sends_a_fresh_invitation(owner):
    r, address, since = invite(owner, "it")
    _, first = _latest_invite(address, since)
    since2 = time.time() - 0.5
    time.sleep(1)
    out = api("POST", f"/admin/users/{r.json()['id']}/reset-password", owner).json()
    assert out["temporary_password"] is None and out["sent"] == "invitation"
    _, second = _latest_invite(address, since2)
    assert second != first
    assert api("POST", "/auth/activate", json={"account": address, "code": second,
                                               "new_password": strong()}).status_code == 200


def test_reset_for_management_without_email_is_refused(owner):
    from app.core.database import SessionLocal
    from app.models.access import User
    uid, _ = _set_up(owner, "it")
    with SessionLocal() as db:   # an IT account made before email was required
        db.get(User, uid).email = None
        db.commit()
    r = api("POST", f"/admin/users/{uid}/reset-password", owner)
    assert r.status_code == 409 and "email" in r.json()["detail"]


def test_reset_for_a_cashier_still_shows_a_temporary_password(owner):
    address = f"cash-{uuid.uuid4().hex[:6]}@test.zm"
    made = api("POST", "/admin/users", owner, json={"name": "Fictional Cashier Reset", "email": address,
                                                    "role_id": "cashier"}).json()
    r = api("POST", f"/admin/users/{made['id']}/reset-password", owner).json()
    assert r["temporary_password"] and r["sent"] is None
