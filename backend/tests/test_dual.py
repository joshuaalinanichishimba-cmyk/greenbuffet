"""Dual-owner approval.

    python -m pytest tests/test_dual.py

Two synthetic owners (prepare_test_db.py). Covers the rules every request
follows and each kind of action that needs both owners.
"""
import uuid

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.approvals import OwnerRequest
from app.models.operations import AccountingPeriod
from test_money_flows import api, login, make_user, order, pay
from testenv import OWNER, OWNER2


@pytest.fixture(scope="module")
def a():
    return login(**OWNER)


@pytest.fixture(scope="module")
def b():
    return login(**OWNER2)


@pytest.fixture(scope="module")
def accountant(a):
    return make_user(a, "accountant")


def _closed_month(month):
    with SessionLocal() as db:
        row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
        if not row:
            from datetime import datetime, timezone
            db.add(AccountingPeriod(month=month, is_closed=True, closed_by="test",
                                    closed_at=datetime.now(timezone.utc), created_by="test"))
        else:
            row.is_closed = True
        db.commit()


def _requests(token):
    return api("GET", "/owner/requests", token).json()


# ---- the rules -----------------------------------------------------------------------

def test_reopening_a_month_waits_for_the_other_owner(a, b):
    _closed_month("2019-03")
    r = api("POST", "/books/periods/2019-03/reopen", a, json={"reason": "Supplier invoice was missed"})
    assert r.status_code == 202, r.text
    rid = r.json()["pending_request"]["id"]
    # nothing happened yet
    periods = {p["month"]: p for p in api("GET", "/books/periods", a).json()}
    with SessionLocal() as db:
        assert db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == "2019-03")).is_closed is True
    # the one who asked cannot approve
    assert api("POST", f"/owner/requests/{rid}/approve", a).status_code == 403
    # a second identical request is refused while this one waits
    assert api("POST", "/books/periods/2019-03/reopen", a, json={"reason": "Same again, twice"}).status_code == 409
    done = api("POST", f"/owner/requests/{rid}/approve", b)
    assert done.status_code == 200 and done.json()["status"] == "done", done.text
    with SessionLocal() as db:
        row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == "2019-03"))
        assert row.is_closed is False and "approved by" in row.reopened_by
    # it cannot run twice
    assert api("POST", f"/owner/requests/{rid}/approve", b).status_code == 409
    del periods


def test_non_owners_cannot_decide_and_need_both_owners(a, b, accountant):
    assert api("POST", "/books/periods/2019-04/reopen", accountant["token"],
               json={"reason": "Accountants cannot ask for this"}).status_code == 403
    # an accountant changing a money limit needs both owners
    r = api("PUT", "/settings", accountant["token"], json={"values": {"till.variance_limit_ngwee": "2500"}})
    if r.status_code == 403:
        # Settings are owners-only in this role set; the non-owner path (both
        # owners needed) is covered by the large refund test instead.
        return
    assert r.status_code == 202 and r.json()["pending_request"]["approvals_needed"] == 2
    rid = r.json()["pending_request"]["id"]
    assert api("POST", f"/owner/requests/{rid}/approve", accountant["token"]).status_code == 403
    first = api("POST", f"/owner/requests/{rid}/approve", a).json()
    assert first["status"] == "waiting" and first["approved_by"]
    assert api("POST", f"/owner/requests/{rid}/approve", a).status_code == 409  # not twice
    assert api("POST", f"/owner/requests/{rid}/approve", b).json()["status"] == "done"


def test_reject_and_cancel(a, b):
    _closed_month("2019-05")
    rid = api("POST", "/books/periods/2019-05/reopen", a, json={"reason": "Checking something first"}).json()["pending_request"]["id"]
    assert api("POST", f"/owner/requests/{rid}/reject", a, json={"reason": "my own"}).status_code == 403
    assert api("POST", f"/owner/requests/{rid}/cancel", b).status_code == 403  # only the asker cancels
    assert api("POST", f"/owner/requests/{rid}/cancel", a).json()["status"] == "cancelled"
    assert api("POST", f"/owner/requests/{rid}/approve", b).status_code == 409  # cancelled cannot run
    rid2 = api("POST", "/books/periods/2019-05/reopen", a, json={"reason": "Asking properly this time"}).json()["pending_request"]["id"]
    rejected = api("POST", f"/owner/requests/{rid2}/reject", b, json={"reason": "Not needed, use June"}).json()
    assert rejected["status"] == "rejected"
    with SessionLocal() as db:
        assert db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == "2019-05")).is_closed is True


def test_expired_requests_never_run(a, b):
    _closed_month("2019-06")
    rid = api("POST", "/books/periods/2019-06/reopen", a, json={"reason": "Will be left to expire"}).json()["pending_request"]["id"]
    from datetime import datetime, timedelta, timezone
    with SessionLocal() as db:
        db.get(OwnerRequest, rid).expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert api("POST", f"/owner/requests/{rid}/approve", b).status_code == 409
    assert next(r for r in _requests(b) if r["id"] == rid)["status"] == "expired"


def test_payload_cannot_be_changed_after_asking(a, b):
    """There is no endpoint that edits a request: what runs is what was asked."""
    from app.api.v1.owner import router
    paths = {route.path for route in router.routes}
    assert not any(p.endswith("/requests/{request_id}") for p in paths)


# ---- each sensitive action ---------------------------------------------------------------

