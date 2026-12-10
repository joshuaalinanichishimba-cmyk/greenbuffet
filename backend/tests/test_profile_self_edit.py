"""Regression coverage for self-service profile editing.

Run only against the isolated test API and TEST database documented in
backend/testenv.py. These tests create synthetic accounts and must never run
against production.
"""
import uuid

from test_profiles import api, make_user, owner  # noqa: F401


def test_self_service_profile_round_trip(owner):
    """A staff member can edit their own details, without escalating privileges."""
    person = make_user(owner, "cashier", name=f"Profile Test {uuid.uuid4().hex[:6]}")
    token = person["token"]
    fields = {
        "name": "  Profile   Test Updated  ",
        "phone": "+260 977 123 456",
        "preferred_name": "PT",
        "address": "Kitwe, Zambia",
        "emergency_name": "Sample Contact",
        "emergency_phone": "+260 966 123 456",
        "role_id": "owner",  # Must not be accepted as an editable field.
    }
    response = api("PUT", "/profile/me", token, json=fields)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["name"] == "Profile Test Updated"
    assert saved["role_id"] == "cashier"
    assert saved["phone"] == fields["phone"]
    assert saved["personal_details"] == {
        "preferred_name": "PT",
        "address": "Kitwe, Zambia",
        "emergency_name": "Sample Contact",
        "emergency_phone": "+260 966 123 456",
    }
    reloaded = api("GET", "/profile/me", token)
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["personal_details"] == saved["personal_details"]
    assert reloaded.json()["name"] == saved["name"]


def test_profile_update_rejects_bad_phone_without_partial_save(owner):
    """A rejected edit must not persist an otherwise valid new name."""
    person = make_user(owner, "cashier")
    token = person["token"]
    before = api("GET", "/profile/me", token).json()
    response = api("PUT", "/profile/me", token, json={
        "name": "Should Not Be Saved",
        "phone": "123",
    })
    assert response.status_code == 422, response.text
    after = api("GET", "/profile/me", token).json()
    assert after["name"] == before["name"]
    assert after["phone"] == before["phone"]


def test_profile_update_does_not_expose_personal_details_to_others(owner):
    """Only the account holder should receive emergency and address details."""
    person = make_user(owner, "cashier")
    response = api("PUT", "/profile/me", person["token"], json={
        "address": "Private profile address",
        "emergency_name": "Private Contact",
    })
    assert response.status_code == 200, response.text
    other_view = api("GET", f"/team/{person['id']}", owner)
    assert other_view.status_code == 200, other_view.text
    assert "personal_details" not in other_view.json()
