"""Retires the shared test password on a hosted copy.

    python -m app.rotate_shared_password

The demo's shared password is written in the code (demo_data, test_sign_in),
so on a server anyone can reach it is a known password. On staging and
production this:
- gives every made-up account that still has it a new random password
  nobody knows, ends its sessions and records it. Made-up means an address
  nobody reads (EMAIL_TEST_DOMAINS, e.g. @greenbuffet.zm) or an account made
  by the demo, seed or starter scripts. An owner gives one a temporary
  password from Team to test that role;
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
from app.services.demo import MADE_BY_SCRIPTS  # noqa: E402  (one list for both)
log = logging.getLogger("rotate_shared_password")


def rotate(only_ids: list[str] | None = None) -> tuple[int, int]:
    """(made-up accounts given a new password, real accounts still on it).
    only_ids limits the check to some accounts (tests)."""
    from app.services.email import is_test_address
    rotated = real = 0
    with SessionLocal() as db:
        query = select(User).where(User.is_active.is_(True))
        if only_ids is not None:
            query = query.where(User.id.in_(only_ids))
        for user in db.scalars(query).all():
            if not any(verify_password(p, user.password_hash) for p in SHARED):
                continue
            if user.created_by in MADE_BY_SCRIPTS or is_test_address(db, user.email):
                user.password_hash = hash_password(secrets.token_urlsafe(24))
                user.token_version = (user.token_version or 0) + 1
                end_sessions(db, user, "password", "start-up")
                record(db, "System", "security", "Shared test password retired", user.name, user.id)
                rotated += 1
            else:
                real += 1
        db.commit()
    return rotated, real


def report(rotated: int, real: int) -> None:
    log.warning("Shared test password: replaced on %s made-up account(s).", rotated)
    if real:
        log.warning("%s real account(s) still use the shared test password. Change it now "
                    "(Profile, Security), or use Forgot password.", real)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if settings.ENVIRONMENT not in ("staging", "production"):
        log.warning("Shared test password check skipped: %s may use it.", settings.ENVIRONMENT)
        return 0
    report(*rotate())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
