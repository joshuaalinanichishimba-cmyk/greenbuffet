"""Builds the synthetic database the integration tests run against.

    python tests/prepare_test_db.py

Refuses to run unless the settings pass safety.validate_test_target: a
loopback PostgreSQL on the test port, a database named greenbuffet_test_...,
a gb_app_ role, the test API address and file email. It then creates the
tables, roles and starter menu, and gives the owner the password in
GB_PASSWORD so the tests can sign in. Nothing else is touched.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from safety import validate_test_target  # noqa: E402


def main() -> None:
    validate_test_target()
    password = os.environ.get("GB_PASSWORD", "")
    if len(password) < 12:
        raise SystemExit("Set GB_PASSWORD to a test-only password of at least 12 characters.")
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.core.security import hash_password
    from app.models.access import User
    from app.seed import seed
    from app.seed_menu import seed_menu

    email = os.environ.get("GB_EMAIL", "owner@greenbuffet.zm")
    seed(email, password)
    seed_menu()
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == email))
        owner.password_hash = hash_password(password)
        owner.must_change_password = False
        # The second owner, so the dual-owner rules can be tested: the same
        # test-only password, a different account.
        second_email = os.environ.get("GB_EMAIL2", "owner2@greenbuffet.zm")
        second = db.scalar(select(User).where(User.email == second_email))
        if not second:
            second = User(name="Second Owner", email=second_email, role_id="owner", is_active=True,
                          password_hash=hash_password(password), created_by="test setup")
            db.add(second)
        second.password_hash = hash_password(password)
        second.must_change_password = False
        # The suite signs in by password alone, as the development database
        # did when the 115-test baseline was recorded: test sign-in mode on.
        # The server refuses this mode in production (test_sign_in.py), and the
        # two-step tests switch it off and on around themselves.
        from app.models.access import Setting
        mode = db.get(Setting, "signin.fill_passwords")
        if mode:
            mode.value = "true"
        else:
            db.add(Setting(key="signin.fill_passwords", value="true", label="Test sign-in mode"))
        db.commit()
    print("Synthetic test database ready.")


if __name__ == "__main__":
    main()
