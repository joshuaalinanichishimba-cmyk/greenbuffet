"""Reporting periods, in the restaurant's own time.

Simple version: "this month" means the month on the calendar in Kitwe, from
midnight on the 1st to midnight after the last day, whatever the server's own
clock says. Every period has a comparison period of the same kind: this month
against last month, this week against last week, a custom range against the
same number of days just before it, this year against last year.

Technical version: a Period is a pair of local dates, both included. `bounds`
turns it into the UTC instants [start, end) used against timestamp columns.
Date columns (journal entry dates, expense dates) are compared with the local
dates directly. Lusaka has no daylight saving, so a fixed +02:00 offset is
exact.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

LUSAKA = timezone(timedelta(hours=2))
TZ_NAME = "Africa/Lusaka"

PRESETS = {
    "today": "Today", "yesterday": "Yesterday", "this_week": "This week", "last_week": "Last week",
    "this_month": "This month", "last_month": "Last month", "this_quarter": "This quarter",
    "this_year": "This year", "last_year": "Previous year", "custom": "Custom range",
}
COMPARISONS = {"previous": "Previous period", "last_year": "Same period last year", "none": "No comparison"}
MAX_DAYS = 800


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # included
    label: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def bounds(self) -> tuple[datetime, datetime]:
        return (datetime(self.start.year, self.start.month, self.start.day, tzinfo=LUSAKA),
                datetime(self.end.year, self.end.month, self.end.day, tzinfo=LUSAKA) + timedelta(days=1))

    def as_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "label": self.label, "days": self.days}


def today() -> date:
    return datetime.now(LUSAKA).date()


def _month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def _month_end(d: date) -> date:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def _shift_year(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


class PeriodError(ValueError):
    pass


def resolve(preset: str = "this_month", start: date | None = None, end: date | None = None,
            on: date | None = None) -> Period:
    """The period a filter names. Periods that include today stop at today:
    "this month" on the 10th is the 1st to the 10th, not the whole month."""
    t = on or today()
    if preset == "today":
        return Period(t, t, "Today")
    if preset == "yesterday":
        y = t - timedelta(days=1)
        return Period(y, y, "Yesterday")
    if preset == "this_week":  # Monday to today
        return Period(t - timedelta(days=t.weekday()), t, "This week")
    if preset == "last_week":
        s = t - timedelta(days=t.weekday() + 7)
        return Period(s, s + timedelta(days=6), "Last week")
    if preset == "this_month":
        return Period(_month_start(t), t, "This month")
    if preset == "last_month":
        e = _month_start(t) - timedelta(days=1)
        return Period(_month_start(e), e, "Last month")
    if preset == "this_quarter":
        q = (t.month - 1) // 3 * 3 + 1
        return Period(date(t.year, q, 1), t, "This quarter")
    if preset == "this_year":
        return Period(date(t.year, 1, 1), t, "This year")
    if preset == "last_year":
        return Period(date(t.year - 1, 1, 1), date(t.year - 1, 12, 31), "Previous year")
    if preset == "custom":
        if not start or not end:
            raise PeriodError("A custom range needs a start and an end date.")
        if end < start:
            raise PeriodError("The end date is before the start date.")
        if (end - start).days + 1 > MAX_DAYS:
            raise PeriodError(f"A range can be at most {MAX_DAYS} days.")
        return Period(start, end, f"{start:%d %b %Y} to {end:%d %b %Y}")
    raise PeriodError(f"Unknown period '{preset}'.")


def comparison(period: Period, preset: str, how: str = "previous") -> Period | None:
    """The period to compare with. Month and year presets compare like with
    like on the calendar: the 1st to the 10th of this month against the 1st
    to the 10th of last month, not the last ten days of last month."""
    if how == "none":
        return None
    if how == "last_year":
        return Period(_shift_year(period.start, -1), _shift_year(period.end, -1), "Same period last year")
    if preset in ("this_month", "last_month"):
        prev_start = _month_start(period.start - timedelta(days=1))
        prev_end = min(prev_start + timedelta(days=period.days - 1), _month_end(prev_start))
        return Period(prev_start, prev_end, "Same days last month" if preset == "this_month" else "The month before")
    if preset in ("this_year", "last_year"):
        return Period(_shift_year(period.start, -1), _shift_year(period.end, -1), "Same days last year")
    if preset == "this_quarter":
        s = date(period.start.year - (period.start.month == 1), (period.start.month - 4) % 12 + 1, 1)
        return Period(s, s + timedelta(days=period.days - 1), "Same days last quarter")
    length = timedelta(days=period.days)
    return Period(period.start - length, period.end - length, "Previous period")


def each_day(period: Period) -> list[date]:
    return [period.start + timedelta(days=i) for i in range(period.days)]
