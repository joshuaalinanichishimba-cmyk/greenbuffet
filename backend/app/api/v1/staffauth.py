"""Quick Staff Login, staff PINs, access codes and help requests (1.40.0).

Simple version:
- On a till an owner approved for it, staff sign in with their own six-digit
  PIN. The till proves it is the approved till (it signs a fresh challenge
  with its own key, which cannot be copied out of the browser), so a PIN
  typed anywhere else is refused before it is even checked.
- Only everyday roles (cashier, kitchen) may use a PIN; managers, owners, IT
  and accounts never can, whatever a setting or screen says.
- New staff without email get a one-time access code from a manager and
  choose their own password (and PIN) with it. A forgotten password works the
  same way. Nobody can ever see someone else's password or PIN.
- Five wrong PINs lock that person's PIN for 15 minutes, the next five for an
  hour, and after that it is switched off until a manager resets it. A till
  that sees too many wrong PINs across everyone is paused, and so is a
  network address. Every refusal is recorded for IT.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1 import auth as _auth
from app.core.database import get_db
from app.core.net import client_ip
from app.core.permissions import current_user, requires
from app.core.security import hash_password, password_problem, verify_password
from app.models.access import LoginAttempt, Role, Setting, User, UserSession
from app.models.offline import OfflineDevice
from app.models.staffauth import AuthChallenge, HelpRequest, PasskeyCredential
from app.schemas.access import LoginOut
from app.services import authpolicy, staffcreds
from app.services import offline_pass as op
from app.services.accounts import end_sessions, notify, notify_owners, owners
from app.services.audit import record
from app.services.ops import security_event

router = APIRouter(tags=["staff sign-in"])

DEVICE_FAILURES = 20          # wrong PINs on one till, across everyone, in 15 minutes
WINDOW = timedelta(minutes=15)
PIN_MESSAGE = "That PIN is not right, or PIN sign-in is not set up for this account."
LOCKED_MESSAGE = "Too many unsuccessful attempts. Please try again later, or ask your manager."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _attempt(db: Session, key: str, ok: bool, request: Request, device: str) -> None:
    db.add(LoginAttempt(email=key[:120], at=_now(), succeeded=ok, ip=client_ip(request), device=device[:80]))


# ---- tills -----------------------------------------------------------------------------

class TillIn(BaseModel):
    device_id: str = Field(min_length=8, max_length=32)


class TillProofIn(TillIn):
    challenge: str = Field(min_length=10, max_length=100)
    signature: str = Field(min_length=10, max_length=200)


def _ready_till(db: Session, device_id: str) -> OfflineDevice | None:
    d = db.get(OfflineDevice, device_id)
    return d if d and d.status == "approved" and d.quick_login else None


def _assigned(d: OfflineDevice) -> set[str]:
    return {x for x in (d.assigned or "").split(",") if x}


def _proved(db: Session, d: OfflineDevice, challenge: str, signature: str) -> bool:
    row = staffcreds.take_challenge(db, "till", challenge, device_id=d.id)
    return bool(row) and op.device_signed(d.public_key, f"gb-till|{d.id}|{challenge}", signature)


@router.post("/auth/till/status")
def till_status(body: TillIn, db: Session = Depends(get_db)) -> dict:
    """What the sign-in page on this device may offer. Only a device that
    knows its own random id can ask; nothing about people is returned."""
    d = db.get(OfflineDevice, body.device_id)
    if not d:
        return {"known": False, "approved": False, "quick_login": False, "staff_list": False}
    return {"known": True, "name": d.name, "approved": d.status == "approved",
            "quick_login": d.status == "approved" and d.quick_login,
            "staff_list": d.status == "approved" and d.quick_login and d.staff_list}


@router.post("/auth/till/challenge")
def till_challenge(body: TillIn, request: Request, db: Session = Depends(get_db)) -> dict:
    d = _ready_till(db, body.device_id)
    if not d:
        security_event(db, "unapproved_device", "medium", "PIN sign-in asked for on a device not approved for it",
                       ip=client_ip(request), path=request.url.path, every_seconds=120)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This device has not been approved for staff PIN sign-in.")
    value = staffcreds.issue_challenge(db, "till", device_id=d.id)
    db.commit()
    return {"challenge": value, "seconds": staffcreds.CHALLENGE_SECONDS}


def _eligible(db: Session, d: OfflineDevice) -> list[User]:
    assigned = _assigned(d)
    people = db.scalars(select(User).where(User.is_active.is_(True), User.pin_hash != "",
                                           User.archived_at.is_(None)).order_by(User.name)).all()
    return [u for u in people if authpolicy.pin_allowed(db, u.role) and not staffcreds.pin_blocked(u)
            and (not assigned or u.id in assigned)]


@router.post("/auth/till/staff")
def till_staff(body: TillProofIn, db: Session = Depends(get_db)) -> dict:
    """The staff who may sign in with a PIN on this till, to pick from. Only
    when the till is approved, proves itself, and an owner switched the list
    on for it; names and roles only."""
    d = _ready_till(db, body.device_id)
    if not d or not d.staff_list or not _proved(db, d, body.challenge, body.signature):
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This device has not been approved to show the staff list.")
    db.commit()
    return {"till": d.name, "staff": [{"id": u.id, "name": u.name, "role": u.role.label, "photo_id": u.photo_id}
                                      for u in _eligible(db, d)]}


class PinLoginIn(TillProofIn):
    # A user id from the staff list, or a username, staff number or email.
    account: str = Field(min_length=1, max_length=120)
    pin: str = Field(min_length=1, max_length=12)


def _device_paused(db: Session, d: OfflineDevice) -> bool:
    count = db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.device == f"till:{d.id}", LoginAttempt.succeeded.is_(False),
        LoginAttempt.at >= _now() - WINDOW)) or 0
    return count >= DEVICE_FAILURES


def _check_pin_on_till(db: Session, d: OfflineDevice, user: User | None, typed: str, pin: str,
                       request: Request) -> User:
    """The PIN check shared by sign-in and unlocking. Raises on failure, after
    recording it; returns the account on success."""
    eligible = bool(user and user.is_active and authpolicy.pin_allowed(db, user.role) and user.pin_hash
                    and (not _assigned(d) or user.id in _assigned(d)))
    key = f"pin:{user.id}" if user else f"pin:?{typed.strip().lower()[:100]}"
    if user and eligible and (staffcreds.pin_blocked(user) or staffcreds.pin_locked(user)):
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, LOCKED_MESSAGE)
    good = staffcreds.check_pin(user if eligible else None, pin)
    if good:
        staffcreds.pin_worked(user)
        _attempt(db, key, True, request, f"till:{d.id}")
        return user
    _attempt(db, key, False, request, f"till:{d.id}")
    security_event(db, "pin_failed", "low", f"Wrong PIN on {d.name}", account=key, ip=client_ip(request),
                   path=request.url.path, every_seconds=60)
    if user and eligible:
        result = staffcreds.pin_failed(user, authpolicy.pin_failures(db))
        if result == "locked":
            record(db, "System", "security", "Staff PIN locked",
                   f"{user.name}: {authpolicy.pin_failures(db)} wrong PINs on {d.name}", user.id)
            security_event(db, "pin_locked", "medium", f"{user.name}'s PIN locked after wrong tries on {d.name}",
                           account=key, ip=client_ip(request), path=request.url.path, every_seconds=0)
        elif result == "blocked":
            record(db, "System", "security", "Staff PIN switched off",
                   f"{user.name}: locked three times on {d.name}; a manager must reset it", user.id)
            security_event(db, "pin_blocked", "high", f"{user.name}'s PIN switched off after repeated wrong tries",
                           account=key, ip=client_ip(request), path=request.url.path, every_seconds=0)
            notify_owners(db, "failed_logins", f"{user.name}'s PIN was switched off",
                          f"Wrong PINs were tried three rounds in a row on {d.name}. A manager can reset it "
                          "under Team → Sign-in and devices.", "/team/sign-in", level="warn")
        db.commit()
        if result:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, LOCKED_MESSAGE)
    db.commit()
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, PIN_MESSAGE)


def _account(db: Session, typed: str) -> User | None:
    value = typed.strip()
    if len(value) == 32 and value.isalnum():
        found = db.get(User, value)
        if found:
            return found
    return staffcreds.find_account(db, value)


@router.post("/auth/pin/login", response_model=LoginOut)
def pin_login(body: PinLoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginOut:
    request.state.response = response
    _auth._network_locked_out(db, request)
    d = _ready_till(db, body.device_id)
    if not d:
        security_event(db, "unapproved_device", "medium", "A PIN was tried on a device not approved for it",
                       ip=client_ip(request), path=request.url.path, every_seconds=120)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This device has not been approved for staff PIN sign-in.")
    if _device_paused(db, d):
        security_event(db, "till_paused", "high", f"Too many wrong PINs on {d.name}: PIN sign-in paused 15 minutes",
                       ip=client_ip(request), path=request.url.path, every_seconds=300)
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, LOCKED_MESSAGE)
    if not _proved(db, d, body.challenge, body.signature):
        security_event(db, "till_proof_failed", "high", f"{d.name} could not prove it is the approved device",
                       ip=client_ip(request), path=request.url.path, every_seconds=120)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "This device could not prove it is the approved till. Ask IT to register it again.")
    user = _account(db, body.account)
    user = _check_pin_on_till(db, d, user, body.account, body.pin, request)
    d.last_seen_at = _now()
    return _auth._signed_in(db, user, request, method="pin", till_id=d.id, how=f"PIN on {d.name}")


class PinUnlockIn(TillProofIn):
    pin: str = Field(min_length=1, max_length=12)


@router.post("/auth/pin/unlock")
def pin_unlock(body: PinUnlockIn, request: Request, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> dict:
    """Unlocks this person's own locked screen with their PIN, on an approved till."""
    session = db.get(UserSession, getattr(request.state, "session_id", None) or "")
    if not session:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sign in again.")
    d = _ready_till(db, body.device_id)
    if not d or not _proved(db, d, body.challenge, body.signature):
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "PIN unlocking is only for approved tills. Use your password.")
    _check_pin_on_till(db, d, user, user.id, body.pin, request)
    session.locked_at = None
    session.last_active_at = session.last_seen_at = _now()
    record(db, user.name, "security", "Screen unlocked", f"PIN on {d.name}")
    db.commit()
    return {"ok": True}


