"""Sign in, sign out, who am I, and changing your own password."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.net import approximate_location, client_ip, is_loopback
from app.core.permissions import clear_session_cookie, current_user, require_fresh, set_session_cookie, wants_cookie
from app.core.security import (
    create_access_token, create_ticket, decode_token, hash_password, password_problem, verify_password,
)
from app.models.access import EmailChallenge, LoginAttempt, Role, Setting, TrustedDevice, User, UserSession
from app.services import email as mail
from app.schemas.access import (
    CodeIn, LoginIn, LoginOut, LogoutIn, PasswordChangeIn, PasswordIn, TwoStepConfirmIn, TwoStepOffIn, UserOut,
)
from app.services import twostep
from app.services import demo as _demo
from app.services.staffcreds import find_account, shown_identity, sign_in_key
from app.services import authpolicy
from app.models.staffauth import PasskeyCredential
from app.services.accounts import PRIVILEGED as PRIVILEGED_ROLES
from app.services.accounts import (
    describe_device, end_sessions, has_two_step, local_time, notify, notify_owners, owners, start_session,
    trust_days, two_step_required,
)
from app.services.audit import record

router = APIRouter(prefix="/auth", tags=["auth"])

MAX_FAILURES = 5
LOCKOUT_MINUTES = 15


def _user_out(user: User, db: Session | None = None) -> UserOut:
    return UserOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role_id=user.role_id,
        role_label=user.role.label,
        extra_role_ids=[r.id for r in user.extra_roles],
        extra_role_labels=[r.label for r in user.extra_roles],
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        photo_id=user.photo_id,
        totp_enabled=user.totp_enabled,
        two_step_required=bool(db and not has_two_step(user) and two_step_required(db, user)),
        email_verified=user.email_verified_at is not None,
        two_step_method=user.two_step_method or ("app" if user.totp_enabled else ""),
        demo=bool(db and _demo.is_demo_account(db, user)),
        username=user.username,
        employee_no=user.employee_no,
        pin_set=bool(user.pin_hash),
        pin_allowed=bool(db and authpolicy.pin_allowed(db, user.role)),
        passkey_allowed=bool(db and authpolicy.passkey_allowed(db, user.role)),
        passkeys=(db.scalar(select(func.count(PasskeyCredential.id)).where(
            PasskeyCredential.user_id == user.id, PasskeyCredential.revoked_at.is_(None))) or 0) if db else 0,
    )


def _failed(db: Session, email: str, request: Request, why: str) -> None:
    """Counts a failed try and, the moment an account locks, tells the owners."""
    moment = datetime.now(timezone.utc)
    device, browser = describe_device(request.headers.get("user-agent", ""))
    db.add(LoginAttempt(email=email, at=moment, succeeded=False,
                        ip=client_ip(request), device=f"{device}, {browser}"))
    from app.services.ops import security_event
    security_event(db, "failed_sign_in", "low", f"Wrong {why}", account=email,
                   ip=client_ip(request), path=request.url.path, every_seconds=60)
    db.flush()
    since = moment - timedelta(minutes=LOCKOUT_MINUTES)
    failures = db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.email == email, LoginAttempt.succeeded.is_(False), LoginAttempt.at >= since)) or 0
    if failures == MAX_FAILURES:
        known = db.get(User, email[5:]) if email.startswith("user:") else \
            db.scalar(select(User).where(User.email == email))
        record(db, "System", "security", "Sign-in locked", f"{MAX_FAILURES} wrong {why} in {LOCKOUT_MINUTES} min", email)
        security_event(db, "sign_in_locked", "high", f"{MAX_FAILURES} wrong {why} in {LOCKOUT_MINUTES} minutes",
                       account=email, ip=client_ip(request), path=request.url.path,
                       every_seconds=0)
        notify_owners(db, "failed_logins", f"{known.name if known else email}: sign-in locked",
                      f"{MAX_FAILURES} wrong {why} in {LOCKOUT_MINUTES} minutes from {device}, {browser}. "
                      "It unlocks by itself; a password reset unlocks it now.",
                      f"/team/{known.id}" if known else "/team", level="warn")
        if known:
            notify(db, [known], "failed_logins", "Someone is trying to sign in as you",
                   f"{MAX_FAILURES} wrong {why} on your account.", "/profile/security", "warn", optional=False)
        # The owners hear by email as well, so it is seen even away from the screen.
        for o in owners(db):
            if not known or o.id != known.id:
                mail.send_owner_alert(db, o, f"{known.name if known else email}: sign-in locked",
                                      f"{MAX_FAILURES} wrong {why} in {LOCKOUT_MINUTES} minutes from {device}, {browser}, "
                                      f"network address {client_ip(request) or 'unknown'}. "
                                      "It unlocks by itself; a password reset unlocks it now.")


# Failed sign-ins from one network address across every account. A whole
# restaurant behind one mobile router stays well under it; someone trying a
# list of emails and passwords does not.
NETWORK_FAILURES = 25
_STAND_IN_HASH: str | None = None


def _stand_in() -> str:
    """A hash to check a password against when no such account exists, so
    a wrong name takes as long as a wrong password. Made on first use, not
    at start-up: on the hosted server's small CPU one hash costs about a
    second of every wake-up (1.48.0)."""
    global _STAND_IN_HASH
    if _STAND_IN_HASH is None:
        _STAND_IN_HASH = hash_password(secrets.token_urlsafe(16))
    return _STAND_IN_HASH


def _network_locked_out(db: Session, request: Request) -> None:
    ip = client_ip(request)
    # The computer the server runs on (the restaurant's own counter
    # computer) is not held back; each account's own limit still applies.
    # Judged on the connection itself, so a typed-in header cannot claim it.
    if not ip or is_loopback(request):
        return
    since = datetime.now(timezone.utc) - timedelta(minutes=LOCKOUT_MINUTES)
    failures = db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.ip == ip, LoginAttempt.succeeded.is_(False), LoginAttempt.at >= since)) or 0
    if failures >= NETWORK_FAILURES:
        from app.services.ops import security_event
        security_event(db, "network_locked", "high", f"{failures} failed sign-ins from one address in {LOCKOUT_MINUTES} minutes",
                       ip=ip, path=request.url.path, every_seconds=300)
        db.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed sign-ins from this network. Try again in {LOCKOUT_MINUTES} minutes.",
        )


def _locked_out(db: Session, email: str) -> None:
    since = datetime.now(timezone.utc) - timedelta(minutes=LOCKOUT_MINUTES)
    failures = db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.email == email, LoginAttempt.succeeded.is_(False), LoginAttempt.at >= since)) or 0
    if failures >= MAX_FAILURES:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed attempts. Try again in {LOCKOUT_MINUTES} minutes.",
        )


# Wrong tries just before a right one that make a sign-in look suspicious:
# someone may have guessed the password.
SUSPICIOUS_AFTER = 3


def _recent_failures(db: Session, email: str) -> int:
    """Wrong tries in the last 15 minutes since the last good sign-in, so one
    burst of failures is reported once, not again at every later sign-in."""
    since = datetime.now(timezone.utc) - timedelta(minutes=LOCKOUT_MINUTES)
    last_good = db.scalar(select(func.max(LoginAttempt.at)).where(
        LoginAttempt.email == email, LoginAttempt.succeeded.is_(True), LoginAttempt.at >= since))
    since = max(since, last_good) if last_good else since
    return db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.email == email, LoginAttempt.succeeded.is_(False), LoginAttempt.at >= since)) or 0


def _signed_in(db: Session, user: User, request: Request, trust: bool = False,
               trusted_device: bool = False, method: str = "password", till_id: str = "",
               how: str = "", strong: bool = True, shared_device: bool = False,
               device_name: str = "") -> LoginOut:
    """The last step of every sign-in: a session, a token, a record."""
    moment = datetime.now(timezone.utc)
    device, browser = describe_device(request.headers.get("user-agent", ""))
    ip = client_ip(request)
    key = sign_in_key(user)
    failures = _recent_failures(db, key)
    db.add(LoginAttempt(email=key, at=moment, succeeded=True, ip=ip, device=f"{device}, {browser}"))
    token, expires, session = start_session(db, user, request, method=method, till_id=till_id)
    # A sign-in that met every check the account needs (the emailed code, a
    # quick sign-in, or a password where nothing more is required) counts as
    # a strong check for sensitive actions; a remembered device alone does
    # not (1.49.0).
    if strong and not trusted_device:
        session.strong_at = moment
    user.last_login_at = moment
    record(db, user.name, "security", "Signed in",
           f"{user.role.label} · {device}, {browser}" + (" · trusted device" if trusted_device else "")
           + (f" · {how}" if how else ""))
    if failures >= SUSPICIOUS_AFTER and not _demo.is_demo_account(db, user):
        _suspicious(db, user, device, browser, ip, failures, session.id, approximate_location(request))
    out = LoginOut(token=token, expires_at=expires.isoformat(), user=_user_out(user, db),
                   permissions=user.permission_codes, session_id=session.id, trusted_device=trusted_device)
    trust_secret = None
    if trust and failures == 0 and trust_days(db, user) > 0 and not shared_device and not till_id:
        trust_secret, until = _trust_device(db, user, device, browser, ip, device_name)
        out.trust_token, out.trust_until = trust_secret, until.isoformat()
        record(db, user.name, "security", "Device trusted", f"{device}, {browser} until {local_time(until)}")
        if user.role_id in PRIVILEGED_ROLES and user.email:
            # Worth an email: a new device can now skip the code (1.49.0).
            mail.send_security_change(db, user, "A device was remembered for your Green Buffet account", [
                f"{device_name or 'A ' + device} ({browser}) was remembered for your account on {local_time(moment)}.",
                f"For the next {trust_days(db, user)} days it can sign in with your password without an email code.",
                "If this was you, there is nothing to do.",
                "If you do not recognise it, open My profile, Security, and remove it.",
            ])
    db.commit()
    db.refresh(user)
    out = _deliver(out, request, token, expires)
    if trust_secret and out.cookie_session:
        # Kept in an HttpOnly cookie that page scripts cannot read; the body
        # no longer carries it (1.49.0).
        response = getattr(request.state, "response", None)
        if response is not None:
            set_trust_cookie(response, request, user, trust_secret, until)
            out.trust_token = None
    return out


def _deliver(out: LoginOut, request: Request, token: str, expires: datetime) -> LoginOut:
    """For the app on the same address, the token goes into an HttpOnly
    cookie and never reaches the page's scripts; the body says so."""
    if wants_cookie(request):
        response = getattr(request.state, "response", None)
        if response is not None:
            set_session_cookie(response, request, token, expires)
            out.token = ""
            out.cookie_session = True
    return out


