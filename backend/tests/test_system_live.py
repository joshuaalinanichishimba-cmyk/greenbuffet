"""The hosted test system as a working system (SYSTEM_LIVE): nothing is
switched off, and the test password stops being shown once it is changed.
In-process, against the test database.

    python -m pytest tests/test_system_live.py
"""
from fastapi.testclient import TestClient

from app.api.v1 import auth
from app.core.config import settings
from app.core.security import hash_password
from app.main import app
from app.models.access import User


def test_test_system_switches_things_off_until_it_is_live(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "ENVIRONMENT", "demo")
    monkeypatch.setattr(settings, "SYSTEM_LIVE", False)
    blocked = client.post("/api/v1/auth/change-password", json={})
    assert blocked.status_code == 403 and "test system" in blocked.json()["detail"]
    assert "demo" not in blocked.json()["detail"].lower()
    monkeypatch.setattr(settings, "SYSTEM_LIVE", True)
    # Now it reaches the route, which asks for a sign-in like anywhere else.
    assert client.post("/api/v1/auth/change-password", json={}).status_code == 401


def test_the_test_password_is_shown_only_while_it_is_still_the_password():
    auth._TEST_PASSWORD_CHECKED.clear()
    same = User(email="a@test.zm", name="A", role_id="cashier", password_hash=hash_password("greenbuffet2026"))
    changed = User(email="b@test.zm", name="B", role_id="cashier", password_hash=hash_password("their-own-one-123"))
    assert auth._still_test_password(same, "greenbuffet2026")
    assert not auth._still_test_password(changed, "greenbuffet2026")
    # Checked once per password, not on every visit.
    assert len(auth._TEST_PASSWORD_CHECKED) == 2