# ---- my own PIN ------------------------------------------------------------------------------

class PinSetIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    pin: str = Field(min_length=1, max_length=12)


class PasswordOnlyIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)


def _password_again(db: Session, user: User, password: str, request: Request) -> None:
    key = staffcreds.sign_in_key(user)
    _auth._locked_out(db, key)
    if not verify_password(password, user.password_hash):
        _auth._failed(db, key, request, "passwords")
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That password is not right.")


@router.post("/auth/pin")
def set_my_pin(body: PinSetIn, request: Request, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> dict:
    """Choose or change my PIN. Needs my password, so someone at an
    unattended screen cannot set a PIN for themselves on my account."""
    if not authpolicy.pin_allowed(db, user.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{user.role.label} accounts do not use a PIN.")
    _password_again(db, user, body.password, request)
    problem = staffcreds.pin_problem(body.pin)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problem)
    had = bool(user.pin_hash)
    staffcreds.set_pin(user, body.pin)
    record(db, user.name, "security", "Staff PIN changed" if had else "Staff PIN set", user.role.label, user.id)
    notify(db, [user], "security", "Your PIN was changed" if had else "Your PIN is set",
           "If this was not you, tell your manager straight away.", "/profile/security", optional=False)
    db.commit()
    return {"ok": True, "pin_set": True}


@router.post("/auth/pin/remove")
def remove_my_pin(body: PasswordOnlyIn, request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict:
    _password_again(db, user, body.password, request)
    staffcreds.clear_pin(user)
    record(db, user.name, "security", "Staff PIN removed", user.role.label, user.id)
    db.commit()
    return {"ok": True, "pin_set": False}


# ---- first sign-in and resets with an access code ---------------------------------------------

def activation_reason(db: Session, users: list[User], typed_code: str) -> str:
    """Why an access code was refused, for the security log and the owners'
    diagnosis, never for the public answer. Only what the records show."""
    typed = "".join(ch for ch in (typed_code or "").upper() if ch.isalnum())
    if len(typed) != 10 or any(ch not in staffcreds.CODE_ALPHABET for ch in typed):
        return "malformed code (wrong length, or a 0/O/1/I/L that codes never contain)"
    reasons = []
    for u in users:
        latest = db.scalar(select(AuthChallenge).where(AuthChallenge.purpose == "access",
                                                       AuthChallenge.user_id == u.id)
                           .order_by(AuthChallenge.created_at.desc()).limit(1))
        if latest is None:
            reasons.append("no code issued")
        elif latest.tries >= staffcreds.ACCESS_CODE_TRIES:
            reasons.append("code switched off after 5 wrong tries")
        elif latest.expires_at <= _now():
            reasons.append("code expired")
        elif latest.used_at is not None:
            reasons.append("code already used or replaced by a newer one")
        else:
            reasons.append("code does not match the current one")
    if len(users) > 1:
        return "name matches several accounts; " + "; ".join(sorted(set(reasons)))
    return reasons[0] if reasons else "account not found"


class ActivateIn(BaseModel):
    account: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=6, max_length=20)
    new_password: str = Field(min_length=1, max_length=200)
    pin: str | None = Field(default=None, max_length=12)


@router.post("/auth/activate", response_model=LoginOut)
def activate(body: ActivateIn, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginOut:
    """A new person (or one who forgot their password) chooses their own
    password, and a PIN if their role uses one, with the one-time code a
    manager gave them. Signs them in."""
    request.state.response = response
    _auth._network_locked_out(db, request)
    # Every account the name could mean; the code itself picks the right one,
    # because a code belongs to exactly one person (1.47.0).
    candidates = [u for u in staffcreds.accounts_for(db, body.account) if u.is_active and not u.archived_at]
    user = candidates[0] if candidates else staffcreds.find_account(db, body.account)
    key = f"code:{user.id}" if user else f"code:?{body.account.strip().lower()[:100]}"
    for c in candidates:
        _auth._locked_out(db, f"code:{c.id}")
    if not candidates:
        _auth._locked_out(db, key)
    used = None
    for c in candidates:
        used = staffcreds.take_access_code(db, c, body.code, count_tries=len(candidates) == 1)
        if used is not None:
            user = c
            key = f"code:{c.id}"
            break
    temp_password = False
    if used is None:
        # Staff & roles -> Reset password hands out a temporary PASSWORD, which
        # looks just like an access code, and people type it on this screen.
        # It is already a full credential for the account (it signs in on the
        # normal page too), so accepting it here weakens nothing; it only
        # works while the account still has to choose a new password, and
        # wrong guesses count against the same lock-out (1.47.1).
        typed = body.code.strip()
        for c in candidates[:3]:
            if c.must_change_password and c.password_hash and verify_password(typed, c.password_hash):
                user, key, temp_password = c, f"code:{c.id}", True
                used = True
                break
    if used is not None:
        if temp_password and body.new_password == body.code.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "Choose your own new password, not the temporary one you were given.")
        weak = password_problem(body.new_password, user.email or user.username or "", user.name)
        if body.pin and not weak:
            if not authpolicy.pin_allowed(db, user.role):
                weak = f"{user.role.label} accounts do not use a PIN. Leave it empty."
            else:
                weak = staffcreds.pin_problem(body.pin)
        if weak:
            # The code is right but the password or PIN is not acceptable:
            # the code is NOT spent, so the person simply fixes it and retries.
            db.rollback()
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, weak)
    eligible = bool(candidates)
    if used is None:
        _attempt(db, key, False, request, "access code")
        reason = activation_reason(db, candidates, body.code) if eligible else (
            "account not found" if not user else "account inactive or archived")
        security_event(db, "access_code_wrong", "low", f"Activation rejected: {reason}", account=key, ip=client_ip(request),
                       path=request.url.path, every_seconds=60)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            ("That name and code do not match a current access code or temporary password. "
                             "Codes work once, for 24 hours; temporary passwords must be typed exactly, capitals included."))
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.token_version = (user.token_version or 0) + 1
    end_sessions(db, user, "password", "access code")
    if body.pin:
        staffcreds.set_pin(user, body.pin)
    emailed = (not temp_password) and (used.created_by or "").startswith("email:") and bool(user.email)
    if emailed:
        # The code came only to this address, so using it proves the person
        # reads it: email sign-in codes start working at once (1.41.0).
        if not user.email_verified_at:
            user.email_verified_at = _now()
        if not user.totp_enabled and user.two_step_method != "email":
            user.two_step_method = "email"
    db.query(LoginAttempt).filter(LoginAttempt.email.in_([staffcreds.sign_in_key(user), key])).delete(
        synchronize_session=False)
    for req in db.scalars(select(HelpRequest).where(HelpRequest.user_id == user.id, HelpRequest.status == "open")).all():
        req.status, req.handled_by, req.handled_at = "done", "access code used", _now()
    record(db, user.name, "security",
           f"{user.role.label} account activated from the email invitation" if emailed
           else "Account activated with a temporary password" if temp_password
           else "Account activated with an access code",
           "password chosen" + (" and PIN set" if body.pin else "") + (", email confirmed" if emailed else ""),
           user.id)
    from app.services.accounts import PRIVILEGED as _INVITED
    if user.role_id in _INVITED and emailed:
        notify_owners(db, "account_created", f"{user.name} activated their {user.role.label.lower()} account",
                      f"{user.name} chose their own password from the emailed invitation.", "/team",
                      level="warn", exclude=user.id)
    db.flush()
    from app.services.accounts import PRIVILEGED
    if user.role_id in PRIVILEGED and user.email and user.email_verified_at and not emailed:
        # A code a manager showed on screen proves nothing about the inbox; one
        # that came by email to this address (an invitation) already is the
        # email step, so that one signs in directly.
        # Roles with mandatory email sign-in never get a session from a code
        # alone: the new password is saved and the emailed code is the second
        # step, exactly as at a normal sign-in (1.47.0).
        if user.totp_enabled:
            user.totp_enabled = False
        user.two_step_method = "email"
        return _auth._email_sign_in_code(db, user)
    return _auth._signed_in(db, user, request, how="temporary password" if temp_password else "access code")


