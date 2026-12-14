"""The permission catalogue and the FastAPI guards that enforce it.

Every protected endpoint declares what it needs. The check runs on the server
on every request, so hiding a button in the front end is never the only
protection.
"""
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.net import client_ip
from app.core.security import decode_token
from app.models.access import User

# code, label, area, sort
PERMISSION_CATALOGUE: list[tuple[str, str, str, int]] = [
    ("pos.use", "Till and cash drawer", "Sales and service", 10),
    ("orders.view", "See orders", "Sales and service", 20),
    ("orders.update", "Move orders along", "Sales and service", 30),
    ("orders.cancel", "Cancel orders", "Sales and service", 40),
    ("kitchen.view", "Kitchen display", "Sales and service", 50),
    ("customers.view", "Customer list", "Sales and service", 80),
    ("customers.manage", "Change customers and stamp cards", "Sales and service", 85),
    ("discounts.give", "Give discounts up to the till limit", "Sales and service", 86),
    ("discounts.approve", "Approve discounts above the limit", "Sales and service", 87),
    ("refunds.request", "Ask for a refund", "Sales and service", 88),
    ("payments.confirm", "Confirm mobile money and card payments", "Sales and service", 89),
    ("cash.move", "Cash drops, petty cash and cash added", "Sales and service", 92),
    ("cash.approve", "Confirm cash movements and review till counts", "Sales and service", 94),
    ("service.control", "Pause orders and wait time", "Sales and service", 90),
    ("menu.edit", "Edit menu and prices", "Menu and stock", 100),
    ("promos.manage", "Promotions", "Menu and stock", 110),
    ("inventory.view", "See stock", "Menu and stock", 120),
    ("inventory.adjust", "Adjust stock", "Menu and stock", 130),
    ("purchases.manage", "Suppliers and purchases", "Menu and stock", 140),
    ("safety.record", "Checklists, fridge temperatures, use-by labels, fault reports", "Food safety", 150),
    ("safety.manage", "Set up checklists and equipment, close faults", "Food safety", 160),
    ("books.view", "See accounts and statements", "Accounting", 200),
    ("books.edit", "Record cash, bank, invoices, expenses", "Accounting", 210),
    ("accounts.manage", "Chart of accounts and bank accounts", "Accounting", 220),
    ("journal.post", "Prepare journals", "Accounting", 230),
    ("journal.approve", "Approve journals and voids", "Accounting", 240),
    ("expenses.record", "Record spending (rent, gas, repairs)", "Accounting", 242),
    ("expenses.approve", "Approve spending over the limit, and void spending", "Accounting", 244),
    ("periods.close", "Close a month in the books", "Accounting", 246),
    ("bank.reconcile", "Import bank statements and match them to the books", "Accounting", 247),
    ("bank.approve", "Approve bank reconciliations", "Accounting", 248),
    ("assets.manage", "Fixed assets and depreciation", "Accounting", 250),
    ("reports.view", "Sales reports and payments", "Accounting", 260),
    ("analytics.view", "Business analytics: sales, menu, stock, kitchen, loss prevention, forecasts", "Analytics", 270),
    ("analytics.finance", "Business analytics: profit, expenses, cash, suppliers and the books", "Analytics", 272),
    ("analytics.people", "Business analytics: labour cost, hours and attendance (no one's pay)", "Analytics", 274),
    ("analytics.customers", "Business analytics: customers and loyalty (no names or numbers)", "Analytics", 276),
    ("analytics.export", "Download analytics reports", "Analytics", 278),
    ("analytics.targets", "Set targets, budgets and analytics alert rules", "Analytics", 279),
    ("hr.view", "See employees", "People", 300),
    ("hr.manage", "Manage employees and departments", "People", 310),
    ("payroll.view", "See payroll and payslips", "People", 320),
    ("payroll.manage", "Prepare payroll, loans, rates", "People", 330),
    ("payroll.approve", "Approve payroll", "People", 340),
    ("payroll.pay", "Record salary payments", "People", 350),
    ("attendance.clock", "Clock in and out, apply for leave", "People", 360),
    ("attendance.manage", "Rosters and attendance records", "People", 370),
    ("leave.approve", "Approve leave", "People", 380),
    ("staff.manage", "User accounts", "Administration", 400),
    ("roles.manage", "Roles and permissions", "Administration", 410),
    ("settings.edit", "System settings", "Administration", 420),
    ("audit.view", "Audit logs", "Administration", 430),
    ("feedback.view", "Customer feedback", "Administration", 440),
    ("team.view", "Team directory: who is working and online", "Administration", 450),
    ("security.manage", "Others' sign-in history, devices, archiving and two-step reset", "Administration", 460),
    ("offline.use", "Sell cash at the till when the internet is down (on an approved device)", "Sales and service", 95),
    ("offline.manage", "Approve and revoke offline devices, and set the offline rules", "Administration", 470),
    ("tickets.report", "Report a technical problem", "Technical", 500),
    ("it.view", "IT workspace: system health, diagnostics, errors, incidents, tickets", "Technical", 510),
    ("it.repair", "Run controlled repairs and integrity fixes", "Technical", 520),
    ("it.control", "Emergency controls: cash-only, stop orders, read-only mode", "Technical", 530),
]

