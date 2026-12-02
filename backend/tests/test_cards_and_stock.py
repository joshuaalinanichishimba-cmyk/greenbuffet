"""Card machines, payments taken twice at once, counted stock and the
shopping list, against the isolated test server.

    python -m pytest tests/test_cards_and_stock.py

Card machines are listed by the business; the cashier keys the amount into
the machine and types the approval code from its slip. Nothing here talks to
a bank. Every machine a test adds is switched off again at the end, so other
tests still take card payments without choosing a machine.
"""
import threading
import uuid

import pytest

from test_money_flows import api, cashier, drink, make_user, manager, order, owner, pay  # noqa: F401


@pytest.fixture
def machines(owner):  # noqa: F811
    made = []

    def add(name, **extra):
        r = api("POST", "/sales/card-terminals", owner,
                json={"name": f"{name} {uuid.uuid4().hex[:5]}", "bank": "Test bank", **extra})
        assert r.status_code == 201, r.text
        made.append(r.json())
        return r.json()
    yield add
    for m in made:
        api("PATCH", f"/sales/card-terminals/{m['id']}", owner,
            json={"name": m["name"], "bank": m["bank"], "terminal_number": m["terminal_number"], "is_active": False})


def card(token, order_id, code, terminal_id=None, amount=None, o=None):
    body = {"method": "card", "amount_ngwee": amount, "reference": code, "confirmed": True}
    if terminal_id:
        body["terminal_id"] = terminal_id
    return pay(token, order_id, **body)


# ---- card machines ----------------------------------------------------------

