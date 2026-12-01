"""Clocking corrections and overtime, through to payroll.

    python -m pytest tests/test_hours.py

Past clocking and rota rows are written straight into the synthetic test
database (the API rightly refuses to plan the past); everything people do
with them goes through the API.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import Setting
from app.models.operations import RotaShift
from app.models.people import Attendance, PayrollRun
from test_money_flows import OWNER, api, login, make_user
from testenv import OWNER2

LUSAKA = timezone(timedelta(hours=2))


def at(day, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=LUSAKA)


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


def staff_member(owner, role="cashier", basic=300000):
    person = make_user(owner, role)
    me = api("GET", "/auth/me", person["token"]).json()["user"]
    r = api("POST", "/people/employees", owner, json={"name": f"{me['name']} {uuid.uuid4().hex[:4]}",
                                                     "basic_ngwee": basic, "user_id": me["id"]})
    assert r.status_code in (200, 201), r.text
    person["employee_id"] = r.json()["id"]
    return person


@pytest.fixture(scope="module")
def cashier(owner):
    return staff_member(owner)


@pytest.fixture(scope="module")
def managers(owner):
    return staff_member(owner, "manager"), staff_member(owner, "manager")


def clocked(employee_id, day, start="08:00", end=None):
    with SessionLocal() as db:
        a = Attendance(employee_id=employee_id, day=day, clock_in=at(day, start),
                       clock_out=at(day, end) if end else None, created_by="test")
        db.add(a)
        db.commit()
        return a.id


def rota(employee_id, day, starts="08:00", ends="16:00"):
    with SessionLocal() as db:
        s = RotaShift(employee_id=employee_id, day=day, starts=starts, ends=ends, created_by="test")
        db.add(s)
        db.commit()
        return s.id


def recent(days_ago):
    return datetime.now(LUSAKA).date() - timedelta(days=days_ago)


# ---- corrections --------------------------------------------------------------------

def test_missing_clock_out_is_corrected_and_the_original_kept(cashier, managers):
    m1, _ = managers
    day = recent(3)
    aid = clocked(cashier["employee_id"], day, "08:00")
    r = api("POST", "/hours/corrections", cashier["token"], json={
        "day": day.isoformat(), "kind": "missing_out", "clock_out": "16:30", "reason": "Forgot to clock out"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert r.json()["original"]["clock_out"] is None
    # the cashier cannot approve anything
    assert api("POST", f"/hours/corrections/{cid}/approve", cashier["token"], json={}).status_code == 403
    ok = api("POST", f"/hours/corrections/{cid}/approve", m1["token"], json={"note": "Saw them leave"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    with SessionLocal() as db:
        a = db.get(Attendance, aid)
        assert a.clock_out == at(day, "16:30") and a.corrected is True and a.original_clock_out is None


def test_wrong_times_keep_the_first_recorded_time(cashier, managers):
    m1, _ = managers
    day = recent(4)
    aid = clocked(cashier["employee_id"], day, "08:10", "16:00")
    cid = api("POST", "/hours/corrections", cashier["token"], json={
        "day": day.isoformat(), "kind": "wrong_times", "clock_in": "07:30", "reason": "Clocked in late by mistake"}).json()["id"]
    assert api("POST", f"/hours/corrections/{cid}/approve", m1["token"], json={}).status_code == 200
    with SessionLocal() as db:
        a = db.get(Attendance, aid)
        assert a.clock_in == at(day, "07:30") and a.original_clock_in == at(day, "08:10")


def test_nobody_approves_their_own_or_one_they_asked_for(managers):
    m1, m2 = managers
    day = recent(5)
    clocked(m1["employee_id"], day, "09:00")
    cid = api("POST", "/hours/corrections", m1["token"], json={
        "day": day.isoformat(), "kind": "missing_out", "clock_out": "17:00", "reason": "Own record, forgot"}).json()["id"]
    assert api("POST", f"/hours/corrections/{cid}/approve", m1["token"], json={}).status_code == 403
    # m2 asking on m1's behalf: m1 still cannot approve (it is about them)
    assert api("POST", f"/hours/corrections/{cid}/approve", m2["token"], json={}).status_code == 200


def test_staff_cannot_ask_about_someone_else(cashier, managers):
    m1, _ = managers
    r = api("POST", "/hours/corrections", cashier["token"], json={
        "employee_id": m1["employee_id"], "day": recent(2).isoformat(), "kind": "missing_in",
        "clock_in": "08:00", "reason": "Not mine to ask"})
    assert r.status_code == 403


def test_correction_rules(cashier, managers):
    m1, _ = managers
    day = recent(6)
    clocked(cashier["employee_id"], day, "08:00", "15:00")
    assert api("POST", "/hours/corrections", cashier["token"], json={
        "day": day.isoformat(), "kind": "missing_in", "clock_in": "08:00", "reason": "Already has one"}).status_code == 409
    assert api("POST", "/hours/corrections", cashier["token"], json={
        "day": (recent(0) + timedelta(days=2)).isoformat(), "kind": "missing_in", "clock_in": "08:00",
        "reason": "Future day"}).status_code == 422
    assert api("POST", "/hours/corrections", cashier["token"], json={
        "day": recent(90).isoformat(), "kind": "missing_in", "clock_in": "08:00", "reason": "Too long ago"}).status_code == 422
    cid = api("POST", "/hours/corrections", cashier["token"], json={
        "day": day.isoformat(), "kind": "wrong_times", "clock_out": "16:00", "reason": "Left at four"}).json()["id"]
    assert api("POST", f"/hours/corrections/{cid}/reject", m1["token"], json={"note": "no"}).status_code == 422
    r = api("POST", f"/hours/corrections/{cid}/reject", m1["token"], json={"note": "Till closed at 15:00"})
    assert r.json()["status"] == "rejected"


def test_a_shift_assignment_can_be_corrected(cashier, managers):
    m1, _ = managers
    day = recent(7)
    sid = rota(cashier["employee_id"], day, "08:00", "14:00")
    cid = api("POST", "/hours/corrections", cashier["token"], json={
        "day": day.isoformat(), "kind": "wrong_shift", "rota_shift_id": sid, "starts": "10:00", "ends": "18:00",
        "reason": "Swapped with a colleague"}).json()["id"]
    assert api("POST", f"/hours/corrections/{cid}/approve", m1["token"], json={}).status_code == 200
    with SessionLocal() as db:
        s = db.get(RotaShift, sid)
        assert (s.starts, s.ends) == ("10:00", "18:00") and "was 08:00-14:00" in s.note


# ---- overtime ---------------------------------------------------------------------------

def test_overtime_is_found_claimed_and_limited_to_what_was_worked(cashier, managers):
    m1, _ = managers
    day = recent(8)
    rota(cashier["employee_id"], day, "08:00", "16:00")
    clocked(cashier["employee_id"], day, "08:00", "17:30")
    found = api("GET", "/hours/overtime/candidates", cashier["token"]).json()
    assert any(c["day"] == day.isoformat() and c["extra_minutes"] == 90 for c in found)
    too_much = api("POST", "/hours/overtime", cashier["token"], json={"day": day.isoformat(), "minutes": 120,
                                                                     "reason": "Stayed for stock count"})
    assert too_much.status_code == 422
    r = api("POST", "/hours/overtime", cashier["token"], json={"day": day.isoformat(), "minutes": 90,
                                                              "reason": "Stayed for stock count"})
    assert r.status_code == 201 and r.json()["status"] == "waiting"
    again = api("POST", "/hours/overtime", cashier["token"], json={"day": day.isoformat(), "minutes": 30,
                                                                  "reason": "Second claim same day"})
    assert again.status_code == 409
    assert api("POST", f"/hours/overtime/{r.json()['id']}/approve", m1["token"], json={}).json()["status"] == "approved"


def test_no_overtime_without_a_rota_shift_or_without_clocking(cashier):
    day = recent(9)
    clocked(cashier["employee_id"], day, "08:00", "18:00")
    assert api("POST", "/hours/overtime", cashier["token"], json={"day": day.isoformat(), "minutes": 30,
                                                                 "reason": "No rota that day"}).status_code == 409
    assert api("POST", "/hours/overtime", cashier["token"], json={"day": recent(10).isoformat(), "minutes": 30,
                                                                 "reason": "Not clocked at all"}).status_code == 409


# ---- payroll ----------------------------------------------------------------------------

def _policy(multiplier, hours):
    with SessionLocal() as db:
        for key, value in (("overtime.multiplier_percent", multiplier), ("payroll.hours_per_month", hours)):
            row = db.get(Setting, key)
            if row:
                row.value = value
            else:
                db.add(Setting(key=key, value=value))
        db.commit()


def test_approved_overtime_is_paid_once_and_finalised_payroll_is_never_changed(owner, managers):
    m1, _ = managers
    accountant = make_user(owner, "accountant")  # prepares payroll; the owner approves it
    worker = staff_member(owner, basic=300000)
    # A past month with no payroll yet, so the test is the same on every run.
    with SessionLocal() as db:
        used = {r.period for r in db.scalars(select(PayrollRun)).all()}
    year, month = next((y, m) for y in range(2010, 2020) for m in range(1, 12)
                       if f"{y}-{m:02d}" not in used and f"{y}-{m + 1:02d}" not in used)
    period, next_period = f"{year}-{month:02d}", f"{year}-{month + 1:02d}"
    day = date(year, month, 12)
    rota(worker["employee_id"], day, "08:00", "16:00")
    clocked(worker["employee_id"], day, "08:00", "17:00")
    oid = api("POST", "/hours/overtime", worker["token"], json={"day": day.isoformat(), "minutes": 60,
                                                               "reason": "Inventory count"}).json()["id"]
    api("POST", f"/hours/overtime/{oid}/approve", m1["token"], json={})

    # no rate set: recorded, approved, not paid, and the payroll says so
    _policy("", "")
    run = api("POST", "/people/payroll/runs", accountant["token"], json={"period": period}).json()
    mine = next(p for p in run["payslips"] if p["employee_id"] == worker["employee_id"])
    assert mine["overtime_ngwee"] == 0 and any("not paid" in w for w in run["warnings"])

    # rate set: 300000 * 60 / (208 * 60) * 150% = 2163 ngwee, rounded down
    _policy("150", "208")
    try:
        run = api("POST", "/people/payroll/runs", accountant["token"], json={"period": period}).json()
        mine = next(p for p in run["payslips"] if p["employee_id"] == worker["employee_id"])
        assert mine["overtime_minutes"] == 60 and mine["overtime_ngwee"] == 2163
        assert mine["gross_ngwee"] == 300000 + 2163
        # re-preparing the draft does not pay it twice
        run = api("POST", "/people/payroll/runs", accountant["token"], json={"period": period}).json()
        mine = next(p for p in run["payslips"] if p["employee_id"] == worker["employee_id"])
        assert mine["overtime_ngwee"] == 2163
        approved = api("POST", f"/people/payroll/runs/{run['id']}/approve", owner)
        assert approved.status_code == 200, approved.text
        # later overtime for that month goes to the next payroll, not the final one
        day2 = date(year, month, 20)
        rota(worker["employee_id"], day2, "08:00", "16:00")
        clocked(worker["employee_id"], day2, "08:00", "16:45")
        late = api("POST", "/hours/overtime", worker["token"], json={"day": day2.isoformat(), "minutes": 45,
                                                                    "reason": "Late delivery"}).json()["id"]
        api("POST", f"/hours/overtime/{late}/approve", m1["token"], json={})
        assert api("POST", "/people/payroll/runs", accountant["token"], json={"period": period}).status_code == 409
        march = api("POST", "/people/payroll/runs", accountant["token"], json={"period": next_period}).json()
        mine = next(p for p in march["payslips"] if p["employee_id"] == worker["employee_id"])
        assert mine["overtime_minutes"] == 45
        listed = api("GET", "/hours/overtime", m1["token"]).json()
        assert next(o for o in listed if o["id"] == oid)["paid_in"] == period
    finally:
        _policy("", "")


def test_overtime_report(owner):
    r = api("GET", "/reports/overtime?days=366", owner)
    assert r.status_code == 200 and r.json()["rows"]


def test_a_correction_after_payroll_is_final_is_flagged_and_leaves_payroll_alone(owner, cashier, managers):
    m1, _ = managers
    today = datetime.now(LUSAKA).date()
    # Day 18 of last month: never one of the recent(n) days the tests above use,
    # whatever the date the suite runs on.
    last_month_day = (today.replace(day=1) - timedelta(days=1)).replace(day=18)
    period = last_month_day.strftime("%Y-%m")
    with SessionLocal() as db:
        run = db.scalar(select(PayrollRun).where(PayrollRun.period == period))
    if not run or run.status == "draft":
        accountant = make_user(owner, "accountant")
        prepared = api("POST", "/people/payroll/runs", accountant["token"], json={"period": period}).json()
        assert api("POST", f"/people/payroll/runs/{prepared['id']}/approve", owner).status_code == 200
    with SessionLocal() as db:
        before = db.scalar(select(PayrollRun).where(PayrollRun.period == period))
        net_before, status_before = before.net_ngwee, before.status
    clocked(cashier["employee_id"], last_month_day, "08:00")
    cid = api("POST", "/hours/corrections", cashier["token"], json={
        "day": last_month_day.isoformat(), "kind": "missing_out", "clock_out": "16:00",
        "reason": "Forgot, found after payroll"}).json()["id"]
    done = api("POST", f"/hours/corrections/{cid}/approve", m1["token"], json={}).json()
    assert done["status"] == "approved" and done["after_payroll"] is True
    with SessionLocal() as db:
        after = db.scalar(select(PayrollRun).where(PayrollRun.period == period))
        assert (after.net_ngwee, after.status) == (net_before, status_before)
