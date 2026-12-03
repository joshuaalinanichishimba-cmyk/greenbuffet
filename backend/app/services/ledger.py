"""Totals from the ledger, read from the per-day summary (ledger_day_totals).

Every statement (trial balance, balance sheet, profit and loss, cash flow,
month totals) needs "the debits and credits of every account between two
dates". Reading that from the journal itself means adding up every line ever
posted, which takes longer each year. The summary holds one row per account
per day, kept exact by database triggers (see app/core/schema_update.py), so
the same question costs the same in year five as in month one.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.books import LedgerDayTotal


def account_sums(db: Session, upto: date | None = None, since: date | None = None,
                 accounts: list[str] | None = None) -> list[tuple[str, int, int]]:
    """(account id, debits, credits) of posted lines, for entries dated from
    `since` to `upto` (both included; either may be open)."""
    stmt = select(LedgerDayTotal.account_id, func.coalesce(func.sum(LedgerDayTotal.debit_ngwee), 0),
                  func.coalesce(func.sum(LedgerDayTotal.credit_ngwee), 0)).group_by(LedgerDayTotal.account_id)
    if upto:
        stmt = stmt.where(LedgerDayTotal.day <= upto)
    if since:
        stmt = stmt.where(LedgerDayTotal.day >= since)
    if accounts is not None:
        stmt = stmt.where(LedgerDayTotal.account_id.in_(accounts))
    return [(a, int(d), int(c)) for a, d, c in db.execute(stmt)]


def check_against_journal(db: Session) -> list[tuple[str, int, int, int, int]]:
    """Accounts where the summary and the journal disagree:
    (account id, summary debits, journal debits, summary credits, journal
    credits). Empty when they agree, which they always should. Reads the
    whole journal, so it is for the IT integrity check, not for screens."""
    from app.models.books import JournalEntry, JournalLine
    journal = {a: (int(d), int(c)) for a, d, c in db.execute(
        select(JournalLine.account_id, func.sum(JournalLine.debit_ngwee), func.sum(JournalLine.credit_ngwee))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id).where(JournalEntry.status == "posted")
        .group_by(JournalLine.account_id))}
    summary = {a: (d, c) for a, d, c in account_sums(db)}
    out = []
    for acc in set(journal) | set(summary):
        jd, jc = journal.get(acc, (0, 0))
        sd, sc = summary.get(acc, (0, 0))
        if (jd, jc) != (sd, sc):
            out.append((acc, sd, jd, sc, jc))
    return out
