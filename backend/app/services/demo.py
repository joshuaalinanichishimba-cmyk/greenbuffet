"""The private demo link (1.38.0).

Someone with the link (pos.example.com/demo#<DEMO_LINK_KEY>) sees the made-up
demo accounts, one per role, and signs in to one with a tap: no password is
shown or typed. Nobody else sees anything: the key is checked on the server,
it sits after "#" so it never reaches a server log, and wrong keys are
counted and slowed down.

Only made-up accounts are offered: created by the demo, seed or starter
scripts and on a made-up email domain (EMAIL_TEST_DOMAINS, e.g. greenbuffet.zm,
where nobody has a mailbox). An account added by a person on the Team screen
never is, and nor is a script's account whose address was later changed to a
real mailbox. (The demo script may mark its made-up addresses as confirmed
for the emailed-code demo; that does not make them real, so it is not a test.)
Accounts that must choose a new password first are not offered: a demo
account may not change a password, so it would be stuck. A real person's account, including
the owner's, is never listed and can never be signed in to this way.

A demo account can look at everything its role can and use the day-to-day
screens (till, kitchen, stock, reports...), but the server refuses it any
change to accounts, passwords, email, security, settings, approvals between
owners, IT controls or payments set-up, so a visitor can neither reach a
real account nor send email from the restaurant's domain.
"""
from __future__ import annotations

import hmac
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.access import User

MADE_BY_SCRIPTS = ("demo", "seed", "starter accounts")

# Changes a demo account may never make (any method other than GET/HEAD/OPTIONS).
_BLOCKED = (
    "/api/v1/admin",          # accounts, roles, backups
    "/api/v1/team",           # passwords, suspend, email recovery, sessions of others
    "/api/v1/profile",        # own name, photo, security
    "/api/v1/owner",          # approvals between owners, owner policies
    "/api/v1/it",             # IT controls, repairs, test email
    "/api/v1/settings",       # business and security settings
    "/api/v1/lenco",          # payment provider set-up
)
_AUTH_ALLOWED = ("/api/v1/auth/logout", "/api/v1/auth/lock", "/api/v1/auth/unlock", "/api/v1/auth/demo/")
_SAFE = ("GET", "HEAD", "OPTIONS")


def is_seeded_demo_identity(user: User) -> bool:
    """Identify script-created test identities without depending on demo-mode flags.

    Used to deny known demo identities access to the real restaurant. Preserve
    the rows and their audit trails instead of destructively deleting them.
    A matching email alone is NOT sufficient: creator provenance must match.
    """
    if user.created_by not in MADE_BY_SCRIPTS:
        return False
    domain = (user.email or "").strip().lower().rpartition("@")[2]
    listed = {d.strip().lower() for d in settings.EMAIL_TEST_DOMAINS.split(",") if d.strip()}
    return bool(domain) and (domain in listed or any(domain.endswith("." + d) for d in listed))


def is_demo_account(db: Session, user: User) -> bool:
    """Allow sandbox demo behavior only when enabled and for seeded identities."""
    return settings.demo_on and is_seeded_demo_identity(user)


def blocked(method: str, path: str) -> bool:
    if method.upper() in _SAFE:
        return False
    if path.startswith("/api/v1/auth/"):
        return not path.startswith(_AUTH_ALLOWED)
    return path.startswith(_BLOCKED)


# ---- wrong keys ------------------------------------------------------------------------
_lock = threading.Lock()
_wrong: dict[str, list[float]] = {}
WRONG_LIMIT = 10
WRONG_WINDOW = 600


def too_many(ip: str) -> bool:
    now = time.time()
    with _lock:
        recent = [t for t in _wrong.get(ip, []) if now - t < WRONG_WINDOW]
        _wrong[ip] = recent
        return len(recent) >= WRONG_LIMIT


def key_ok(key: str, ip: str) -> bool:
    if not settings.demo_link_on:
        return False
    good = hmac.compare_digest(key.strip().encode(), settings.DEMO_LINK_KEY.strip().encode())
    if not good:
        with _lock:
            _wrong.setdefault(ip, []).append(time.time())
    return good


ROLE_ORDER = ("owner", "manager", "cashier", "kitchen", "accountant", "analyst", "it")


def accounts(db: Session) -> list[User]:
    people = [u for u in db.scalars(select(User).where(User.is_active.is_(True), User.must_change_password.is_(False))).all()
              if is_demo_account(db, u)]
    rank = {r: i for i, r in enumerate(ROLE_ORDER)}
    people.sort(key=lambda u: (rank.get(u.role_id, 99), u.name))
    return people