# ---- "I cannot sign in" -------------------------------------------------------------------

class HelpIn(BaseModel):
    account: str = Field(min_length=1, max_length=120)
    what: str = Field(default="password", pattern="^(password|pin)$")
    device_id: str = Field(default="", max_length=32)


@router.post("/auth/help")
def ask_for_help(body: HelpIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """Puts a request in front of the managers. The answer is the same
    whoever was typed, so it tells nobody who works here."""
    ip = client_ip(request)
    recent = db.scalar(select(func.count(HelpRequest.id)).where(
        HelpRequest.ip == ip, HelpRequest.at >= _now() - timedelta(hours=1))) or 0
    if recent < 10:
        user = staffcreds.find_account(db, body.account) or \
            (db.get(User, body.account.strip()) if len(body.account.strip()) == 32 else None)
        db.add(HelpRequest(user_id=user.id if user else "", typed=body.account.strip()[:120], what=body.what,
                           at=_now(), ip=ip[:60], till_id=body.device_id[:32]))
        security_event(db, "help_requested", "low", f"Sign-in help asked for ({body.what})",
                       account=f"user:{user.id}" if user else "", ip=ip, path=request.url.path, every_seconds=30)
        if user and user.is_active:
            managers = [u for u in db.scalars(select(User).where(User.is_active.is_(True))).all()
                        if {"staff.manage", "hr.manage"} & set(u.permission_codes) and u.id != user.id]
            notify(db, managers, "security", f"{user.name} cannot sign in",
                   f"Asked for help with their {body.what}. Check it is them, then reset it under "
                   "Team → Sign-in and devices.", "/team/sign-in", "info", optional=False)
        db.commit()
    return {"message": "Your manager has been told. Ask them to reset it for you once they have checked it is you."}


# ---- for owners, managers and IT ------------------------------------------------------------------

def _mask(email: str | None) -> str:
    from app.services.email import mask
    return mask(email)


@router.get("/staff-auth/overview")
def overview(db: Session = Depends(get_db),
             viewer: User = Depends(requires("staff.manage", "hr.manage", "security.manage", "offline.manage"))) -> dict:
    """The sign-in picture for the owners and managers: the rules, each
    account's sign-in methods (never a secret), help requests and tills."""
    perms = set(viewer.permission_codes)
    people = db.scalars(select(User).where(User.archived_at.is_(None)).order_by(User.name)).all()
    passkeys: dict[str, int] = dict(db.execute(select(PasskeyCredential.user_id, func.count(PasskeyCredential.id))
                                               .where(PasskeyCredential.revoked_at.is_(None))
                                               .group_by(PasskeyCredential.user_id)).all())
    from app.models.staffauth import AuthChallenge
    open_codes: dict[str, datetime] = dict(db.execute(
        select(AuthChallenge.user_id, func.max(AuthChallenge.expires_at)).where(
            AuthChallenge.purpose == "access", AuthChallenge.used_at.is_(None), AuthChallenge.expires_at > _now())
        .group_by(AuthChallenge.user_id)).all())
    rules: dict[str, dict] = {}
    rows = []
    for u in people:
        if u.role_id not in rules:
            rules[u.role_id] = authpolicy.methods_for(db, u)
        m = rules[u.role_id]
        code_until = open_codes.get(u.id)
        rows.append({
            "id": u.id, "name": u.name, "role_id": u.role_id, "role": u.role.label, "active": u.is_active,
            "email": _mask(u.email) if u.email else "", "email_verified": u.email_verified_at is not None,
            "username": u.username or "", "employee_no": u.employee_no or "",
            "pin_allowed": m["pin"], "pin_set": bool(u.pin_hash), "pin_locked": staffcreds.pin_locked(u),
            "pin_blocked": staffcreds.pin_blocked(u), "passkeys": passkeys.get(u.id, 0),
            "passkey_allowed": m["passkey"], "privileged": m["privileged"],
            "access_code_until": code_until.isoformat() if code_until else None,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "may_reset": ("staff.manage" in perms and u.role_id != "owner")
            or ("hr.manage" in perms and not m["privileged"]),
        })
    requests_ = db.scalars(select(HelpRequest).where(HelpRequest.status == "open")
                           .order_by(HelpRequest.at.desc()).limit(50)).all()
    names = {u.id: u.name for u in people}
    tills = db.scalars(select(OfflineDevice).where(OfflineDevice.status != "revoked")
                       .order_by(OfflineDevice.name)).all()
    return {
        "policy": authpolicy.describe(db),
        "lock_minutes": int((db.get(Setting, "lock.after_minutes").value if db.get(Setting, "lock.after_minutes")
                             else "10") or 10),
        "people": rows,
        "requests": [{"id": r.id, "at": r.at.isoformat(), "what": r.what, "typed": r.typed,
                      "user_id": r.user_id, "name": names.get(r.user_id, "")} for r in requests_],
        "tills": [{"id": d.id, "name": d.name, "status": d.status, "quick_login": d.quick_login,
                   "staff_list": d.staff_list, "assigned": sorted(_assigned(d)),
                   "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None} for d in tills],
        "may": {"policy": "settings.edit" in perms, "tills": "offline.manage" in perms,
                "reset": bool({"staff.manage", "hr.manage"} & perms)},
    }


class PolicyIn(BaseModel):
    pin_roles: list[str] = Field(default_factory=list, max_length=40)
    passkey_roles: list[str] | str = "*"
    pin_failures: int = Field(ge=authpolicy.PIN_FAILURES_RANGE[0], le=authpolicy.PIN_FAILURES_RANGE[1])
    lock_minutes: int


def _put(db: Session, key: str, value: str, label: str) -> None:
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value, label=label))


@router.put("/staff-auth/policy")
def update_policy(body: PolicyIn, db: Session = Depends(get_db), user: User = Depends(requires("settings.edit"))) -> dict:
    """The owners' sign-in rules. Within safe bounds: a password always works,
    a privileged role can never be given a PIN, failure limits stay 3..10,
    and the screen lock is one of 1, 2, 5, 10 or 15 minutes."""
    roles = {r.id: r for r in db.scalars(select(Role)).all()}
    unknown = [r for r in body.pin_roles if r not in roles]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown role: {unknown[0]}")
    refused = [roles[r].label for r in body.pin_roles if authpolicy.privileged(roles[r])]
    if refused:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{', '.join(refused)} accounts can approve money, change settings or see private "
                            "records, so they never sign in with a PIN.")
    if body.lock_minutes not in authpolicy.LOCK_MINUTE_CHOICES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose 1, 2, 5, 10 or 15 minutes.")
    passkeys = "*" if body.passkey_roles == "*" else ",".join(r for r in body.passkey_roles if r in roles)
    before = authpolicy.describe(db)
    before_lock = db.get(Setting, "lock.after_minutes")
    _put(db, authpolicy.PIN_ROLES_KEY, ",".join(sorted(set(body.pin_roles))), "Roles that may sign in with a PIN")
    _put(db, authpolicy.PASSKEY_ROLES_KEY, passkeys, "Roles that may sign in with a passkey")
    _put(db, authpolicy.PIN_FAILURES_KEY, str(body.pin_failures), "Wrong PINs before a PIN locks")
    _put(db, "lock.after_minutes", str(body.lock_minutes), "Lock the screen after this many idle minutes")
    db.flush()
    after = authpolicy.describe(db)
    record(db, user.name, "security", "Sign-in rules changed", "PIN, passkey, failure limit, screen lock", "",
           before={"pin_roles": before["pin_roles"], "passkey_roles": before["passkey_roles"],
                   "pin_failures": before["pin_failures"], "lock_minutes": before_lock.value if before_lock else "10"},
           after={"pin_roles": after["pin_roles"], "passkey_roles": after["passkey_roles"],
                  "pin_failures": after["pin_failures"], "lock_minutes": body.lock_minutes})
    security_event(db, "policy_changed", "medium", f"Sign-in rules changed by {user.name}", every_seconds=0)
    notify_owners(db, "access_changed", "Sign-in rules changed", f"By {user.name}.", "/team/sign-in", exclude=user.id)
    # Anyone whose role lost PIN sign-in keeps no PIN.
    for member in db.scalars(select(User).where(User.pin_hash != "")).all():
        if not authpolicy.pin_allowed(db, member.role):
            staffcreds.clear_pin(member)
    db.commit()
    return after


