"""Spending and month end.

Spending is money going out that is not stock (purchases) or pay (payroll):
rent, gas, a plumber, cleaning things. Whoever paid records it with the
receipt. Small amounts go straight into the books. Above the limit in
Settings, a second person who is allowed to approve looks at it first, and
the person who recorded it can never approve their own.

Month end closes a month in the books. After that nothing can be written
into it: hand-written entries are refused, and anything the system writes by
itself for that month (a late offline sale, say) is dated today instead and
says why. Only an owner can reopen a month, with a reason, and both are kept.
"""
import json
from calendar import monthrange
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.books import Account, JournalEntry, JournalLine, LedgerDayTotal
from app.models.operations import AccountingPeriod, Expense
from app.models.sales import Shift
from app.services.accounts import LUSAKA, notify, notify_owners, people_who_can
from app.services.approvals import setting_int
from app.services.audit import record
from app.services.numbering import numbered
from app.services import dual, recovery
from app.services.posting import Unbalanced, account_by_code, month_closed, post
from app.models.ops import AccountingTask

router = APIRouter(tags=["books"])

can_record = requires("expenses.record")
can_approve = requires("expenses.approve")
can_see = requires("expenses.record", "expenses.approve", "books.view")
can_close = requires("periods.close")
can_see_periods = requires("periods.close", "books.view")

# Where spending can be paid from. The drawer is left out on purpose: money
# from the till is petty cash, recorded at the till against the shift.
PAID_FROM = ("1005", "1010", "1020", "1030", "1040")
# Accounts that have their own screens and must not be charged by hand here:
# cost of food and waste come from stock, wages from payroll, depreciation
# from the asset register.
NOT_HERE = {"5000", "5100", "6000", "6010", "6800", "6950"}


def _today() -> date:
    return datetime.now(LUSAKA).date()


def _k(ngwee: int) -> str:
    return f"K{ngwee / 100:,.2f}"


# ---- spending -------------------------------------------------------------

class ExpenseIn(BaseModel):
    spent_on: date
    account_code: str = Field(min_length=4, max_length=8)
    paid_from: str = Field(min_length=4, max_length=8)
    payee: str = Field(default="", max_length=80)
    description: str = Field(min_length=3, max_length=200)
    amount_ngwee: int = Field(gt=0, le=1_000_000_000)
    reference: str = Field(default="", max_length=40)
    receipt_file_id: str | None = Field(default=None, max_length=32)


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=200)


class VoidIn(BaseModel):
    reason: str = Field(min_length=5, max_length=200)


class ExpenseOut(BaseModel):
    id: str
    number: str
    spent_on: date
    account_code: str
    account_name: str
    paid_from: str
    paid_from_name: str
    payee: str
    description: str
    amount_ngwee: int
    reference: str
    receipt_file_id: str | None
    status: str
    recorded_by: str
    created_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str
    journal_number: str | None
    voided_by: str | None
    void_reason: str
    # Whether the person asking may approve this one (not their own).
    can_decide: bool = False


def _names(db: Session) -> dict[str, str]:
    return {a.code: a.name for a in db.scalars(select(Account)).all()}


def _out(e: Expense, names: dict[str, str], viewer: User | None = None) -> ExpenseOut:
    allowed = bool(viewer and "expenses.approve" in viewer.role.permission_codes
                   and viewer.id != e.recorded_by_id and e.status == "waiting")
    return ExpenseOut(
        id=e.id, number=e.number, spent_on=e.spent_on, account_code=e.account_code,
        account_name=names.get(e.account_code, e.account_code), paid_from=e.paid_from,
        paid_from_name=names.get(e.paid_from, e.paid_from), payee=e.payee, description=e.description,
        amount_ngwee=e.amount_ngwee, reference=e.reference, receipt_file_id=e.receipt_file_id,
        status=e.status, recorded_by=e.recorded_by, created_at=e.created_at, decided_by=e.decided_by,
        decided_at=e.decided_at, decision_note=e.decision_note, journal_number=e.journal_number,
        voided_by=e.voided_by, void_reason=e.void_reason, can_decide=allowed,
    )


