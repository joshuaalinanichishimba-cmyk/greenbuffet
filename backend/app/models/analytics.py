"""What the analytics module keeps of its own.

Simple version: the analytics screens read the restaurant's existing records
and never change them. The only things kept here are the owners' targets and
budgets (with every change kept, so a past month is always judged against the
target it actually had), the alert rules and the alerts they raised, and each
person's own arrangement of their analytics screen.

Technical version: no business figure is stored here. AnalyticsTarget is
append-only: a change is a new row with an effective date that can never be
in the past, so an old period's target cannot be rewritten after the event.
AnalyticsAlert is unique per (rule, period key), which is what stops the same
alert being raised twice.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id


class AnalyticsTarget(Base, TimestampMixin):
    __tablename__ = "analytics_targets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    metric: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    # Money targets are whole ngwee, percentages tenths of a percent, times
    # whole minutes. A value of None ends a target from its effective date.
    value: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    set_by: Mapped[str] = mapped_column(String(80), nullable=False)
    set_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)


class AlertRule(Base):
    __tablename__ = "analytics_alert_rules"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    severity: Mapped[str] = mapped_column(String(10), default="warning", nullable=False)
    # Who is told: a permission code everyone holding it shares.
    recipients: Mapped[str] = mapped_column(String(40), default="analytics.view", nullable=False)
    frequency: Mapped[str] = mapped_column(String(10), default="daily", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AnalyticsAlert(Base, TimestampMixin):
    __tablename__ = "analytics_alerts"
    __table_args__ = (UniqueConstraint("rule_key", "period_key", name="analytics_alert_once"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    rule_key: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    period_key: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    figures: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    link: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    # open | acknowledged | resolved
    status: Mapped[str] = mapped_column(String(14), default="open", nullable=False, index=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str] = mapped_column(String(400), default="", nullable=False)


class AnalyticsLayout(Base):
    """One person's arrangement of their analytics screen. Only how things
    are shown: what a person may see is decided by their permissions alone,
    on the server, every time."""

    __tablename__ = "analytics_layouts"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    layout: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
