"""Bank reconciliation.

Simple version: the bank sends a statement; the books have their own record
of the same account. Reconciling is ticking each statement line against the
entry in the books that it is, recording what only the bank knew (charges,
interest, transfers), and confirming that what is left over explains the
difference exactly. A second person approves the result, and after that the
matched lines up to that date are locked.

Nothing here changes a sale or a payment. A match only points a statement
line at journal lines; a bank charge is a new journal entry of its own.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id


class BankAccount(Base, TimestampMixin):
    """A real account at a bank or a mobile money provider, tied to its
    account in the books (1010 Bank, 1020 Airtel ...)."""

    __tablename__ = "bank_accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    ledger_code: Mapped[str] = mapped_column(String(8), nullable=False, unique=True)
    institution: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    # Only the last four digits are ever kept.
    number_last4: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class StatementImport(Base, TimestampMixin):
    """One statement file. The file's fingerprint is unique per account, so
    the same file cannot be imported twice."""

    __tablename__ = "statement_imports"
    __table_args__ = (UniqueConstraint("bank_account_id", "file_hash", name="statement_imported_once"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    bank_account_id: Mapped[str] = mapped_column(ForeignKey("bank_accounts.id"), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(160), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lines_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lines_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    imported_by: Mapped[str] = mapped_column(String(80), nullable=False)


class StatementLine(Base, TimestampMixin):
    """One line of a bank statement. Money in is positive, money out
    negative, in whole ngwee. line_key is unique per account, so a line
    that appears in two overlapping statements is only kept once."""

    __tablename__ = "statement_lines"
    __table_args__ = (UniqueConstraint("bank_account_id", "line_key", name="statement_line_once"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    bank_account_id: Mapped[str] = mapped_column(ForeignKey("bank_accounts.id"), nullable=False, index=True)
    import_id: Mapped[str | None] = mapped_column(ForeignKey("statement_imports.id"), nullable=True)
    line_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    reference: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    line_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # unmatched | matched. Locked once an approved reconciliation covers it.
    status: Mapped[str] = mapped_column(String(12), default="unmatched", nullable=False, index=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    entered_by_hand: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class StatementMatch(Base):
    """One statement line matched to one journal line, for an amount. A line
    may match several journal lines (a deposit of three days' takings), and
    a journal line may be split across statement lines (a part payment)."""

    __tablename__ = "statement_matches"
    __table_args__ = (UniqueConstraint("statement_line_id", "journal_line_id", name="match_once"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    statement_line_id: Mapped[str] = mapped_column(ForeignKey("statement_lines.id"), nullable=False, index=True)
    journal_line_id: Mapped[str] = mapped_column(ForeignKey("journal_lines.id"), nullable=False, index=True)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    matched_by: Mapped[str] = mapped_column(String(80), nullable=False)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Reconciliation(Base, TimestampMixin):
    """The result for one account at one statement date."""

    __tablename__ = "bank_reconciliations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    bank_account_id: Mapped[str] = mapped_column(ForeignKey("bank_accounts.id"), nullable=False, index=True)
    statement_date: Mapped[date] = mapped_column(Date, nullable=False)
    statement_balance_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    ledger_balance_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    # On the statement, not yet in the books (charges not recorded, say).
    unmatched_statement_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    # In the books, not yet on the statement (a deposit still clearing).
    unmatched_ledger_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    difference_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="prepared", nullable=False)
    note: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prepared_by: Mapped[str] = mapped_column(String(80), nullable=False)
    prepared_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The figures behind the result, as they were (JSON).
    detail: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
