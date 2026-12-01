"""Corrections to clocking, and overtime.

A correction never overwrites history silently: the attendance row keeps the
time first recorded (original_clock_in/out), and each correction keeps a
snapshot of what it changed, who asked, who approved and why.

Overtime is time worked beyond the rota, claimed with a reason and approved
by a manager who is not the person claiming. Approved overtime is paid in
the next payroll that has not been finalised; a payroll already approved is
never changed.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id

CORRECTION_KINDS = ("missing_in", "missing_out", "wrong_times", "wrong_shift")


class AttendanceCorrection(Base, TimestampMixin):
    __tablename__ = "attendance_corrections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    attendance_id: Mapped[str | None] = mapped_column(ForeignKey("attendance.id"), nullable=True)
    rota_shift_id: Mapped[str | None] = mapped_column(ForeignKey("rota_shifts.id"), nullable=True)
    proposed_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proposed_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proposed_starts: Mapped[str] = mapped_column(String(5), default="", nullable=False)
    proposed_ends: Mapped[str] = mapped_column(String(5), default="", nullable=False)
    # What the record said before, as JSON, so nothing is lost.
    original: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="waiting", nullable=False, index=True)
    requested_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(80), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    # Approved for a month whose payroll was already final: the record is
    # corrected, and any pay difference belongs to the next payroll.
    after_payroll: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class OvertimeRecord(Base, TimestampMixin):
    __tablename__ = "overtime_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    scheduled_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # The overtime claimed and, once approved, paid.
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Sunday: paid at the Sunday rate when the owners have set one.
    rest_day: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="waiting", nullable=False, index=True)
    requested_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(80), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    # The payroll it was paid in, and how much. Empty until then.
    payroll_run_id: Mapped[str | None] = mapped_column(ForeignKey("payroll_runs.id"), nullable=True, index=True)
    pay_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
