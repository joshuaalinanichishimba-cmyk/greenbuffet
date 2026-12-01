"""Targets and budgets, and how the business is doing against them.

Simple version: the owners set targets (sales a month, food cost, a spending
budget ...). A change takes effect from today or a later date, never from a
past date, and the old value is kept. So last March is always judged against
the target March actually had, and nobody can make a bad month look good by
lowering its target afterwards.

Technical version: AnalyticsTarget rows are append-only. For money targets
set per month or per day, the target for any period is built day by day from
the row in force on each day (a monthly target spread evenly over that
month's days), so a period that straddles a change is judged fairly. Rate
targets (margins, food cost) use the row in force on the period's last day.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.access import User
from app.models.analytics import AnalyticsTarget
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx
from app.services.analytics.periods import Period, each_day, today

# key: (label, unit, basis, direction)
#   basis: month | day | rate | minutes ; direction: at_least | at_most
TARGETS = {
    "revenue_month": ("Net sales a month", "ngwee", "month", "at_least"),
    "net_sales_day": ("Net sales a day", "ngwee", "day", "at_least"),
    "profit_month": ("Net profit a month", "ngwee", "month", "at_least"),
    "gross_margin": ("Gross margin", "percent", "rate", "at_least"),
    "food_cost": ("Food cost", "percent", "rate", "at_most"),
    "labour_cost": ("Labour cost", "percent", "rate", "at_most"),
    "expense_budget": ("Operating expenses a month (budget)", "ngwee", "month", "at_most"),
    "payroll_budget": ("Payroll a month (budget)", "ngwee", "month", "at_most"),
    "waste_month": ("Wasted stock a month", "ngwee", "month", "at_most"),
    "average_order": ("Average order value", "ngwee", "rate", "at_least"),
    "prep_minutes": ("Average kitchen ticket time", "minutes", "rate", "at_most"),
}
FINANCE_TARGETS = {"profit_month", "gross_margin", "food_cost", "labour_cost", "expense_budget", "payroll_budget",
                   "waste_month"}


def _rows(db: Session, metric: str) -> list[AnalyticsTarget]:
    return db.scalars(select(AnalyticsTarget).where(AnalyticsTarget.metric == metric)
                      .order_by(AnalyticsTarget.effective_from, AnalyticsTarget.created_at)).all()


def in_force(rows: list[AnalyticsTarget], day: date) -> AnalyticsTarget | None:
    current = None
    for r in rows:
        if r.effective_from <= day:
            current = r
    return current if current and current.value is not None else None


def target_for(db: Session, metric: str, period: Period) -> int | None:
    rows = _rows(db, metric)
    if not rows:
        return None
    basis = TARGETS[metric][2]
    if basis in ("rate", "minutes"):
        r = in_force(rows, period.end)
        return r.value if r else None
    total, any_day = Decimal(0), False
    for d in each_day(period):
        r = in_force(rows, d)
        if not r:
            continue
        any_day = True
        total += Decimal(r.value) / (calendar.monthrange(d.year, d.month)[1] if basis == "month" else 1)
    return int(total.quantize(Decimal(1), rounding=ROUND_HALF_UP)) if any_day else None


def actual_for(ctx: Ctx, metric: str, period: Period):
    db = ctx.db
    if metric in ("revenue_month", "net_sales_day"):
        return F.till(db, period)["net_sales"]
    if metric == "average_order":
        t = F.till(db, period)
        return int((Decimal(t["after_discount"]) / t["orders"]).quantize(Decimal(1), rounding=ROUND_HALF_UP)) \
            if t["orders"] else None
    if metric == "prep_minutes":
        from app.services.analytics.sections_b import kitchen
        from app.services.analytics.context import Ctx as C
        k = kitchen(C(db, period, None, ctx.user, ctx.codes))
        return k["kpis"][0]["value"]
    b = F.books(db, period)

    def tenths(part, whole):
        if not whole:
            return None
        return int((Decimal(part) * 1000 / Decimal(whole)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return {"profit_month": b["net_profit"], "expense_budget": b["operating_expenses"], "payroll_budget": b["payroll"],
            "waste_month": b["waste"], "gross_margin": tenths(b["gross_profit"], b["revenue"]),
            "food_cost": tenths(b["cogs"], b["revenue"]), "labour_cost": tenths(b["payroll"], b["revenue"])}[metric]


def _score(metric: str, target, actual) -> dict:
    label, unit, basis, direction = TARGETS[metric]
    if target is None or actual is None:
        return {"achieved": None, "remaining": None, "variance": None, "on_track": None}
    variance = actual - target
    achieved = float((Decimal(actual) / Decimal(target) * 100).quantize(Decimal("0.1"))) if target else None
    on_track = actual >= target if direction == "at_least" else actual <= target
    remaining = max(target - actual, 0) if direction == "at_least" else max(actual - target, 0)
    return {"achieved": achieved, "remaining": remaining, "variance": variance, "on_track": on_track}


def allowed(ctx: Ctx, metric: str) -> bool:
    if metric in FINANCE_TARGETS and not ctx.can("analytics.finance"):
        return False
    if metric in ("labour_cost", "payroll_budget") and not ctx.can("analytics.people"):
        return False
    return True


def progress(ctx: Ctx, only: tuple[str, ...] | None = None, period: Period | None = None) -> list[dict]:
    p = period or ctx.period
    out = []
    for metric, (label, unit, basis, direction) in TARGETS.items():
        if (only and metric not in only) or not allowed(ctx, metric):
            continue
        target = target_for(ctx.db, metric, p)
        if target is None:
            continue
        actual = actual_for(ctx, metric, p)
        out.append({"metric": metric, "label": label, "unit": "tenths_percent" if unit == "percent" else unit,
                    "direction": direction, "target": target, "actual": actual, **_score(metric, target, actual)})
    return out


def history(ctx: Ctx, months: int = 6) -> list[dict]:
    """Each of the last few whole months against the target it had then."""
    out = []
    d = today().replace(day=1)
    for _ in range(months):
        end = d - timedelta(days=1)
        d = end.replace(day=1)
        span = Period(d, end, d.strftime("%b %Y"))
        for row in progress(ctx, period=span):
            out.append({"month": span.label, **row})
    return out


def section(ctx: Ctx) -> dict:
    db = ctx.db
    changes = []
    for metric in TARGETS:
        if not allowed(ctx, metric):
            continue
        for r in _rows(db, metric):
            changes.append({"metric": metric, "label": TARGETS[metric][0], "value": r.value,
                            "effective_from": r.effective_from.isoformat(), "reason": r.reason, "set_by": r.set_by,
                            "set_at": r.created_at.isoformat()})
    changes.sort(key=lambda c: c["set_at"], reverse=True)
    if not any(True for _ in changes):
        ctx.warn("No targets are set yet. Owners can set them here; until then nothing is compared with a target.",
                 "info")
    catalogue = [{"metric": k, "label": v[0], "unit": v[1], "basis": v[2], "direction": v[3]}
                 for k, v in TARGETS.items() if allowed(ctx, k)]
    return ctx.out("targets", progress=progress(ctx), history=history(ctx), changes=changes, catalogue=catalogue,
                   can_set=ctx.can("analytics.targets"))


def set_target(db: Session, user: User, metric: str, value: int | None, effective_from: date, reason: str) -> AnalyticsTarget:
    if metric not in TARGETS:
        raise HTTPException(422, "Unknown target.")
    if effective_from < today():
        raise HTTPException(422, "A target can start today or later, never in the past: past periods keep the "
                                 "target they had.")
    if value is not None and value < 0:
        raise HTTPException(422, "A target cannot be negative.")
    if TARGETS[metric][1] == "percent" and value is not None and value > 1000:
        raise HTTPException(422, "A percentage target is in tenths of a percent, at most 1000 (100%).")
    if len(reason.strip()) < 5:
        raise HTTPException(422, "Say why the target is set or changed.")
    row = AnalyticsTarget(metric=metric, value=value, effective_from=effective_from, reason=reason.strip()[:300],
                          set_by=user.name, set_by_id=user.id, created_by=user.name)
    db.add(row)
    from app.services.audit import record
    record(db, user.name, "settings", "Analytics target set",
           f"{TARGETS[metric][0]}: {value if value is not None else 'none'} from {effective_from}", metric,
           after={"value": value, "effective_from": effective_from.isoformat()})
    return row
