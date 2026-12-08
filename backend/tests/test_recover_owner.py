"""Owner recovery from the hosting settings. Test database only."""
import uuid

from sqlalchemy import select

from app import recover_owner
from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.access import User


def _user(role: str) -> User:
    with SessionLocal() as db:
        u = User(email=f"rec-{uuid.uuid4().hex[:6]}@realmail.co.zm", role_id=role, name="Recovery Test",
                 password_hash=hash_password("Old-" + uuid.uuid4().hex), is_active=True, must_change_password=False,
                 created_by="test")
        db.add(u)
        db.commit()
        return u.id, u.email


def test_an_owner_gets_the_password_once_and_must_change_it():
    uid, email = _user("owner")
    new = "Recover-" + uuid.uuid4().hex[:12]
    try:
        assert recover_owner.run(email, new).startswith("applied")
        with SessionLocal() as db:
            u = db.get(User, uid)
            assert verify_password(new, u.password_hash) and u.must_change_password
            u.password_hash = hash_password("Changed-" + uuid.uuid4().hex)   # the person chose their own
            db.commit()
        # A restart with the same value left in the settings does nothing.
        assert recover_owner.run(email, new).startswith("already applied")
        with SessionLocal() as db:
            assert not verify_password(new, db.get(User, uid).password_hash)
    finally:
        with SessionLocal() as db:
            db.get(User, uid).is_active = False
            db.commit()


def test_only_owner_accounts_and_strong_passwords():
    uid, email = _user("cashier")
    try:
        assert recover_owner.run(email, "Recover-" + uuid.uuid4().hex[:12]).startswith("refused")
        assert recover_owner.run(f"nobody-{uuid.uuid4().hex[:5]}@x.zm", "Recover-1234567").startswith("refused")
    finally:
        with SessionLocal() as db:
            db.get(User, uid).is_active = False
            db.commit()
    oid, oemail = _user("owner")
    try:
        assert "refused" in recover_owner.run(oemail, "short")
    finally:
        with SessionLocal() as db:
            db.get(User, oid).is_active = False
            db.commit()