def _target(db: Session, manager: User, user_id: str) -> User:
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That account no longer exists.")
    if target.id == manager.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Change your own sign-in from your profile.")
    if target.role_id == "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "An owner's sign-in is never reset by someone else here. Owners use Forgot your "
                            "password, or the owner recovery procedure.")
    perms = set(manager.permission_codes)
    if "staff.manage" not in perms and authpolicy.privileged(target.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Managers reset cashier and kitchen accounts only. An owner handles this one.")
    return target


class ResetIn(BaseModel):
    identity_check: str = Field(min_length=3, max_length=200)


@router.post("/staff-auth/people/{user_id}/access-code")
def give_access_code(user_id: str, body: ResetIn, db: Session = Depends(get_db),
                     manager: User = Depends(requires("staff.manage", "hr.manage"))) -> dict:
    """A one-time code (24 hours) for the person to choose a new password
    (and PIN). Shown once; their old password works until they use it, then
    every session they had ends."""
    target = _target(db, manager, user_id)
    if not target.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "This account is switched off. Restore it first.")
    code, until = staffcreds.new_access_code(db, target, manager.name)
    # A verified manager has issued a fresh credential. Reset only the old
    # account-specific activation attempt counter, not password or network limits.
    db.query(LoginAttempt).filter(LoginAttempt.email == f"code:{target.id}").delete(synchronize_session=False)
    for req in db.scalars(select(HelpRequest).where(HelpRequest.user_id == target.id, HelpRequest.status == "open")).all():
        req.status, req.handled_by, req.handled_at = "done", manager.name, _now()
    record(db, manager.name, "security", "Access code given", f"{target.name}. Identity: {body.identity_check}", target.id)
    security_event(db, "access_code_issued", "low", f"{manager.name} gave {target.name} an access code",
                   account=f"user:{target.id}", every_seconds=0)
    notify(db, [target], "security", "A manager gave you an access code",
           f"{manager.name} gave you a code to set a new password. If you did not ask, tell an owner.",
           "/profile/security", "warn", optional=False)
    db.commit()
    return {"code": code, "until": until.isoformat(), "account": target.username or target.employee_no or target.email,
            "name": target.name}


