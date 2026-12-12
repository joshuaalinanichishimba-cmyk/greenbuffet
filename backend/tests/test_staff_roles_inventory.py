"""Business location everywhere, colleagues without email, extra roles, and the
store room grouped into categories (1.43.0).

Runs against the isolated test server. Each test makes its own records and
puts back any setting it changes.
"""
from __future__ import annotations

import io
import uuid

import pytest

from test_money_flows import api, login, make_user, OWNER  # noqa: F401


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


def person(owner, role):
    c = make_user(owner, role)
    c["id"] = api("GET", "/auth/me", c["token"]).json()["user"]["id"]
    return c


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), (40, 120, 60)).save(buf, "PNG")
    return buf.getvalue()


# ---- the business location, set once -----------------------------------------------

def test_changing_the_location_in_settings_changes_the_shop_and_receipt_details(owner):
    before = api("GET", "/settings", owner).json()["values"]
    try:
        r = api("PUT", "/settings", owner, json={"values": {"business_address": "Cairo Road, Lusaka"}})
        assert r.status_code == 200, r.text
        shop = api("GET", "/business", None).json()
        assert shop["location"] == "Cairo Road, Lusaka"
        assert shop["name"] == before["business_name"]
    finally:
        api("PUT", "/settings", owner, json={"values": {"business_address": before["business_address"]}})
    assert api("GET", "/business", None).json()["location"] == before["business_address"]


# ---- an owner looks after a colleague who has no email ----------------------------

@pytest.fixture(scope="module")
def no_email_cashier(owner):
    tag = uuid.uuid4().hex[:6]
    r = api("POST", "/admin/users", owner, json={"name": f"Chanda {tag}", "role_id": "cashier",
                                                 "username": f"chanda.{tag}"})
    assert r.status_code == 201, r.text
    assert not r.json().get("email")
    return r.json()["id"], tag


