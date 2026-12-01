"""Makes the first owner of a hosted system, once, from two settings.

    python -m app.bootstrap_owner

Hosted on a plan with no shell (Render's free plan), there is nowhere to run
`python -m app.seed <email>` by hand. Instead the host is given:

    BOOTSTRAP_OWNER_EMAIL     the first owner's email
    BOOTSTRAP_OWNER_PASSWORD  a temporary password, at least 14 characters

On start-up this makes that owner only if the system has no active owner at
all. The password must be changed at the first sign-in, and two-step
sign-in must be set up before anything else opens, as for any owner. Once an
owner exists this does nothing, whatever the settings say, so it can never
be used to add or take over an account later. It never prints the password.
After the first sign-in the two settings can be removed from the host.
"""
import os
import sys

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.access import User


def main() -> int:
    email = os.environ.get("BOOTSTRAP_OWNER_EMAIL", "").strip().lower()
    password = os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
    if not email:
        return 0
    if settings.ENVIRONMENT in ("development", "test"):
        print("Bootstrap owner skipped: use python -m app.seed on this computer.")
        return 0
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.role_id == "owner", User.is_active.is_(True))):
            print("Bootstrap owner skipped: the system already has an owner.")
            return 0
        if "@" not in email or len(password) < 14:
            print("Bootstrap owner refused: BOOTSTRAP_OWNER_EMAIL must be an address and "
                  "BOOTSTRAP_OWNER_PASSWORD at least 14 characters.")
            return 1
        user = db.scalar(select(User).where(User.email == email))
        if user:
            # An account with that address exists but is not an owner: never
            # promote it from a setting.
            print("Bootstrap owner refused: that address already belongs to another account.")
            return 1
        db.add(User(email=email, role_id="owner", name="Owner", password_hash=hash_password(password),
                    is_active=True, must_change_password=True, created_by="bootstrap"))
        db.commit()
    print(f"First owner created for {email}. The password must be changed at the first sign-in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
