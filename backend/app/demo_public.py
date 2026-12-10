"""Gives the made-up demo accounts the password shown on the sign-in page
(DEMO_PUBLIC_PASSWORD), at start-up on the hosted test system.

Only accounts services/demo.py counts as demo accounts (made by the demo,
seed or starter scripts, on a made-up email domain). A real person's account
is never touched. Does nothing when DEMO_PUBLIC_PASSWORD is not set.

    python -m app.demo_public
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.access import User
from app.services.audit import record
from app.services.demo import is_demo_account

log = logging.getLogger("greenbuffet")


def run() -> int:
    if settings.secure_deployment or not settings.demo_public_on:
        return 0
    password = settings.DEMO_PUBLIC_PASSWORD.strip()
    changed = 0
    with SessionLocal() as db:
        for user in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if not is_demo_account(db, user):
                continue
            if user.must_change_password or not verify_password(password, user.password_hash):
                user.password_hash = hash_password(password)
                user.must_change_password = False
                record(db, "System", "security", "Demo password set", user.name, user.id)
                changed += 1
        db.commit()
    return changed


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    n = run()
    if settings.demo_public_on:
        log.warning("Demo accounts on the sign-in page: password set on %s made-up account(s).", n)


if __name__ == "__main__":
    main()
