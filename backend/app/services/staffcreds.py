"""Staff PINs, one-time challenges and access codes, and finding an account
by whatever the person typed (1.40.0).

Simple version:
- A PIN is never stored. The server keeps a slow, salted hash of it, mixed
  with a key only the server holds, so a stolen copy of the database is not
  enough to try every PIN. Easy PINs (123456, 000000, 111111, dates in a
  row...) are refused.
- An access code (for new staff, and for resets) is shown once to the
  manager, kept only as a hash, works once, and expires after 24 hours.
- A challenge is a random value the server hands out for one purpose; it
  works once and only for a couple of minutes.

Technical version:
- PIN verifier: Argon2id(HMAC-SHA256(pepper, user_id ":" pin)). The pepper is
  PIN_PEPPER if set, else derived from JWT_SECRET with HKDF; rotating either
  switches every PIN off (people set a new one after a manager's reset).
- Codes and challenges: SHA-256 of pepper-HMAC in auth_challenges, unique, so
  the same value can never be issued twice; marked used in the same
  transaction that acts on it (SELECT ... FOR UPDATE on PostgreSQL).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.models.access import User
from app.models.staffauth import AuthChallenge

ACCESS_CODE_HOURS = 24
ACCESS_CODE_TRIES = 5
CHALLENGE_SECONDS = 120
# Letters and digits that cannot be mistaken for each other when read aloud
# or copied from a screen (no 0/O, 1/I/L).
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _pepper() -> bytes:
    source = (settings.PIN_PEPPER or settings.JWT_SECRET).encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"green-buffet", info=b"gb-staff-pin-v1").derive(source)


def _mac(text: str) -> str:
    return hmac.new(_pepper(), text.encode(), hashlib.sha256).hexdigest()


# ---- PINs -------------------------------------------------------------------------------

COMMON_PINS = frozenset({
    "123456", "654321", "123123", "321321", "121212", "112233", "123321", "102030", "101010", "202020",
    "159753", "147258", "258369", "147852", "963852", "789456", "456789", "987654", "246810", "135790",
    "112211", "131313", "696969", "777888", "999000", "000111", "123654", "121314", "111222", "232323",
    "212121", "007007", "100200", "142536", "520520", "131420",
})


def pin_problem(pin: str) -> str:
    """Why a PIN is not acceptable, in plain words, or '' if it is fine."""
    if not pin.isdigit() or len(pin) != 6:
        return "Your PIN must be exactly 6 digits."
    if len(set(pin)) == 1:
        return "That PIN is too easy to guess: all the digits are the same."
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    if steps in ({1}, {-1}):
        return "That PIN is too easy to guess: the digits run in order."
    if len(set(pin)) <= 2:
        return "That PIN is too easy to guess: use at least three different digits."
    if pin in COMMON_PINS:
        return "That PIN is one of the most common ones. Choose another."
    if pin[:3] == pin[3:]:
        return "That PIN is too easy to guess: the same three digits twice."
    return ""


def set_pin(user: User, pin: str) -> None:
    user.pin_hash = hash_password(_mac(f"{user.id}:{pin}"))
    user.pin_set_at = now()
    user.pin_failed = 0
    user.pin_locked_until = None
    user.pin_lock_count = 0


def clear_pin(user: User) -> None:
    user.pin_hash = ""
    user.pin_set_at = None
    user.pin_failed = 0
    user.pin_locked_until = None
    user.pin_lock_count = 0


_STAND_IN_HASH: str | None = None


def _stand_in() -> str:
    """Made on first use, not at start-up (1.48.0); see auth._stand_in."""
    global _STAND_IN_HASH
    if _STAND_IN_HASH is None:
        _STAND_IN_HASH = hash_password(secrets.token_hex(16))
    return _STAND_IN_HASH


def check_pin(user: User | None, pin: str) -> bool:
    """Runs the slow check even for an unknown account or no PIN, so the time
    taken does not tell a guesser which names exist."""
    if user is None or not user.pin_hash:
        verify_password(secrets.token_hex(8), _stand_in())
        return False
    return verify_password(_mac(f"{user.id}:{pin}"), user.pin_hash)


def pin_blocked(user: User) -> bool:
    """Locked three times without a good PIN in between: off until a manager resets it."""
    return (user.pin_lock_count or 0) >= 3


def pin_locked(user: User) -> bool:
    return bool(user.pin_locked_until and user.pin_locked_until > now())


def pin_failed(user: User, limit: int) -> str:
    """Counts a wrong PIN. Returns 'locked' when this one locked the PIN,
    'blocked' when it switched the PIN off, else ''."""
    user.pin_failed = (user.pin_failed or 0) + 1
    if user.pin_failed < limit:
        return ""
    user.pin_failed = 0
    user.pin_lock_count = (user.pin_lock_count or 0) + 1
    if pin_blocked(user):
        user.pin_locked_until = None
        return "blocked"
    # 15 minutes, then 60.
    user.pin_locked_until = now() + timedelta(minutes=15 * (4 ** (user.pin_lock_count - 1)))
    return "locked"


def pin_worked(user: User) -> None:
    user.pin_failed = 0
    user.pin_locked_until = None
    user.pin_lock_count = 0


# ---- finding an account ---------------------------------------------------------------

def _clean_identifier(typed: str) -> str:
    value = (typed or "").strip()
    if value.startswith("@") and "@" not in value[1:]:
        value = value[1:].strip()
    return value


def accounts_for(db: Session, typed: str) -> list[User]:
    """Every account the typed name could mean, most specific first (1.47.0).

    An email address means exactly one account. Otherwise a username, the
    sign-in staff number on the account, or the staff number on the person's
    staff record (the one shown on their clocking card and payslip). Before
    1.47.0 only the first two were looked at, and a staff-record number could
    equal someone else's sign-in number, so the code was checked against the
    wrong person (see documentation/AUTH-REVIEW-2026-12.md).
    """
    value = _clean_identifier(typed)
    if not value:
        return []
    low = value.lower()
    if "@" in value:
        found = db.scalar(select(User).where(func.lower(User.email) == low))
        return [found] if found else []
    from app.models.people import Employee
    out: list[User] = []
    for stmt in (select(User).where(func.lower(User.username) == low),
                 select(User).where(func.lower(User.employee_no) == low),
                 select(User).join(Employee, Employee.user_id == User.id).where(func.lower(Employee.number) == low)):
        for u in db.scalars(stmt).all():
            if u not in out:
                out.append(u)
    return out


def find_account(db: Session, typed: str) -> User | None:
    """An email address, a username or a staff number, whatever the letter case.
    When a name could mean more than one account, the most specific match
    (username, then sign-in number, then staff-record number)."""
    found = accounts_for(db, typed)
    return found[0] if found else None


def sign_in_key(user: User) -> str:
    """What failed tries are counted under: the email address, or for an
    account without one, its id. One key per account, however the person
    typed their name, so switching between email and username gives no extra
    tries."""
    return (user.email or "").lower() or f"user:{user.id}"


def shown_identity(user: User) -> str:
    """How screens and logs refer to the account without an email."""
    return user.email or (f"@{user.username}" if user.username else "") or (user.employee_no or "") or user.name


# ---- one-time challenges and access codes ---------------------------------------------------

def _digest(purpose: str, value: str) -> str:
    return _mac(f"{purpose}|{value}")


def issue_challenge(db: Session, purpose: str, user_id: str = "", device_id: str = "",
                    seconds: int = CHALLENGE_SECONDS, keep_value: bool = True) -> str:
    value = secrets.token_urlsafe(32)
    moment = now()
    db.add(AuthChallenge(purpose=purpose, user_id=user_id, device_id=device_id, value_hash=_digest(purpose, value),
                         value=value if keep_value else "", created_at=moment,
                         expires_at=moment + timedelta(seconds=seconds)))
    return value


def take_challenge(db: Session, purpose: str, value: str, device_id: str | None = None,
                   user_id: str | None = None) -> AuthChallenge | None:
    """Marks a challenge used and returns it, if it is unused, unexpired and
    for this purpose (and device and account, when given). A second use, or a
    challenge for anything else, gives None."""
    if not value or len(value) > 200:
        return None
    query = select(AuthChallenge).where(AuthChallenge.value_hash == _digest(purpose, value))
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        query = query.with_for_update()
    row = db.scalar(query)
    if not row or row.purpose != purpose or row.used_at is not None or row.expires_at <= now():
        return None
    if device_id is not None and row.device_id != device_id:
        return None
    if user_id is not None and row.user_id and row.user_id != user_id:
        return None
    row.used_at = now()
    return row


def new_access_code(db: Session, user: User, made_by: str, emailed: bool = False) -> tuple[str, datetime]:
    """A code for first sign-in or a reset. Any earlier unused code for the
    same person stops working. An emailed code (an owner invitation, 1.41.0)
    is marked, so using it also proves the person reads that address."""
    moment = now()
    db.execute(update(AuthChallenge).where(AuthChallenge.purpose == "access", AuthChallenge.user_id == user.id,
                                           AuthChallenge.used_at.is_(None)).values(used_at=moment))
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(10))
    until = moment + timedelta(hours=ACCESS_CODE_HOURS)
    db.add(AuthChallenge(purpose="access", user_id=user.id, value_hash=_digest("access", raw), value="",
                         created_by=(f"email:{made_by}" if emailed else made_by)[:80], created_at=moment, expires_at=until))
    return f"{raw[:5]}-{raw[5:]}", until


def take_access_code(db: Session, user: User | None, code: str, count_tries: bool = True) -> AuthChallenge | None:
    """The code's row, used up, when the code is this person's, current and
    unused; otherwise None.
    Five wrong codes against one person's current code switch it off."""
    typed = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    raw = "".join(ch for ch in typed if ch in CODE_ALPHABET)
    if user is None:
        return None
    if len(raw) != 10 or raw != typed:
        # Not the shape of a code (a 0, O, 1, I or L, which codes never
        # contain, or too short): refused without spending one of the five
        # tries, so a typing slip cannot switch off the real code.
        return None
    query = select(AuthChallenge).where(
        AuthChallenge.purpose == "access", AuthChallenge.user_id == user.id, AuthChallenge.used_at.is_(None),
        AuthChallenge.expires_at > now())
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        query = query.with_for_update()
    current = db.scalars(query.execution_options(populate_existing=True)).all()
    if not current:
        return None
    match = next((c for c in current if hmac.compare_digest(c.value_hash, _digest("access", raw))), None)
    if match is None:
        for c in current if count_tries else []:
            c.tries = (c.tries or 0) + 1
            if c.tries >= ACCESS_CODE_TRIES:
                c.used_at = now()
        return None
    match.used_at = now()
    return match