@router.post("/staff-auth/people/{user_id}/pin/reset")
def reset_pin(user_id: str, body: ResetIn, db: Session = Depends(get_db),
              manager: User = Depends(requires("staff.manage", "hr.manage"))) -> dict:
    """Clears a forgotten or switched-off PIN. The person signs in with their
    password and chooses a new one; their open sessions end."""
    target = _target(db, manager, user_id)
    staffcreds.clear_pin(target)
    target.token_version = (target.token_version or 0) + 1
    end_sessions(db, target, "revoked", manager.name)
    for req in db.scalars(select(HelpRequest).where(HelpRequest.user_id == target.id, HelpRequest.status == "open",
                                                    HelpRequest.what == "pin")).all():
        req.status, req.handled_by, req.handled_at = "done", manager.name, _now()
    record(db, manager.name, "security", "Staff PIN reset", f"{target.name}. Identity: {body.identity_check}", target.id)
    security_event(db, "pin_reset", "low", f"{manager.name} reset {target.name}'s PIN",
                   account=f"user:{target.id}", every_seconds=0)
    notify(db, [target], "security", "Your PIN was reset",
           f"{manager.name} reset it. Sign in with your password and choose a new one.", "/profile/security",
           "warn", optional=False)
    db.commit()
    return {"ok": True}