def _post_expense(db: Session, e: Expense, who: str) -> None:
    """Into the books: the cost up, the money it came from down."""
    try:
        entry = post(
            db,
            [(e.account_code, e.amount_ngwee, 0, e.description[:120]),
             (e.paid_from, 0, e.amount_ngwee, e.payee or e.description[:120])],
            f"{e.number}: {e.description}"[:200], source="expense", reference=e.number,
            when=e.spent_on, who=who,
        )
    except Unbalanced as problem:
        raise HTTPException(status.HTTP_409_CONFLICT, str(problem))
    e.journal_number = entry.number
    e.status = "posted"


@router.get("/expenses/setup")
def expense_setup(db: Session = Depends(get_db), user: User = Depends(can_see)):
    """What the form offers: the accounts spending can go to, where it can be
    paid from, and the approval limit."""
    accounts = db.scalars(select(Account).where(Account.is_active.is_(True)).order_by(Account.sort)).all()
    return {
        "categories": [{"code": a.code, "name": a.name, "description": a.description}
                       for a in accounts if a.type == "expense" and a.code not in NOT_HERE],
        "paid_from": [{"code": a.code, "name": a.name} for a in accounts if a.code in PAID_FROM],
        "approval_over_ngwee": setting_int(db, "expenses.approval_over_ngwee", 100_000),
    }


class ExpenseCategoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)


@router.post("/expenses/categories", status_code=status.HTTP_201_CREATED)
def create_expense_category(body: ExpenseCategoryIn, db: Session = Depends(get_db),
                            user: User = Depends(requires("accounts.manage"))):
    """Create a reusable expense ledger account, never an unclassified posting."""
    from sqlalchemy.exc import IntegrityError
    import secrets

    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can add spending categories.")
    name = " ".join(body.name.split())
    if len(name) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a category name.")
    # Serialize creation so two owners cannot create the same name concurrently.
    db.execute(select(Account.id).where(Account.code == "6900").with_for_update()).all()
    existing = db.scalar(select(Account).where(Account.type == "expense", func.lower(Account.name) == name.lower()))
    if existing:
        if not existing.is_active or existing.code in NOT_HERE:
            raise HTTPException(status.HTTP_409_CONFLICT, "This category already exists but is not available for spending.")
        return {"code": existing.code, "name": existing.name, "description": existing.description}
    # Eight characters, matching the existing expense account-code field.
    account = Account(code="6X" + secrets.token_hex(3).upper(), name=name, type="expense",
                      description="Custom spending category", is_cash=False, is_system=False,
                      sort=730, created_by=user.name)
    db.add(account)
    try:
        db.flush()
        record(db, user.name, "money", "Spending category added", name, account.code)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Could not allocate a category. Try again.")
    return {"code": account.code, "name": account.name, "description": account.description}


@router.get("/expenses", response_model=list[ExpenseOut])
def list_expenses(
    status_: str | None = Query(None, alias="status"),
    start: date | None = None, end: date | None = None,
    db: Session = Depends(get_db), user: User = Depends(can_see),
):
    stmt = select(Expense).order_by(Expense.spent_on.desc(), Expense.created_at.desc()).limit(500)
    if status_:
        stmt = stmt.where(Expense.status == status_)
    if start:
        stmt = stmt.where(Expense.spent_on >= start)
    if end:
        stmt = stmt.where(Expense.spent_on <= end)
    names = _names(db)
    return [_out(e, names, user) for e in db.scalars(stmt).all()]


