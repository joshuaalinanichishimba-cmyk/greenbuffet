"""The shared test password (written in the code) never survives on a hosted
copy for a made-up account, and a real account is only reported, never
locked out. Test database only."""
import uuid

from app import rotate_shared_password
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.access import User


def _account(created_by: str, domain: str = "realmail.co.zm") -> str:
    with SessionLocal() as db:
        u = User(email=f"shared-{uuid.uuid4().hex[:6]}@{domain}", role_id="owner", name="Shared Test",
                 password_hash=hash_password("greenbuffet2026"), is_active=True, must_change_password=False,
                 created_by=created_by)
        db.add(u)
        db.commit()
        return u.id


def _still_shared(user_id: str) -> bool:
    with SessionLocal() as db:
        return verify_password("greenbuffet2026", db.get(User, user_id).password_hash)


def test_made_up_accounts_lose_the_shared_password_and_real_ones_are_only_reported(monkeypatch):
    demo, real = _account("demo"), _account("owner")
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    try:
        rotated, real_left = rotate_shared_password.rotate([demo, real])
        assert not _still_shared(demo)
        assert _still_shared(real)                 # a real address is never locked out
        assert rotated >= 1 and real_left >= 1
    finally:
        with SessionLocal() as db:
            for i in (demo, real):
                db.get(User, i).is_active = False
            db.commit()


def test_a_made_up_address_loses_it_whoever_made_the_account(monkeypatch):
    seeded = _account("seed", domain="greenbuffet.zm")
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    try:
        rotate_shared_password.rotate([seeded])
        assert not _still_shared(seeded)
    finally:
        with SessionLocal() as db:
            db.get(User, seeded).is_active = False
            db.commit()


def test_nothing_changes_on_the_demo_itself(monkeypatch):
    demo = _account("demo")
    monkeypatch.setattr(settings, "ENVIRONMENT", "demo")
    try:
        rotate_shared_password.main()
        assert _still_shared(demo)
    finally:
        with SessionLocal() as db:
            db.get(User, demo).is_active = False
            db.commit()