ALL_PERMISSIONS = [c for c, _, _, _ in PERMISSION_CATALOGUE]

OPS = [
    "pos.use", "orders.view", "orders.update", "orders.cancel", "kitchen.view",
    "customers.view", "customers.manage", "service.control",
    "discounts.give", "discounts.approve", "refunds.request", "payments.confirm",
    "cash.move", "cash.approve",
    "menu.edit", "promos.manage", "inventory.view", "inventory.adjust",
    "purchases.manage", "reports.view", "feedback.view",
    "safety.record", "safety.manage", "expenses.record", "expenses.approve",
]
FINANCE = [
    "books.view", "books.edit", "accounts.manage", "journal.post",
    "journal.approve", "assets.manage", "expenses.record", "expenses.approve", "periods.close",
    "bank.reconcile", "bank.approve",
]
PEOPLE = [
    "hr.view", "hr.manage", "payroll.view", "payroll.manage", "payroll.approve",
    "payroll.pay", "attendance.clock", "attendance.manage", "leave.approve",
]
ADMIN = ["staff.manage", "roles.manage", "settings.edit", "audit.view"]
ANALYTICS_READ = ["analytics.view", "analytics.finance", "analytics.people", "analytics.customers",
                  "analytics.export"]

# Starting roles: the five account types of the business brief. The owners
# can change these, or make their own, on the Roles screen. "Administrator"
# and "Inventory staff" were retired at the owners' request (24 Nov 2026):
# their accounts became Manager and Kitchen accounts, and their work moved
# onto the owner, manager and kitchen screens.
DEFAULT_ROLES: dict[str, tuple[str, str, list[str]]] = {
    "owner": ("Owner", "Full access to everything", ALL_PERMISSIONS),
    "manager": (
        "Manager",
        "Day-to-day running, approvals at the till, stock, books and people; no payroll approval",
        OPS + ["books.view", "books.edit", "hr.view", "hr.manage", "payroll.view",
               "attendance.clock", "attendance.manage", "leave.approve", "audit.view", "team.view", "tickets.report",
               "analytics.view", "analytics.people", "analytics.export", "offline.use"],
    ),
    "accountant": (
        "Accountant",
        "Books, statements, purchases, payroll and reconciling payments",
        ["orders.view", "reports.view", "inventory.view", "purchases.manage", "customers.view",
         "payments.confirm", "cash.approve"]
        + FINANCE
        + ["payroll.view", "payroll.manage", "payroll.approve", "payroll.pay",
           "hr.view", "attendance.clock", "audit.view", "tickets.report"]
        + ANALYTICS_READ,
    ),
    "cashier": (
        "Cashier",
        "Till, payments, small discounts, refund requests, cash drops, own attendance",
        ["pos.use", "orders.view", "orders.update", "attendance.clock",
         "discounts.give", "refunds.request", "cash.move", "tickets.report", "safety.record", "offline.use"],
    ),
    "kitchen": (
        "Kitchen staff",
        "Kitchen display, sold-out switches, stock counts and waste",
        ["kitchen.view", "orders.view", "orders.update", "inventory.view", "inventory.adjust",
         "service.control", "attendance.clock", "tickets.report", "safety.record"],
    ),
    # Technical support. Deliberately no money, pay, prices or refunds: the IT
    # person keeps the system running, they do not run the business.
    "it": (
        "IT administrator",
        "System health, diagnostics, controlled repairs, incidents and support tickets; no business money or pay",
        ["it.view", "it.repair", "it.control", "tickets.report", "attendance.clock"],
    ),
}