def _suspicious(db: Session, user: User, device: str, browser: str, ip: str, failures: int, session_id: str,
                where: str = "") -> None:
    """A right password straight after several wrong ones: the person and the
    owners hear about it at once, whatever their notice settings."""
    from app.core.security import create_not_me_token
    from app.services.ops import security_event
    when = local_time(datetime.now(timezone.utc))
    why = f"{failures} wrong tries in the {LOCKOUT_MINUTES} minutes before it"
    security_event(db, "suspicious_sign_in", "high", f"Signed in after {why}", account=sign_in_key(user), ip=ip,
                   path="/api/v1/auth/login", every_seconds=0)
    record(db, "System", "security", "Suspicious sign-in", f"{device}, {browser} after {why}", shown_identity(user))
    notify(db, [user], "security", "Check this sign-in",
           f"Your account was signed in to on {device}, {browser} after {why}.", "/profile/security", "warn",
           optional=False)
    mail.send_sign_in_notice(db, user, device, browser, when, ip,
                             create_not_me_token(user.id, user.token_version or 0, session_id),
                             why, "signed in after failed attempts", where=where)
    for o in owners(db):
        if o.id == user.id:
            continue
        notify(db, [o], "failed_logins", f"{user.name}: sign-in after wrong tries",
               f"{device}, {browser} · {ip} · {why}", f"/team/{user.id}", "warn", optional=False)
        mail.send_owner_alert(db, o, f"{user.name} signed in after several wrong tries",
                              f"{user.role.label} account, {device}, {browser}, at {when}, network address "
                              f"{ip or 'unknown'}, after {why}. If {user.name.split()[0]} does not recognise it, "
                              "end their sessions under Team.")


# ---- trusted devices --------------------------------------------------------

def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _trust_device(db: Session, user: User, device: str, browser: str, ip: str,
                  name: str = "") -> tuple[str, datetime]:
    moment = datetime.now(timezone.utc)
    secret = secrets.token_urlsafe(32)
    until = moment + timedelta(days=trust_days(db, user))
    db.add(TrustedDevice(user_id=user.id, secret_hash=_hash(secret), device=device[:60], browser=browser[:60],
                         ip=ip[:60], token_version=user.token_version or 0, created_at=moment, expires_at=until,
                         name=(name or "").strip()[:60], role_id=user.role_id))
    return secret, until


TRUST_COOKIE_PREFIX = "gb_dt_"


def _trust_cookie_name(user: User) -> str:
    # One per account, so two people on one personal computer do not share it.
    return TRUST_COOKIE_PREFIX + hashlib.sha256(user.id.encode()).hexdigest()[:16]


def set_trust_cookie(response: Response, request: Request, user: User, secret: str, until: datetime) -> None:
    response.set_cookie(_trust_cookie_name(user), secret, expires=until, path="/api/v1/auth", httponly=True,
                        secure=request.url.scheme == "https" or settings.ENVIRONMENT == "production",
                        samesite="strict")


def trust_secret_from(request: Request, user: User, given: str | None) -> str | None:
    """The remembered-device secret: from its HttpOnly cookie (1.49.0), or, for
    devices remembered before that, from the request body."""
    return request.cookies.get(_trust_cookie_name(user)) or given


def _trusted(db: Session, user: User, secret: str | None, request: Request) -> TrustedDevice | None:
    """The trusted-device row this browser holds for this account, if it still
    counts: not expired or revoked, from the same kind of device and browser,
    the account's sign-ins not reset since, trust still allowed for the
    account, and no wrong tries on it just now."""
    secret = trust_secret_from(request, user, secret)
    days = trust_days(db, user)
    if not secret or days <= 0:
        return None
    row = db.scalar(select(TrustedDevice).where(TrustedDevice.secret_hash == _hash(secret)))
    moment = datetime.now(timezone.utc)
    device, browser = describe_device(request.headers.get("user-agent", ""))
    if (not row or row.user_id != user.id or row.revoked_at or row.expires_at <= moment
            or row.token_version != (user.token_version or 0) or (row.device, row.browser) != (device, browser)):
        return None
    # A shorter limit set by the owners applies to devices remembered before
    # it, too (1.49.0); and a device remembered under another role is checked
    # again.
    if row.created_at + timedelta(days=days) <= moment:
        return None
    if row.role_id and row.role_id != user.role_id:
        return None
    if _recent_failures(db, sign_in_key(user)) > 0:
        return None
    row.last_used_at = moment
    return row


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


# What each kind of account opens on, in the words of the sign-in screen.
SIGN_IN_ORDER = ["owner", "manager", "accountant", "analyst", "cashier", "kitchen", "it"]
SIGN_IN_SEES = {
    "owner": "Everything: sales, money, staff and settings",
    "manager": "Service, approvals at the till, menu, stock, staff and reports",
    "accountant": "Takings, the books, suppliers and payroll",
    "analyst": "Business analytics and reports: reads everything, changes nothing",
    "cashier": "The till, orders and collection",
    "kitchen": "The kitchen display, sold-out items, stock counts and waste",
}


