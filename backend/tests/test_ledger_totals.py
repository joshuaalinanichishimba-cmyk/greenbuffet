"""The ledger summary (ledger_day_totals) stays equal to the journal, however
the journal changes: postings, drafts, approval, re-dating, edited and
deleted draft lines, reversals and deleted entries. In-process, against the
isolated test database; every entry made here is reversed or a draft that is
deleted, so the test books stay balanced.

    python -m pytest tests/test_ledger_totals.py
"""
from datetime import date, timedelta

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.books import JournalEntry, JournalLine, LedgerDayTotal
from app.services.ledger import account_sums, check_against_journal
from app.services.posting import account_by_code, post

CASH, SALES = "1000", "4000"


def _day(db, code, day):
    acc = account_by_code(db, code)
    row = db.get(LedgerDayTotal, (acc.id, day))
    return (row.debit_ngwee, row.credit_ngwee) if row else (0, 0)


def test_summary_follows_every_change_to_the_journal():
    with SessionLocal() as db:
        assert check_against_journal(db) == []
        day = date.today() - timedelta(days=3)
        before = _day(db, CASH, day)

        # A posted entry adds its lines to its day.
        e = post(db, [(CASH, 1234, 0, ""), (SALES, 0, 1234, "")], "ledger test", when=day, who="test")
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1234, before[1])

        # A draft adds nothing until it is posted; then all of it counts.
        d = post(db, [(CASH, 500, 0, ""), (SALES, 0, 500, "")], "ledger draft", when=day, who="test", status="draft")
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1234, before[1])
        # Editing a draft's line changes nothing in the summary either.
        line = next(x for x in d.lines if x.debit_ngwee)
        line.debit_ngwee = 600
        next(x for x in d.lines if x.credit_ngwee).credit_ngwee = 600
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1234, before[1])
        d.status = "posted"
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1834, before[1])

        # Re-dating a posted entry moves its share to the new day.
        other = day - timedelta(days=1)
        other_before = _day(db, CASH, other)
        d.entry_date = other
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1234, before[1])
        assert _day(db, CASH, other) == (other_before[0] + 600, other_before[1])

        # Editing a posted line (the application never does; a script might).
        db.execute(JournalLine.__table__.update().where(JournalLine.entry_id == d.id, JournalLine.debit_ngwee == 600)
                   .values(debit_ngwee=700))
        db.execute(JournalLine.__table__.update().where(JournalLine.entry_id == d.id, JournalLine.credit_ngwee == 600)
                   .values(credit_ngwee=700))
        db.flush()
        assert _day(db, CASH, other) == (other_before[0] + 700, other_before[1])
        assert check_against_journal(db) == []

        # Un-posting and deleting an entry takes its share off.
        db.delete(d)
        db.flush()
        assert _day(db, CASH, other) == other_before

        # A reversal is a new posted entry with the sides swapped.
        post(db, [(CASH, 0, 1234, ""), (SALES, 1234, 0, "")], "ledger test reversal", when=day, who="test")
        db.flush()
        assert _day(db, CASH, day) == (before[0] + 1234, before[1] + 1234)
        assert check_against_journal(db) == []
        db.rollback()  # leaves the shared test books as they were
        assert check_against_journal(db) == []


def test_statements_read_the_same_numbers_as_the_journal():
    """account_sums (the summary) against a direct sum over the journal, for
    open, closed and partial date ranges."""
    from sqlalchemy import func
    with SessionLocal() as db:
        for since, upto in ((None, None), (date.today() - timedelta(days=30), None),
                            (None, date.today() - timedelta(days=7)),
                            (date.today() - timedelta(days=60), date.today() - timedelta(days=2))):
            stmt = select(JournalLine.account_id, func.sum(JournalLine.debit_ngwee), func.sum(JournalLine.credit_ngwee)) \
                .join(JournalEntry, JournalEntry.id == JournalLine.entry_id).where(JournalEntry.status == "posted") \
                .group_by(JournalLine.account_id)
            if since:
                stmt = stmt.where(JournalEntry.entry_date >= since)
            if upto:
                stmt = stmt.where(JournalEntry.entry_date <= upto)
            journal = {a: (int(d), int(c)) for a, d, c in db.execute(stmt)}
            summary = {a: (d, c) for a, d, c in account_sums(db, upto=upto, since=since) if d or c}
            assert summary == {a: v for a, v in journal.items() if v != (0, 0)}, (since, upto)