@router.post("/staff-auth/requests/{request_id}/close")
def close_request(request_id: str, db: Session = Depends(get_db),
                  manager: User = Depends(requires("staff.manage", "hr.manage"))) -> dict:
    row = db.get(HelpRequest, request_id)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That request no longer exists.")
    row.status, row.handled_by, row.handled_at = "closed", manager.name, _now()
    record(db, manager.name, "security", "Sign-in help request closed", row.typed, row.id)
    db.commit()
    return {"ok": True}


class TillSettingsIn(BaseModel):
    quick_login: bool
    staff_list: bool = False
    assigned: list[str] = Field(default_factory=list, max_length=200)


@router.put("/staff-auth/tills/{device_id}")
def till_settings(device_id: str, body: TillSettingsIn, db: Session = Depends(get_db),
                  user: User = Depends(requires("offline.manage"))) -> dict:
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That device is not registered.")
    if d.status != "approved" and body.quick_login:
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve the device first.")
    people = [i for i in body.assigned if db.get(User, i)]
    before = {"quick_login": d.quick_login, "staff_list": d.staff_list, "assigned": d.assigned}
    d.quick_login = body.quick_login
    d.staff_list = body.quick_login and body.staff_list
    d.assigned = ",".join(sorted(set(people)))
    record(db, user.name, "security", "Till sign-in settings changed", d.name, d.id, before=before,
           after={"quick_login": d.quick_login, "staff_list": d.staff_list, "assigned": d.assigned})
    security_event(db, "till_settings", "low", f"{user.name} changed PIN sign-in on {d.name}", every_seconds=0)
    db.commit()
    return {"id": d.id, "quick_login": d.quick_login, "staff_list": d.staff_list, "assigned": sorted(_assigned(d))}


