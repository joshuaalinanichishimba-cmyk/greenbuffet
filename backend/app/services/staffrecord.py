"""One person, one staff record (1.44.0).

Every sign-in account that belongs to a working person has exactly one row in
the staff list (`employees`), linked by `employees.user_id`, which the
database keeps unique. That row is what clocking, leave, overtime, the rota
and payroll hang off.

Before this, an owner made the account under Users and then had to add the
same person again under Staff and link the two. Until they did, the person
was told "Your account is not on the staff list yet" when they tried to clock
in. Now:

- making an account makes the staff record in the same transaction, with a
  staff number from the database counter (`GB001`, `GB002`, ...): if either
  fails, neither is saved;
- an account made before this, with no staff record, gets one once at
  start-up (`repair`), or the first time the person opens their clocking;
- a staff record somebody already typed in under Staff with the same name and
  no account is linked instead of duplicated, but only when exactly one such
  record exists; two or more is left for an owner to decide, and reported;
- a name or phone changed on the account is changed on the staff record.

Nothing here invents pay, NAPSA or TPIN details: a new record has none, and
payroll says so until an owner fills them in. Staff numbers come from the
counter, which only goes up, so a number is never given to a second person.
"""
from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.access import User
from app.models.people import Employee
from app.services.numbering import numbered

log = logging.getLogger("greenbuffet")

# Where someone works, from their role, for a new record only. An owner can
# change it on the staff record; it is never overwritten afterwards.
DEPARTMENT_BY_ROLE = {
    "owner": "Owner", "manager": "Management", "cashier": "Front of house", "kitchen": "Kitchen",
    "stock": "Store room", "accountant": "Accounts", "it": "IT",
}


def next_staff_number(db: Session) -> str:
    """The next free staff number. The counter is atomic; skipping on past a
    number typed in by hand keeps the unique index happy."""
    number = numbered(db, "GB", width=3)
    for _ in range(10_000):
        # Never a number already on a record, or used as anyone's username or
        # sign-in staff number (1.47.0): a staff number means one person.
        if not db.scalar(select(Employee.id).where(func.lower(Employee.number) == number.lower())) and \
                not db.scalar(select(User.id).where((func.lower(User.employee_no) == number.lower())
                                                    | (func.lower(User.username) == number.lower()))):
            return number
        number = numbered(db, "GB", width=3)
    raise RuntimeError("No free staff number.")


def _unlinked_namesakes(db: Session, name: str) -> list[Employee]:
    return list(db.scalars(select(Employee).where(
        Employee.user_id.is_(None), func.lower(func.trim(Employee.name)) == name.strip().lower())).all())


def _sync_sign_in_number(db: Session, user: User, employee: Employee) -> None:
    """Someone with no sign-in staff number of their own may sign in with the
    staff number on their record, unless another account already uses it."""
    if user.employee_no:
        return
    taken = db.scalar(select(User.id).where(func.lower(User.employee_no) == employee.number.lower(),
                                            User.id != user.id))
    if not taken:
        user.employee_no = employee.number


def ensure_employee(db: Session, user: User, who: str) -> tuple[Employee | None, str]:
    """The person's staff record, making or linking it if needed.

    Returns (record, what happened): "linked already", "linked existing",
    "created", or (None, reason) when it was left for an owner. Does not
    commit: it is part of the caller's transaction.
    """
    existing = db.scalar(select(Employee).where(Employee.user_id == user.id))
    if existing:
        if user.is_active and not user.archived_at and not existing.is_active:
            # Restored after leaving: same record, same staff number.
            existing.is_active = True
            return existing, "reactivated"
        return existing, "linked already"
    namesakes = _unlinked_namesakes(db, user.name)
    if len(namesakes) > 1:
        return None, f"{len(namesakes)} staff records named {user.name!r} with no account: an owner should link the right one"
    from app.services.audit import record
    if namesakes:
        e = namesakes[0]
        e.user_id = user.id
        if not e.phone and user.phone:
            e.phone = user.phone
        db.flush()
        _sync_sign_in_number(db, user, e)
        record(db, who, "people", "Staff record linked to account", f"{e.name} ({e.number})", e.number)
        return e, "linked existing"
    e = Employee(number=next_staff_number(db), name=user.name.strip()[:80], user_id=user.id,
                 job_title=(user.role.label if user.role else "")[:60],
                 department=DEPARTMENT_BY_ROLE.get(user.role_id, ""), phone=(user.phone or "")[:24],
                 basic_ngwee=0, allowances_ngwee=0, is_active=bool(user.is_active and not user.archived_at),
                 created_by=who)
    db.add(e)
    db.flush()
    _sync_sign_in_number(db, user, e)
    record(db, who, "people", "Employee added", f"{e.name}, automatically with their account", e.number)
    return e, "created"


