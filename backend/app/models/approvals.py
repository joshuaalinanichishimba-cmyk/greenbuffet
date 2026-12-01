"""Requests that need both owners.

The Green Buffet has two owners with equal authority. A few actions are
serious enough that one owner alone should not be able to do them: reopening
a closed month, changing who can manage roles or money, changing the till
and spending limits, resetting the other owner's two-step sign-in, and (when
switched on in Settings) large refunds, large journals and payroll approval.

Such an action is saved as a request instead of being done. It runs only
when the required owners have approved it: the other owner when an owner
asked, both owners when anyone else asked. Nobody approves their own
request, nobody approves twice, an expired or cancelled request can never
run, and what the request will do cannot be edited after it is made.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id

REQUEST_STATES = ("waiting", "done", "rejected", "cancelled", "expired", "failed")


class OwnerRequest(Base):
    __tablename__ = "owner_requests"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # What will run, from a fixed list (services/dual.py ACTIONS).
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    # What it acts on (a month, a role, an order), so one thing has one
    # request waiting at a time.
    target: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    summary: Mapped[str] = mapped_column(String(300), nullable=False)
    # Exactly what will be done, fixed when the request is made (JSON).
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    requested_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(80), nullable=False)
    approvals_needed: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="waiting", nullable=False, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result: Mapped[str] = mapped_column(String(400), default="", nullable=False)


class OwnerApproval(Base):
    """One owner's yes to one request. The pair is unique, so the same owner
    cannot count twice."""

    __tablename__ = "owner_approvals"
    __table_args__ = (UniqueConstraint("request_id", "owner_id", name="owner_approves_once"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    request_id: Mapped[str] = mapped_column(ForeignKey("owner_requests.id"), nullable=False, index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    owner_name: Mapped[str] = mapped_column(String(80), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