# Whether an account still has the shared test password, kept per password
# hash so each one is checked once, not on every visit to the sign-in page.
# Once someone changes or resets their password it is no longer shown.
_TEST_PASSWORD_CHECKED: dict[str, bool] = {}


def _still_test_password(user: User, test_password: str) -> bool:
    known = _TEST_PASSWORD_CHECKED.get(user.password_hash)
    if known is None:
        known = verify_password(test_password, user.password_hash)
        if len(_TEST_PASSWORD_CHECKED) > 500:
            _TEST_PASSWORD_CHECKED.clear()
        _TEST_PASSWORD_CHECKED[user.password_hash] = known
    return known


@router.get("/roles")
def sign_in_roles(db: Session = Depends(get_db)) -> list[dict]:
    """The kinds of account someone can sign in as, for the sign-in screen.

    Public, because it is shown before anyone signs in. The seven standard
    roles always appear, like the demo's account cards; a role the owner made
    up appears once someone has an account with it. Each card carries the
    names and emails of its active accounts unless the owner has switched
    that off; never a password, and never a disabled account.
    """
    roles = db.scalars(select(Role)).all()
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name)).all()
    in_use = {u.role_id for u in users}
    rows = [r for r in roles if r.id in SIGN_IN_ORDER or r.id in in_use]
    rows.sort(key=lambda r: (SIGN_IN_ORDER.index(r.id) if r.id in SIGN_IN_ORDER else 99, r.label))

    # One tap to sign in, like the demo: each card lists its people, and a tap
    # fills the email. This is a counter system on the restaurant's own
    # network, where everyone already knows who works there; the owner can
    # still switch it off in Settings, and the password is always typed.
    setting = db.get(Setting, "signin.show_accounts")
    show = settings.ENVIRONMENT == "demo" and (setting.value if setting else "true") != "false"
    # Test mode (scripts\test-sign-in.ps1): the shared test password rides
    # along so a tap and Enter signs in, like the demo. Never in production,
    # whatever the switch says.
    fill = db.get(Setting, "signin.fill_passwords")
    test_password = None
    if show and fill and fill.value == "true" and settings.test_sign_in_allowed:
        from app.test_sign_in import TEST_PASSWORD
        test_password = TEST_PASSWORD
    by_role: dict[str, list[dict]] = {}
    if show:
        for u in users:
            if u.created_by != "demo":
                continue
            entry = {"name": u.name, "email": u.email}
            # On the public demo only the invented staff share the test
            # password; a real account (the owner's own) keeps its own and is
            # never shown with one.
            if test_password and settings.ENVIRONMENT != "demo":
                entry["password"] = test_password
            elif test_password and u.created_by == "demo" and _still_test_password(u, test_password):
                # On the hosted test system only the test accounts are shown,
                # and only while they still have the test password.
                entry["password"] = test_password
            by_role.setdefault(u.role_id, []).append(entry)
    return [
        {"id": r.id, "label": r.label, "sees": SIGN_IN_SEES.get(r.id) or r.description,
         "accounts": by_role.get(r.id, [])}
        for r in rows
    ]


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginOut:
    request.state.response = response
    # An email address, a username or a staff number (1.40.0). Failed tries
    # count against the account however its name was typed.
    _network_locked_out(db, request)
    from app.services.staffcreds import accounts_for
    candidates = accounts_for(db, body.email)[:3]
    user = candidates[0] if candidates else None
    email = sign_in_key(user) if user else body.email.strip().lower()
    _locked_out(db, email)
    # A password is checked even for an address with no account, against a
    # stand-in, so the time taken does not tell a guesser which emails exist.
    stored, active = (user.password_hash if user else _stand_in()), bool(user and user.is_active)
    # Hand the database connection back to the pool while the slow password
    # check runs (and waits its turn, see core/security.py). Held through it,
    # a burst of sign-ins used up every connection and other requests failed.
    db.commit()
    ok = verify_password(body.password, stored) and active
    if not ok and len(candidates) > 1:
        # A staff number that is also someone else's username or sign-in
        # number: the password decides which of them this is (1.47.0).
        for other in candidates[1:]:
            if other.is_active and verify_password(body.password, other.password_hash):
                user, ok, email = other, True, sign_in_key(other)
                _locked_out(db, email)
                break
    if not ok:
        _failed(db, email, request, "passwords")
        db.commit()
        # The same message either way, so the form cannot be used to discover emails.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "The name or password is incorrect.")

    # Checked only after the password, so it reveals nothing to a guesser,
    # and not counted as a failure: the person knows their password, they
    # just picked the wrong kind of account.
    if body.role_id and body.role_id != user.role_id:
        chosen = db.get(Role, body.role_id)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"This is {_article(user.role.label)} {user.role.label} account, not "
            f"{_article(chosen.label if chosen else body.role_id)} {chosen.label if chosen else body.role_id} one. "
            f"Choose {user.role.label} and sign in again.",
        )

    from app.services.accounts import PRIVILEGED
    if user.role_id in PRIVILEGED and two_step_required(db, user):
        if not user.email:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This role requires an email address. Ask an owner to add your own email.")
        if body.email.strip().lower() != user.email.strip().lower():
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in with your registered email address for this role.")
        if user.email_verified_at:
            if user.totp_enabled:
                _retire_app(db, user)
            user.two_step_method = "email"
            # A personal device the person chose to remember after a full
            # sign-in skips the code, never the password (1.49.0).
            if not body.shared_device and _trusted(db, user, body.device_trust, request):
                return _signed_in(db, user, request, trusted_device=True, strong=False)
            return _email_sign_in_code(db, user, shared=body.shared_device)
        # The existing restricted setup session permits email verification only,
        # not business operations, until mandatory two-step is configured.

    # The hosted test system with the second step paused (TWO_STEP_PAUSED,
    # refused in production): the password alone signs in.
    if settings.two_step_paused:
        return _signed_in(db, user, request)

    # A device the person trusted after a full sign-in skips the code, never
    # the password. Owners and IT never get this.
    if has_two_step(user) and _trusted(db, user, body.device_trust, request):
        return _signed_in(db, user, request, trusted_device=True, strong=False)
    if user.totp_enabled:
        # The authenticator app is retired (1.36.0): emailed codes replace it.
        # An account still on the app moves to email codes here, at its next
        # sign-in, if its address is confirmed and email works. If not, the
        # app keeps working for now, so nobody is locked out; the person is
        # asked to confirm their email under Security.
        if user.email_verified_at and mail.configured():
            _retire_app(db, user)
            return _email_sign_in_code(db, user)
        return LoginOut(token="", expires_at="", user=_user_out(user, db), permissions=[],
                        needs_code=True, code_by="app", ticket=create_ticket(user.id, user.token_version or 0),
                        may_trust=trust_days(db, user) > 0)
    if user.two_step_method == "email" and user.email_verified_at:
        return _email_sign_in_code(db, user)
    return _signed_in(db, user, request)


def _retire_app(db: Session, user: User) -> None:
    """Moves one account from the authenticator app to emailed codes. The
    app's secret is kept (unused) and nothing in the history is removed;
    recovery codes stay valid."""
    user.totp_enabled = False
    user.two_step_method = "email"
    record(db, user.name, "security", "Two-step moved from the authenticator app to email codes",
           mail.mask(user.email), user.id)
    notify(db, [user], "security", "Sign-in codes now come by email",
           "The authenticator app is no longer used. Your codes now arrive at your confirmed email address; "
           "your recovery codes still work.", "/profile/security", optional=False)


