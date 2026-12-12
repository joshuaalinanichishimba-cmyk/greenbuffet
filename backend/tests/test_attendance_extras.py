"""Clocking with the till, attendance rules and reports, and clocking during an
outage (1.45.0). Against the isolated test server.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from test_money_flows import OWNER, api, login
from test_offline_devices import Device, approved_device, cashier_with_till, make_user


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


def me(token):
    return api("GET", "/people/me", token).json()


# ---- the till and attendance ---------------------------------------------------------

def test_opening_the_till_can_clock_in_and_closing_it_never_clocks_out(owner):
    c = make_user(owner, "cashier")
    assert me(c["token"])["clocked_in"] is False
    r = api("POST", "/sales/shifts", c["token"], key=True, json={"float_ngwee": 10000, "clock_in": True})
    assert r.status_code == 201, r.text
    assert me(c["token"])["clocked_in"] is True
    closed = api("POST", f"/sales/shifts/{r.json()['id']}/close", c["token"], key=True, json={"counted_ngwee": 10000})
    assert closed.status_code == 200, closed.text
    assert me(c["token"])["clocked_in"] is True          # still working after the till is closed
    assert api("POST", "/people/clock-out", c["token"], json={}).status_code == 200


def test_opening_the_till_without_the_tick_does_not_clock_in(owner):
    c = make_user(owner, "cashier")
    r = api("POST", "/sales/shifts", c["token"], key=True, json={"float_ngwee": 0})
    assert r.status_code == 201, r.text
    assert me(c["token"])["clocked_in"] is False


# ---- rules -----------------------------------------------------------------------------

def test_attendance_rules_are_owner_set_and_checked(owner):
    before = api("GET", "/people/attendance/rules", owner).json()
    try:
        r = api("PUT", "/people/attendance/rules", owner, json={**before, "early_minutes": 15, "default_shift": "08:00-16:00"})
        assert r.status_code == 200, r.text
        assert r.json()["early_minutes"] == 15 and r.json()["default_shift"] == "08:00-16:00"
        assert api("PUT", "/people/attendance/rules", owner,
                   json={**before, "default_shift": "8am to 4"}).status_code == 422
        cashier = make_user(owner, "cashier")
        assert api("PUT", "/people/attendance/rules", cashier["token"], json=before).status_code == 403
    finally:
        api("PUT", "/people/attendance/rules", owner, json=before)


# ---- reports ---------------------------------------------------------------------------

def test_the_attendance_report_totals_and_exports(owner):
    c = make_user(owner, "kitchen")
    assert api("POST", "/people/clock-in", c["token"], json={}).status_code == 200
    assert api("POST", "/people/clock-out", c["token"], json={}).status_code == 200
    data = api("GET", "/people/attendance/report?period=today", owner).json()
    row = next(p for p in data["people"] if p["employee_id"] == me(c["token"])["employee_id"])
    assert row["days"] == 1 and row["worked_minutes"] >= 0
    days = api("GET", "/people/attendance/report?period=today&view=days", owner).json()["days"]
    assert any(d["employee_id"] == row["employee_id"] for d in days)
    for fmt, kind in (("csv", "text/csv"), ("xlsx", "spreadsheet"), ("pdf", "application/pdf")):
        f = api("GET", f"/people/attendance/report?period=week&fmt={fmt}", owner)
        assert f.status_code == 200 and kind in f.headers["content-type"], (fmt, f.text[:200])
    assert api("GET", "/people/attendance/report?period=today", c["token"]).status_code == 403
    assert api("GET", "/people/attendance/report?start=2026-12-10&end=2026-12-01", owner).status_code == 422


# ---- clocking during an outage -------------------------------------------------------

def clock_sig(d: Device, event_id: str, kind: str, at: datetime) -> str:
    return d.sign(f"gb-offline-clock|{event_id}|{kind}|{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}")


def test_offline_clocking_under_a_good_pass_is_recorded_once(owner):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    if me(c["token"])["clocked_in"]:
        api("POST", "/people/clock-out", c["token"], json={})
    at_in = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=3)   # the pass was issued just now
    eid = str(uuid.uuid4())
    body = {"id": eid, "kind": "in", "at": at_in.isoformat(), "device_id": d.id, "grant_id": g["gid"],
            "signature": clock_sig(d, eid, "in", at_in)}
    r = api("POST", "/people/offline-clock", c["token"], json=body)
    assert r.status_code == 200 and r.json()["status"] == "applied", r.text
    again = api("POST", "/people/offline-clock", c["token"], json=body)
    assert again.json()["already"] is True
    m = me(c["token"])
    # The till's time, not the time it was sent.
    assert m["clocked_in"] and datetime.fromisoformat(m["open"]["clock_in"]) == at_in
    at_out = at_in + timedelta(minutes=2)
    oid = str(uuid.uuid4())
    out = api("POST", "/people/offline-clock", c["token"], json={
        "id": oid, "kind": "out", "at": at_out.isoformat(), "device_id": d.id, "grant_id": g["gid"],
        "signature": clock_sig(d, oid, "out", at_out)})
    assert out.json()["status"] == "applied", out.text
    assert me(c["token"])["clocked_in"] is False


def test_offline_clocking_without_a_valid_signature_changes_nothing(owner):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    if me(c["token"])["clocked_in"]:
        api("POST", "/people/clock-out", c["token"], json={})
    at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=5)
    eid = str(uuid.uuid4())
    r = api("POST", "/people/offline-clock", c["token"], json={
        "id": eid, "kind": "in", "at": at.isoformat(), "device_id": d.id, "grant_id": g["gid"],
        "signature": clock_sig(d, str(uuid.uuid4()), "in", at)})       # signed for a different event
    assert r.status_code == 200 and r.json()["status"] == "review", r.text
    assert me(c["token"])["clocked_in"] is False
    # No pass at all, and dated in the future: kept for review too.
    nid = str(uuid.uuid4())
    r2 = api("POST", "/people/offline-clock", c["token"], json={"id": nid, "kind": "in",
                                                                "at": (at + timedelta(hours=3)).isoformat()})
    assert r2.json()["status"] == "review"
    listed = api("GET", "/people/offline-clock?state=review", owner).json()
    assert {eid, nid} <= {e["id"] for e in listed}
    assert api("POST", f"/people/offline-clock/{eid}/checked", owner).json()["status"] == "checked"
    assert api("GET", "/people/offline-clock", c["token"]).status_code == 403
    # Someone else cannot replay another person's event id.
    other = make_user(owner, "cashier")
    assert api("POST", "/people/offline-clock", other["token"], json={"id": nid, "kind": "in",
                                                                      "at": at.isoformat()}).status_code == 403