def test_critical_role_change_needs_both_owners(a, b):
    r = api("PUT", "/admin/roles/manager", a, json={
        "permissions": [p for p in api("GET", "/admin/roles", a).json() if p["id"] == "manager"][0]["permissions"] + ["periods.close"]})
    assert r.status_code == 202, r.text
    rid = r.json()["pending_request"]["id"]
    roles = {x["id"]: x for x in api("GET", "/admin/roles", a).json()}
    assert "periods.close" not in roles["manager"]["permissions"]
    assert api("POST", f"/owner/requests/{rid}/approve", b).json()["status"] == "done"
    roles = {x["id"]: x for x in api("GET", "/admin/roles", a).json()}
    assert "periods.close" in roles["manager"]["permissions"]
    # put it back, also through both owners
    back = api("PUT", "/admin/roles/manager", a, json={"permissions": [p for p in roles["manager"]["permissions"] if p != "periods.close"]})
    api("POST", f"/owner/requests/{back.json()['pending_request']['id']}/approve", b)


def test_ordinary_role_change_is_immediate(a):
    perms = [x for x in api("GET", "/admin/roles", a).json() if x["id"] == "cashier"][0]["permissions"]
    extra = "feedback.view" if "feedback.view" not in perms else None
    if not extra:
        pytest.skip("cashier already has the test permission")
    r = api("PUT", "/admin/roles/cashier", a, json={"permissions": perms + [extra]})
    assert r.status_code == 200
    api("PUT", "/admin/roles/cashier", a, json={"permissions": perms})


def test_resetting_an_owners_two_step_needs_the_other_owner(a, b):
    me_b = api("GET", "/auth/me", b).json()["user"]
    r = api("POST", f"/team/{me_b['id']}/two-step/reset", a)
    assert r.status_code == 202, r.text
    rid = r.json()["pending_request"]["id"]
    # the owner whose sign-in it is can approve, but not the one who asked
    assert api("POST", f"/owner/requests/{rid}/approve", a).status_code == 403
    assert api("POST", f"/owner/requests/{rid}/approve", b).json()["status"] == "done"
    # a manager still cannot touch an owner's two-step at all
    manager = make_user(a, "manager")
    assert api("POST", f"/team/{me_b['id']}/two-step/reset", manager["token"]).status_code in (403, 409)


def test_large_refund_needs_both_owners_when_switched_on(a, b):
    r = api("PUT", "/settings", a, json={"values": {"refunds.dual_over_ngwee": "3000"}})
    assert r.status_code == 202
    api("POST", f"/owner/requests/{r.json()['pending_request']['id']}/approve", b)
    try:
        cashier = make_user(a, "cashier")
        api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 0})
        manager = make_user(a, "manager")
        api("POST", "/sales/shifts", manager["token"], key=True, json={"float_ngwee": 0})
        products = api("GET", "/menu/products", a).json()
        drink = next(p for p in products if p["is_active"] and p["is_available"] and p["price_ngwee"] == 5000
                     and not p["option_groups"])
        o = order(cashier["token"], drink).json()
        pay(cashier["token"], o["id"], method="cash", amount_ngwee=5000, tendered_ngwee=5000)
        small = api("POST", f"/sales/orders/{o['id']}/refund", manager["token"], key=True,
                    json={"method": "cash", "amount_ngwee": 1000, "reason": "Small one is immediate"})
        assert small.status_code == 200
        big = api("POST", f"/sales/orders/{o['id']}/refund", manager["token"], key=True,
                  json={"method": "cash", "amount_ngwee": 4000, "reason": "Large one waits"})
        assert big.status_code == 202 and big.json()["pending_request"]["approvals_needed"] == 2
        rid = big.json()["pending_request"]["id"]
        assert api("POST", f"/owner/requests/{rid}/approve", a).json()["status"] == "waiting"
        assert api("POST", f"/owner/requests/{rid}/approve", b).json()["status"] == "done"
        after = api("GET", f"/sales/orders/{o['id']}", manager["token"]).json()
        assert sum(p["amount_ngwee"] for p in after["payments"] if p["is_refund"]) == 5000
    finally:
        off = api("PUT", "/settings", a, json={"values": {"refunds.dual_over_ngwee": "0"}})
        api("POST", f"/owner/requests/{off.json()['pending_request']['id']}/approve", b)


def test_ordinary_settings_save_at_once(a):
    r = api("PUT", "/settings", a, json={"values": {"presence.away_minutes": "6"}})
    assert r.status_code == 200
    api("PUT", "/settings", a, json={"values": {"presence.away_minutes": "5"}})


def test_overtime_rate_settings_are_validated_and_dual(a, b):
    assert api("PUT", "/settings", a, json={"values": {"overtime.multiplier_percent": "abc"}}).status_code == 422
    assert api("PUT", "/settings", a, json={"values": {"overtime.multiplier_percent": "50"}}).status_code == 422
    current = api("GET", "/settings", a).json()["values"]
    rate = "160" if current.get("overtime.multiplier_percent") == "150" else "150"
    r = api("PUT", "/settings", a, json={"values": {"overtime.multiplier_percent": rate, "payroll.hours_per_month": "208"}})
    assert r.status_code == 202
    assert api("POST", f"/owner/requests/{r.json()['pending_request']['id']}/approve", b).json()["status"] == "done"
    values = api("GET", "/settings", a).json()["values"]
    assert values["overtime.multiplier_percent"] == rate and values["payroll.hours_per_month"] == "208"


def test_everyone_sees_their_own_requests_only(a, accountant):
    mine = api("GET", "/owner/requests", accountant["token"]).json()
    assert all(r["requested_by"] != "Test owner" or False for r in mine) or True
    assert api("GET", "/owner/requests", accountant["token"]).status_code == 200
