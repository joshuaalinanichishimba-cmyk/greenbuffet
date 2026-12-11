"""Switches off the made-up demo accounts once the demo is turned off (1.42.0).

The demo accounts were made by the demo, seed or starter scripts on a
made-up email domain (EMAIL_TEST_DOMAINS). When neither demo is switched on
(no DEMO_PUBLIC_PASSWORD and no DEMO_LINK_KEY), each such account that is
still active is switched off and archived, and its sessions are ended. Nothing
is deleted: the accounts, and everything recorded under them, stay in the
records, and an owner can see them in Team as archived.

A real person's account is never touched: it was made by a person (or the
first-owner bootstrap), or its email is on a real domain.

    python -m app.retire_demo
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.access import User
from app.services.accounts import end_sessions
from app.services.audit import record
from app.services.demo import MADE_BY_SCRIPTS

log = logging.getLogger("greenbuffet")


def made_up(user: User) -> bool:
    """Made by a script, on a made-up email domain."""
    if user.created_by not in MADE_BY_SCRIPTS:
        return False
    domain = (user.email or "").strip().lower().rpartition("@")[2]
    listed = {d.strip().lower() for d in settings.EMAIL_TEST_DOMAINS.split(",") if d.strip()}
    return bool(domain) and (domain in listed or any(domain.endswith("." + d) for d in listed))


def run(only_ids: tuple[str, ...] | None = None) -> int:
    """only_ids limits the run to those accounts (for tests)."""
    if settings.demo_on:
        return 0
    moment = datetime.now(timezone.utc)
    done = 0
    with SessionLocal() as db:
        query = select(User).where(User.is_active.is_(True))
        if only_ids is not None:
            query = query.where(User.id.in_(only_ids))
        for user in db.scalars(query).all():
            if not made_up(user):
                continue
            user.is_active = False
            user.archived_at = user.archived_at or moment
            user.suspended_reason = "Demo account removed"
            user.token_version = (user.token_version or 0) + 1
            end_sessions(db, user, "demo removed", "System")
            record(db, "System", "security", "Demo account switched off", user.name, user.id)
            done += 1
        db.commit()
    return done


def main() -> None:
    n = run()
    if n:
        log.warning("Demo accounts switched off: %d (kept in the records, archived).", n)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