def _check_expense(db: Session, body: "ExpenseIn", exclude_id: str | None = None) -> Account:
    """The rules every recorded or corrected expense meets; returns its account."""
    account = account_by_code(db, body.account_code)
    if not account or not account.is_active or account.type != "expense" or account.code in NOT_HERE:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose what the money was spent on from the list.")
    if body.paid_from not in PAID_FROM:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Choose where the money came from: the safe, the bank or a mobile money line.")
    if body.spent_on > _today():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Spending cannot be dated in the future.")
    if month_closed(db, body.spent_on):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{body.spent_on.strftime('%B %Y')} is closed in the books. Use today's date and say "
                            "in the description when it was paid, or ask an owner to reopen the month.")
    if body.reference.strip():
        repeat = db.scalar(select(Expense).where(
            func.lower(Expense.reference) == body.reference.strip().lower(), Expense.payee == body.payee.strip(),
            Expense.status.in_(("waiting", "posted")), Expense.id != (exclude_id or "")))
        if repeat:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"Receipt {body.reference.strip()} from {body.payee.strip() or 'this payee'} is already "
                                f"recorded as {repeat.number}. The same receipt cannot be claimed twice.")

    return account


@router.post("/expenses", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def record_expense(body: ExpenseIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    account = _check_expense(db, body)
    e = Expense(
        number=numbered(db, f"EXP-{_today():%Y%m}-"), spent_on=body.spent_on, account_code=account.code,
        paid_from=body.paid_from, payee=body.payee.strip(), description=body.description.strip(),
        amount_ngwee=body.amount_ngwee, reference=body.reference.strip(),
        receipt_file_id=body.receipt_file_id or None, status="waiting",
        recorded_by=user.name, recorded_by_id=user.id, created_by=user.name,
    )
    db.add(e)
    db.flush()
    limit = setting_int(db, "expenses.approval_over_ngwee", 100_000)
    if body.amount_ngwee <= limit:
        _post_expense(db, e, user.name)
        record(db, user.name, "money", "Spending recorded", f"{e.number}: {_k(e.amount_ngwee)} {e.description}", e.number)
    else:
        record(db, user.name, "money", "Spending waiting for approval",
               f"{e.number}: {_k(e.amount_ngwee)} {e.description} (over the {_k(limit)} limit)", e.number)
        notify(db, people_who_can(db, "expenses.approve", exclude=user.id), "expenses",
               f"Spending to approve: {_k(e.amount_ngwee)}", f"{e.number}, {e.description}, recorded by {user.name}.",
               link="/expenses", level="warning")
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


def _waiting(db: Session, expense_id: str, user: User) -> Expense:
    e = db.get(Expense, expense_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Spending not found.")
    if e.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been decided.")
    if e.recorded_by_id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Someone other than the person who recorded it has to decide.")
    return e


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(expense_id: str, body: DecisionIn, db: Session = Depends(get_db),
                    user: User = Depends(can_approve)):
    e = _waiting(db, expense_id, user)
    _post_expense(db, e, user.name)
    e.decided_by, e.decided_at, e.decision_note = user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "money", "Spending approved", f"{e.number}: {_k(e.amount_ngwee)}", e.number)
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


@router.post("/expenses/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(expense_id: str, body: DecisionIn, db: Session = Depends(get_db),
                   user: User = Depends(can_approve)):
    e = _waiting(db, expense_id, user)
    if len(body.note.strip()) < 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say why, so the person who recorded it knows.")
    e.status = "rejected"
    e.decided_by, e.decided_at, e.decision_note = user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "money", "Spending rejected", f"{e.number}: {body.note.strip()}", e.number)
    recorder = db.get(User, e.recorded_by_id)
    if recorder:
        notify(db, [recorder], "expenses", f"{e.number} was not approved", body.note.strip(), link="/expenses")
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


def _void(db: Session, e: Expense, reason: str, user: User) -> None:
    """The mirror entry and the record of it, without committing."""
    if e.status != "posted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only spending already in the books can be voided.")
    try:
        entry = post(
            db,
            [(e.paid_from, e.amount_ngwee, 0, f"Void of {e.number}"), (e.account_code, 0, e.amount_ngwee, reason[:120])],
            f"Voids {e.number}: {reason}"[:200], source="expense", reference=e.number,
            when=_today(), who=user.name,
        )
    except Unbalanced as problem:
        raise HTTPException(status.HTTP_409_CONFLICT, str(problem))
    e.status, e.voided_by, e.void_reason = "voided", user.name, reason
    record(db, user.name, "money", "Spending voided", f"{e.number}: {reason} ({entry.number})", e.number)
    notify_owners(db, "expenses", f"{e.number} voided", f"{_k(e.amount_ngwee)}: {reason} (by {user.name})",
                  link="/expenses", exclude=user.id)


