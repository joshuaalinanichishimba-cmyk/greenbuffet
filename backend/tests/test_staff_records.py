"""Register once: every account gets its staff record, staff number and
clocking straight away (1.44.0).

Against the isolated test server and database. Accounts made here are new;
nothing existing is changed except by the repair test, which makes its own
accounts first.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import User
from app.models.people import Attendance, Employee
from app.services import staffrecord
from test_money_flows import OWNER, api, login, make_user


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


def person(owner, role):
    c = make_user(owner, role)
    c["id"] = api("GET", "/auth/me", c["token"]).json()["user"]["id"]
    return c


def record_of(user_id):
    with SessionLocal() as db:
        return db.scalar(select(Employee).where(Employee.user_id == user_id))


# ---- one registration --------------------------------------------------------------

def test_registering_a_cashier_without_email_makes_the_staff_record_and_number(owner):
    tag = uuid.uuid4().hex[:6]
    r = api("POST", "/admin/users", owner, json={"name": f"Bwalya {tag}", "role_id": "cashier",
                                                 "username": f"bwalya.{tag}"})
    assert r.status_code == 201, r.text
    e = record_of(r.json()["id"])
    assert e is not None and e.number.startswith("GB") and e.is_active
    assert e.name == f"Bwalya {tag}" and e.department == "Front of house" and e.basic_ngwee == 0
    # With no sign-in staff number of their own, the staff number is theirs to sign in with.
    with SessionLocal() as db:
        assert db.get(User, r.json()["id"]).employee_no == e.number
    # Exactly one record for the account.
    with SessionLocal() as db:
        assert len(db.scalars(select(Employee).where(Employee.user_id == r.json()["id"])).all()) == 1


def test_staff_numbers_are_unique_and_never_reused(owner):
    a, b = person(owner, "kitchen"), person(owner, "kitchen")
    na, nb = record_of(a["id"]).number, record_of(b["id"]).number
    assert na != nb
    with SessionLocal() as db:
        numbers = db.scalars(select(Employee.number)).all()
    assert len(numbers) == len(set(numbers))


@pytest.mark.parametrize("role", ["kitchen", "manager", "cashier"])
def test_a_new_account_can_clock_in_at_once_without_payroll(owner, role):
    p = person(owner, role)
    me = api("GET", "/people/me", p["token"]).json()
    assert me["linked"] and me["staff_no"] and me["clocked_in"] is False
    r = api("POST", "/people/clock-in", p["token"], json={})
    assert r.status_code == 200, r.text
    assert api("POST", "/people/clock-in", p["token"], json={}).status_code == 409   # not twice
    assert api("POST", "/people/clock-out", p["token"], json={}).status_code == 200
    assert api("POST", "/people/clock-out", p["token"], json={}).status_code == 409   # not out twice


def test_adding_the_same_person_under_staff_fills_in_their_record(owner):
    p = person(owner, "cashier")
    first = record_of(p["id"])
    r = api("POST", "/people/employees", owner, json={"name": first.name, "basic_ngwee": 350000,
                                                     "user_id": p["id"], "job_title": "Cashier"})
    assert r.status_code in (200, 201), r.text
    assert r.json()["id"] == first.id and r.json()["number"] == first.number and r.json()["basic_ngwee"] == 350000


def test_a_name_change_on_the_account_changes_the_staff_record(owner):
    p = person(owner, "cashier")
    new = f"Renamed {uuid.uuid4().hex[:5]}"
    assert api("PUT", f"/team/{p['id']}/details", owner, json={"name": new}).status_code == 200
    assert record_of(p["id"]).name == new


# ---- breaks, hours, overnight -------------------------------------------------------

def test_breaks_start_and_end_once_and_come_off_the_hours(owner):
    p = person(owner, "kitchen")
    assert api("POST", "/people/break-start", p["token"], json={}).status_code == 409   # not clocked in
    assert api("POST", "/people/clock-in", p["token"], json={}).status_code == 200
    assert api("POST", "/people/break-start", p["token"], json={}).status_code == 200
    assert api("POST", "/people/break-start", p["token"], json={}).status_code == 409   # no overlapping breaks
    assert api("GET", "/people/me", p["token"]).json()["on_break"] is True
    assert api("POST", "/people/break-end", p["token"], json={}).status_code == 200
    assert api("POST", "/people/break-end", p["token"], json={}).status_code == 409
    assert api("POST", "/people/clock-out", p["token"], json={}).status_code == 200


def test_worked_time_is_less_breaks_never_negative_and_handles_overnight():
    t0 = datetime(2026, 12, 11, 20, 0, tzinfo=timezone(timedelta(hours=2)))
    night = Attendance(employee_id="x", day=t0.date(), clock_in=t0, clock_out=t0 + timedelta(hours=9),
                       break_seconds=1800)
    assert night.worked_seconds() == 9 * 3600 - 1800          # 20:00 to 05:00, half-hour break
    assert night.day == t0.date()                              # counted on the day it started
    odd = Attendance(employee_id="x", day=t0.date(), clock_in=t0, clock_out=t0 - timedelta(minutes=5), break_seconds=0)
    assert odd.worked_seconds() == 0
    on_break = Attendance(employee_id="x", day=t0.date(), clock_in=t0, clock_out=None,
                          break_started_at=t0 + timedelta(hours=2), break_seconds=0)
    assert on_break.worked_seconds(t0 + timedelta(hours=3)) == 2 * 3600


# ---- who may clock whom -------------------------------------------------------------

def test_nobody_clocks_in_for_someone_else_without_permission(owner):
    a, b = person(owner, "cashier"), person(owner, "cashier")
    other = record_of(b["id"]).id
    assert api("POST", "/people/clock-in", a["token"], json={"employee_id": other}).status_code == 403


def test_a_suspended_person_cannot_be_clocked_in(owner):
    p = person(owner, "kitchen")
    emp = record_of(p["id"]).id
    assert api("POST", f"/team/{p['id']}/suspend", owner, json={"reason": "test"}).status_code == 200
    assert api("GET", "/people/me", p["token"]).status_code in (401, 403)
    r = api("POST", "/people/clock-in", owner, json={"employee_id": emp})
    assert r.status_code == 409 and "suspended" in r.json()["detail"]
    # Restored: the same record and staff number come back.
    number = record_of(p["id"]).number
    assert api("POST", f"/team/{p['id']}/restore", owner).status_code == 200
    assert record_of(p["id"]).number == number


# ---- the one-time repair ------------------------------------------------------------

def test_repair_links_or_creates_once_and_flags_ambiguous_names(owner):
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        lone = User(name=f"Lone {tag}", username=f"lone{tag}", role_id="cashier", password_hash="x", created_by="test")
        typed = User(name=f"Typed {tag}", username=f"typed{tag}", role_id="kitchen", password_hash="x", created_by="test")
        twin = User(name=f"Twin {tag}", username=f"twin{tag}", role_id="kitchen", password_hash="x", created_by="test")
        gone = User(name=f"Gone {tag}", username=f"gone{tag}", role_id="cashier", password_hash="x",
                    created_by="test", is_active=False)
        db.add_all([lone, typed, twin, gone])
        db.flush()
        typed_rec = Employee(number=f"T{tag}", name=f"Typed {tag}", basic_ngwee=410000, created_by="test")
        db.add_all([typed_rec,
                    Employee(number=f"A{tag}", name=f"Twin {tag}", created_by="test"),
                    Employee(number=f"B{tag}", name=f"Twin {tag}", created_by="test")])
        db.commit()
        ids = {k: u.id for k, u in (("lone", lone), ("typed", typed), ("twin", twin), ("gone", gone))}
    with SessionLocal() as db:
        result = staffrecord.repair(db)
    assert any(f"Twin {tag}" in f for f in result["flagged"])
    made = record_of(ids["lone"])
    assert made is not None and made.number.startswith("GB")
    linked = record_of(ids["typed"])
    assert linked.number == f"T{tag}" and linked.basic_ngwee == 410000      # existing details kept
    assert record_of(ids["twin"]) is None                                   # left for an owner
    assert record_of(ids["gone"]) is None                                   # inactive accounts untouched
    with SessionLocal() as db:
        again = staffrecord.repair(db)
    assert again["counts"]["created"] == 0 and again["counts"]["linked existing"] == 0


def test_the_today_board_counts_people(owner):
    r = api("GET", "/people/attendance/today", owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["active"] >= 1 and set(body["counts"]) >= {"on_duty", "on_break", "not_in", "not_scheduled", "late"}
    cashier = person(owner, "cashier")
    assert api("GET", "/people/attendance/today", cashier["token"]).status_code == 403