def _email_sign_in_code(db: Session, user: User, shared: bool = False) -> LoginOut:
    """Right password; now a code by email. No session exists until it is entered."""
    try:
        challenge, code = mail.issue(db, user, "sign_in", user.email)
        mail.send_code(db, user, "sign_in", user.email, code)
    except mail.TooSoon as exc:
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
    except mail.EmailNotSent as exc:
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            f"{exc} You can type one of your recovery codes instead, or ask an owner to "
                            "reset your sign-in.")
    record(db, user.name, "security", "Sign-in code emailed", mail.mask(user.email))
    db.commit()
    return LoginOut(token="", expires_at="", user=_user_out(user, db), permissions=[], needs_code=True,
                    code_by="email", sent_to=mail.mask(user.email),
                    ticket=create_ticket(user.id, user.token_version or 0, challenge=challenge.id),
                    code_seconds=mail.CODE_MINUTES * 60, may_trust=trust_days(db, user) > 0 and not shared,
                    trust_days=trust_days(db, user), shared_device=shared)


@router.post("/login/code", response_model=LoginOut)
def login_code(body: CodeIn, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginOut:
    request.state.response = response
    """The second step: the six-digit code, or one of the recovery codes."""
    payload = decode_token(body.ticket)
    if not payload or payload.get("purpose") != "two_step":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That took too long. Enter your password again.")
    user = db.get(User, payload.get("sub"))
    if not user or not user.is_active or payload.get("v", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Enter your password again.")
    _locked_out(db, sign_in_key(user))
    cid = payload.get("cid")
    if cid:
        challenge = db.get(EmailChallenge, cid)
        if challenge and challenge.user_id != user.id:
            challenge = None
        try:
            mail.check(db, challenge, body.code)
            return _signed_in(db, user, request, trust=body.trust, shared_device=body.shared_device,
                              device_name=body.device_name)
        except mail.CodeProblem as exc:
            if len(body.code.strip()) != 9:   # a recovery code is tried below
                _failed(db, sign_in_key(user), request, "email codes")
                db.commit()
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))
    elif user.totp_enabled and twostep.check_code(user.totp_secret, body.code):
        # Only an account not yet moved to email codes (see _retire_app).
        return _signed_in(db, user, request, trust=body.trust, shared_device=body.shared_device)
    remaining = twostep.use_recovery_code(user.recovery_codes, body.code)
    if remaining is not None:
        user.recovery_codes = remaining
        left = len(__import__("json").loads(remaining))
        record(db, user.name, "security", "Recovery code used", f"{left} left")
        notify(db, [user], "security", "A recovery code was used to sign in",
               f"{left} recovery codes are left. Make new ones under Security if you are running low.",
               "/profile/security", "warn", optional=False)
        return _signed_in(db, user, request)
    _failed(db, sign_in_key(user), request, "two-step codes")
    db.commit()
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code is not right. Check the time on your phone.")


def _session_of(request: Request, db: Session) -> UserSession | None:
    sid = getattr(request.state, "session_id", None)
    return db.get(UserSession, sid) if sid else None


@router.post("/logout")
def logout(body: LogoutIn, request: Request, response: Response, user: User = Depends(current_user),
           db: Session = Depends(get_db)) -> dict:
    """Ends this device's session. The token stops working at once."""
    clear_session_cookie(response)
    session = _session_of(request, db)
    if session and not session.ended_at:
        session.ended_at = datetime.now(timezone.utc)
        session.end_reason = "switched" if body.switch else "signed_out"
        session.ended_by = user.name
    record(db, user.name, "security", "Switched person" if body.switch else "Signed out",
           f"{session.device}, {session.browser}" if session else "")
    db.commit()
    return {"ok": True}


