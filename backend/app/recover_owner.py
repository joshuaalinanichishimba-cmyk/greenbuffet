"""Owner recovery from the hosting settings, for a server with no command line.

The restaurant computer uses `python -m app.reset_owner`. A hosted server on
a plan with no shell cannot run it, so the same thing runs at start-up when
the operator puts a new password in the hosting settings:

    OWNER_RECOVERY_PASSWORD   the new password (at least 10 characters)
    OWNER_RECOVERY_EMAIL      the owner account (optional: defaults to
                              BOOTSTRAP_OWNER_EMAIL, the first owner)

Access to the hosting settings is the proof, as access to the server
computer is for reset_owner. It applies once per value (a fingerprint is
kept, never the password), only to an owner account, switches the account
back on, clears the lock-out, ends every session, and makes the person
choose their own password at the next sign-in, so the value left in the
settings stops being useful. Recorded in the audit log; the other owners are
told. The password is never printed or logged. Remove the setting after use.
"""
import hashlib
import logging
import os

from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password, password_problem
from app.models.access import LoginAttempt, Setting, User

log = logging.getLogger("recover_owner")
KEY = "owner.recovery_applied"


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


def run(email: str, password: str) -> str:
    """What happened, in words with no secret in them."""
    email = email.strip().lower()
    fingerprint = hashlib.sha256(f"{email}\n{password}\n{settings.JWT_SECRET}".encode()).hexdigest()
    with SessionLocal() as db:
        done = db.get(Setting, KEY)
        if done and done.value == fingerprint:
            return "already applied; remove OWNER_RECOVERY_PASSWORD from the settings"
        user = db.scalar(select(User).where(User.email == email))
        if user is None or user.role_id != "owner":
            return f"refused: {_mask(email)} is not an owner account"
        weak = password_problem(password, user.email, user.name)
        if weak:
            return f"refused: {weak}"
        user.password_hash = hash_password(password)
        user.token_version = (user.token_version or 0) + 1
        user.must_change_password = True
        user.is_active = True
        user.archived_at = None
        user.suspended_reason = ""
        from app.services.accounts import end_sessions, notify_owners
        from app.services.audit import record
        end_sessions(db, user, "password", "hosting settings")
        db.execute(delete(LoginAttempt).where(LoginAttempt.email == email, LoginAttempt.succeeded.is_(False)))
        if done:
            done.value = fingerprint
        else:
            db.add(Setting(key=KEY, value=fingerprint, label="Owner recovery from the hosting settings"))
        record(db, "hosting settings", "security", "Owner password reset",
               f"{_mask(email)}: password set from OWNER_RECOVERY_PASSWORD; must be changed at next sign-in", user.id)
        notify_owners(db, "security_changed", f"{user.name}'s password was reset from the server's settings",
                      "Done by whoever controls the hosting account.", f"/team/{user.id}", exclude=user.id)
        db.commit()
    return f"applied to {_mask(email)}: sign in with the new password, then choose your own"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    password = os.environ.get("OWNER_RECOVERY_PASSWORD", "")
    if not password:
        return 0
    email = os.environ.get("OWNER_RECOVERY_EMAIL", "") or os.environ.get("BOOTSTRAP_OWNER_EMAIL", "")
    if not email:
        log.warning("Owner recovery refused: set OWNER_RECOVERY_EMAIL (or BOOTSTRAP_OWNER_EMAIL).")
        return 0
    log.warning("Owner recovery: %s", run(email, password))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