# A business analyst reads and explains; they change nothing. No prices,
# refunds, payments, pay, journals, deletions, permissions, credentials or
# maintenance. Nobody holds this role until the owners give it to someone, and
# they can narrow it (take away people or customer analytics) on the Roles screen.
DEFAULT_ROLES["analyst"] = (
    "Business analyst",
    "Reads business analytics and prepares reports; changes nothing",
    ANALYTICS_READ + ["attendance.clock", "tickets.report"],
)

# Retired roles and where their accounts go. Applied once by seed.py.
RETIRED_ROLES = {"admin": "manager", "inventory": "kitchen"}


# Calls a locked screen may still make: to unlock, sign out, switch person,
# and to keep its heartbeat going (a locked screen is "away", not offline).
LOCKED_MAY = ("/auth/unlock", "/auth/unlock/options", "/auth/unlock/passkey", "/auth/pin/unlock", "/auth/logout",
              "/auth/me", "/presence/heartbeat")
# Calls an owner who has not yet set up two-step sign-in may make: enough to
# set it up, change a password and sign out, and nothing else.
SETUP_MAY = ("/auth/me", "/auth/logout", "/auth/change-password", "/auth/two-step", "/auth/email",
             "/presence/heartbeat", "/profile/me", "/notifications", "/auth/lock", "/auth/unlock")


# ---- the session cookie ---------------------------------------------------------
# When the app and the API are served from one address (the counter computer,
# or a hosted set-up behind one domain), the browser keeps the sign-in in a
# cookie its scripts cannot read (HttpOnly), so a script slipped into a page
# cannot carry the session away. Scripts, tests and the cross-site staging
# set-up still use a bearer token in the Authorization header.
COOKIE_NAME = "gb_session"
# Sent by the app with every request. A page on another site cannot add a
# custom header without the browser first asking the server (CORS), which
# refuses unknown sites: together with SameSite=Strict this stops another
# site from using the cookie (cross-site request forgery).
COOKIE_HEADER = "x-gb-cookie"


def wants_cookie(request: Request) -> bool:
    """Only for the app itself (it sends the header), from the same address
    as the API. A browser on another site gets a bearer token as before."""
    if request.headers.get(COOKIE_HEADER) != "1":
        return False
    origin = request.headers.get("origin", "")
    if not origin:
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return origin.split("://", 1)[-1].rstrip("/").lower() == host.lower()


def set_session_cookie(response, request: Request, token: str, expires) -> None:
    from app.core.config import settings
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https" \
        or settings.ENVIRONMENT == "production"
    response.set_cookie(COOKIE_NAME, token, path="/api/", httponly=True, secure=secure,
                        samesite="strict")


