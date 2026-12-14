"""1.47.1: the temporary password from Staff & roles -> Reset password works
on the activation screen, and removing someone closes their staff record.
Fictional people only, against the isolated test server."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import User
from app.models.people import Employee
from app.services import staffrecord
from test_auth_policy_147 import activate, api, no_email_staff, owner, strong  # noqa: F401  (owner is a fixture)


def reset(owner_token, user_id) -> str:
    r = api("POST", f"/admin/users/{user_id}/reset-password", owner_token)
    assert r.status_code == 200, r.text
    return r.json()["temporary_password"]


def staff_record(user_id) -> Employee:
    with SessionLocal() as db:
        return db.scalar(select(Employee).where(Employee.user_id == user_id))


# ---- the reported error: a temporary password typed on the activation screen ---------

def test_temporary_password_from_reset_activates_the_account(owner):
    person, username = no_email_staff(owner)
    temporary = reset(owner, person["id"])
    r, chosen = activate(username, temporary, pin="482915")
    assert r.status_code == 200 and r.json()["token"], r.text
    with SessionLocal() as db:
        u = db.get(User, person["id"])
        assert not u.must_change_password
    # The temporary password is finished; the chosen one works.
    assert activate(username, temporary)[0].status_code == 401
    assert api("POST", "/auth/login", json={"email": username, "password": chosen}).status_code == 200


def test_temporary_password_is_case_sensitive_and_cannot_be_kept(owner):
    person, username = no_email_staff(owner)
    temporary = reset(owner, person["id"])
    flipped = temporary.swapcase()
    assert activate(username, flipped)[0].status_code == 401
    r, _ = activate(username, temporary, password=temporary)
    assert r.status_code == 422 and "temporary" in r.json()["detail"]
    # Refused attempts did not spend it.
    assert activate(username, temporary)[0].status_code == 200


def test_temporary_password_stops_working_once_a_password_is_chosen(owner):
    person, username = no_email_staff(owner)
    temporary = reset(owner, person["id"])
    with SessionLocal() as db:
        db.get(User, person["id"]).must_change_password = False
        db.commit()
    assert activate(username, temporary)[0].status_code == 401


def test_temporary_password_never_skips_the_email_step_for_management(owner):
    address = f"mgr-{strong()[3:9]}@test.zm"
    made = api("POST", "/admin/users", owner, json={"name": "Fictional Manager T", "email": address,
                                                    "role_id": "manager"}).json()
    with SessionLocal() as db:
        u = db.get(User, made["id"])
        u.email_verified_at, u.two_step_method = datetime.now(timezone.utc), "email"
        db.commit()
    # Reset password no longer shows management passwords (1.47.4); a manager
    # given a temporary password before then must still get the email step.
    from testenv import temporary_password
    temporary = temporary_password({"id": made["id"]}, owner)
    r, _ = activate(address, temporary)
    assert r.status_code == 200 and r.json()["needs_code"] and not r.json()["token"], r.text


def test_removed_accounts_cannot_activate_with_a_temporary_password(owner):
    person, username = no_email_staff(owner)
    temporary = reset(owner, person["id"])
    assert api("POST", f"/team/{person['id']}/archive", owner, json={"reason": "left"}).status_code == 200
    assert activate(username, temporary)[0].status_code == 401


# ---- removing someone: gone from the lists, history kept, restorable --------------------

def test_removing_closes_the_staff_record_and_restore_reopens_it(owner):
    person, _ = no_email_staff(owner)
    before = staff_record(person["id"])
    assert before is not None and before.is_active
    assert api("POST", f"/team/{person['id']}/archive", owner, json={"reason": "left the business"}).status_code == 200
    closed = staff_record(person["id"])
    assert closed.id == before.id and closed.number == before.number and not closed.is_active
    listed = [u["id"] for u in api("GET", "/admin/users", owner).json()]
    assert person["id"] not in listed
    everyone = [u["id"] for u in api("GET", "/admin/users?archived=true", owner).json()]
    assert person["id"] in everyone
    assert api("POST", f"/team/{person['id']}/restore", owner).status_code == 200
    reopened = staff_record(person["id"])
    assert reopened.is_active and reopened.number == before.number
    assert person["id"] in [u["id"] for u in api("GET", "/admin/users", owner).json()]


def test_suspending_leaves_the_staff_record_open(owner):
    person, _ = no_email_staff(owner)
    assert api("POST", f"/team/{person['id']}/suspend", owner, json={"reason": "checking a till gap"}).status_code == 200
    assert staff_record(person["id"]).is_active
    assert person["id"] in [u["id"] for u in api("GET", "/admin/users", owner).json()]


def test_staff_record_check_closes_records_of_accounts_removed_earlier(owner):
    person, _ = no_email_staff(owner)
    with SessionLocal() as db:   # how a pre-1.47.1 removal left things
        u = db.get(User, person["id"])
        u.is_active, u.archived_at = False, datetime.now(timezone.utc)
        db.commit()
    assert staff_record(person["id"]).is_active
    with SessionLocal() as db:
        result = staffrecord.repair(db)
    assert result["counts"]["closed for removed accounts"] >= 1
    assert not staff_record(person["id"]).is_active
    with SessionLocal() as db:   # a second run changes nothing for them
        staffrecord.repair(db)
    assert not staff_record(person["id"]).is_active