@router.post("/expenses/{expense_id}/void", response_model=ExpenseOut)
def void_expense(expense_id: str, body: VoidIn, db: Session = Depends(get_db), user: User = Depends(can_approve)):
    """Takes a posted expense back out of the books with a mirror entry
    dated today. Neither is deleted."""
    e = db.get(Expense, expense_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Spending not found.")
    _void(db, e, body.reason.strip(), user)
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


# ---- correcting mistakes (1.42.0) ---------------------------------------------------
# Waiting spending is not in the books yet, so it can be edited or withdrawn.
# Spending already in the books is corrected by voiding it (a mirror entry)
# and recording the right one, in one step; nothing is ever deleted.

def _editable(db: Session, expense_id: str, user: User) -> Expense:
    e = db.get(Expense, expense_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Spending not found.")
    if e.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Only spending still waiting for approval can be changed. Spending in the books is "
                            "corrected instead (it is voided and the right one recorded).")
    if e.recorded_by_id != user.id and "expenses.approve" not in user.role.permission_codes:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the person who recorded it, or an approver, can change it.")
    return e


FIELDS = ("spent_on", "account_code", "paid_from", "payee", "description", "amount_ngwee", "reference", "receipt_file_id")


@router.patch("/expenses/{expense_id}", response_model=ExpenseOut)
def edit_expense(expense_id: str, body: ExpenseIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    e = _editable(db, expense_id, user)
    account = _check_expense(db, body, exclude_id=e.id)
    before = {f: str(getattr(e, f)) for f in FIELDS}
    e.spent_on, e.account_code, e.paid_from = body.spent_on, account.code, body.paid_from
    e.payee, e.description = body.payee.strip(), body.description.strip()
    e.amount_ngwee, e.reference, e.receipt_file_id = body.amount_ngwee, body.reference.strip(), body.receipt_file_id or None
    after = {f: str(getattr(e, f)) for f in FIELDS}
    changed = [f for f in FIELDS if before[f] != after[f]]
    if changed:
        record(db, user.name, "money", "Waiting spending changed", f"{e.number}: {', '.join(changed)}", e.number,
               before={f: before[f] for f in changed}, after={f: after[f] for f in changed})
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


class WithdrawIn(BaseModel):
    reason: str = Field(default="", max_length=200)


@router.post("/expenses/{expense_id}/withdraw", response_model=ExpenseOut)
def withdraw_expense(expense_id: str, body: WithdrawIn, db: Session = Depends(get_db),
                     user: User = Depends(can_record)):
    """Cancels spending still waiting for approval. Its number stays used."""
    e = _editable(db, expense_id, user)
    e.status = "withdrawn"
    e.decided_by, e.decided_at = user.name, datetime.now(timezone.utc)
    e.decision_note = body.reason.strip() or "Withdrawn"
    record(db, user.name, "money", "Waiting spending withdrawn", f"{e.number}: {e.decision_note}", e.number)
    db.commit()
    db.refresh(e)
    return _out(e, _names(db), user)


class CorrectIn(ExpenseIn):
    reason: str = Field(min_length=5, max_length=200)


@router.post("/expenses/{expense_id}/correct", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def correct_expense(expense_id: str, body: CorrectIn, db: Session = Depends(get_db),
                    user: User = Depends(can_approve)):
    """Spending in the books with a mistake: voids it (mirror entry dated
    today) and records the right one, linked by its description. Returns the
    new expense."""
    old = db.get(Expense, expense_id)
    if not old:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Spending not found.")
    if old.status != "posted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only spending in the books is corrected this way.")
    account = _check_expense(db, body, exclude_id=old.id)
    _void(db, old, f"Corrected: {body.reason.strip()}"[:200], user)
    new = Expense(
        number=numbered(db, f"EXP-{_today():%Y%m}-"), spent_on=body.spent_on, account_code=account.code,
        paid_from=body.paid_from, payee=body.payee.strip(),
        description=f"{body.description.strip()} (corrects {old.number})"[:200],
        amount_ngwee=body.amount_ngwee, reference=body.reference.strip(),
        receipt_file_id=body.receipt_file_id or old.receipt_file_id, status="waiting",
        recorded_by=user.name, recorded_by_id=user.id, created_by=user.name,
    )
    db.add(new)
    db.flush()
    _post_expense(db, new, user.name)
    record(db, user.name, "money", "Spending corrected", f"{old.number} voided, {new.number} recorded: "
           f"{body.reason.strip()}", new.number, before={"number": old.number, "amount": old.amount_ngwee},
           after={"number": new.number, "amount": new.amount_ngwee})
    db.commit()
    db.refresh(new)
    return _out(new, _names(db), user)


# ---- spending categories ------------------------------------------------------------

def _custom_category(db: Session, code: str, user: User) -> Account:
    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can change spending categories.")
    a = account_by_code(db, code)
    if not a or a.type != "expense":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Category not found.")
    if a.is_system or not a.code.startswith("6X"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This is one of the standard categories in the chart of accounts. Only categories you "
                            "added yourself can be changed here.")
    return a


def _category_used(db: Session, code: str) -> int:
    lines = db.scalar(select(func.count(JournalLine.id)).join(Account, Account.id == JournalLine.account_id)
                      .where(Account.code == code)) or 0
    spent = db.scalar(select(func.count(Expense.id)).where(Expense.account_code == code)) or 0
    return lines + spent


@router.get("/expenses/categories")
def list_custom_categories(db: Session = Depends(get_db), user: User = Depends(can_see)) -> list[dict]:
    """The categories people added (not the standard chart), active or archived."""
    rows = db.scalars(select(Account).where(Account.type == "expense", Account.code.like("6X%"),
                                            Account.is_system.is_(False)).order_by(Account.name)).all()
    return [{"code": a.code, "name": a.name, "is_active": a.is_active, "used": _category_used(db, a.code)}
            for a in rows]


@router.patch("/expenses/categories/{code}")
def rename_expense_category(code: str, body: ExpenseCategoryIn, db: Session = Depends(get_db),
                            user: User = Depends(requires("accounts.manage"))):
    a = _custom_category(db, code, user)
    name = " ".join(body.name.split())
    clash = db.scalar(select(Account).where(Account.type == "expense", func.lower(Account.name) == name.lower(),
                                            Account.id != a.id))
    if clash:
        raise HTTPException(status.HTTP_409_CONFLICT, "Another category already has that name.")
    old, a.name = a.name, name
    record(db, user.name, "money", "Spending category renamed", f"{old} to {name}", a.code)
    db.commit()
    return {"code": a.code, "name": a.name, "is_active": a.is_active}


class ActiveIn(BaseModel):
    is_active: bool


@router.post("/expenses/categories/{code}/active")
def archive_expense_category(code: str, body: ActiveIn, db: Session = Depends(get_db),
                             user: User = Depends(requires("accounts.manage"))):
    """Archived categories are not offered for new spending; their history stays."""
    a = _custom_category(db, code, user)
    a.is_active = body.is_active
    record(db, user.name, "money", "Spending category " + ("restored" if body.is_active else "archived"), a.name, a.code)
    db.commit()
    return {"code": a.code, "name": a.name, "is_active": a.is_active}


@router.delete("/expenses/categories/{code}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense_category(code: str, db: Session = Depends(get_db),
                            user: User = Depends(requires("accounts.manage"))):
    a = _custom_category(db, code, user)
    if _category_used(db, a.code):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This category has spending recorded against it, so it cannot be deleted. Archive it "
                            "instead: it stops being offered and its history stays.")
    record(db, user.name, "money", "Spending category deleted", a.name, a.code)
    db.delete(a)
    db.commit()


# ---- month end --------------------------------------------------------------

class PeriodOut(BaseModel):
    month: str
    label: str
    is_closed: bool
    can_close: bool
    blockers: list[str]
    closed_by: str | None = None
    closed_at: datetime | None = None
    reopened_by: str | None = None
    reopen_reason: str = ""
    income_ngwee: int
    costs_ngwee: int


class ReopenIn(BaseModel):
    reason: str = Field(min_length=10, max_length=200)


def _bounds(month: str) -> tuple[date, date]:
    try:
        year, mon = (int(x) for x in month.split("-"))
        return date(year, mon, 1), date(year, mon, monthrange(year, mon)[1])
    except (ValueError, TypeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A month looks like 2026-11.")


def _totals(db: Session, first: date, last: date) -> tuple[int, int]:
    # From the per-day ledger summary (app/services/ledger.py).
    rows = db.execute(
        select(Account.type, func.coalesce(func.sum(LedgerDayTotal.credit_ngwee - LedgerDayTotal.debit_ngwee), 0))
        .join(Account, Account.id == LedgerDayTotal.account_id)
        .where(LedgerDayTotal.day >= first, LedgerDayTotal.day <= last, Account.type.in_(("income", "expense")))
        .group_by(Account.type)
    ).all()
    by = dict(rows)
    return int(by.get("income", 0)), int(-by.get("expense", 0))


def _blockers(db: Session, first: date, last: date) -> list[str]:
    """What has to be finished before a month can be closed."""
    found = []
    if last >= _today():
        found.append("The month has not ended yet.")
    drafts = db.scalar(select(func.count(JournalEntry.id)).where(
        JournalEntry.status == "draft", JournalEntry.entry_date >= first, JournalEntry.entry_date <= last)) or 0
    if drafts:
        found.append(f"{drafts} journal entr{'y is' if drafts == 1 else 'ies are'} still drafts: approve or delete them.")
    waiting = db.scalar(select(func.count(Expense.id)).where(
        Expense.status == "waiting", Expense.spent_on >= first, Expense.spent_on <= last)) or 0
    if waiting:
        found.append(f"{waiting} spending record{'' if waiting == 1 else 's'} still waiting for approval.")
    start = datetime(first.year, first.month, first.day, tzinfo=LUSAKA)
    end = datetime(last.year, last.month, last.day, 23, 59, 59, tzinfo=LUSAKA)
    unposted = recovery.open_count(db, first, last)
    if unposted:
        found.append(f"{unposted} sale{'' if unposted == 1 else 's'} or other record{'' if unposted == 1 else 's'} from that "
                     "month not yet in the books: retry or resolve them under Accounting to put right.")
    tills = db.scalar(select(func.count(Shift.id)).where(
        Shift.closed_at.is_(None), Shift.opened_at >= start, Shift.opened_at <= end)) or 0
    if tills:
        found.append(f"{tills} till{'' if tills == 1 else 's'} opened in that month {'is' if tills == 1 else 'are'} still open.")
    return found


def _totals_by_month(db: Session, first: date, last: date) -> dict[str, tuple[int, int]]:
    """Income and costs for every month between two days, in one pass over
    the ledger instead of one pass per month."""
    month = func.to_char(LedgerDayTotal.day, "YYYY-MM")
    rows = db.execute(
        select(month, Account.type, func.coalesce(func.sum(LedgerDayTotal.credit_ngwee - LedgerDayTotal.debit_ngwee), 0))
        .join(Account, Account.id == LedgerDayTotal.account_id)
        .where(LedgerDayTotal.day >= first, LedgerDayTotal.day <= last, Account.type.in_(("income", "expense")))
        .group_by(month, Account.type)
    ).all()
    out: dict[str, list[int]] = {}
    for m, kind, total in rows:
        pair = out.setdefault(m, [0, 0])
        if kind == "income":
            pair[0] = int(total)
        else:
            pair[1] = int(-total)
    return {m: (i, c) for m, (i, c) in out.items()}


def _period(db: Session, month: str, totals: tuple[int, int] | None = None) -> PeriodOut:
    first, last = _bounds(month)
    row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
    income, costs = totals if totals is not None else _totals(db, first, last)
    closed = bool(row and row.is_closed)
    blockers = [] if closed else _blockers(db, first, last)
    return PeriodOut(
        month=month, label=first.strftime("%B %Y"), is_closed=closed, can_close=not closed and not blockers,
        blockers=blockers, closed_by=row.closed_by if row else None, closed_at=row.closed_at if row else None,
        reopened_by=row.reopened_by if row else None, reopen_reason=row.reopen_reason if row else "",
        income_ngwee=income, costs_ngwee=costs,
    )


@router.get("/books/periods", response_model=list[PeriodOut])
def list_periods(db: Session = Depends(get_db), user: User = Depends(can_see_periods)):
    """The last twelve months, newest first."""
    today = _today()
    months = []
    year, mon = today.year, today.month
    for _ in range(12):
        months.append(f"{year:04d}-{mon:02d}")
        mon -= 1
        if mon == 0:
            year, mon = year - 1, 12
    totals = _totals_by_month(db, _bounds(months[-1])[0], _bounds(months[0])[1])
    return [_period(db, m, totals.get(m, (0, 0))) for m in months]


@router.post("/books/periods/{month}/close", response_model=PeriodOut)
def close_period(month: str, db: Session = Depends(get_db), user: User = Depends(can_close)):
    first, last = _bounds(month)
    row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
    if row and row.is_closed:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{first.strftime('%B %Y')} is already closed.")
    blockers = _blockers(db, first, last)
    if blockers:
        raise HTTPException(status.HTTP_409_CONFLICT, " ".join(blockers))
    income, costs = _totals(db, first, last)
    summary = json.dumps({"income_ngwee": income, "costs_ngwee": costs})
    now = datetime.now(timezone.utc)
    if row:
        row.is_closed, row.closed_by, row.closed_at, row.summary = True, user.name, now, summary
    else:
        db.add(AccountingPeriod(month=month, is_closed=True, closed_by=user.name, closed_at=now, summary=summary,
                                created_by=user.name))
    record(db, user.name, "money", "Month closed", f"{first.strftime('%B %Y')}: income {_k(income)}, costs {_k(costs)}",
           month, after={"income": income, "costs": costs})
    notify_owners(db, "month_end", f"{first.strftime('%B %Y')} closed", f"Closed by {user.name}.", link="/books",
                  exclude=user.id)
    db.commit()
    return _period(db, month)


@router.post("/books/periods/{month}/reopen")
def reopen_period(month: str, body: ReopenIn, db: Session = Depends(get_db), user: User = Depends(can_close)):
    """Needs both owners: one asks with a reason, the other approves, and
    only then does the month open. The reason is kept with the request."""
    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can ask to reopen a closed month.")
    first, _ = _bounds(month)
    row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
    if not row or not row.is_closed:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{first.strftime('%B %Y')} is not closed.")
    req = dual.ask(db, user, "reopen_month", month, f"Reopen {first.strftime('%B %Y')}: {body.reason.strip()}",
                   {"month": month, "reason": body.reason.strip()}, reason=body.reason)
    db.commit()
    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=dual.pending(req))


@dual.register("reopen_month", "Reopen a closed month")
def _reopen(db: Session, payload: dict, approver: User, requester: User) -> str:
    month = payload["month"]
    first, _ = _bounds(month)
    row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
    if not row or not row.is_closed:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{first.strftime('%B %Y')} is no longer closed.")
    row.is_closed = False
    row.reopened_by = f"{requester.name}, approved by {approver.name}"[:80]
    row.reopened_at, row.reopen_reason = datetime.now(timezone.utc), payload["reason"]
    record(db, approver.name, "money", "Month reopened",
           f"{first.strftime('%B %Y')}: {payload['reason']} (asked by {requester.name})", month)
    return f"{first.strftime('%B %Y')} is open again."


# ---- accounting to put right -----------------------------------------------------

can_fix = requires("journal.approve", "periods.close")


class TaskOut(BaseModel):
    id: str
    created_at: datetime
    kind: str
    label: str
    reference: str
    entry_day: str
    error: str
    status: str
    attempts: int
    last_attempt_at: datetime | None
    resolved_by: str | None
    resolved_at: datetime | None
    resolution: str


class ResolveIn(BaseModel):
    note: str = Field(min_length=10, max_length=300)


def _task_out(t: AccountingTask) -> TaskOut:
    return TaskOut(id=t.id, created_at=t.created_at, kind=t.kind, label=recovery.KINDS.get(t.kind, t.kind),
                   reference=t.reference, entry_day=t.entry_day, error=t.error, status=t.status, attempts=t.attempts,
                   last_attempt_at=t.last_attempt_at, resolved_by=t.resolved_by, resolved_at=t.resolved_at,
                   resolution=t.resolution)


@router.get("/books/accounting-tasks", response_model=list[TaskOut])
def accounting_tasks(include_resolved: bool = False, db: Session = Depends(get_db), user: User = Depends(can_see_periods)):
    """Business records whose journal entries could not be written yet."""
    stmt = select(AccountingTask).order_by(AccountingTask.created_at.desc()).limit(500)
    if not include_resolved:
        stmt = stmt.where(AccountingTask.status == "open")
    return [_task_out(t) for t in db.scalars(stmt).all()]


@router.post("/books/accounting-tasks/{task_id}/retry", response_model=TaskOut)
def retry_task(task_id: str, db: Session = Depends(get_db), user: User = Depends(can_fix)):
    t = db.get(AccountingTask, task_id)
    if not t:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found.")
    if t.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been put right.")
    recovery.retry(db, t, user.name)
    db.commit()
    return _task_out(t)


@router.post("/books/accounting-tasks/retry-all")
def retry_all(db: Session = Depends(get_db), user: User = Depends(can_fix)):
    done = failed = 0
    for t in db.scalars(select(AccountingTask).where(AccountingTask.status == "open")
                        .order_by(AccountingTask.created_at)).all():
        if recovery.retry(db, t, user.name):
            done += 1
        else:
            failed += 1
    db.commit()
    return {"posted": done, "still_open": failed}


@router.post("/books/accounting-tasks/{task_id}/resolve", response_model=TaskOut)
def resolve_task(task_id: str, body: ResolveIn, db: Session = Depends(get_db), user: User = Depends(can_fix)):
    """For when the entry was made another way (a journal by hand, say).
    The note says how; nothing is posted here."""
    t = db.get(AccountingTask, task_id)
    if not t:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found.")
    if t.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been put right.")
    t.status, t.resolved_by, t.resolved_at = "resolved", user.name, datetime.now(timezone.utc)
    t.resolution = f"Resolved by hand: {body.note.strip()}"
    record(db, user.name, "money", "Accounting task resolved by hand",
           f"{recovery.KINDS.get(t.kind, t.kind)} {t.reference}: {body.note.strip()}", t.reference)
    db.commit()
    return _task_out(t)