def open_access_code(db: Session, user: User) -> datetime | None:
    """When this person's unused access code runs out, if they have one."""
    return db.scalar(select(func.max(AuthChallenge.expires_at)).where(
        AuthChallenge.purpose == "access", AuthChallenge.user_id == user.id, AuthChallenge.used_at.is_(None),
        AuthChallenge.expires_at > now()))


def free_email(db, email: str, actor, *, keep_for=None):
    """Make an email address usable again when the only account holding it
    has been removed (archived), 1.47.3.

    Removing someone keeps their account so their sales, clocking, payslips
    and audit trail stay attached to them; until now it also kept their email,
    so the address could never be used again. Here the address is taken off
    the removed account (its history is untouched; Restore will ask for an
    email if its role needs one) and the change is written to the audit log.
    An address still held by an active, suspended or switched-off account is
    never released. Raises 409 in that case; returns the removed account it
    was taken from, or None if nobody held it."""
    from fastapi import HTTPException, status
    from sqlalchemy import func, select
    from app.models.access import User
    from app.services.audit import record
    holder = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if holder is None or (keep_for is not None and holder.id == keep_for):
        return None
    if holder.archived_at is None:
        state = "an active" if holder.is_active else "a switched-off"
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"That email belongs to {state} account ({holder.name}). Use that account, or change "
                            "its email first.")
    if holder.role_id == "owner" and actor is not None and actor.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "That email belonged to a removed owner account. Only an owner can reuse it.")
    holder.email = None
    holder.email_verified_at = None
    if holder.two_step_method == "email":
        holder.two_step_method = ""
    db.flush()
    record(db, getattr(actor, "name", "system"), "security", "Email released from a removed account",
           f"{email.strip().lower()} taken off {holder.name}'s removed account so it can be used again; "
           "their history is kept", holder.id)
    return holder
