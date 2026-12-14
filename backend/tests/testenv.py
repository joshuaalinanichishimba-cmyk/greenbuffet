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
    """The temporary password for an account a test just made.

    Cashier and kitchen accounts with an email get one when they are made.
    Owner and management accounts (Manager, Accountant, Business Analyst, IT)
    are invited by email instead and get none (1.47.2); for those the test
    asks for one exactly as an owner would, with Staff & roles -> Reset
    password. The account still has to choose a new password and, for
    management, still signs in with the emailed code."""
    if created.get("temporary_password"):
        return created["temporary_password"]
    import requests
    r = requests.post(f"{BASE}/admin/users/{created['id']}/reset-password",
                      headers={"Authorization": f"Bearer {owner_token}"}, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()["temporary_password"]
