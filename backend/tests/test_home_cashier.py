"""The cashier's home screen: my sales today, my unpaid orders, my recent
orders, and the orders ready at the pass.

Since 1.35.0 the totals are counted by the database and only orders with an
unfinished kitchen ticket are read for the pass, instead of the whole day's
trade. These tests pin down that the figures did not change in the process.
"""
import uuid

import pytest

from test_money_flows import api, make_user, order, pay


@pytest.fixture(scope="module")
def owner():
    from test_money_flows import OWNER, login
    return login(**OWNER)


@pytest.fixture(scope="module")
def till(owner):
    c = make_user(owner, "cashier")
    r = api("POST", "/sales/shifts", c["token"], key=True, json={"float_ngwee": 50000})
    assert r.status_code == 201, r.text
    return c


@pytest.fixture(scope="module")
def cooked(owner):
    """A menu item that makes a kitchen ticket when sold."""
    products = api("GET", "/menu/products", owner).json()
    for p in products:
        if p["is_active"] and p["price_ngwee"] > 0 and not p["option_groups"] and p.get("station", "kitchen") != "none":
            return p
    pytest.skip("no simple menu item")


def _home(token):
    r = api("GET", "/home/cashier", token)
    assert r.status_code == 200, r.text
    return r.json()


def _tickets_for(owner, order_id):
    return [t for t in api("GET", "/kitchen/tickets", owner).json() if t["order_id"] == order_id]


def test_my_totals_unpaid_and_recent(till, cooked):
    before = _home(till["token"])
    a = order(till["token"], cooked).json()
    pay(till["token"], a["id"], method="cash", amount_ngwee=a["total_ngwee"], tendered_ngwee=a["total_ngwee"])
    b = order(till["token"], cooked, qty=2).json()
    pay(till["token"], b["id"], method="cash", amount_ngwee=b["total_ngwee"], tendered_ngwee=b["total_ngwee"])
    unpaid = order(till["token"], cooked).json()

    after = _home(till["token"])
    assert after["my_orders"] == before["my_orders"] + 2
    assert after["my_sales_ngwee"] == before["my_sales_ngwee"] + a["total_ngwee"] + b["total_ngwee"]
    assert unpaid["id"] in [o["id"] for o in after["unpaid"]]
    assert len(after["unpaid"]) <= 5
    assert [o["id"] for o in after["recent"]][:3] == [unpaid["id"], b["id"], a["id"]]
    assert len(after["recent"]) <= 6
    assert after["shift"] is not None


def test_a_ready_order_waits_at_the_pass_and_leaves_when_served(owner, till, cooked):
    o = order(till["token"], cooked, customer_name=f"Pass {uuid.uuid4().hex[:4]}").json()
    pay(till["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"], tendered_ngwee=o["total_ngwee"])
    if not _tickets_for(owner, o["id"]):
        pytest.skip("this item makes no kitchen ticket")
    home = _home(till["token"])
    assert o["id"] not in [w["id"] for w in home["waiting"]]
    assert home["preparing"] >= 1

    r = api("POST", f"/kitchen/tickets/{o['id']}/status", owner, json={"status": "ready"})
    assert r.status_code == 200, r.text
    assert o["id"] in [w["id"] for w in _home(till["token"])["waiting"]]

    r = api("POST", f"/kitchen/tickets/{o['id']}/status", owner, json={"status": "served"})
    assert r.status_code == 200, r.text
    assert o["id"] not in [w["id"] for w in _home(till["token"])["waiting"]]


def test_another_cashiers_sales_are_not_mine(owner, till, cooked):
    other = make_user(owner, "cashier")
    api("POST", "/sales/shifts", other["token"], key=True, json={"float_ngwee": 10000})
    before = _home(till["token"])
    o = order(other["token"], cooked).json()
    pay(other["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"], tendered_ngwee=o["total_ngwee"])
    after = _home(till["token"])
    assert after["my_orders"] == before["my_orders"]
    assert after["my_sales_ngwee"] == before["my_sales_ngwee"]