def follow_role(db: Session, user: User, old_role_id: str) -> None:
    """After a role change: the staff record's job and department follow, but
    only where they still hold the old role's defaults (an owner's own wording
    is kept). Staff number, pay, attendance and history are untouched."""
    from app.models.access import Role
    e = db.scalar(select(Employee).where(Employee.user_id == user.id))
    if not e:
        return
    old = db.get(Role, old_role_id)
    new = db.get(Role, user.role_id)
    if new and (not e.job_title or (old and e.job_title == old.label)):
        e.job_title = new.label[:60]
    if not e.department or e.department == DEPARTMENT_BY_ROLE.get(old_role_id, ""):
        e.department = DEPARTMENT_BY_ROLE.get(user.role_id, e.department)


def follow_account(db: Session, user: User) -> None:
    """After a name or phone change on the account: the same on the staff record."""
    e = db.scalar(select(Employee).where(Employee.user_id == user.id))
    if not e:
        return
    if user.name and e.name != user.name:
        e.name = user.name[:80]
    if user.phone and e.phone != user.phone:
        e.phone = user.phone[:24]


def repair(db: Session) -> dict:
    """Once at start-up: every active account gets its staff record. Idempotent:
    a second run finds everything linked and changes nothing. Archived and
    suspended accounts never get a new record, so removed sample accounts never
    return; a removed account's open staff record is closed."""
    counts = {"checked": 0, "created": 0, "linked existing": 0, "linked already": 0, "reactivated": 0, "left": 0}
    flagged: list[str] = []
    users = db.scalars(select(User).where(User.is_active.is_(True), User.archived_at.is_(None))).all()
    for u in users:
        counts["checked"] += 1
        e, what = ensure_employee(db, u, "system (staff record check)")
        if e is None:
            counts["left"] += 1
            flagged.append(what)
        else:
            counts[what] = counts.get(what, 0) + 1
    # Accounts removed (archived) before 1.47.1 kept an active staff record,
    # so the person stayed on the staff list, rota and payroll. Close those
    # records; nothing is deleted and Restore reopens them. Suspended (not
    # removed) people are still employed and are left alone (1.47.1).
    from app.services.audit import record
    counts["closed for removed accounts"] = 0
    for e, u in db.execute(select(Employee, User).join(User, Employee.user_id == User.id).where(
            User.archived_at.is_not(None), Employee.is_active.is_(True))).all():
        e.is_active = False
        counts["closed for removed accounts"] += 1
        record(db, "system (staff record check)", "people", "Staff record closed",
               f"{u.name}: their account was removed", e.number)
    db.commit()
    return {"counts": counts, "flagged": flagged}


def main() -> None:
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        result = repair(db)
    c = result["counts"]
    log.warning("Staff records: %d active account(s) checked; %d created, %d linked to an existing record, "
                "%d already linked, %d left for an owner; %d closed because the account was removed.",
                c["checked"], c["created"], c["linked existing"], c["linked already"], c["left"],
                c.get("closed for removed accounts", 0))
    for line in result["flagged"]:
        log.warning("  staff record needs an owner: %s", line)


def clock_in_if_out(db: Session, user: User, at, note: str) -> bool:
    """Clocks the person in at `at` unless they are clocked in already.
    Part of the caller's transaction. True when a clock-in was made."""
    from app.models.people import Attendance
    from app.services.accounts import LUSAKA
    e, _ = ensure_employee(db, user, user.name)
    if e is None or not e.is_active:
        return False
    db.execute(select(Employee.id).where(Employee.id == e.id).with_for_update())
    if db.scalar(select(Attendance.id).where(Attendance.employee_id == e.id, Attendance.clock_out.is_(None))):
        return False
    db.add(Attendance(employee_id=e.id, day=at.astimezone(LUSAKA).date(), clock_in=at, note=note[:160],
                      created_by=user.name))
    return True
