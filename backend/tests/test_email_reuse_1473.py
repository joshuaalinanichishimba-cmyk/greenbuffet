"""1.47.3: the email of a removed (archived) account can be used again; an
email still held by a current account cannot. History stays with the old
account. Fictional people only."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import AuditLog, User
from test_auth_policy_147 import api, owner  # noqa: F401  (owner is a fixture)


def cashier(owner_token, address):
    r = api("POST", "/admin/users", owner_token, json={"name": f"Fictional Reuse {uuid.uuid4().hex[:4]}",
                                                      "email": address, "role_id": "cashier"})
    assert r.status_code == 201, r.text
    return r.json()


def test_email_of_a_removed_account_can_be_used_for_a_new_account(owner):
    address = f"reuse-{uuid.uuid4().hex[:6]}@test.zm"
    old = cashier(owner, address)
    assert api("POST", f"/team/{old['id']}/archive", owner, json={"reason": "left"}).status_code == 200
    new = api("POST", "/admin/users", owner, json={"name": "Fictional Manager Again", "email": address.upper(),
                                                   "role_id": "manager"})
    assert new.status_code == 201, new.text
    with SessionLocal() as db:
        kept = db.get(User, old["id"])
        assert kept is not None and kept.archived_at is not None and kept.email is None   # history row kept
        assert db.get(User, new.json()["id"]).email == address
        assert db.scalar(select(AuditLog).where(AuditLog.action == "Email released from a removed account",
                                                AuditLog.reference == old["id"]))


def test_email_of_a_current_account_is_never_taken(owner):
    address = f"keep-{uuid.uuid4().hex[:6]}@test.zm"
    held = cashier(owner, address)
    r = api("POST", "/admin/users", owner, json={"name": "Fictional Copycat", "email": address, "role_id": "cashier"})
    assert r.status_code == 409 and "active account" in r.json()["detail"]
    # Switched off is still current: not released either.
    assert api("PATCH", f"/admin/users/{held['id']}", owner, json={"is_active": False}).status_code == 200
    r = api("POST", "/admin/users", owner, json={"name": "Fictional Copycat", "email": address, "role_id": "cashier"})
    assert r.status_code == 409
    with SessionLocal() as db:
        assert db.get(User, held["id"]).email == address


def test_editing_an_email_to_a_removed_accounts_address_releases_it(owner):
    address = f"edit-{uuid.uuid4().hex[:6]}@test.zm"
    old = cashier(owner, address)
    assert api("POST", f"/team/{old['id']}/archive", owner, json={"reason": "left"}).status_code == 200
    other = cashier(owner, f"other-{uuid.uuid4().hex[:6]}@test.zm")
    r = api("PATCH", f"/admin/users/{other['id']}", owner, json={"email": address})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.get(User, other["id"]).email == address and db.get(User, old["id"]).email is None
