"""Background jobs kept in PostgreSQL (1.48.0).

Work the person on screen should not wait for (a customer's emailed
receipt, for a start) is written here in the same transaction as the
business record it belongs to, then done by a worker inside the server
process (services/jobs.py). Because the job is a row, it survives the
server restarting, a deploy, or the free hosting plan putting the server to
sleep: it is picked up again on the next start.

A job holds what it needs to run (``payload``, never a password, code or
token) and what happened (status, attempts, the last failure category).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id


class BackgroundJob(Base):
    __tablename__ = "background_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # The business record it is for (an order id), for history screens.
    ref: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    # Lower runs first: 10 sign-in and security, 20 customer receipts,
    # 50 ordinary, 90 maintenance.
    priority: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    # queued, processing, retrying, done, failed, cancelled
    status: Mapped[str] = mapped_column(String(12), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A second request for the same thing finds this job instead of making another.
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    payload: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # What the job produced, e.g. the email log entry id.
    result_ref: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    requested_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_background_jobs_due", "status", "priority", "run_after"),)
