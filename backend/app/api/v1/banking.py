"""Bank reconciliation: statements in, matched to the books, approved.

The flow on screen:
1. Bank accounts: each real account is tied to its account in the books.
2. Import a statement (CSV), or type lines in by hand.
3. Match each statement line to the journal lines it is. The screen offers
   likely matches (same amount, close date); several journal lines can make
   one statement line, and one journal line can be split.
4. Lines only the bank knew about (charges, transfers) are recorded from the
   line itself: that writes a new journal entry and matches it.
5. Prepare the reconciliation for the statement date: the books' balance,
   plus what is on the statement but not yet in the books, minus what is in
   the books but not yet on the statement, must equal the statement balance.
6. Someone else approves it. Matched lines up to that date are then locked.

Duplicates: a statement file is fingerprinted (SHA-256) and refused if seen
before for that account; each line has its own key, so a line repeated in an
overlapping statement is skipped. A recorded charge uses a reference tied to
its statement line, so it cannot be posted twice.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.banking import BankAccount, Reconciliation, StatementImport, StatementLine, StatementMatch
from app.models.books import Account, JournalEntry, JournalLine
from app.services.audit import record
from app.services.posting import Unbalanced, account_by_code, already_posted, post

router = APIRouter(prefix="/bank", tags=["books"])

can_reconcile = requires("bank.reconcile")
can_approve = requires("bank.approve")
can_see = requires("bank.reconcile", "bank.approve", "books.view")

# Accounts in the books that a bank or mobile money account can be tied to,
# and that a transfer can go to or come from.
MONEY_ACCOUNTS = ("1005", "1010", "1020", "1030", "1040", "1050")
MAX_FILE = 2 * 1024 * 1024


def _k(ngwee: int) -> str:
    sign = "-" if ngwee < 0 else ""
    return f"{sign}K{abs(ngwee) / 100:,.2f}"


# ---- accounts -------------------------------------------------------------------

class AccountIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    ledger_code: str
    institution: str = Field(default="", max_length=80)
    number_last4: str = Field(default="", max_length=4, pattern=r"^\d{0,4}$")
    is_active: bool = True


class AccountOut(BaseModel):
    id: str
    name: str
    ledger_code: str
    ledger_name: str
    institution: str
    number_last4: str
    is_active: bool
    unmatched_lines: int
    last_reconciled: date | None


def _account_out(db: Session, a: BankAccount) -> AccountOut:
    ledger = account_by_code(db, a.ledger_code)
    unmatched = db.scalar(select(func.count(StatementLine.id)).where(
        StatementLine.bank_account_id == a.id, StatementLine.status == "unmatched")) or 0
    last = db.scalar(select(func.max(Reconciliation.statement_date)).where(
        Reconciliation.bank_account_id == a.id, Reconciliation.status == "approved"))
    return AccountOut(id=a.id, name=a.name, ledger_code=a.ledger_code, ledger_name=ledger.name if ledger else "",
                      institution=a.institution, number_last4=a.number_last4, is_active=a.is_active,
                      unmatched_lines=unmatched, last_reconciled=last)


@router.get("/accounts", response_model=list[AccountOut])
def accounts(db: Session = Depends(get_db), user: User = Depends(can_see)):
    return [_account_out(db, a) for a in db.scalars(select(BankAccount).order_by(BankAccount.name)).all()]


@router.post("/accounts", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def add_account(body: AccountIn, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    if body.ledger_code not in MONEY_ACCOUNTS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tie it to the bank, safe or a mobile money account.")
    if db.scalar(select(BankAccount).where(BankAccount.ledger_code == body.ledger_code)):
        raise HTTPException(status.HTTP_409_CONFLICT, "That account in the books already has a bank account tied to it.")
    a = BankAccount(name=body.name.strip(), ledger_code=body.ledger_code, institution=body.institution.strip(),
                    number_last4=body.number_last4, is_active=body.is_active, created_by=user.name)
    db.add(a)
    record(db, user.name, "money", "Bank account added", f"{a.name} ({a.ledger_code})")
    db.commit()
    return _account_out(db, a)


def _account(db: Session, account_id: str) -> BankAccount:
    a = db.get(BankAccount, account_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bank account not found.")
    return a


# ---- statements ----------------------------------------------------------------

class LineIn(BaseModel):
    line_date: date
    description: str = Field(min_length=1, max_length=200)
    reference: str = Field(default="", max_length=80)
    amount_ngwee: int = Field(ge=-1_000_000_000, le=1_000_000_000)

    @field_validator("amount_ngwee")
    @classmethod
    def _not_nothing(cls, value: int) -> int:
        if value == 0:
            raise ValueError("A statement line has an amount.")
        return value
    balance_ngwee: int | None = None


class LineOut(BaseModel):
    id: str
    line_date: date
    description: str
    reference: str
    amount_ngwee: int
    balance_ngwee: int | None
    matched_ngwee: int
    status: str
    locked: bool
    entered_by_hand: bool


def _key(day: date, amount: int, reference: str, description: str, occurrence: int) -> str:
    raw = f"{day.isoformat()}|{amount}|{reference.strip().lower()}|{' '.join(description.lower().split())}|{occurrence}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _matched(db: Session, line_id: str) -> int:
    return db.scalar(select(func.coalesce(func.sum(StatementMatch.amount_ngwee), 0))
                     .where(StatementMatch.statement_line_id == line_id)) or 0


def _line_out(db: Session, line: StatementLine) -> LineOut:
    return LineOut(id=line.id, line_date=line.line_date, description=line.description, reference=line.reference,
                   amount_ngwee=line.amount_ngwee, balance_ngwee=line.balance_ngwee, matched_ngwee=_matched(db, line.id),
                   status=line.status, locked=line.locked, entered_by_hand=line.entered_by_hand)


DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%Y/%m/%d")


def _date(text: str) -> date:
    text = text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"date '{text}' is not in a format this import reads (2026-11-30 or 30/11/2026)")


def _ngwee(text: str) -> int | None:
    """'1,234.50', 'K1,234.50', '(12.00)', '12.00 DR' -> ngwee. Empty -> None."""
    t = text.strip().upper().replace("K", "").replace("ZMW", "").replace(",", "").replace(" ", "")
    if not t or t in ("-", "0.00-"):
        return None
    negative = t.startswith("(") and t.endswith(")") or t.endswith("DR") or t.startswith("-")
    t = re.sub(r"[()]|DR$|CR$|^-", "", t)
    if not re.fullmatch(r"\d+(\.\d{1,2})?", t):
        raise ValueError(f"amount '{text}' is not a number")
    whole, _, cents = t.partition(".")
    value = int(whole) * 100 + int((cents + "00")[:2])
    return -value if negative else value


HEADERS = {
    "date": ("date", "transaction date", "trans date", "value date", "posting date"),
    "description": ("description", "details", "narration", "narrative", "particulars", "transaction details"),
    "reference": ("reference", "ref", "ref no", "reference number", "cheque no", "transaction id"),
    "amount": ("amount", "transaction amount"),
    "debit": ("debit", "money out", "withdrawal", "withdrawals", "paid out", "dr"),
    "credit": ("credit", "money in", "deposit", "deposits", "paid in", "cr"),
    "balance": ("balance", "running balance", "closing balance"),
}


def _parse(content: bytes) -> list[dict]:
    """Reads a CSV statement. Columns are found by their heading; money out
    can be a negative amount or a separate debit column."""
    text = content.decode("utf-8-sig", errors="strict")
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    for start, row in enumerate(rows[:15]):
        names = [c.strip().lower() for c in row]
        found = {key: next((i for i, n in enumerate(names) if n in options), None) for key, options in HEADERS.items()}
        if found["date"] is not None and (found["amount"] is not None or found["debit"] is not None
                                          or found["credit"] is not None):
            break
    else:
        raise ValueError("no heading row with a date and an amount (or debit and credit) column was found")
    lines = []
    for number, row in enumerate(rows[start + 1:], start=start + 2):
        cell = lambda key: row[found[key]].strip() if found[key] is not None and found[key] < len(row) else ""  # noqa: E731
        if not cell("date"):
            continue
        try:
            if found["amount"] is not None:
                amount = _ngwee(cell("amount"))
            else:
                out, into = _ngwee(cell("debit")) or 0, _ngwee(cell("credit")) or 0
                amount = into - abs(out)
            if not amount:
                continue
            lines.append({"line_date": _date(cell("date")), "description": cell("description")[:200] or "(no description)",
                          "reference": cell("reference")[:80], "amount_ngwee": amount,
                          "balance_ngwee": _ngwee(cell("balance")) if found["balance"] is not None else None})
        except ValueError as problem:
            raise ValueError(f"row {number}: {problem}")
    return lines


def _add_lines(db: Session, account: BankAccount, lines: list[dict], import_id: str | None, by_hand: bool,
               who: str) -> tuple[int, int]:
    added = skipped = 0
    seen: dict[tuple, int] = {}
    for line in lines:
        ident = (line["line_date"], line["amount_ngwee"], line["reference"].strip().lower(),
                 " ".join(line["description"].lower().split()))
        occurrence = seen.get(ident, 0)
        seen[ident] = occurrence + 1
        key = _key(line["line_date"], line["amount_ngwee"], line["reference"], line["description"], occurrence)
        if db.scalar(select(StatementLine.id).where(StatementLine.bank_account_id == account.id,
                                                    StatementLine.line_key == key)):
            skipped += 1
            continue
        db.add(StatementLine(bank_account_id=account.id, import_id=import_id, line_key=key, entered_by_hand=by_hand,
                             created_by=who, **line))
        added += 1
    return added, skipped


@router.post("/accounts/{account_id}/import")
def import_statement(account_id: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                           user: User = Depends(can_reconcile)):
    account = _account(db, account_id)
    # A plain def, not async: FastAPI runs it on a worker thread, so the
    # database and disk work here never holds up the event loop.
    content = file.file.read()
    if len(content) > MAX_FILE:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Statements up to 2 MB.")
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Import the statement as a CSV file (most banks offer 'Export to CSV' or Excel; save Excel as CSV).")
    digest = hashlib.sha256(content).hexdigest()
    if db.scalar(select(StatementImport).where(StatementImport.bank_account_id == account.id,
                                               StatementImport.file_hash == digest)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This exact statement file has already been imported.")
    try:
        lines = _parse(content)
    except (ValueError, UnicodeDecodeError) as problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Could not read the statement: {problem}.")
    imp = StatementImport(bank_account_id=account.id, file_name=(file.filename or "statement.csv")[:160],
                          file_hash=digest, imported_by=user.name, created_by=user.name)
    db.add(imp)
    db.flush()
    imp.lines_added, imp.lines_skipped = _add_lines(db, account, lines, imp.id, False, user.name)
    record(db, user.name, "money", "Bank statement imported",
           f"{account.name}: {imp.file_name}, {imp.lines_added} lines added, {imp.lines_skipped} already there", imp.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This statement was imported at the same moment by someone else.")
    return {"import_id": imp.id, "added": imp.lines_added, "already_there": imp.lines_skipped}


@router.post("/accounts/{account_id}/lines", response_model=LineOut, status_code=status.HTTP_201_CREATED)
def add_line(account_id: str, body: LineIn, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    account = _account(db, account_id)
    added, _ = _add_lines(db, account, [body.model_dump()], None, True, user.name)
    if not added:
        raise HTTPException(status.HTTP_409_CONFLICT, "That exact line is already on this account.")
    db.flush()
    line = db.scalar(select(StatementLine).where(StatementLine.bank_account_id == account.id)
                     .order_by(StatementLine.created_at.desc()))
    record(db, user.name, "money", "Bank line entered by hand", f"{account.name}: {body.line_date} {_k(body.amount_ngwee)}", line.id)
    db.commit()
    return _line_out(db, line)


@router.get("/accounts/{account_id}/lines", response_model=list[LineOut])
def lines(account_id: str, status_: str | None = None, db: Session = Depends(get_db), user: User = Depends(can_see)):
    _account(db, account_id)
    stmt = select(StatementLine).where(StatementLine.bank_account_id == account_id)
    if status_:
        stmt = stmt.where(StatementLine.status == status_)
    return [_line_out(db, x) for x in db.scalars(stmt.order_by(StatementLine.line_date.desc()).limit(1000)).all()]


# ---- the books' side --------------------------------------------------------------

class LedgerLineOut(BaseModel):
    journal_line_id: str
    entry_number: str
    entry_date: date
    memo: str
    amount_ngwee: int       # money in positive, out negative
    matched_ngwee: int
    remaining_ngwee: int


def _ledger_lines(db: Session, account: BankAccount, upto: date | None = None,
                  only_open: bool = False) -> list[LedgerLineOut]:
    ledger = account_by_code(db, account.ledger_code)
    if not ledger:
        return []
    stmt = (select(JournalLine, JournalEntry).join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
            .where(JournalLine.account_id == ledger.id, JournalEntry.status == "posted"))
    if upto:
        stmt = stmt.where(JournalEntry.entry_date <= upto)
    matched = dict(db.execute(select(StatementMatch.journal_line_id, func.sum(StatementMatch.amount_ngwee))
                              .group_by(StatementMatch.journal_line_id)).all())
    out = []
    for jl, entry in db.execute(stmt.order_by(JournalEntry.entry_date.desc())).all():
        amount = jl.debit_ngwee - jl.credit_ngwee
        done = int(matched.get(jl.id, 0) or 0)
        if only_open and done == amount:
            continue
        out.append(LedgerLineOut(journal_line_id=jl.id, entry_number=entry.number, entry_date=entry.entry_date,
                                 memo=jl.memo or entry.memo, amount_ngwee=amount, matched_ngwee=done,
                                 remaining_ngwee=amount - done))
    return out


@router.get("/accounts/{account_id}/ledger", response_model=list[LedgerLineOut])
def ledger(account_id: str, unmatched_only: bool = True, db: Session = Depends(get_db), user: User = Depends(can_see)):
    return _ledger_lines(db, _account(db, account_id), only_open=unmatched_only)[:1000]


@router.get("/lines/{line_id}/suggestions", response_model=list[LedgerLineOut])
def suggestions(line_id: str, db: Session = Depends(get_db), user: User = Depends(can_see)):
    """Unmatched entries in the books with the same amount, nearest date first."""
    line = db.get(StatementLine, line_id)
    if not line:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Statement line not found.")
    remaining = line.amount_ngwee - _matched(db, line.id)
    candidates = [x for x in _ledger_lines(db, db.get(BankAccount, line.bank_account_id), only_open=True)
                  if (x.remaining_ngwee > 0) == (remaining > 0)]
    exact = [x for x in candidates if x.remaining_ngwee == remaining]
    exact.sort(key=lambda x: abs((x.entry_date - line.line_date).days))
    near = [x for x in candidates if x not in exact and abs((x.entry_date - line.line_date).days) <= 7]
    near.sort(key=lambda x: abs((x.entry_date - line.line_date).days))
    return (exact + near)[:15]


# ---- matching ------------------------------------------------------------------------

class MatchIn(BaseModel):
    journal_line_ids: list[str] = Field(min_length=1, max_length=50)


def _open_line(db: Session, line_id: str) -> StatementLine:
    line = db.scalar(select(StatementLine).where(StatementLine.id == line_id).with_for_update())
    if not line:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Statement line not found.")
    if line.locked:
        raise HTTPException(status.HTTP_409_CONFLICT, "That line is part of an approved reconciliation and cannot change.")
    return line


@router.post("/lines/{line_id}/match", response_model=LineOut)
def match(line_id: str, body: MatchIn, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    """Fills the statement line from the chosen journal lines, in order. The
    last one may be used only in part (a split). The total must come out
    exactly; nothing is ever matched beyond what an entry holds."""
    line = _open_line(db, line_id)
    account = db.get(BankAccount, line.bank_account_id)
    ledger = account_by_code(db, account.ledger_code)
    need = line.amount_ngwee - _matched(db, line.id)
    if need == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "That line is already fully matched.")
    plan = []
    for jl_id in dict.fromkeys(body.journal_line_ids):
        jl = db.scalar(select(JournalLine).where(JournalLine.id == jl_id).with_for_update())
        entry = db.get(JournalEntry, jl.entry_id) if jl else None
        if not jl or jl.account_id != ledger.id or not entry or entry.status != "posted":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose posted entries in this account only.")
        amount = jl.debit_ngwee - jl.credit_ngwee
        left = amount - (db.scalar(select(func.coalesce(func.sum(StatementMatch.amount_ngwee), 0))
                                   .where(StatementMatch.journal_line_id == jl.id)) or 0)
        if left == 0 or (left > 0) != (need > 0):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"{entry.number} is {'already matched' if left == 0 else 'money the other way'}.")
        take = min(abs(left), abs(need - sum(p[1] for p in plan)))
        if take:
            plan.append((jl.id, take if need > 0 else -take))
    total = sum(p[1] for p in plan)
    if total != need:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Those entries add up to {_k(total)}; the statement line needs {_k(need)}.")
    now = datetime.now(timezone.utc)
    for jl_id, amount in plan:
        db.add(StatementMatch(statement_line_id=line.id, journal_line_id=jl_id, amount_ngwee=amount,
                              matched_by=user.name, matched_at=now))
    line.status = "matched"
    record(db, user.name, "money", "Bank line matched",
           f"{account.name} {line.line_date} {_k(line.amount_ngwee)} to {len(plan)} entr{'y' if len(plan) == 1 else 'ies'}", line.id)
    db.commit()
    return _line_out(db, line)


@router.post("/lines/{line_id}/unmatch", response_model=LineOut)
def unmatch(line_id: str, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    line = _open_line(db, line_id)
    for m in db.scalars(select(StatementMatch).where(StatementMatch.statement_line_id == line.id)).all():
        db.delete(m)
    line.status = "unmatched"
    record(db, user.name, "money", "Bank line unmatched", f"{line.line_date} {_k(line.amount_ngwee)}", line.id)
    db.commit()
    return _line_out(db, line)


class RecordIn(BaseModel):
    kind: str  # charge | transfer | other
    account_code: str = ""
    memo: str = Field(default="", max_length=120)


@router.post("/lines/{line_id}/record", response_model=LineOut)
def record_from_line(line_id: str, body: RecordIn, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    """For what only the bank knew: a charge, a transfer between accounts, or
    another item. Writes its own journal entry dated on the statement line,
    and matches it. The statement line's reference makes it impossible to
    post twice."""
    line = _open_line(db, line_id)
    if line.status == "matched":
        raise HTTPException(status.HTTP_409_CONFLICT, "That line is already matched.")
    account = db.get(BankAccount, line.bank_account_id)
    if body.kind == "charge":
        counter = "6600"
        if line.amount_ngwee > 0:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A bank charge is money out.")
    elif body.kind == "transfer":
        counter = body.account_code
        if counter not in MONEY_ACCOUNTS or counter == account.ledger_code:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose the other bank, safe or mobile money account.")
    elif body.kind == "other":
        counter = body.account_code
        target = account_by_code(db, counter)
        if not target or target.type not in ("income", "expense") or counter in ("4000", "5000", "6000"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose an income or cost account.")
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose charge, transfer or other.")
    reference = f"BANK-{line.id[:12]}"
    if already_posted(db, "bank", reference):
        raise HTTPException(status.HTTP_409_CONFLICT, "This line has already been recorded in the books.")
    amount = abs(line.amount_ngwee)
    memo = (body.memo.strip() or line.description)[:120]
    lines_ = ([(account.ledger_code, amount, 0, memo), (counter, 0, amount, memo)] if line.amount_ngwee > 0
              else [(counter, amount, 0, memo), (account.ledger_code, 0, amount, memo)])
    try:
        entry = post(db, lines_, f"{account.name}: {memo}", source="bank", reference=reference, when=line.line_date,
                     who=user.name)
    except Unbalanced as problem:
        raise HTTPException(status.HTTP_409_CONFLICT, str(problem))
    ledger = account_by_code(db, account.ledger_code)
    db.flush()
    jl = db.scalar(select(JournalLine).where(JournalLine.entry_id == entry.id, JournalLine.account_id == ledger.id))
    db.add(StatementMatch(statement_line_id=line.id, journal_line_id=jl.id, amount_ngwee=line.amount_ngwee,
                          matched_by=user.name, matched_at=datetime.now(timezone.utc)))
    line.status = "matched"
    record(db, user.name, "money", "Bank line recorded", f"{account.name} {line.line_date} {_k(line.amount_ngwee)}: "
           f"{body.kind} ({entry.number})", line.id)
    db.commit()
    return _line_out(db, line)


# ---- reconciliation ---------------------------------------------------------------------

class PrepareIn(BaseModel):
    statement_date: date
    statement_balance_ngwee: int
    note: str = Field(default="", max_length=400)
    document_id: str | None = Field(default=None, max_length=32)


class ApproveIn(BaseModel):
    note: str = Field(default="", max_length=400)


class ReconOut(BaseModel):
    id: str
    bank_account_id: str
    statement_date: date
    statement_balance_ngwee: int
    ledger_balance_ngwee: int
    unmatched_statement_ngwee: int
    unmatched_ledger_ngwee: int
    difference_ngwee: int
    status: str
    note: str
    document_id: str | None
    prepared_by: str
    approved_by: str | None
    approved_at: datetime | None
    created_at: datetime
    can_approve: bool


def _recon_out(r: Reconciliation, viewer: User | None = None) -> ReconOut:
    allowed = bool(viewer and r.status == "prepared" and viewer.id != r.prepared_by_id
                   and "bank.approve" in viewer.role.permission_codes)
    return ReconOut(id=r.id, bank_account_id=r.bank_account_id, statement_date=r.statement_date,
                    statement_balance_ngwee=r.statement_balance_ngwee, ledger_balance_ngwee=r.ledger_balance_ngwee,
                    unmatched_statement_ngwee=r.unmatched_statement_ngwee, unmatched_ledger_ngwee=r.unmatched_ledger_ngwee,
                    difference_ngwee=r.difference_ngwee, status=r.status, note=r.note, document_id=r.document_id,
                    prepared_by=r.prepared_by, approved_by=r.approved_by, approved_at=r.approved_at,
                    created_at=r.created_at, can_approve=allowed)


def _figures(db: Session, account: BankAccount, day: date) -> dict:
    """The reconciliation at one date. A match only counts when both sides
    are on or before the date: a deposit in the books on Friday that reached
    the bank on Monday is, at Friday, still in the books and not yet on the
    statement."""
    ledger = account_by_code(db, account.ledger_code)
    books = db.execute(
        select(JournalLine.id, JournalLine.debit_ngwee - JournalLine.credit_ngwee)
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .where(JournalLine.account_id == (ledger.id if ledger else ""), JournalEntry.status == "posted",
               JournalEntry.entry_date <= day)
    ).all()
    statement = db.execute(select(StatementLine.id, StatementLine.amount_ngwee, StatementLine.status).where(
        StatementLine.bank_account_id == account.id, StatementLine.line_date <= day)).all()
    # Matches where both the statement line and the journal entry are dated
    # on or before the day.
    both = db.execute(
        select(StatementMatch.statement_line_id, StatementMatch.journal_line_id, StatementMatch.amount_ngwee)
        .join(StatementLine, StatementMatch.statement_line_id == StatementLine.id)
        .join(JournalLine, StatementMatch.journal_line_id == JournalLine.id)
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .where(StatementLine.bank_account_id == account.id, StatementLine.line_date <= day,
               JournalEntry.entry_date <= day)
    ).all()
    matched_statement = sum(m[2] for m in both)
    ledger_balance = sum(b[1] for b in books)
    return {
        "ledger": ledger_balance,
        "unmatched_ledger": ledger_balance - matched_statement,
        "unmatched_statement": sum(x[1] for x in statement) - matched_statement,
        "open_statement_lines": sum(1 for x in statement if x[2] == "unmatched"),
    }


@router.post("/accounts/{account_id}/reconciliations", response_model=ReconOut, status_code=status.HTTP_201_CREATED)
def prepare(account_id: str, body: PrepareIn, db: Session = Depends(get_db), user: User = Depends(can_reconcile)):
    account = _account(db, account_id)
    last = db.scalar(select(func.max(Reconciliation.statement_date)).where(
        Reconciliation.bank_account_id == account.id, Reconciliation.status == "approved"))
    if last and body.statement_date <= last:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This account is already reconciled up to {last}.")
    f = _figures(db, account, body.statement_date)
    expected = f["ledger"] - f["unmatched_ledger"] + f["unmatched_statement"]
    r = Reconciliation(bank_account_id=account.id, statement_date=body.statement_date,
                       statement_balance_ngwee=body.statement_balance_ngwee, ledger_balance_ngwee=f["ledger"],
                       unmatched_statement_ngwee=f["unmatched_statement"], unmatched_ledger_ngwee=f["unmatched_ledger"],
                       difference_ngwee=body.statement_balance_ngwee - expected, note=body.note.strip(),
                       document_id=body.document_id, prepared_by=user.name, prepared_by_id=user.id,
                       detail=json.dumps(f), created_by=user.name)
    db.add(r)
    record(db, user.name, "money", "Bank reconciliation prepared",
           f"{account.name} to {body.statement_date}: difference {_k(r.difference_ngwee)}")
    db.commit()
    return _recon_out(r, user)


@router.get("/accounts/{account_id}/reconciliations", response_model=list[ReconOut])
def history(account_id: str, db: Session = Depends(get_db), user: User = Depends(can_see)):
    _account(db, account_id)
    return [_recon_out(r, user) for r in db.scalars(select(Reconciliation).where(
        Reconciliation.bank_account_id == account_id).order_by(Reconciliation.statement_date.desc(),
                                                               Reconciliation.created_at.desc())).all()]


@router.post("/reconciliations/{recon_id}/approve", response_model=ReconOut)
def approve(recon_id: str, body: ApproveIn, db: Session = Depends(get_db), user: User = Depends(can_approve)):
    """Someone other than the preparer. A difference left over must be
    explained in a note, and only an owner can approve one; a clean result
    any approver can. Matched lines up to the date are then locked."""
    r = db.scalar(select(Reconciliation).where(Reconciliation.id == recon_id).with_for_update())
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reconciliation not found.")
    if r.status != "prepared":
        raise HTTPException(status.HTTP_409_CONFLICT, f"That reconciliation is {r.status}.")
    if r.prepared_by_id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Someone other than the person who prepared it approves it.")
    account = db.get(BankAccount, r.bank_account_id)
    # Things may have moved since it was prepared: work it out again.
    f = _figures(db, account, r.statement_date)
    expected = f["ledger"] - f["unmatched_ledger"] + f["unmatched_statement"]
    difference = r.statement_balance_ngwee - expected
    if difference != r.difference_ngwee:
        r.status = "outdated"
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Matches or entries changed after this was prepared. Prepare it again.")
    if difference and (user.role_id != "owner" or len((body.note or r.note).strip()) < 10):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"There is a difference of {_k(difference)}. Find it, or an owner approves with a note "
                            "explaining it.")
    r.status, r.approved_by, r.approved_at = "approved", user.name, datetime.now(timezone.utc)
    if body.note.strip():
        r.note = (r.note + " | Approver: " + body.note.strip()).strip(" |")[:400]
    for line in db.scalars(select(StatementLine).where(StatementLine.bank_account_id == account.id,
                                                       StatementLine.line_date <= r.statement_date,
                                                       StatementLine.status == "matched")).all():
        line.locked = True
    for other in db.scalars(select(Reconciliation).where(Reconciliation.bank_account_id == account.id,
                                                         Reconciliation.status == "prepared",
                                                         Reconciliation.id != r.id,
                                                         Reconciliation.statement_date <= r.statement_date)).all():
        other.status = "superseded"
    record(db, user.name, "money", "Bank reconciliation approved",
           f"{account.name} to {r.statement_date}: difference {_k(difference)}", r.id)
    db.commit()
    return _recon_out(r, user)
