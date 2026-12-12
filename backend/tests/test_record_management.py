"""Correcting and removing records (1.42.0 record-management pass).

Each test uses its own records on the isolated test server.
Rules checked: drafts and waiting records can be edited or withdrawn;
anything already in the books is corrected by a reversal, never deleted;
something with history can be archived but not deleted; only unused things
can be deleted; permissions are enforced by the server.
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest

from test_money_flows import api, login, make_user, OWNER  # noqa: F401


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


@pytest.fixture(scope="module")
def setup(owner):
    return api("GET", "/expenses/setup", owner).json()


def expense(token, setup, amount, **extra):
    body = {"spent_on": date.today().isoformat(), "account_code": setup["categories"][0]["code"],
            "paid_from": setup["paid_from"][0]["code"], "payee": "Shop", "description": "Gas refill",
            "amount_ngwee": amount, "reference": uuid.uuid4().hex[:8]}
    body.update(extra)
    return api("POST", "/expenses", token, json=body), body


# ---- expenses ------------------------------------------------------------------------

def test_waiting_spending_can_be_edited_and_withdrawn_by_who_recorded_it(owner, setup):
    big = setup["approval_over_ngwee"] + 100
    r, body = expense(owner, setup, big)
    assert r.status_code == 201 and r.json()["status"] == "waiting", r.text
    e = r.json()
    body.update(description="Gas refill, two cylinders", amount_ngwee=big + 500)
    ed = api("PATCH", f"/expenses/{e['id']}", owner, json=body)
    assert ed.status_code == 200 and ed.json()["amount_ngwee"] == big + 500
    assert ed.json()["status"] == "waiting" and ed.json()["number"] == e["number"]
    # Someone who neither recorded it nor approves cannot touch it.
    cashier = make_user(owner, "cashier")
    assert api("PATCH", f"/expenses/{e['id']}", cashier["token"], json=body).status_code == 403
    w = api("POST", f"/expenses/{e['id']}/withdraw", owner, json={"reason": "Bought elsewhere"})
    assert w.status_code == 200 and w.json()["status"] == "withdrawn"
    assert api("PATCH", f"/expenses/{e['id']}", owner, json=body).status_code == 409


def test_spending_in_the_books_is_corrected_not_edited(owner, setup):
    r, body = expense(owner, setup, 1500)
    e = r.json()
    assert e["status"] == "posted"
    assert api("PATCH", f"/expenses/{e['id']}", owner, json=body).status_code == 409
    body.update(amount_ngwee=150, reason="Typed K15.00 instead of K1.50")
    c = api("POST", f"/expenses/{e['id']}/correct", owner, json=body)
    assert c.status_code == 201, c.text
    new = c.json()
    assert new["amount_ngwee"] == 150 and new["status"] == "posted" and e["number"] in new["description"]
    old = next(x for x in api("GET", "/expenses", owner).json() if x["id"] == e["id"])
    assert old["status"] == "voided" and "Corrected" in old["void_reason"]
    # A reason is required.
    r2, body2 = expense(owner, setup, 900)
    body2["reason"] = ""
    assert api("POST", f"/expenses/{r2.json()['id']}/correct", owner, json=body2).status_code == 422


def test_spending_categories_rename_archive_and_delete_only_when_unused(owner, setup):
    name = f"Generator fuel {uuid.uuid4().hex[:5]}"
    cat = api("POST", "/expenses/categories", owner, json={"name": name}).json()
    code = cat["code"]
    assert api("PATCH", f"/expenses/categories/{code}", owner, json={"name": name + " and oil"}).json()["name"].endswith("and oil")
    used = f"Cleaning {uuid.uuid4().hex[:5]}"
    ucode = api("POST", "/expenses/categories", owner, json={"name": used}).json()["code"]
    r, _ = expense(owner, setup, 500, account_code=ucode)
    assert r.status_code == 201, r.text
    refused = api("DELETE", f"/expenses/categories/{ucode}", owner)
    assert refused.status_code == 409 and "Archive" in refused.json()["detail"]
    assert api("POST", f"/expenses/categories/{ucode}/active", owner, json={"is_active": False}).json()["is_active"] is False
    offered = [c["code"] for c in api("GET", "/expenses/setup", owner).json()["categories"]]
    assert ucode not in offered, "an archived category is not offered for new spending"
    assert api("DELETE", f"/expenses/categories/{code}", owner).status_code == 204
    # The standard chart of accounts is not changed here.
    std = setup["categories"][0]["code"]
    assert api("DELETE", f"/expenses/categories/{std}", owner).status_code in (404, 409)


# ---- payroll drafts ------------------------------------------------------------------

def test_draft_payroll_can_leave_someone_out_and_be_cancelled(owner):
    import random
    from app.core.database import SessionLocal
    from app.models.people import PayrollRun
    period = f"{random.randint(2060, 2099)}-{random.randint(1, 12):02d}"
    r = api("POST", "/people/payroll/runs", owner, json={"period": period})
    assert r.status_code == 201, r.text
    run = r.json()
    assert len(run["payslips"]) >= 2
    first = run["payslips"][0]
    out = api("DELETE", f"/people/payroll/runs/{run['id']}/payslips/{first['id']}", owner)
    assert out.status_code == 200, out.text
    after = out.json()
    assert len(after["payslips"]) == len(run["payslips"]) - 1
    assert after["net_ngwee"] == sum(p["net_ngwee"] for p in after["payslips"])
    # A cashier cannot touch payroll.
    cashier = make_user(owner, "cashier")
    assert api("DELETE", f"/people/payroll/runs/{run['id']}", cashier["token"]).status_code == 403
    # Approved payroll is in the books and is never cancelled here.
    with SessionLocal() as db:
        db.get(PayrollRun, run["id"]).status = "approved"
        db.commit()
    assert api("DELETE", f"/people/payroll/runs/{run['id']}", owner).status_code == 409
    with SessionLocal() as db:
        db.get(PayrollRun, run["id"]).status = "draft"
        db.commit()
    assert api("DELETE", f"/people/payroll/runs/{run['id']}", owner).status_code == 204
    assert all(x["id"] != run["id"] for x in api("GET", "/people/payroll/runs", owner).json())


# ---- customers -----------------------------------------------------------------------

def _customer(phone_tail, stamps=0, orders=0, spent=0, name=""):
    from app.core.database import SessionLocal
    from app.models.customers import Customer
    with SessionLocal() as db:
        c = Customer(phone=f"260977{phone_tail}", name=name, stamps=stamps, orders_count=orders, spent_ngwee=spent)
        db.add(c)
        db.commit()
        return c.id


def test_customers_archive_restore_delete_unused_and_merge(owner):
    tail = uuid.uuid4().int % 1_000_000
    unused = _customer(f"{tail:06d}"[:6])
    assert api("DELETE", f"/customers/{unused}", owner).status_code == 204

    keep = _customer(f"{(tail + 1) % 1_000_000:06d}", stamps=2, orders=3, spent=9000, name="Mwila Banda")
    dup = _customer(f"{(tail + 2) % 1_000_000:06d}", stamps=1, orders=1, spent=3000)
    # Something with history cannot be deleted.
    refused = api("DELETE", f"/customers/{keep}", owner)
    assert refused.status_code == 409 and "Archive" in refused.json()["detail"]
    a = api("POST", f"/customers/{keep}/archive", owner, json={"archived": True})
    assert a.status_code == 200 and a.json()["archived"] is True
    listed = [c["id"] for c in api("GET", "/customers?limit=200", owner).json()]
    assert keep not in listed
    assert keep in [c["id"] for c in api("GET", "/customers?archived=true&limit=200", owner).json()]
    api("POST", f"/customers/{keep}/archive", owner, json={"archived": False})

    m = api("POST", f"/customers/{dup}/merge", owner, json={"into_id": keep})
    assert m.status_code == 200, m.text
    kept = m.json()
    assert kept["stamps"] == 3 and kept["orders_count"] == 4 and kept["spent_ngwee"] == 12000
    assert "Also used" in kept["note"]
    from app.core.database import SessionLocal
    from app.models.customers import Customer
    with SessionLocal() as db:
        assert db.get(Customer, dup) is None
    # A cashier may look customers up but not manage them.
    cashier = make_user(owner, "cashier")
    assert api("POST", f"/customers/{keep}/archive", cashier["token"], json={"archived": True}).status_code == 403


# ---- promotions, products, ingredients, suppliers, devices ------------------------------

def test_promotions_edit_and_delete_only_when_unused(owner):
    code = "T" + uuid.uuid4().hex[:6].upper()
    p = api("POST", "/dashboard/promotions", owner, json={"code": code, "kind": "percent", "value": 10}).json()
    e = api("PATCH", f"/dashboard/promotions/{p['id']}", owner, json={"label": "Lunch", "kind": "amount", "value": 500})
    assert e.status_code == 200 and e.json()["summary"].startswith("K5")
    from app.core.database import SessionLocal
    from app.models.business import Promotion
    used = api("POST", "/dashboard/promotions", owner, json={"code": code + "U", "kind": "percent", "value": 5}).json()
    with SessionLocal() as db:
        db.get(Promotion, used["id"]).uses = 1
        db.commit()
    assert api("DELETE", f"/dashboard/promotions/{used['id']}", owner).status_code == 409
    assert api("DELETE", f"/dashboard/promotions/{p['id']}", owner).status_code == 204


def test_products_duplicate_and_delete_only_when_never_sold(owner):
    products = api("GET", "/menu/products", owner).json()
    src = next(p for p in products if p["is_active"])
    d = api("POST", f"/menu/products/{src['id']}/duplicate", owner)
    assert d.status_code == 201, d.text
    copy = d.json()
    assert copy["is_active"] is False and copy["price_ngwee"] == src["price_ngwee"] and "(copy)" in copy["name"]
    assert api("DELETE", f"/menu/products/{copy['id']}", owner).status_code == 204
    # The source has been sold in the test database's orders.
    from app.core.database import SessionLocal
    from sqlalchemy import func, select
    from app.models.sales import OrderLine
    with SessionLocal() as db:
        sold = db.scalar(select(OrderLine.product_id).group_by(OrderLine.product_id).limit(1))
    refused = api("DELETE", f"/menu/products/{sold}", owner)
    assert refused.status_code == 409 and "Archive" in refused.json()["detail"]


def test_ingredients_and_suppliers_delete_only_when_unused(owner):
    i = api("POST", "/menu/ingredients", owner, json={"name": f"Test spice {uuid.uuid4().hex[:5]}", "unit": "g"})
    assert i.status_code == 201, i.text
    assert api("DELETE", f"/menu/ingredients/{i.json()['id']}", owner).status_code == 204
    s = api("POST", "/stock/suppliers", owner, json={"name": f"Test supplier {uuid.uuid4().hex[:5]}"})
    assert s.status_code == 201, s.text
    assert api("DELETE", f"/stock/suppliers/{s.json()['id']}", owner).status_code == 204
    from app.core.database import SessionLocal
    from sqlalchemy import select
    from app.models.stock import Purchase, StockMove
    with SessionLocal() as db:
        used_sup = db.scalar(select(Purchase.supplier_id).limit(1))
        used_ing = db.scalar(select(StockMove.ingredient_id).limit(1))
    if used_sup:
        assert api("DELETE", f"/stock/suppliers/{used_sup}", owner).status_code == 409
    if used_ing:
        assert api("DELETE", f"/menu/ingredients/{used_ing}", owner).status_code == 409


def test_devices_rename_and_remove_only_when_revoked_and_empty(owner):
    from app.core.database import SessionLocal
    from app.models.offline import OfflineDevice
    import datetime as dt
    with SessionLocal() as db:
        uid = db.scalar(__import__("sqlalchemy").select(__import__("app.models.access", fromlist=["User"]).User.id).limit(1))
        d = OfflineDevice(name="Old till", public_key="{}", key_print=uuid.uuid4().hex[:24], status="approved",
                          registered_by_id=uid, registered_by="t", registered_at=dt.datetime.now(dt.timezone.utc))
        db.add(d)
        db.commit()
        did = d.id
    r = api("PATCH", f"/offline/devices/{did}", owner, json={"name": "Counter till 2"})
    assert r.status_code == 200 and r.json()["name"] == "Counter till 2"
    assert api("POST", f"/offline/devices/{did}/remove", owner).status_code == 409     # still approved
    api("POST", f"/offline/devices/{did}/revoke", owner, json={"reason": "Replaced"})
    with SessionLocal() as db:
        db.get(OfflineDevice, did).reported_waiting = 2
        db.commit()
    assert api("POST", f"/offline/devices/{did}/remove", owner).status_code == 409     # sales waiting
    with SessionLocal() as db:
        db.get(OfflineDevice, did).reported_waiting = 0
        db.commit()
    assert api("POST", f"/offline/devices/{did}/remove", owner).status_code == 200
    listed = [x["id"] for x in api("GET", "/offline/devices", owner).json()["devices"]]
    assert did not in listed