def test_owner_edits_name_phone_username_and_staff_number_without_email(owner, no_email_cashier):
    uid, tag = no_email_cashier
    r = api("PUT", f"/team/{uid}/details", owner, json={
        "name": f"Chanda Mulenga {tag}", "phone": "0977 123 456",
        "username": f"chanda.m{tag}", "employee_no": f"GB{tag}"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["name"] == f"Chanda Mulenga {tag}" and p["phone"] == "0977 123 456"
    assert p["username"] == f"chanda.m{tag}" and p["sign_in_staff_no"].lower() == f"gb{tag}"
    # Without email, at least one way to sign in must remain.
    bad = api("PUT", f"/team/{uid}/details", owner, json={"username": "", "employee_no": ""})
    assert bad.status_code == 422
    assert api("PUT", f"/team/{uid}/details", owner, json={"phone": "12"}).status_code == 422
    # Recorded with before and after.
    audit = api("GET", "/admin/audit?area=users&limit=20", owner).json()
    assert any(a["action"] == "Colleague's details changed" and a["reference"] == uid for a in audit)


def test_owner_adds_and_removes_a_colleagues_photo(owner, no_email_cashier):
    uid, _ = no_email_cashier
    r = api("POST", f"/team/{uid}/photo", owner, files={"file": ("me.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    assert api("GET", f"/team/{uid}", owner).json()["photo_id"] == r.json()["photo_id"]
    assert api("DELETE", f"/team/{uid}/photo", owner).status_code == 200
    assert api("GET", f"/team/{uid}", owner).json()["photo_id"] is None


def test_only_managers_edit_others_and_never_an_owner_or_themselves(owner, no_email_cashier):
    uid, _ = no_email_cashier
    cashier = person(owner, "cashier")
    assert api("PUT", f"/team/{uid}/details", cashier["token"], json={"phone": "0977000000"}).status_code == 403
    me = api("GET", "/profile/me", owner).json()["id"]
    assert api("PUT", f"/team/{me}/details", owner, json={"phone": "0977000000"}).status_code == 409


# ---- one person, more than one role ------------------------------------------------

def test_a_cashier_can_also_work_in_the_kitchen(owner):
    c = person(owner, "cashier")
    before = api("GET", "/auth/me", c["token"]).json()["permissions"]
    assert "kitchen.view" not in before
    r = api("PUT", f"/admin/users/{c['id']}/extra-roles", owner, json={"role_ids": ["kitchen"]})
    assert r.status_code == 200, r.text
    assert r.json()["extra_role_ids"] == ["kitchen"]
    # Old sessions end, so the change applies at once.
    assert api("GET", "/auth/me", c["token"]).status_code == 401
    token = login(c["email"], c["password"])
    perms = api("GET", "/auth/me", token).json()["permissions"]
    assert "kitchen.view" in perms and "pos.use" in perms
    assert api("GET", f"/team/{c['id']}", owner).json()["extra_roles"] == [{"id": "kitchen", "label": "Kitchen staff"}]
    # Taken away again.
    assert api("PUT", f"/admin/users/{c['id']}/extra-roles", owner, json={"role_ids": []}).status_code == 200
    token = login(c["email"], c["password"])
    assert "kitchen.view" not in api("GET", "/auth/me", token).json()["permissions"]


def test_extra_roles_never_add_owner_it_or_accounts_authority(owner):
    c = person(owner, "cashier")
    for role in ("owner", "accountant", "it", "manager"):
        r = api("PUT", f"/admin/users/{c['id']}/extra-roles", owner, json={"role_ids": [role]})
        assert r.status_code == 409, (role, r.text)
    # A cashier cannot give themselves (or anyone) extra roles.
    assert api("PUT", f"/admin/users/{c['id']}/extra-roles", c["token"],
               json={"role_ids": ["kitchen"]}).status_code == 403


# ---- the store room, grouped into categories ---------------------------------------

def test_inventory_categories_group_the_stock_list(owner):
    tag = uuid.uuid4().hex[:6]
    r = api("POST", "/menu/inventory-categories", owner, json={"name": f"Drinks {tag}"})
    assert r.status_code == 201, r.text
    cat = r.json()
    assert api("POST", "/menu/inventory-categories", owner, json={"name": f"drinks {tag}"}).status_code == 409
    item = api("POST", "/menu/ingredients", owner, json={
        "name": f"Coca-Cola 500ml {tag}", "unit": "bottle", "cost_ngwee": 750,
        "pack_name": "crate", "pack_size_milli": 24000, "category_id": cat["id"]})
    assert item.status_code == 201, item.text
    assert item.json()["category_name"] == f"Drinks {tag}"
    row = [x for x in api("GET", "/stock/levels", owner).json() if x["ingredient_id"] == item.json()["id"]][0]
    assert row["category_id"] == cat["id"] and row["status"] == "out"
    # A category with items cannot be deleted; it can be archived and renamed.
    assert api("DELETE", f"/menu/inventory-categories/{cat['id']}", owner).status_code == 409
    assert api("PATCH", f"/menu/inventory-categories/{cat['id']}", owner,
               json={"name": f"Soft drinks {tag}"}).json()["name"] == f"Soft drinks {tag}"
    assert api("POST", f"/menu/inventory-categories/{cat['id']}/active", owner,
               json={"active": False}).json()["is_active"] is False
    # An archived heading cannot be chosen for a new item.
    assert api("PATCH", f"/menu/ingredients/{item.json()['id']}", owner,
               json={"category_id": cat["id"]}).status_code == 409
    # Moving the item out empties it, and then it can be deleted.
    assert api("PATCH", f"/menu/ingredients/{item.json()['id']}", owner,
               json={"category_id": ""}).json()["category_id"] is None
    assert api("DELETE", f"/menu/inventory-categories/{cat['id']}", owner).status_code == 204
    api("DELETE", f"/menu/ingredients/{item.json()['id']}", owner)


def test_suggested_categories_are_headings_only_and_added_once(owner):
    first = api("POST", "/menu/inventory-categories/suggested", owner)
    assert first.status_code == 200, first.text
    names = [c["name"] for c in first.json()]
    assert "Packaging" in names
    again = api("POST", "/menu/inventory-categories/suggested", owner).json()
    assert len(again) == len(first.json())


def test_a_cashier_cannot_manage_store_room_categories(owner):
    c = person(owner, "cashier")
    assert api("POST", "/menu/inventory-categories", c["token"], json={"name": "Nope"}).status_code == 403