def clear_session_cookie(response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/api/", httponly=True, samesite="strict")


def request_token(request: Request) -> str:
    """The bearer token, or the session cookie when the app sent its header."""
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    if request.headers.get(COOKIE_HEADER) == "1":
        return request.cookies.get(COOKIE_NAME, "")
    return ""


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Reads the bearer token (or the app's session cookie) and returns the
    signed-in user, or refuses."""
    raw = request_token(request)
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    payload = decode_token(raw)
    if not payload or payload.get("purpose"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session has ended. Sign in again.")
    user = db.get(User, payload.get("sub"))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled.")
    if payload.get("v", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session has ended. Sign in again.")
    path = request.url.path
    sid = payload.get("sid")
    request.state.session_id = sid
    if sid:
        from app.models.access import UserSession
        session = db.get(UserSession, sid)
        if not session or session.user_id != user.id or session.ended_at is not None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This device was signed out. Sign in again.")
        from datetime import datetime, timedelta, timezone
        moment = datetime.now(timezone.utc)
        last_active = session.last_active_at or session.started_at
        if last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=timezone.utc)
        from app.services.accounts import MANAGEMENT_IDLE_END_HOURS, lock_minutes_for
        lock_after = lock_minutes_for(db, user)
        if lock_after is None:
            # Cashier and kitchen: unchanged, signed out after 5 idle minutes.
            if moment - last_active >= timedelta(minutes=5):
                session.ended_at = moment
                session.end_reason = "Inactivity timeout"
                session.ended_by = "System"
                db.commit()
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired after inactivity. Sign in again.")
        else:
            # Management (1.49.0): the screen locks instead, so nothing open
            # is lost; the session still ends after a long time unused, and
            # always when its sign-in expires.
            if moment - last_active >= timedelta(hours=MANAGEMENT_IDLE_END_HOURS):
                session.ended_at = moment
                session.end_reason = "Inactivity timeout"
                session.ended_by = "System"
                db.commit()
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in again.")
            if moment - last_active >= timedelta(minutes=lock_after) and not session.locked_at:
                session.locked_at = moment
                db.commit()
        # Locked at the counter: refused here, not only hidden on screen, so
        # nobody can carry on under someone else's name.
        if session.locked_at and not path.endswith(LOCKED_MAY):
            raise HTTPException(status.HTTP_423_LOCKED, "The screen is locked. Unlock it to carry on.")
    from app.services import demo
    if demo.blocked(request.method, path) and demo.is_demo_account(db, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "This is a demo account: it can look at this but not change it.")
    from app.services.accounts import has_two_step, two_step_required
    if not has_two_step(user) and two_step_required(db, user) and not any(p in path for p in SETUP_MAY):
        raise HTTPException(
            status.HTTP_428_PRECONDITION_REQUIRED,
            f"{user.role.label} accounts sign in with email and a code. Confirm your email address "
            "under My profile, Security to carry on.",
        )
    return user


def requires(*codes: str):
    """Guard a route: requires('payroll.approve'). Any one of the codes is enough."""

    def guard(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        allowed = set(user.permission_codes)
        if not any(c in allowed for c in codes):
            # A refusal is usually a wrong click. It is kept so a pattern can
            # be seen (someone trying screen after screen), not as an accusation.
            try:
                from app.services.ops import security_event
                security_event(db, "access_refused", "low", f"Needed {' or '.join(codes)}",
                               account=user.email, ip=client_ip(request),
                               path=request.url.path)
                db.commit()
            except Exception:
                db.rollback()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"{user.role.label} accounts cannot do this.",
            )
        return user

    return guard


# ---- confirm it's you (1.49.0) ------------------------------------------------------
#
# Sensitive actions need a strong check on this very session within the last
# few minutes (security.fresh_minutes, 5 by default): the emailed code or a
# quick sign-in (passkey with fingerprint, face or PIN), or a sign-in that
# met every check the account needs. A remembered device alone never counts.
# The time is kept on the server (user_sessions.strong_at), never taken from
# the screen. It proves who is acting; it never replaces a second owner's
# approval where one is needed.

FRESH_SCOPES = {
    "security_policy": "change a sign-in or security setting",
    "roles": "change someone's role or permissions",
    "credentials": "remove a sign-in method",
    "backups": "make or download a database backup",
    "it_repair": "run an IT repair",
    "approvals": "approve an owner request",
    "payments": "change payment settings",
}


def require_fresh(scope: str):
    if scope not in FRESH_SCOPES:
        raise ValueError(f"unknown fresh-auth scope {scope}")

    def dependency(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        check_fresh(db, request, scope)
        return user

    return dependency


def check_fresh(db: Session, request: Request, scope: str) -> None:
    """Raises 428 unless this session passed a strong check recently. For
    endpoints where only some changes are sensitive (a role change inside an
    ordinary edit)."""
    from datetime import datetime, timedelta, timezone
    from app.models.access import UserSession
    from app.services.accounts import fresh_minutes
    sid = getattr(request.state, "session_id", None)
    session = db.get(UserSession, sid) if sid else None
    strong = session.strong_at if session else None
    if strong is not None and strong.tzinfo is None:
        strong = strong.replace(tzinfo=timezone.utc)
    if strong is None or datetime.now(timezone.utc) - strong > timedelta(minutes=fresh_minutes(db)):
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, {
            "code": "confirm_identity", "scope": scope,
            "message": f"Confirm that it is you. You are about to {FRESH_SCOPES[scope]}."})

