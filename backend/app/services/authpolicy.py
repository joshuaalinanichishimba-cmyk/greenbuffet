"""Who may sign in how (1.40.0).

Simple version:
- Every account can sign in with a password. That never changes, so nobody
  can be locked out by a policy.
- Staff in "everyday" roles (cashier and kitchen to start with) may work
  without an email address, sign in with a username or staff number, and use
  a personal six-digit PIN, but only on a till an owner approved.
- A role is "privileged" if it holds any permission that touches money
  approvals, pay, the books, settings, accounts, security or IT controls.
  Privileged roles never use a PIN. Email is mandatory only for roles
  subject to mandatory two-step sign-in. The
  owners can narrow who may use a PIN, but cannot give a PIN to a privileged
  role: the server checks the role's permissions on every sign-in, so
  changing a setting or a screen cannot get round it.
- Passkeys (the phone or computer's fingerprint, face or device PIN) are
  allowed for every role unless the owners switch them off for a role. They
  are a strong sign-in on their own (something you have, unlocked by
  something you are or know), so owners may use them too.

Technical version: settings rows `auth.pin_roles` and `auth.passkey_roles`
(comma-separated role ids, or "*" for all), `auth.pin_failures` (3..10).
PIN eligibility = in auth.pin_roles AND not privileged, evaluated from the
role's current permissions every time.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.models.access import Role, Setting, User

# Any one of these makes a role privileged.
PRIVILEGED_PERMISSIONS = frozenset({
    "staff.manage", "roles.manage", "settings.edit", "security.manage", "audit.view",
    "offline.manage", "it.view", "it.repair", "it.control",
    "cash.approve", "discounts.approve", "payments.confirm", "menu.edit", "promos.manage", "purchases.manage",
    "books.view", "books.edit", "accounts.manage", "journal.post", "journal.approve", "assets.manage",
    "expenses.approve", "periods.close", "bank.reconcile", "bank.approve",
    "hr.view", "hr.manage", "payroll.view", "payroll.manage", "payroll.approve", "payroll.pay",
    "leave.approve", "attendance.manage",
    "analytics.view", "analytics.finance", "analytics.people", "analytics.customers", "analytics.export",
    "analytics.targets", "reports.view",
})

PIN_ROLES_KEY = "auth.pin_roles"
PASSKEY_ROLES_KEY = "auth.passkey_roles"
PIN_FAILURES_KEY = "auth.pin_failures"
DEFAULT_PIN_ROLES = "cashier,kitchen"
DEFAULT_PASSKEY_ROLES = "*"
DEFAULT_PIN_FAILURES = 5
PIN_FAILURES_RANGE = (3, 10)
LOCK_MINUTE_CHOICES = (1, 2, 5, 10, 15)

USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")
EMPLOYEE_NO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,19}$")


def privileged(role: Role | None) -> bool:
    if role is None:
        return True
    from app.services.accounts import PRIVILEGED
    return role.id in PRIVILEGED or bool(PRIVILEGED_PERMISSIONS & set(role.permission_codes))


def email_required(role: Role | None, db: Session | None = None) -> bool:
    """Email is required for roles subject to mandatory email two-step."""
    from app.services.accounts import PRIVILEGED, two_step_roles
    return role is None or role.id in (two_step_roles(db) if db is not None else set(PRIVILEGED))


def _ids(db: Session, key: str, default: str) -> set[str] | None:
    row = db.get(Setting, key)
    raw = (row.value if row and row.value is not None else default).strip()
    if raw == "*":
        return None
    return {x.strip() for x in raw.split(",") if x.strip()}


def pin_roles(db: Session) -> set[str]:
    return _ids(db, PIN_ROLES_KEY, DEFAULT_PIN_ROLES) or set()


def pin_allowed(db: Session, role: Role | None) -> bool:
    return role is not None and not privileged(role) and role.id in pin_roles(db)


def passkey_allowed(db: Session, role: Role | None) -> bool:
    if role is None:
        return False
    allowed = _ids(db, PASSKEY_ROLES_KEY, DEFAULT_PASSKEY_ROLES)
    return allowed is None or role.id in allowed


def pin_failures(db: Session) -> int:
    row = db.get(Setting, PIN_FAILURES_KEY)
    try:
        value = int(row.value) if row and row.value else DEFAULT_PIN_FAILURES
    except ValueError:
        value = DEFAULT_PIN_FAILURES
    low, high = PIN_FAILURES_RANGE
    return min(max(value, low), high)


def methods_for(db: Session, user: User) -> dict:
    """What this account may use, for screens and the owners' overview."""
    return {
        "password": True,
        "pin": pin_allowed(db, user.role),
        "passkey": passkey_allowed(db, user.role),
        "email_required": email_required(user.role, db),
        "privileged": privileged(user.role),
    }


def clean_username(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().lower()
    if not value:
        return None
    if not USERNAME.match(value) or "@" in value:
        raise ValueError("A username is 3 to 40 lower-case letters, digits, dots, dashes or underscores, "
                         "starting with a letter or digit.")
    return value


def clean_employee_no(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if not EMPLOYEE_NO.match(value):
        raise ValueError("A staff number is up to 20 letters, digits or dashes.")
    return value.upper()


def describe(db: Session) -> dict:
    """The policy as the owners' screen shows it."""
    roles = db.query(Role).order_by(Role.label).all()
    return {
        "pin_roles": sorted(pin_roles(db)),
        "passkey_roles": "*" if _ids(db, PASSKEY_ROLES_KEY, DEFAULT_PASSKEY_ROLES) is None
        else sorted(_ids(db, PASSKEY_ROLES_KEY, DEFAULT_PASSKEY_ROLES) or []),
        "pin_failures": pin_failures(db),
        "pin_failures_range": list(PIN_FAILURES_RANGE),
        "lock_minute_choices": list(LOCK_MINUTE_CHOICES),
        "roles": [{"id": r.id, "label": r.label, "privileged": privileged(r),
                   "pin": pin_allowed(db, r), "passkey": passkey_allowed(db, r),
                   "email_required": email_required(r, db)} for r in roles],
    }
