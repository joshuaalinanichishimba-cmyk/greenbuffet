"""Where the integration tests send their requests, and as whom.

Both come from the environment, never from the code: the API must be the
isolated test server (checked by safety.validate_test_target before any test
runs), and the owner password is the one prepare_test_db.py gave the
synthetic database. Nothing here can reach a real restaurant's data.
"""
import os

BASE = os.environ.get("GB_BASE", "http://127.0.0.1:18000/api/v1")
OWNER = {"email": os.environ.get("GB_EMAIL", "owner@greenbuffet.zm"), "password": os.environ.get("GB_PASSWORD", "")}
OWNER2 = {"email": os.environ.get("GB_EMAIL2", "owner2@greenbuffet.zm"), "password": os.environ.get("GB_PASSWORD", "")}


def temporary_password(created: dict, owner_token: str) -> str:
    """A temporary password for an account a test just made.

    Cashier and kitchen accounts get one on screen when they are made.
    Owner and management accounts (Manager, Accountant, Business Analyst, IT)
    never do: they are invited by email (1.47.2) and Reset password emails
    them a link (1.47.4). For those, this fixture puts a known temporary
    password straight into the isolated test database, as if the person had
    used their link; the account still has to choose a new password and,
    for management, still signs in with the emailed code."""
    if created.get("temporary_password"):
        return created["temporary_password"]
    import secrets as _s
    from app.core.database import SessionLocal
    from app.core.security import hash_password
    from app.models.access import User
    temp = "Tmp-" + _s.token_hex(6)
    with SessionLocal() as db:
        u = db.get(User, created["id"])
        u.password_hash, u.must_change_password = hash_password(temp), True
        db.commit()
    return temp
