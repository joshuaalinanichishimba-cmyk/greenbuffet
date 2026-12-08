"""Retires the shared test password on a hosted copy.

    python -m app.rotate_shared_password

The demo's shared password is written in the code (demo_data, test_sign_in),
so on a server anyone can reach it is a known password. On staging and
production this:
- gives every made-up account (created_by "demo") that still has it a new
  random password nobody knows, ends its sessions and records it; an owner
  gives one a temporary password from Team to test that role;
- only counts real accounts that still have it (never names or addresses in
  the log), because replacing a real person's password here would lock them
  out: they change it themselves (Profile, Security) or use Forgot password.
Does nothing on development, test or the demo itself.
"""
import logging
import secrets

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.access import User
from app.services.accounts import end_sessions
from app.services.audit import record

SHARED = ("greenbuffet2026",)
log = logging.getLogger("rotate_shared_password")


def main() -> int:
    if settings.ENVIRONMENT not in ("staging", "production"):
        print(f"Skipped: {settings.ENVIRONMENT} may use the shared test password.")
        return 0
    rotated = real = 0
    with SessionLocal() as db:
        for user in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if not any(verify_password(p, user.password_hash) for p in SHARED):
                continue
            if user.created_by == "demo":
                user.password_hash = hash_password(secrets.token_urlsafe(24))
                user.token_version = (user.token_version or 0) + 1
                end_sessions(db, user, "password", "start-up")
                record(db, "System", "security", "Shared test password retired", user.name, user.id)
                rotated += 1
            else:
                real += 1
        db.commit()
    print(f"Shared test password: replaced on {rotated} made-up account(s).")
    if real:
        print(f"WARNING: {real} real account(s) still use the shared test password. Change it now "
              "(Profile, Security), or use Forgot password.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())