def test_the_approval_code_must_look_like_one(cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    for bad in ("", "12", "slip says ok", "1234567890123"):
        r = card(cashier["token"], o["id"], bad, amount=o["total_ngwee"])
        assert r.status_code == 422, bad


def test_one_machine_is_chosen_for_the_cashier(owner, cashier, drink, machines):  # noqa: F811
    m = machines("Counter")
    o = order(cashier["token"], drink).json()
    code = uuid.uuid4().hex[:6].upper()
    r = card(cashier["token"], o["id"], code, amount=o["total_ngwee"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paid"


def test_two_machines_mean_choosing_one_and_a_slip_is_never_typed_twice(owner, cashier, drink, machines):  # noqa: F811
    a, b = machines("Front"), machines("Back")
    o1, o2, o3 = (order(cashier["token"], drink).json() for _ in range(3))
    code = uuid.uuid4().hex[:6].upper()
    unchosen = card(cashier["token"], o1["id"], code, amount=o1["total_ngwee"])
    assert unchosen.status_code == 422 and "Choose which card machine" in unchosen.json()["detail"]
    assert card(cashier["token"], o1["id"], code, a["id"], o1["total_ngwee"]).status_code == 200
    twice = card(cashier["token"], o2["id"], code, a["id"], o2["total_ngwee"])
    assert twice.status_code == 409 and "never typed in twice" in twice.json()["detail"]
    # The same short code from a different machine is a different payment.
    assert card(cashier["token"], o3["id"], code, b["id"], o3["total_ngwee"]).status_code == 200
    totals = api("GET", "/sales/card-terminals/totals", owner).json()["machines"]
    by_id = {t["terminal_id"]: t for t in totals}
    assert by_id[a["id"]]["payments"] == 1 and by_id[a["id"]]["taken_ngwee"] == o1["total_ngwee"]
    assert by_id[b["id"]]["payments"] == 1


def test_a_machine_that_was_retired_cannot_be_used(owner, cashier, drink, machines):  # noqa: F811
    a, b = machines("Old"), machines("New")
    api("PATCH", f"/sales/card-terminals/{a['id']}", owner,
        json={"name": a["name"], "bank": a["bank"], "terminal_number": "", "is_active": False})
    o = order(cashier["token"], drink).json()
    r = card(cashier["token"], o["id"], uuid.uuid4().hex[:6].upper(), a["id"], o["total_ngwee"])
    assert r.status_code == 422 and "not in use" in r.json()["detail"]


def test_only_managers_and_owners_list_the_machines(cashier):  # noqa: F811
    r = api("POST", "/sales/card-terminals", cashier["token"], json={"name": "Mine", "bank": "x"})
    assert r.status_code == 403


def test_card_cannot_pay_more_than_owed(cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = card(cashier["token"], o["id"], uuid.uuid4().hex[:6].upper(), amount=o["total_ngwee"] + 100)
    assert r.status_code == 422


# ---- the same order paid from two places at once -------------------------------

def test_two_tills_paying_the_same_order_at_once_take_it_once(cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    results = []

    def go():
        results.append(pay(cashier["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"],
                           tendered_ngwee=o["total_ngwee"]).status_code)
    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results).count(200) == 1, results
    after = api("GET", f"/sales/orders/{o['id']}", cashier["token"]).json()
    assert after["paid_ngwee"] == o["total_ngwee"] and after["outstanding_ngwee"] == 0


# ---- counted stock and packs --------------------------------------------------

def test_drinks_and_eggs_are_counted_and_packs_are_remembered(owner):  # noqa: F811
    name = f"Test cola {uuid.uuid4().hex[:5]}"
    made = api("POST", "/menu/ingredients", owner, json={
        "name": name, "unit": "bottle", "cost_ngwee": 1000, "pack_name": "crate", "pack_size_milli": 24000})
    assert made.status_code == 201, made.text
    assert made.json()["pack_name"] == "crate" and made.json()["pack_size_milli"] == 24000
    # A pack of one, or a pack with no name, is refused.
    bad = api("POST", "/menu/ingredients", owner, json={
        "name": name + " x", "unit": "bottle", "pack_name": "crate", "pack_size_milli": 1000})
    assert bad.status_code == 422
    unknown = api("POST", "/menu/ingredients", owner, json={"name": name + " y", "unit": "crates"})
    assert unknown.status_code == 422
    # Three bottles counted on the shelf are 3000 thousandths.
    counted = api("POST", "/stock/count", owner, json={"ingredient_id": made.json()["id"], "counted_milli": 3000})
    assert counted.status_code == 200 and counted.json()["quantity_milli"] == 3000
    # With stock recorded in bottles, it cannot become kilograms.
    switched = api("PATCH", f"/menu/ingredients/{made.json()['id']}", owner, json={"unit": "kg"})
    assert switched.status_code == 409 and "new item" in switched.json()["detail"]
    # Bottles to cans is still a count, so it is allowed.
    assert api("PATCH", f"/menu/ingredients/{made.json()['id']}", owner, json={"unit": "can"}).status_code == 200


# ---- the shopping list ----------------------------------------------------------

def _ingredient(owner, unit="each", **extra):  # noqa: F811
    r = api("POST", "/menu/ingredients", owner, json={
        "name": f"Shop item {uuid.uuid4().hex[:6]}", "unit": unit, "cost_ngwee": 500, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_low_stock_is_suggested_and_people_control_the_list(owner, cashier):  # noqa: F811
    eggs = _ingredient(owner, "each", pack_name="tray", pack_size_milli=30000)
    api("POST", "/stock/count", owner, json={"ingredient_id": eggs["id"], "counted_milli": 5000})
    api("POST", "/stock/reorder-level", owner, json={"ingredient_id": eggs["id"], "reorder_milli": 20000})
    listed = api("GET", "/stock/shopping", owner).json()
    s = next(x for x in listed["suggestions"] if x["ingredient_id"] == eggs["id"])
    # Back up to twice the warning level (40), so 35 more, rounded up to whole trays of 30.
    assert s["suggest_milli"] == 60000
    # A cashier can read the list but not change it.
    assert api("POST", "/stock/shopping", cashier["token"], json={"name": "Soap", "quantity_milli": 1000}).status_code == 403
    after = api("POST", "/stock/shopping", owner, json={"ingredient_id": eggs["id"], "quantity_milli": 30000}).json()
    line = next(x for x in after["items"] if x["ingredient_id"] == eggs["id"])
    assert not any(x["ingredient_id"] == eggs["id"] for x in after["suggestions"])
    # Adding the same thing again adds to the amount, never a second line.
    after = api("POST", "/stock/shopping", owner, json={"ingredient_id": eggs["id"], "quantity_milli": 30000}).json()
    assert [x["quantity_milli"] for x in after["items"] if x["ingredient_id"] == eggs["id"]] == [60000]
    # Something that is not a stock item.
    after = api("POST", "/stock/shopping", owner, json={"name": "Washing-up liquid", "quantity_milli": 2000,
                                                        "unit_text": "bottles"}).json()
    soap = next(x for x in after["items"] if x["name"] == "Washing-up liquid" and x["ingredient_id"] is None)
    assert soap["estimate_ngwee"] is None
    # Change an amount, tick one off, take one off.
    changed = api("PATCH", f"/stock/shopping/{line['id']}", owner, json={"quantity_milli": 90000}).json()
    assert [x["quantity_milli"] for x in changed["items"] if x["id"] == line["id"]] == [90000]
    assert api("PATCH", f"/stock/shopping/{line['id']}", owner, json={"quantity_milli": 0}).status_code == 422
    bought = api("POST", f"/stock/shopping/{line['id']}/bought", owner).json()
    assert not any(x["id"] == line["id"] for x in bought["items"])
    gone = api("POST", f"/stock/shopping/{soap['id']}/remove", owner).json()
    assert not any(x["id"] == soap["id"] for x in gone["items"])
    # A line already ticked off cannot be ticked twice.
    assert api("POST", f"/stock/shopping/{line['id']}/bought", owner).status_code == 404
    # Ticking off does not change stock: that happens when the delivery comes in.
    level = next(x for x in api("GET", "/stock/levels", owner).json() if x["ingredient_id"] == eggs["id"])
    assert level["quantity_milli"] == 5000


def test_add_all_running_low_in_one_go(owner):  # noqa: F811
    item = _ingredient(owner, "kg")
    api("POST", "/stock/count", owner, json={"ingredient_id": item["id"], "counted_milli": 500})
    api("POST", "/stock/reorder-level", owner, json={"ingredient_id": item["id"], "reorder_milli": 2000})
    after = api("POST", "/stock/shopping/suggested", owner).json()
    line = next(x for x in after["items"] if x["ingredient_id"] == item["id"])
    assert line["quantity_milli"] == 4000  # 3.5 kg needed, rounded up to whole kilograms
    assert not after["suggestions"]
    api("POST", f"/stock/shopping/{line['id']}/remove", owner)
