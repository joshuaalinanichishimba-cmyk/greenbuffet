"""Running the restaurant day to day: spending, month end, food safety,
equipment and the staff rota.

Money here is whole ngwee and temperatures are tenths of a degree, like
everything else, so nothing is ever rounded twice.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id


# ---- spending -------------------------------------------------------------

EXPENSE_STATUSES = ("waiting", "posted", "rejected", "voided")


class Expense(Base, TimestampMixin):
    """Money the business spent that is not stock or pay: rent, gas,
    repairs, cleaning. Recorded by whoever paid; over the limit set in
    Settings, a second person approves it before it reaches the books."""

    __tablename__ = "expenses"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # The expense account it is charged to, such as 6100 Rent.
    account_code: Mapped[str] = mapped_column(String(8), nullable=False)
    # Where the money came from: the safe, the bank or a mobile money line.
    paid_from: Mapped[str] = mapped_column(String(8), nullable=False)
    payee: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    # The number on the supplier's receipt or invoice.
    reference: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    # A photo of the receipt, kept with the stored files.
    receipt_file_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="waiting", nullable=False, index=True)
    recorded_by: Mapped[str] = mapped_column(String(80), nullable=False)
    recorded_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    journal_number: Mapped[str | None] = mapped_column(String(24), nullable=True)
    voided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)


# ---- month end ------------------------------------------------------------

class AccountingPeriod(Base, TimestampMixin):
    """A month that has been closed. Nothing can be posted into it until an
    owner reopens it with a reason. A month with no row is open."""

    __tablename__ = "accounting_periods"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    month: Mapped[str] = mapped_column(String(7), unique=True, nullable=False)  # "2026-11"
    is_closed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    closed_by: Mapped[str] = mapped_column(String(80), nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The figures at the moment it was closed, so a later change shows.
    summary: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reopened_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reopen_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)


# ---- checklists -------------------------------------------------------------

CHECKLIST_TIMES = ("opening", "during", "closing", "cleaning", "weekly")


class ChecklistTemplate(Base, TimestampMixin):
    __tablename__ = "checklist_templates"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    timing: Mapped[str] = mapped_column(String(12), default="opening", nullable=False)
    # One line per item, in order.
    items: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ChecklistRun(Base, TimestampMixin):
    """One checklist done on one day: which items were ticked, by whom."""

    __tablename__ = "checklist_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    template_id: Mapped[str] = mapped_column(ForeignKey("checklist_templates.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # JSON: [{"item": "...", "done": true, "note": ""}]
    results: Mapped[str] = mapped_column(Text, nullable=False)
    all_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    done_by: Mapped[str] = mapped_column(String(80), nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)


# ---- equipment and temperatures --------------------------------------------

EQUIPMENT_KINDS = ("fridge", "freezer", "hot_holding", "oven", "blender", "other")
EQUIPMENT_STATES = ("working", "fault", "out_of_service")


class Equipment(Base, TimestampMixin):
    __tablename__ = "equipment"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="other", nullable=False)
    location: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    serial: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    # The safe range, in tenths of a degree, for anything that holds food.
    temp_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temp_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    service_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="working", nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class TemperatureReading(Base, TimestampMixin):
    __tablename__ = "temperature_readings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id"), nullable=False, index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    tenths: Mapped[int] = mapped_column(Integer, nullable=False)
    in_range: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Out of range, the person says what they did: moved the food, called
    # for repair, threw it away.
    action: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(80), nullable=False)


class EquipmentFault(Base, TimestampMixin):
    __tablename__ = "equipment_faults"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id"), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    reported_by: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="open", nullable=False, index=True)
    fixed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    fixed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fix_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)


# ---- use-by labels ----------------------------------------------------------

class UseByLabel(Base, TimestampMixin):
    """Food prepared ahead (cut fruit, cooked rice, sauces) with the time it
    must be used by. The list shows what runs out first."""

    __tablename__ = "use_by_labels"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    item: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    use_by: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    made_by: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="in_use", nullable=False, index=True)
    closed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_note: Mapped[str] = mapped_column(String(160), default="", nullable=False)


# ---- the rota ---------------------------------------------------------------

class RotaShift(Base, TimestampMixin):
    """Who is meant to work when. Compared with clocking to show who was
    late or did not come."""

    __tablename__ = "rota_shifts"
    __table_args__ = (UniqueConstraint("employee_id", "day", "starts", name="rota_once_per_start"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    starts: Mapped[str] = mapped_column(String(5), nullable=False)  # "07:30"
    ends: Mapped[str] = mapped_column(String(5), nullable=False)
    station: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(160), default="", nullable=False)
