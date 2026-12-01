"""Stage 28: spending, month end, food safety, equipment, use-by labels, the
rota, till handover and the owner's reports.

    python -m pytest tests/test_operations.py

Runs against the test server and its test database. Month-end tests close a
month far in the past (January 2020) so they never touch the months the other
suites use, and reopen it afterwards.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from test_money_flows import OWNER, api, login, make_user

LUSAKA = timezone(timedelta(hours=2))
today = lambda: datetime.now(LUSAKA).date()


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


@pytest.fixture(scope="module")
def manager(owner):
    return make_user(owner, "manager")


@pytest.fixture(scope="module")
def accountant(owner):
    return make_user(owner, "accountant")


@pytest.fixture(scope="module")
def cashier(owner):
    return make_user(owner, "cashier")


@pytest.fixture(scope="module")
def limit(owner):
    return api("GET", "/expenses/setup", owner).json()["approval_over_ngwee"]


def expense(token, amount, **extra):
    body = {"spent_on": today().isoformat(), "account_code": "6120", "paid_from": "1005", "payee": "Gas shop",
            "description": "Gas refill for the kitchen", "amount_ngwee": amount, **extra}
    return api("POST", "/expenses", token, json=body)


# ---- spending ---------------------------------------------------------------

def test_small_spending_goes_straight_into_the_books(manager, limit):
    r = expense(manager["token"], min(limit, 15000))
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["status"] == "posted" and e["journal_number"]
    assert e["account_name"] == "Gas" and e["paid_from_name"] == "Cash in the safe"


def test_large_spending_waits_and_cannot_be_approved_by_whoever_recorded_it(manager, accountant, limit):
    r = expense(manager["token"], limit + 100)
    assert r.status_code == 201 and r.json()["status"] == "waiting" and not r.json()["journal_number"]
    eid = r.json()["id"]
    own = api("POST", f"/expenses/{eid}/approve", manager["token"], json={})
    assert own.status_code == 403
    ok = api("POST", f"/expenses/{eid}/approve", accountant["token"], json={"note": "Receipt seen"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "posted" and ok.json()["decided_by"] and ok.json()["journal_number"]
    again = api("POST", f"/expenses/{eid}/approve", accountant["token"], json={})
    assert again.status_code == 409


def test_rejecting_needs_a_reason(manager, accountant, limit):
    eid = expense(manager["token"], limit + 200).json()["id"]
    assert api("POST", f"/expenses/{eid}/reject", accountant["token"], json={"note": ""}).status_code == 422
    r = api("POST", f"/expenses/{eid}/reject", accountant["token"], json={"note": "No receipt attached"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"


def test_the_same_receipt_cannot_be_claimed_twice(manager):
    ref = "R-" + uuid.uuid4().hex[:6]
    assert expense(manager["token"], 1000, reference=ref).status_code == 201
    second = expense(manager["token"], 1000, reference=ref)
    assert second.status_code == 409 and "already" in second.json()["detail"]


def test_voiding_takes_it_back_out_with_a_mirror_entry(manager, accountant):
    eid = expense(manager["token"], 2500).json()["id"]
    short = api("POST", f"/expenses/{eid}/void", accountant["token"], json={"reason": "x"})
    assert short.status_code == 422
    r = api("POST", f"/expenses/{eid}/void", accountant["token"], json={"reason": "Recorded twice by mistake"})
    assert r.status_code == 200 and r.json()["status"] == "voided"
    journal = api("GET", "/books/journal", accountant["token"]).json()
    assert any("Voids" in j["memo"] and r.json()["number"] in j["memo"] for j in journal)


def test_spending_rules(manager, cashier):
    assert expense(cashier["token"], 1000).status_code == 403
    wrong_account = expense(manager["token"], 1000, account_code="6000")  # wages come from payroll
    assert wrong_account.status_code == 422
    drawer = expense(manager["token"], 1000, paid_from="1000")  # the drawer is petty cash at the till
    assert drawer.status_code == 422
    future = expense(manager["token"], 1000, spent_on=(today() + timedelta(days=2)).isoformat())
    assert future.status_code == 422


# ---- month end ----------------------------------------------------------------

def test_month_end_locks_the_month_and_only_an_owner_reopens(owner, accountant, manager):
    month = "2020-01"
    listed = api("GET", "/books/periods", accountant["token"])
    assert listed.status_code == 200 and len(listed.json()) == 12
    current = listed.json()[0]
    assert current["can_close"] is False and any("not ended" in b for b in current["blockers"])
    assert api("POST", f"/books/periods/{today():%Y-%m}/close", accountant["token"]).status_code == 409

    r = api("POST", f"/books/periods/{month}/close", accountant["token"])
    assert r.status_code == 200, r.text
    assert r.json()["is_closed"] is True
    try:
        # a hand-written entry into the closed month is refused
        entry = api("POST", "/books/journal", accountant["token"], json={
            "entry_date": "2020-01-15", "memo": "Test into a closed month", "reference": "",
            "lines": [{"account_code": "6900", "debit_ngwee": 100, "credit_ngwee": 0, "memo": ""},
                      {"account_code": "1005", "debit_ngwee": 0, "credit_ngwee": 100, "memo": ""}]})
        assert entry.status_code == 422 and "closed" in entry.json()["detail"]
        # and so is spending dated in it
        old = expense(manager["token"], 1000, spent_on="2020-01-20")
        assert old.status_code == 409 and "closed" in old.json()["detail"]
        # a manager cannot close or reopen
        assert api("POST", f"/books/periods/{month}/reopen", manager["token"], json={"reason": "Want to fix something"}).status_code == 403
        # an accountant can close but not reopen
        assert api("POST", f"/books/periods/{month}/reopen", accountant["token"], json={"reason": "Want to fix something"}).status_code == 403
        assert api("POST", f"/books/periods/{month}/reopen", owner, json={"reason": "short"}).status_code == 422
    finally:
        # Reopening needs both owners (stage 28B): one asks, the other approves.
        from testenv import OWNER2
        back = api("POST", f"/books/periods/{month}/reopen", owner, json={"reason": "Test finished, reopening"})
        assert back.status_code == 202, back.text
        done = api("POST", f"/owner/requests/{back.json()['pending_request']['id']}/approve", login(**OWNER2))
        assert done.status_code == 200 and done.json()["status"] == "done"


# ---- checklists ---------------------------------------------------------------

def test_checklist_items_must_be_ticked_or_explained(cashier, manager):
    lists = api("GET", "/safety/checklists", cashier["token"]).json()
    opening = next(t for t in lists if t["timing"] == "opening")
    n = len(opening["items"])
    bad = api("POST", f"/safety/checklists/{opening['id']}/runs", cashier["token"],
              json={"results": [{"done": True}] * (n - 1) + [{"done": False, "note": ""}]})
    assert bad.status_code == 422
    wrong_count = api("POST", f"/safety/checklists/{opening['id']}/runs", cashier["token"],
                      json={"results": [{"done": True}]})
    assert wrong_count.status_code == 409
    ok = api("POST", f"/safety/checklists/{opening['id']}/runs", cashier["token"],
             json={"results": [{"done": True}] * (n - 1) + [{"done": False, "note": "Sanitiser ran out, ordered"}]})
    assert ok.status_code == 201 and ok.json()["all_done"] is False
    today_view = api("GET", "/safety/today", cashier["token"]).json()
    assert any(c["id"] == opening["id"] and c["done_by"] for c in today_view["checklists"])
    # only a manager changes the list
    assert api("POST", "/safety/checklists", cashier["token"],
               json={"name": "Mine", "timing": "opening", "items": ["a"]}).status_code == 403
    made = api("POST", "/safety/checklists", manager["token"],
               json={"name": "Blender clean " + uuid.uuid4().hex[:4], "timing": "cleaning", "items": ["Rinse", "Sanitise"]})
    assert made.status_code == 201


# ---- equipment and temperatures --------------------------------------------------

@pytest.fixture(scope="module")
def fridge(manager):
    r = api("POST", "/safety/equipment", manager["token"],
            json={"name": "Test fridge " + uuid.uuid4().hex[:4], "kind": "fridge", "location": "Kitchen"})
    assert r.status_code == 201, r.text
    assert r.json()["temp_min"] == 0 and r.json()["temp_max"] == 5  # filled in for a fridge
    return r.json()


def test_a_reading_in_range_is_recorded(cashier, fridge):
    r = api("POST", f"/safety/equipment/{fridge['id']}/readings", cashier["token"], json={"celsius": 3.4})
    assert r.status_code == 201 and r.json()["in_range"] is True and r.json()["celsius"] == 3.4


def test_out_of_range_needs_what_was_done(cashier, fridge):
    bare = api("POST", f"/safety/equipment/{fridge['id']}/readings", cashier["token"], json={"celsius": 9})
    assert bare.status_code == 422 and "outside the safe range" in bare.json()["detail"]
    r = api("POST", f"/safety/equipment/{fridge['id']}/readings", cashier["token"],
            json={"celsius": 9, "action": "Door left open; closed it, moved milk to the other fridge"})
    assert r.status_code == 201 and r.json()["in_range"] is False
    eq = next(e for e in api("GET", "/safety/equipment", cashier["token"]).json() if e["id"] == fridge["id"])
    assert eq["last_in_range"] is False and eq["reading_due"] is False


def test_faults_mark_the_equipment_and_a_manager_closes_them(cashier, manager, fridge):
    r = api("POST", f"/safety/equipment/{fridge['id']}/faults", cashier["token"],
            json={"description": "Compressor very loud", "out_of_service": False})
    assert r.status_code == 201
    eq = next(e for e in api("GET", "/safety/equipment", cashier["token"]).json() if e["id"] == fridge["id"])
    assert eq["state"] == "fault" and eq["open_faults"] == 1
    assert api("POST", f"/safety/faults/{r.json()['id']}/fix", cashier["token"], json={"note": "fixed"}).status_code == 403
    fixed = api("POST", f"/safety/faults/{r.json()['id']}/fix", manager["token"], json={"note": "Technician serviced it"})
    assert fixed.status_code == 200 and fixed.json()["status"] == "fixed"
    eq = next(e for e in api("GET", "/safety/equipment", cashier["token"]).json() if e["id"] == fridge["id"])
    assert eq["state"] == "working"


def test_equipment_without_a_range_is_not_read(manager, cashier):
    r = api("POST", "/safety/equipment", manager["token"], json={"name": "Blender " + uuid.uuid4().hex[:4], "kind": "blender"})
    assert r.status_code == 201 and r.json()["holds_food"] is False
    assert api("POST", f"/safety/equipment/{r.json()['id']}/readings", cashier["token"], json={"celsius": 20}).status_code == 409
    bad = api("POST", "/safety/equipment", manager["token"], json={"name": "Odd", "kind": "fridge", "temp_min": 8, "temp_max": 2})
    assert bad.status_code == 422


# ---- use-by labels ---------------------------------------------------------------

def test_use_by_labels(cashier):
    r = api("POST", "/safety/use-by", cashier["token"], json={"item": "Cut mango", "quantity": "2 tubs", "hours": 24})
    assert r.status_code == 201 and r.json()["state"] == "fine"
    soon = api("POST", "/safety/use-by", cashier["token"], json={"item": "Cooked rice", "hours": 1})
    assert soon.json()["state"] == "soon"
    used = api("POST", f"/safety/use-by/{r.json()['id']}/close", cashier["token"], json={"outcome": "used"})
    assert used.status_code == 200 and used.json()["status"] == "used"
    assert api("POST", f"/safety/use-by/{r.json()['id']}/close", cashier["token"], json={"outcome": "used"}).status_code == 409
    past = api("POST", "/safety/use-by", cashier["token"],
               json={"item": "Old", "use_by": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()})
    assert past.status_code == 422


# ---- the rota --------------------------------------------------------------------

def _employee_for(owner, person):
    me = api("GET", "/auth/me", person["token"]).json()["user"]
    found = [e for e in api("GET", "/people/employees", owner).json() if e.get("user_id") == me["id"]]
    if found:
        return found[0]
    r = api("POST", "/people/employees", owner, json={"name": me["name"] + " " + uuid.uuid4().hex[:3],
                                                       "basic_ngwee": 300000, "user_id": me["id"]})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_rota_planning_and_who_sees_what(owner, manager, cashier):
    emp = _employee_for(owner, cashier)
    day = today() + timedelta(days=2)
    r = api("POST", "/rota", manager["token"], json={"employee_id": emp["id"], "day": day.isoformat(),
                                                    "starts": "07:30", "ends": "15:00", "station": "Till"})
    assert r.status_code == 201, r.text
    assert r.json()["state"] == "upcoming"
    clash = api("POST", "/rota", manager["token"], json={"employee_id": emp["id"], "day": day.isoformat(),
                                                        "starts": "12:00", "ends": "18:00"})
    assert clash.status_code == 409
    bad_time = api("POST", "/rota", manager["token"], json={"employee_id": emp["id"], "day": day.isoformat(),
                                                           "starts": "25:00", "ends": "18:00"})
    assert bad_time.status_code == 422
    assert api("POST", "/rota", cashier["token"], json={"employee_id": emp["id"], "day": day.isoformat(),
                                                       "starts": "16:00", "ends": "18:00"}).status_code == 403
    mine = api("GET", f"/rota?start={day.isoformat()}", cashier["token"]).json()
    assert mine and all(s["employee_id"] == emp["id"] for s in mine)
    assert api("DELETE", f"/rota/{r.json()['id']}", manager["token"]).status_code == 204


def test_copying_a_week_skips_clashes(owner, manager, cashier):
    emp = _employee_for(owner, cashier)
    base = today() + timedelta(days=21)
    monday = base - timedelta(days=base.weekday())
    api("POST", "/rota", manager["token"], json={"employee_id": emp["id"], "day": monday.isoformat(),
                                                "starts": "08:00", "ends": "12:00"})
    first = api("POST", "/rota/copy-week", manager["token"],
                json={"from_week": monday.isoformat(), "to_week": (monday + timedelta(days=7)).isoformat()})
    assert first.status_code == 200 and first.json()["added"] >= 1
    second = api("POST", "/rota/copy-week", manager["token"],
                 json={"from_week": monday.isoformat(), "to_week": (monday + timedelta(days=7)).isoformat()})
    assert second.json()["added"] == 0 and second.json()["skipped"] >= 1


# ---- till handover -----------------------------------------------------------------

def test_handover_closes_one_till_and_opens_the_next_with_the_count(owner):
    a = make_user(owner, "cashier")
    b = make_user(owner, "cashier")
    shift = api("POST", "/sales/shifts", a["token"], key=True, json={"float_ngwee": 30000}).json()
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"])
    held = api("POST", "/sales/orders", a["token"], key=True, json={"lines": [{"product_id": drink["id"], "quantity": 1}]})
    assert held.status_code == 201, held.text

    wrong = api("POST", f"/sales/shifts/{shift['id']}/handover", a["token"],
                json={"counted_ngwee": 30000, "incoming": {"email": b["email"], "password": "not it"}})
    assert wrong.status_code == 403
    self_ = api("POST", f"/sales/shifts/{shift['id']}/handover", a["token"],
                json={"counted_ngwee": 30000, "incoming": {"email": a["email"], "password": a["password"]}})
    assert self_.status_code == 403
    short = api("POST", f"/sales/shifts/{shift['id']}/handover", a["token"],
                json={"counted_ngwee": 10000, "incoming": {"email": b["email"], "password": b["password"]}})
    assert short.status_code == 409 and "short" in short.json()["detail"]
    still = api("GET", "/sales/shifts/current", a["token"]).json()
    assert still and still["id"] == shift["id"]  # nothing changed

    r = api("POST", f"/sales/shifts/{shift['id']}/handover", a["token"],
            json={"counted_ngwee": 30000, "incoming": {"email": b["email"], "password": b["password"]}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["closed"]["is_open"] is False and out["closed"]["variance_ngwee"] == 0
    assert out["opened"]["is_open"] is True and out["opened"]["float_ngwee"] == 30000
    assert out["orders_moved"] == 1
    mine = api("GET", "/sales/shifts/current", b["token"]).json()
    assert mine["id"] == out["opened"]["id"]
    order = api("GET", f"/sales/orders/{held.json()['id']}", b["token"]).json()
    assert order["status"] == "open"


# ---- reports ---------------------------------------------------------------------

def test_new_reports(owner, manager):
    for rid in ("discounts", "spending", "temperatures", "checklists"):
        r = api("GET", f"/reports/{rid}?days=30", owner)
        assert r.status_code == 200, (rid, r.text)
        assert r.json()["headings"]
    temps = api("GET", "/reports/temperatures?days=2", owner).json()
    assert any(row[3] == "NO" for row in temps["rows"])
    csv = api("GET", "/reports/discounts/download?fmt=csv&days=30", owner)
    assert csv.status_code == 200


def test_owner_security_summary(owner, manager):
    r = api("GET", "/owner/security-summary", owner)
    assert r.status_code == 200, r.text
    s = r.json()
    assert {"warnings", "failed_sign_ins", "accounts", "two_step", "sessions"} <= s.keys()
    assert s["two_step"]["required"] >= 1
    assert api("GET", "/owner/security-summary", manager["token"]).status_code == 403