# ---- why an activation fails: for owners, managers and IT (1.47.0) -------------

@router.get("/staff-auth/people/{user_id}/activation")
def activation_status(user_id: str, db: Session = Depends(get_db), viewer: User = Depends(current_user)) -> dict:
    """Everything the records show about one person's access code, and what to
    do. Never the code, a hash or a password."""
    from app.models.ops import SecurityEvent
    from app.models.people import Employee
    perms = set(viewer.permission_codes)
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such account.")
    if not ("staff.manage" in perms or "it.view" in perms or
            ("hr.manage" in perms and not authpolicy.privileged(target.role))):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners, managers and IT can see this.")
    record_row = db.scalar(select(Employee).where(Employee.user_id == target.id))
    codes = db.scalars(select(AuthChallenge).where(AuthChallenge.purpose == "access", AuthChallenge.user_id == target.id)
                       .order_by(AuthChallenge.created_at.desc()).limit(5)).all()
    latest = codes[0] if codes else None
    moment = _now()
    if latest is None:
        code_state = "no code issued"
    elif latest.used_at is None and latest.expires_at > moment:
        code_state = "current"
    elif latest.tries >= staffcreds.ACCESS_CODE_TRIES:
        code_state = "switched off after 5 wrong tries"
    elif latest.used_at is not None and latest.expires_at > moment and latest.used_at < latest.expires_at:
        code_state = "used, or replaced by a newer code"
    else:
        code_state = "expired" if latest.expires_at <= moment else "used"
    # Names that point at more than one account.
    conflicts = []
    for label, value in (("username", target.username), ("sign-in staff number", target.employee_no),
                         ("staff-record number", record_row.number if record_row else None)):
        if value:
            others = [u for u in staffcreds.accounts_for(db, value) if u.id != target.id]
            if others:
                conflicts.append({"identifier": label, "value": value, "also": [u.name for u in others]})
    failure = db.scalar(select(SecurityEvent).where(SecurityEvent.kind == "access_code_wrong",
                                                    SecurityEvent.account == f"code:{target.id}")
                        .order_by(SecurityEvent.at.desc()).limit(1))
    locked = db.scalar(select(func.count(LoginAttempt.id)).where(LoginAttempt.email == f"code:{target.id}",
                                                                 LoginAttempt.succeeded.is_(False))) or 0
    status_word = "active" if target.is_active and not target.archived_at else (
        "archived" if target.archived_at else "switched off")
    if status_word != "active":
        advice = "Restore the account first, then give a new access code."
    elif target.role_id in ("owner", "it", "manager", "accountant", "analyst"):
        advice = ("This role signs in with email: send a password reset to the person's confirmed email, or, "
                  "for a new account, use the emailed invitation.") if target.email else \
            "Add the person's own email address first; this role signs in with email."
    elif conflicts:
        advice = ("The person can sign in with their username"
                  + (f" @{target.username}" if target.username else "") + ". Give a new access code and "
                  "use the personal link it shows, which names the account exactly.")
    elif code_state == "current":
        advice = "A code is waiting. Make sure the person uses the latest one; giving another cancels it."
    elif code_state == "no code issued" and not target.must_change_password:
        advice = "No code needed: the account already has a password. A forgotten password needs a new code."
    else:
        advice = "Give a new access code (it cancels any earlier one) and share the personal link it shows."
    return {
        "name": target.name, "role": target.role.label, "status": status_word,
        "username": target.username or "", "sign_in_staff_no": target.employee_no or "",
        "staff_record_no": record_row.number if record_row else "",
        "email": "set, confirmed" if target.email and target.email_verified_at else ("set, not confirmed" if target.email else "none"),
        "code": {"state": code_state,
                 "issued_at": latest.created_at.isoformat() if latest else None,
                 "expires_at": latest.expires_at.isoformat() if latest else None,
                 "wrong_tries": latest.tries if latest else 0,
                 "issued_by": (latest.created_by or "").replace("email:", "") if latest else "",
                 "earlier_codes": max(0, len(codes) - 1)},
        "account_wrong_tries_recent": locked,
        "latest_failure": {"at": failure.at.isoformat(), "detail": failure.detail} if failure else None,
        "conflicts": conflicts,
        "advice": advice,
    }