@router.post("/lock")
def lock(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Locks this screen. Until it is unlocked the server refuses its token."""
    session = _session_of(request, db)
    if not session:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sign in again to use the lock screen.")
    if not session.locked_at:
        session.locked_at = datetime.now(timezone.utc)
        record(db, user.name, "security", "Screen locked", f"{session.device}, {session.browser}")
        db.commit()
    return {"ok": True}


@router.post("/unlock")
def unlock(body: PasswordIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Only the person who locked the screen can unlock it, with their password."""
    session = _session_of(request, db)
    if not session:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sign in again.")
    _locked_out(db, sign_in_key(user))
    if not verify_password(body.password, user.password_hash):
        _failed(db, sign_in_key(user), request, "passwords at the lock screen")
        since = datetime.now(timezone.utc) - timedelta(minutes=LOCKOUT_MINUTES)
        failures = db.scalar(select(func.count(LoginAttempt.id)).where(
            LoginAttempt.email == sign_in_key(user), LoginAttempt.succeeded.is_(False), LoginAttempt.at >= since)) or 0
        if failures >= MAX_FAILURES:
            # Too many guesses at a locked screen: sign this device out.
            session.ended_at, session.end_reason, session.ended_by = datetime.now(timezone.utc), "signed_out", "System"
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That password is not right.")
    session.locked_at = None
    now = datetime.now(timezone.utc)
    session.last_active_at = session.last_seen_at = now
    record(db, user.name, "security", "Screen unlocked", f"{session.device}, {session.browser}")
    db.commit()
    return {"ok": True}


@router.get("/me", response_model=LoginOut)
def me(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> LoginOut:
    out_user = _user_out(user, db)
    session = db.get(UserSession, getattr(request.state, "session_id", None) or "")
    out_user.signed_in_with = session.method if session else ""
    return LoginOut(
        token="",
        expires_at="",
        user=out_user,
        permissions=user.permission_codes,
        session_id=getattr(request.state, "session_id", None) or "",
    )


@router.post("/change-password")
def change_password(
    body: PasswordChangeIn,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Your current password is not correct.")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a password you have not used here before.")
    weak = password_problem(body.new_password, user.email or user.username or "", user.name)
    if weak:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, weak)
    was_temporary = bool(user.must_change_password)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    # Sessions on other devices end; this one gets a fresh token.
    user.token_version = (user.token_version or 0) + 1
    sid = getattr(request.state, "session_id", None)
    ended = end_sessions(db, user, "password", user.name, keep=sid)
    record(db, user.name, "security", "Password changed", f"{shown_identity(user)}; {ended} other device(s) signed out")
    notify(db, [user], "security", "Your password was changed",
           "If this was not you, tell an owner straight away.", "/profile/security", optional=False)
    # A first-time change from a temporary password is expected; any later
    # change is also told by email, in case it was not the account's owner.
    if not was_temporary:
        mail.send_alert(db, user, "Your Green Buffet password was changed",
                        f"Other devices were signed out ({ended}). If this was not you, use "
                        "Forgot your password on the sign-in page and tell an owner straight away.")
    if user.role_id == "owner":
        notify_owners(db, "security_changed", f"{user.name} changed their password", "", f"/team/{user.id}",
                      exclude=user.id)
    session = db.get(UserSession, sid) if sid else None
    db.commit()
    token, expires = create_access_token(
        user.id, user.role_id, user.token_version, sid, session.expires_at if session else None)
    if wants_cookie(request):
        set_session_cookie(response, request, token, expires)
        return {"ok": True, "token": "", "cookie_session": True, "expires_at": expires.isoformat()}
    return {"ok": True, "token": token, "expires_at": expires.isoformat()}


# ---- two-step sign-in ---------------------------------------------------------

@router.post("/two-step/start")
def two_step_start(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Retired in 1.36.0: the authenticator app is no longer offered."""
    raise HTTPException(status.HTTP_410_GONE, "The authenticator app is no longer offered. Two-step sign-in uses "
                        "codes sent to your confirmed email address (Profile, Security).")


@router.post("/two-step/confirm")
def two_step_confirm(body: TwoStepConfirmIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    raise HTTPException(status.HTTP_410_GONE, "The authenticator app is no longer offered. Use email codes.")


@router.post("/two-step/recovery-codes")
def new_recovery(body: PasswordIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if not has_two_step(user):
        raise HTTPException(status.HTTP_409_CONFLICT, "Turn on two-step sign-in first.")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That password is not right.")
    codes, stored = twostep.new_recovery_codes()
    user.recovery_codes = stored
    record(db, user.name, "security", "Recovery codes replaced", shown_identity(user))
    db.commit()
    return {"recovery_codes": codes}


@router.post("/two-step/off")
def two_step_off(body: TwoStepOffIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if two_step_required(db, user) and not (user.two_step_method == "email" and user.email_verified_at):
        raise HTTPException(status.HTTP_409_CONFLICT, "Owner and IT accounts must keep two-step sign-in on. "
                            "Switch to email codes first if you want to stop using the app.")
    if not user.totp_enabled:
        return {"ok": True}
    if not verify_password(body.password, user.password_hash) or not twostep.check_code(user.totp_secret, body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The password or the code is not right.")
    user.totp_enabled, user.totp_secret, user.recovery_codes = False, "", "[]"
    record(db, user.name, "security", "Two-step sign-in turned off", shown_identity(user))
    notify(db, [user], "security", "Two-step sign-in was turned off", "", "/profile/security", "warn", optional=False)
    notify_owners(db, "security_changed", f"{user.name} turned off two-step sign-in", "", f"/team/{user.id}",
                  level="warn", exclude=user.id)
    db.commit()
    return {"ok": True}



# ---- email: sign-in code resend, confirming an address, changing it -----------

class TicketIn(BaseModel):
    ticket: str = Field(min_length=10, max_length=1000)


@router.post("/login/resend", response_model=LoginOut)
def resend_code(body: TicketIn, db: Session = Depends(get_db)) -> LoginOut:
    """A new emailed code for the same sign-in. The old code stops working."""
    payload = decode_token(body.ticket)
    if not payload or payload.get("purpose") != "two_step" or not payload.get("cid"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Enter your password again.")
    user = db.get(User, payload.get("sub"))
    if not user or not user.is_active or payload.get("v", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Enter your password again.")
    _locked_out(db, sign_in_key(user))
    return _email_sign_in_code(db, user)


class CodeOnlyIn(BaseModel):
    code: str = Field(min_length=6, max_length=12)


@router.post("/email/verify/start")
def verify_start(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if user.email_verified_at:
        return {"verified": True}
    if not user.email:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Your account has no email address. Add one under Change email address first.")
    try:
        challenge, code = mail.issue(db, user, "verify", user.email)
        mail.send_code(db, user, "verify", user.email, code)
    except mail.TooSoon as exc:
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
    except mail.EmailNotSent as exc:
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    db.commit()
    return {"sent_to": mail.mask(user.email), "minutes": mail.CODE_MINUTES}


@router.post("/email/verify/confirm")
def verify_confirm(body: CodeOnlyIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    challenge = db.scalar(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.purpose == "verify",
        EmailChallenge.used_at.is_(None), EmailChallenge.cancelled_at.is_(None)))
    try:
        mail.check(db, challenge, body.code)
    except mail.CodeProblem as exc:
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    if challenge.email != user.email:
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Your email changed since the code was sent. Ask for a new one.")
    user.email_verified_at = datetime.now(timezone.utc)
    record(db, user.name, "security", "Email address confirmed", mail.mask(user.email))
    db.commit()
    return {"verified": True}


class MethodIn(BaseModel):
    method: str = Field(pattern="^(email|app)$")


@router.post("/email/two-step")
def choose_method(body: MethodIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Use emailed codes for the second step. An authenticator app, if set up,
    keeps working too. Recovery codes are made if there are none yet, so a
    day without email does not lock anyone out."""
    import json
    if body.method == "email":
        if not user.email_verified_at:
            raise HTTPException(status.HTTP_409_CONFLICT, "Confirm your email address first.")
        if not mail.configured():
            raise HTTPException(status.HTTP_409_CONFLICT, "Email is not set up on this server yet. Ask IT.")
    else:
        raise HTTPException(status.HTTP_410_GONE, "The authenticator app is no longer offered. Use email codes.")
    if user.totp_enabled:
        _retire_app(db, user)
    user.two_step_method = body.method
    codes = []
    if not json.loads(user.recovery_codes or "[]"):
        codes, user.recovery_codes = twostep.new_recovery_codes()
    record(db, user.name, "security", "Two-step method chosen", body.method)
    notify(db, [user], "security", f"Two-step sign-in now uses {'email codes' if body.method == 'email' else 'the app'}",
           "", "/profile/security", optional=False)
    db.commit()
    return {"method": user.two_step_method, "recovery_codes": codes}


class EmailChangeIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    new_email: str = Field(min_length=5, max_length=160)


@router.post("/email/change/start")
def change_email_start(body: EmailChangeIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Step one: password again, then a code to the new address and, if the
    current one is confirmed, a code to that too. Nothing changes until both
    are entered."""
    new_email = body.new_email.strip().lower()
    if "@" not in new_email or "." not in new_email.split("@")[-1] or " " in new_email:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That is not an email address.")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That password is not right.")
    if new_email == user.email:
        raise HTTPException(status.HTTP_409_CONFLICT, "That is already your email address.")
    if db.scalar(select(User.id).where(User.email == new_email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "That email already has an account.")
    group = __import__("uuid").uuid4().hex
    try:
        needs_old = user.email_verified_at is not None
        if needs_old:
            _, old_code = mail.issue(db, user, "change_old", user.email, group_id=group)
            mail.send_code(db, user, "change_old", user.email, old_code)
        _, new_code = mail.issue(db, user, "change_new", new_email, group_id=group)
        mail.send_code(db, user, "change_new", new_email, new_code)
    except mail.TooSoon as exc:
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
    except mail.EmailNotSent as exc:
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    record(db, user.name, "security", "Email change started", f"{mail.mask(user.email)} to {mail.mask(new_email)}")
    db.commit()
    return {"group": group, "needs_old": needs_old, "old": mail.mask(user.email), "new": mail.mask(new_email),
            "code_seconds": mail.CODE_MINUTES * 60, "resend_after_seconds": mail.RESEND_SECONDS,
            "max_tries": mail.MAX_TRIES}


class EmailChangeGroupIn(BaseModel):
    group: str = Field(min_length=10, max_length=40)
    which: str = Field(default="new", pattern="^(old|new)$")


@router.post("/email/change/resend")
def change_email_resend(body: EmailChangeGroupIn, user: User = Depends(current_user),
                        db: Session = Depends(get_db)) -> dict:
    """A fresh code to one side of an email change. The older code for that
    side stops working; the usual wait and limits apply."""
    purpose = "change_old" if body.which == "old" else "change_new"
    current = db.scalar(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.group_id == body.group, EmailChallenge.purpose == purpose,
        EmailChallenge.used_at.is_(None), EmailChallenge.cancelled_at.is_(None)))
    if not current:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That email change is no longer open. Start it again.")
    try:
        _, code = mail.issue(db, user, purpose, current.email, group_id=body.group, resend=True)
        mail.send_code(db, user, purpose, current.email, code)
    except mail.TooSoon as exc:
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
    except mail.EmailNotSent as exc:
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    db.commit()
    return {"sent_to": mail.mask(current.email), "code_seconds": mail.CODE_MINUTES * 60,
            "resend_after_seconds": mail.RESEND_SECONDS}


@router.post("/email/change/cancel")
def change_email_cancel(body: EmailChangeGroupIn, user: User = Depends(current_user),
                        db: Session = Depends(get_db)) -> dict:
    """Stops an email change: both codes stop working, nothing is changed."""
    rows = db.scalars(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.group_id == body.group,
        EmailChallenge.used_at.is_(None), EmailChallenge.cancelled_at.is_(None))).all()
    for c in rows:
        c.cancelled_at = mail.now()
    if rows:
        record(db, user.name, "security", "Email change cancelled", mail.mask(user.email))
    db.commit()
    return {"cancelled": len(rows)}


class EmailChangeConfirmIn(BaseModel):
    group: str = Field(min_length=10, max_length=40)
    new_code: str = Field(min_length=6, max_length=12)
    old_code: str = Field(default="", max_length=12)


@router.post("/email/change/confirm")
def change_email_confirm(body: EmailChangeConfirmIn, request: Request, user: User = Depends(current_user),
                         db: Session = Depends(get_db)) -> dict:
    found = {c.purpose: c for c in db.scalars(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.group_id == body.group)).all()}
    new = found.get("change_new")
    if not new:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Start the change again.")
    try:
        if "change_old" in found:
            mail.check(db, found["change_old"], body.old_code)
        mail.check(db, new, body.new_code)
    except mail.CodeProblem as exc:
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    if db.scalar(select(User.id).where(User.email == new.email, User.id != user.id)):
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "That email has just been taken by another account.")
    old_email = user.email
    # Tell the old address first, so a takeover is noticed even if it worked.
    mail.send_alert(db, user, "Your Green Buffet email address was changed", f"It is now {mail.mask(new.email)}.")
    user.email = new.email
    user.email_verified_at = datetime.now(timezone.utc)
    mail.cancel_all(db, user)
    revoke_trusted(db, user.id, "email address changed")      # 1.49.0
    db.query(LoginAttempt).filter(LoginAttempt.email == new.email).delete()
    ended = end_sessions(db, user, "password", user.name, keep=getattr(request.state, "session_id", None))
    mail.send_alert(db, user, "This is now your Green Buffet email address", f"It replaced {mail.mask(old_email)}.")
    record(db, user.name, "security", "Email address changed", f"{mail.mask(old_email)} to {mail.mask(new.email)}; "
           f"{ended} other device(s) signed out", user.id, before={"email": mail.mask(old_email)},
           after={"email": mail.mask(new.email)})
    notify_owners(db, "security_changed", f"{user.name} changed their email address", "", f"/team/{user.id}",
                  exclude=user.id)
    db.commit()
    return {"email": user.email}


# ---- forgotten passwords ------------------------------------------------------------

class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=160)


@router.post("/password/forgot")
def forgot(body: ForgotIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """Always the same answer, so it cannot be used to find out who has an
    account. A link goes to the address of an active account: the address
    saved on that account, never one typed here that is not an account's.
    Before 1.37.1 the address also had to be confirmed already, which left
    people whose address was entered for them (by an owner, or at set-up)
    with no way back in. Opening the link proves the mailbox, so a reset
    made with it confirms the address."""
    email = body.email.strip().lower()
    # The same answer, and the same countdown, whether or not a link went out.
    # No countdown of a link here: one may not have been made. Only the
    # wait before another request, which is the same for everyone.
    answer = {"message": "If the email address is registered and eligible for recovery, you will receive a secure "
                         "password reset link.",
              "link_minutes": mail.RESET_MINUTES,
              "resend_after_seconds": mail.RESEND_SECONDS,
              # Kept for clients older than 1.36.0; not a countdown of a real link.
              "expires_in_seconds": mail.RESET_MINUTES * 60}
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    from app.services.ops import security_event
    security_event(db, "password_reset_asked", "low", "Reset link requested", account=email,
                   ip=client_ip(request), path=request.url.path, every_seconds=60)
    if user and user.is_active and user.email and "@" in user.email:
        try:
            _, token = mail.issue(db, user, "reset", user.email, link=True)
            mail.send_reset(db, user, token)
            record(db, "System", "security", "Password reset link sent", mail.mask(email), user.id)
        except (mail.TooSoon, mail.EmailNotSent):
            pass
    db.commit()
    return answer


class LinkIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


@router.post("/password/reset/check")
def check_reset_link(body: LinkIn, db: Session = Depends(get_db)) -> dict:
    """Says whether a reset link can still be used, before the person types a
    new password, so an old or used link is explained straight away. It
    changes nothing and never says whose link it is beyond a masked address."""
    challenge = mail.find_link(db, body.token)
    user = db.get(User, challenge.user_id) if challenge else None
    if not challenge or not user or not user.is_active:
        return {"usable": False, "reason": "That link is not valid. Ask for a new one."}
    if challenge.cancelled_at is not None:
        return {"usable": False, "reason": "A newer link was sent after this one. Use the latest email."}
    if challenge.used_at is not None:
        return {"usable": False, "reason": "That link has already been used. Ask for a new one if you need it."}
    if challenge.expires_at <= mail.now():
        return {"usable": False, "reason": "That link has expired. Ask for a new one."}
    # Seconds left, worked out here, so a phone with the wrong time still
    # counts down correctly.
    left = int((challenge.expires_at - mail.now()).total_seconds())
    return {"usable": True, "email": mail.mask(user.email),
            "expires_at": challenge.expires_at.isoformat(), "seconds_left": max(left, 0)}


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=1, max_length=100)


@router.post("/password/reset")
def reset(body: ResetIn, db: Session = Depends(get_db)) -> dict:
    challenge = mail.find_link(db, body.token)
    user = db.get(User, challenge.user_id) if challenge else None
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That link is not valid. Ask for a new one.")
    weak = password_problem(body.new_password, user.email or user.username or "", user.name)
    if weak:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, weak)
    try:
        mail.check(db, challenge, body.token)
    except mail.CodeProblem as exc:
        db.commit()
        msg = str(exc).replace("code", "link")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, msg)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.token_version = (user.token_version or 0) + 1
    if user.email_verified_at is None:
        # The link reached this mailbox and was used: the address is confirmed.
        user.email_verified_at = mail.now()
    end_sessions(db, user, "password", "password reset")
    mail.cancel_all(db, user)
    db.query(LoginAttempt).filter(LoginAttempt.email == sign_in_key(user), LoginAttempt.succeeded.is_(False)).delete()
    record(db, user.name, "security", "Password reset by email link", mail.mask(user.email), user.id)
    notify(db, [user], "security", "Your password was reset", "Every device was signed out.", "/profile/security",
           "warn", optional=False)
    # And by email, so a reset the person did not make is noticed even if
    # someone else now holds the account.
    mail.send_alert(db, user, "Your Green Buffet password was reset",
                    "It was reset with a link sent to this address, and every device was signed out.")
    if user.role_id in ("owner", "it"):
        notify_owners(db, "security_changed", f"{user.name} reset their password by email", "", f"/team/{user.id}",
                      exclude=user.id)
    db.commit()
    return {"ok": True}



# ---- "This was not me" -------------------------------------------------------

class NotMeIn(BaseModel):
    token: str = Field(min_length=20, max_length=2000)


@router.post("/not-me")
def not_me(body: NotMeIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """From the link in a new-device email: the person did not sign in.

    Every session of the account ends at once (the stranger's included), all
    its tokens stop working, a new password is required, and a reset link is
    emailed. The owners are told. It needs no password, because the person
    may not be able to sign in, and it can only lock the account more, never
    open it. The link works once."""
    payload = decode_token(body.token)
    if not payload or payload.get("purpose") != "not_me":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That link has expired or was already used.")
    user = db.get(User, payload.get("sub"))
    if not user or payload.get("v", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That link has expired or was already used.")
    ended = end_sessions(db, user, "not_me", user.name)
    user.token_version = (user.token_version or 0) + 1
    user.must_change_password = True
    record(db, user.name, "security", "Reported a sign-in as not them",
           f"{ended} sessions ended from the emailed link", user.id)
    from app.services.ops import security_event
    security_event(db, "not_me", "high", f"{user.name} reported a sign-in that was not them",
                   account=user.email, ip=client_ip(request), path=request.url.path,
                   every_seconds=0)
    notify_owners(db, "security", f"{user.name}: a sign-in was not them",
                  f"They used the link in the new-device email. {ended} sessions were ended and a new password "
                  "is needed.", f"/team/{user.id}", level="warn")
    for o in owners(db):
        if o.id != user.id:
            mail.send_owner_alert(db, o, f"{user.name} says a sign-in was not them",
                                  f"Every session of the account was ended ({ended}) and a new password is needed. "
                                  "Check what was done under Team, then Activity.")
    sent = False
    try:
        challenge, token = mail.issue(db, user, "reset", user.email, link=True)
        mail.send_reset(db, user, token)
        sent = True
    except (mail.TooSoon, mail.EmailNotSent):
        pass
    db.commit()
    return {"ended": ended, "reset_sent": sent, "to": mail.mask(user.email) if sent else ""}


# ---- trusted devices, for the person themselves ------------------------------

def _trusted_out(t: TrustedDevice, days: int | None = None) -> dict:
    # The end is the earlier of what it was given and the owners' current
    # limit, so the screen never promises more days than the server allows.
    ends = t.expires_at
    if days is not None:
        ends = min(ends, t.created_at + timedelta(days=days))
    left = max(0, (ends - datetime.now(timezone.utc)).days)
    return {"id": t.id, "name": t.name or "", "device": t.device, "browser": t.browser,
            "created_at": t.created_at.isoformat(), "expires_at": ends.isoformat(), "days_left": left,
            "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None}


@router.get("/trusted")
def my_trusted_devices(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    moment = datetime.now(timezone.utc)
    rows = db.scalars(select(TrustedDevice).where(
        TrustedDevice.user_id == user.id, TrustedDevice.revoked_at.is_(None), TrustedDevice.expires_at > moment,
        TrustedDevice.token_version == (user.token_version or 0)).order_by(TrustedDevice.created_at.desc())).all()
    days = trust_days(db, user)
    rows = [t for t in rows if t.created_at + timedelta(days=days) > moment]
    return {"devices": [_trusted_out(t, days) for t in rows], "trust_days": days}


class DeviceNameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.post("/trusted/{device_id}/rename")
def rename_trusted(device_id: str, body: DeviceNameIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)) -> dict:
    row = db.get(TrustedDevice, device_id)
    if not row or row.user_id != user.id or row.revoked_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That device is not remembered any more.")
    row.name = body.name.strip()[:60]
    db.commit()
    return my_trusted_devices(user, db)


def revoke_trusted(db: Session, user_id: str, why: str, only: str | None = None) -> int:
    """Stops trusted devices working. Kept as rows, for the history."""
    moment = datetime.now(timezone.utc)
    stmt = select(TrustedDevice).where(TrustedDevice.user_id == user_id, TrustedDevice.revoked_at.is_(None))
    if only:
        stmt = stmt.where(TrustedDevice.id == only)
    rows = db.scalars(stmt).all()
    for t in rows:
        t.revoked_at, t.revoked_why = moment, why[:80]
    return len(rows)


@router.post("/trusted/{device_id}/revoke")
def revoke_one(device_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if not revoke_trusted(db, user.id, "removed by the person", only=device_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That device is not trusted any more.")
    record(db, user.name, "security", "Trusted device removed", device_id)
    db.commit()
    return my_trusted_devices(user, db)


@router.post("/trusted/revoke-all")
def revoke_all(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    n = revoke_trusted(db, user.id, "all removed by the person")
    record(db, user.name, "security", "All trusted devices removed", str(n))
    db.commit()
    return my_trusted_devices(user, db)


# ---- the owners' sign-in policy ------------------------------------------------

POLICY_ROLES = ("cashier", "kitchen")


def _policy_out(db: Session) -> dict:
    from app.services.accounts import DEFAULT_TWO_STEP_ROLES, PRIVILEGED, owner_alert_level, policy, two_step_roles
    return {
        "two_step_roles": sorted(two_step_roles(db)),
        "always_two_step": list(PRIVILEGED),
        "optional_roles": list(POLICY_ROLES),
        "trust_days": int(policy(db, "security.trust_days", "7") or 7),
        "owner_alerts": owner_alert_level(db),
        "default_two_step_roles": DEFAULT_TWO_STEP_ROLES.split(","),
    }


@router.get("/policy")
def get_policy(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if user.role_id not in ("owner", "it"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners and IT see the sign-in policy.")
    return _policy_out(db)


class PolicyIn(BaseModel):
    two_step_roles: list[str] = Field(default_factory=list, max_length=10)
    trust_days: int = Field(ge=0, le=7)
    owner_alerts: str = Field(pattern="^(incidents|privileged|all)$")
    password: str = Field(min_length=1, max_length=200)


@router.put("/policy")
def set_policy(body: PolicyIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Owners only, with their password again. Owners and IT always keep
    two-step sign-in whatever is chosen here."""
    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner changes the sign-in policy.")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password is not right.")
    from app.services.accounts import PRIVILEGED
    unknown = [r for r in body.two_step_roles if r not in POLICY_ROLES + PRIVILEGED]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown role: {', '.join(unknown)}.")
    roles = ",".join(sorted(set(body.two_step_roles) | set(PRIVILEGED)))
    before = _policy_out(db)
    for key, value, label in (("security.two_step_roles", roles, "Roles that must use two-step sign-in"),
                              ("security.trust_days", str(body.trust_days), "Days a device may be trusted"),
                              ("security.owner_alerts", body.owner_alerts, "Sign-ins the owners are emailed about")):
        row = db.get(Setting, key)
        if row:
            row.value = value
        else:
            db.add(Setting(key=key, value=value, label=label))
    if body.trust_days == 0:
        # Turning trust off ends every trust already given.
        for uid in db.scalars(select(TrustedDevice.user_id).where(TrustedDevice.revoked_at.is_(None)).distinct()).all():
            revoke_trusted(db, uid, "trusted devices turned off by an owner")
    db.flush()
    after = _policy_out(db)
    record(db, user.name, "security", "Sign-in policy changed",
           f"two-step: {','.join(after['two_step_roles'])}; trust days: {after['trust_days']}; "
           f"owner alerts: {after['owner_alerts']} (was {','.join(before['two_step_roles'])}; "
           f"{before['trust_days']}; {before['owner_alerts']})")
    from app.services.ops import security_event
    security_event(db, "policy_changed", "medium", f"Sign-in policy changed by {user.name}", account=user.email,
                   path="/api/v1/auth/policy", every_seconds=0)
    notify_owners(db, "security_changed", "Sign-in policy changed",
                  f"{user.name} changed who must use two-step sign-in, trusted devices or owner alerts.",
                  "/profile/security", level="warn", exclude=user.id)
    db.commit()
    return after


# ---- the private demo link (services/demo.py) -----------------------------------------

class DemoKeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=200)


class DemoSignInIn(DemoKeyIn):
    user_id: str = Field(min_length=1, max_length=40)


def _demo_key(db: Session, request: Request, key: str) -> None:
    if not settings.demo_link_on:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no demo link on this system.")
    ip = client_ip(request)
    if _demo.too_many(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many tries. Wait ten minutes.")
    if not _demo.key_ok(key, ip):
        from app.services.ops import security_event
        security_event(db, "demo_link_wrong", "medium", "A wrong demo link was tried", ip=ip,
                       path=request.url.path, every_seconds=60)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That demo link is not valid. Ask for the latest one.")


@router.post("/demo/accounts")
def demo_accounts(body: DemoKeyIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """The made-up accounts, one tap each. Never a real person's account."""
    _demo_key(db, request, body.key)
    return {"accounts": [{"id": u.id, "name": u.name, "role_id": u.role_id, "role_label": u.role.label}
                         for u in _demo.accounts(db)]}


@router.post("/demo/sign-in", response_model=LoginOut)
def demo_sign_in(body: DemoSignInIn, request: Request, response: Response,
                 db: Session = Depends(get_db)) -> LoginOut:
    request.state.response = response
    _demo_key(db, request, body.key)
    user = db.get(User, body.user_id)
    if not user or not user.is_active or not _demo.is_demo_account(db, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the demo accounts can be opened from the demo link.")
    record(db, user.name, "security", "Signed in with the demo link", user.role.label, user.id)
    return _signed_in(db, user, request)


@router.get("/demo/public")
def demo_public(db: Session = Depends(get_db)) -> dict:
    """The demo accounts and their password, for the sign-in page, when the
    hosted test system shows them (DEMO_PUBLIC_PASSWORD). Made-up accounts only."""
    if not settings.demo_public_on:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No demo accounts are shown on this system.")
    return {"password": settings.DEMO_PUBLIC_PASSWORD.strip(),
            "accounts": [{"name": u.name, "email": u.email, "role_id": u.role_id, "role_label": u.role.label}
                         for u in _demo.accounts(db)]}


# ---- confirm it's you, and quick-sign-in unlock (1.49.0) -------------------------------

def _mark_strong(db: Session, request: Request, user: User, how: str) -> None:
    session = _session_of(request, db)
    if not session:
        raise HTTPException(status.HTTP_409_CONFLICT, "Please sign in again.")
    session.strong_at = datetime.now(timezone.utc)
    record(db, user.name, "security", "Identity confirmed", how)


@router.post("/confirm/options")
def confirm_options(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """What this person can confirm with: quick sign-in on this device (if set
    up), or their password (plus an emailed code for management accounts)."""
    from app.api.v1 import passkeys
    options = passkeys.own_options(db, user, "confirm")
    db.commit()
    needs_code = user.role_id in PRIVILEGED_ROLES or two_step_required(db, user)
    return {"passkey": options, "password": True, "email_code": bool(needs_code and user.email and user.email_verified_at),
            "sent_to": mail.mask(user.email) if needs_code and user.email else ""}


class ConfirmPasskeyIn(BaseModel):
    credential: dict


@router.post("/confirm/passkey")
def confirm_passkey(body: ConfirmPasskeyIn, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)) -> dict:
    from app.api.v1 import passkeys
    used = passkeys.verify_own(db, user, body.credential, "confirm", request)
    _mark_strong(db, request, user, f"quick sign-in: {used.name}")
    db.commit()
    return {"ok": True}


@router.post("/confirm/password")
def confirm_password(body: PasswordIn, request: Request, user: User = Depends(current_user),
                     db: Session = Depends(get_db)) -> dict:
    """The password. For an account that signs in with password alone, that
    is enough; for management an emailed code follows (see /confirm/code)."""
    key = sign_in_key(user)
    _locked_out(db, key)
    db.commit()
    if not verify_password(body.password, user.password_hash):
        _failed(db, key, request, "passwords when confirming identity")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That password is not right.")
    if user.role_id in PRIVILEGED_ROLES or two_step_required(db, user):
        if not (user.email and user.email_verified_at):
            raise HTTPException(status.HTTP_409_CONFLICT, "Confirm your email address under My profile, Security first.")
        try:
            challenge, code = mail.issue(db, user, "confirm", user.email)
            mail.send_code(db, user, "confirm", user.email, code)
        except mail.TooSoon as exc:
            db.commit()
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc))
        except mail.EmailNotSent:
            db.commit()
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                "The email could not be sent. Use quick sign-in, or try again shortly.")
        db.commit()
        return {"needs_code": True, "sent_to": mail.mask(user.email),
                "ticket": create_ticket(user.id, user.token_version or 0, challenge=challenge.id)}
    _mark_strong(db, request, user, "password")
    db.commit()
    return {"ok": True}


class ConfirmCodeIn(BaseModel):
    ticket: str = Field(min_length=10, max_length=1000)
    code: str = Field(min_length=6, max_length=12)


@router.post("/confirm/code")
def confirm_code(body: ConfirmCodeIn, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    payload = decode_token(body.ticket)
    if not payload or payload.get("purpose") != "two_step" or payload.get("sub") != user.id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That took too long. Start again.")
    challenge = db.get(EmailChallenge, payload.get("cid") or "")
    if not challenge or challenge.user_id != user.id or challenge.purpose != "confirm":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That took too long. Start again.")
    try:
        mail.check(db, challenge, body.code)
    except mail.CodeProblem as exc:
        _failed(db, sign_in_key(user), request, "email codes when confirming identity")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))
    _mark_strong(db, request, user, "password and emailed code")
    db.commit()
    return {"ok": True}


@router.post("/unlock/options")
def unlock_options(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Quick sign-in options for unlocking this screen, if the person has it."""
    from app.api.v1 import passkeys
    options = passkeys.own_options(db, user, "unlock")
    db.commit()
    return {"passkey": options}


@router.post("/unlock/passkey")
def unlock_passkey(body: ConfirmPasskeyIn, request: Request, user: User = Depends(current_user),
                   db: Session = Depends(get_db)) -> dict:
    """Unlocks with the signed-in person's own quick sign-in. Only that person
    can unlock; the session must still be good (checked before this runs)."""
    from app.api.v1 import passkeys
    session = _session_of(request, db)
    if not session:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sign in again.")
    used = passkeys.verify_own(db, user, body.credential, "unlock", request)
    now = datetime.now(timezone.utc)
    session.locked_at = None
    session.last_active_at = session.last_seen_at = now
    session.strong_at = now
    record(db, user.name, "security", "Screen unlocked", f"{session.device}, {session.browser} · quick sign-in: {used.name}")
    db.commit()
    return {"ok": True}


# ---- management sign-in settings (1.49.0) ----------------------------------------

def _management_policy(db: Session) -> dict:
    from app.services import accounts as acc
    return {"trust_days": acc.management_trust_days(db), "trust_choices": list(acc.MANAGEMENT_TRUST_CHOICES),
            "lock_minutes": {r: int(acc.policy(db, f"lock.management.{r}", str(d)))
                             for r, d in acc.MANAGEMENT_LOCK_DEFAULTS.items()},
            "lock_range": list(acc.MANAGEMENT_LOCK_RANGE), "fresh_minutes": acc.fresh_minutes(db),
            "fresh_range": list(acc.FRESH_RANGE)}


@router.get("/policy/management")
def get_management_policy(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if user.role_id not in ("owner", "it"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners and IT see the sign-in settings.")
    return _management_policy(db)


class ManagementPolicyIn(BaseModel):
    trust_days: int
    lock_minutes: dict[str, int]
    fresh_minutes: int


@router.put("/policy/management")
def set_management_policy(body: ManagementPolicyIn, user: User = Depends(require_fresh("security_policy")),
                          db: Session = Depends(get_db)) -> dict:
    """Owners only, after confirming it is them. A shorter remembered-device
    time applies at once to devices already remembered."""
    from app.services import accounts as acc
    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner changes the sign-in settings.")
    if body.trust_days not in acc.MANAGEMENT_TRUST_CHOICES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose 0 (off), 1, 7, 14 or 30 days.")
    low, high = acc.MANAGEMENT_LOCK_RANGE
    if set(body.lock_minutes) - set(acc.MANAGEMENT_LOCK_DEFAULTS) or any(not low <= v <= high for v in body.lock_minutes.values()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Lock times are {low} to {high} minutes, per management role.")
    flow, fhigh = acc.FRESH_RANGE
    if not flow <= body.fresh_minutes <= fhigh:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Choose {flow} to {fhigh} minutes.")
    before = _management_policy(db)
    values = {"security.trust_days_management": str(body.trust_days), "security.fresh_minutes": str(body.fresh_minutes)}
    values.update({f"lock.management.{r}": str(v) for r, v in body.lock_minutes.items()})
    for key, value in values.items():
        row = db.get(Setting, key)
        if row:
            row.value = value
        else:
            db.add(Setting(key=key, value=value))
    db.flush()
    after = _management_policy(db)
    record(db, user.name, "security", "Management sign-in settings changed", f"{before} -> {after}")
    db.commit()
    return after
