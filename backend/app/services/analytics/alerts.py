"""Analytics alerts: checks that raise a notice once, not every hour.

Simple version: some things should reach the right people without anyone
opening the analytics screen: sales falling behind target, refunds or
discounts running high, cash short in a till, postings missing from the
books, supplier invoices overdue. Each rule can be switched off, given its
own threshold, severity and audience. An alert is raised once for its day,
week or month; it stays until someone acknowledges it and, when dealt with,
resolves it with a note.

Technical version: `check(db)` runs every enabled rule for the current day
in Lusaka. A rule returns (period_key, title, detail, figures, link) or None.
AnalyticsAlert has a unique constraint on (rule_key, period_key), so a second
check in the same period finds the alert already there and sends nothing.
Checks run when someone presses Check now, and at most once every 30 minutes
when the analytics screens are opened; there is no background scheduler in
this system yet.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.access import Setting, User
from app.models.analytics import AlertRule, AnalyticsAlert
from app.services.accounts import notify, people_who_can
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx
from app.services.analytics.periods import Period, today

# key: (label, default threshold, threshold meaning, severity, recipients, frequency, enabled)
RULES = {
    "sales_below_target": ("Sales behind the monthly target", 90, "% of the target for the month so far",
                           "warning", "analytics.view", "daily", True),
    "margin_down": ("Gross margin falling", 3, "points below last month", "warning", "analytics.finance", "daily", True),
    "food_cost_over": ("Food cost over its target", None, "uses the food cost target", "warning", "analytics.finance",
                       "daily", True),
    "payroll_over": ("Payroll over its budget", None, "uses the payroll budget", "warning", "analytics.people",
                     "monthly", True),
    "refunds_high": ("Refunds high", 3, "% of gross sales this week", "warning", "analytics.view", "weekly", True),
    "discounts_high": ("Discounts high", 8, "% of gross sales this week", "warning", "analytics.view", "weekly", True),
    "waste_high": ("Waste over its target", None, "uses the waste target", "warning", "analytics.view", "daily", True),
    "cash_short": ("A till counted short", 5000, "ngwee short in one count", "warning", "cash.approve", "daily", True),
    "stock_missing": ("Stock found missing in counts", 50000, "ngwee this week", "warning", "inventory.adjust",
                      "weekly", True),
    "supplier_price_up": ("Supplier prices rising", 10, "% rise in an ingredient's price this month", "info",
                          "purchases.manage", "monthly", True),
    "accounting_tasks": ("Postings missing from the books", 0, "open tasks above this", "critical",
                         "journal.approve", "daily", True),
    "supplier_overdue": ("Supplier invoices overdue", 0, "overdue invoices above this", "warning",
                         "analytics.finance", "weekly", True),
    "bank_difference": ("Bank reconciliation difference", 0, "ngwee of unexplained difference", "warning",
                        "bank.approve", "weekly", True),
}


def rules(db: Session) -> list[dict]:
    stored = {r.key: r for r in db.scalars(select(AlertRule)).all()}
    out = []
    for key, (label, threshold, meaning, severity, recipients, frequency, enabled) in RULES.items():
        r = stored.get(key)
        out.append({"key": key, "label": label, "meaning": meaning,
                    "threshold": r.threshold if r else threshold, "default_threshold": threshold,
                    "severity": r.severity if r else severity, "recipients": r.recipients if r else recipients,
                    "frequency": r.frequency if r else frequency, "enabled": r.enabled if r else enabled,
                    "updated_by": r.updated_by if r else ""})
    return out


def _key(frequency: str) -> str:
    t = today()
    if frequency == "weekly":
        y, w, _ = t.isocalendar()
        return f"{y}-W{w:02d}"
    if frequency == "monthly":
        return t.strftime("%Y-%m")
    return t.isoformat()


def _period(frequency: str) -> Period:
    t = today()
    if frequency == "weekly":
        return Period(t - timedelta(days=t.weekday()), t, "This week")
    return Period(t.replace(day=1), t, "This month")


def _evaluate(db: Session, rule: dict, owner: User) -> tuple[str, str, dict, str] | None:
    key, th = rule["key"], rule["threshold"]
    p = _period(rule["frequency"]) if rule["frequency"] != "daily" else Period(today().replace(day=1), today(), "This month")
    ctx = Ctx(db, p, None, owner, set(owner.role.permission_codes))
    from app.services.analytics.targets import progress
    if key in ("sales_below_target", "food_cost_over", "payroll_over", "waste_high"):
        metric = {"sales_below_target": "revenue_month", "food_cost_over": "food_cost",
                  "payroll_over": "payroll_budget", "waste_high": "waste_month"}[key]
        rows = progress(ctx, only=(metric,))
        if not rows:
            return None
        r = rows[0]
        if key == "sales_below_target":
            if r["achieved"] is not None and r["achieved"] < (th or 90):
                return (f"Net sales are {r['achieved']}% of the target so far this month.",
                        f"Target for the month so far K{r['target'] / 100:,.2f}, net sales K{r['actual'] / 100:,.2f}.",
                        r, "/analytics/targets")
            return None
        if r["on_track"] is False:
            return (f"{r['label']} is past its target.", f"Actual {r['actual']}, target {r['target']}.", r,
                    "/analytics/targets")
        return None
    if key == "margin_down":
        b = F.books(db, p)
        last = Period((p.start - timedelta(days=1)).replace(day=1), p.start - timedelta(days=1), "Last month")
        bl = F.books(db, last)
        if b["revenue"] and bl["revenue"]:
            now = b["gross_profit"] * 1000 // b["revenue"]
            before = bl["gross_profit"] * 1000 // bl["revenue"]
            if before - now >= (th or 3) * 10:
                return ("Gross margin is falling.", f"{now / 10:.1f}% this month against {before / 10:.1f}% last month.",
                        {"now": now, "before": before}, "/analytics/profitability")
        return None
    if key in ("refunds_high", "discounts_high"):
        t = F.till(db, p)
        part = t["refunds"] if key == "refunds_high" else t["discounts"]
        if t["gross_sales"] and part * 100 >= t["gross_sales"] * (th or 0) and part:
            what = "Refunds" if key == "refunds_high" else "Discounts"
            return (f"{what} are high this week.",
                    f"{what} K{part / 100:,.2f}, {part * 100 / t['gross_sales']:.1f}% of gross sales.",
                    {"amount": part, "gross_sales": t["gross_sales"]}, "/analytics/loss")
        return None
    if key == "cash_short":
        from app.models.sales import Shift
        start, end = Period(today(), today(), "").bounds()
        worst = db.scalar(select(func.min(Shift.variance_ngwee)).where(Shift.closed_at >= start, Shift.closed_at < end))
        if worst is not None and -worst >= (th or 0) and worst < 0:
            return ("A till was counted short today.", f"Largest shortage K{-worst / 100:,.2f}.", {"short": -worst},
                    "/shifts")
        return None
    if key == "stock_missing":
        from app.models.stock import StockMove
        start, end = p.bounds()
        lost = -(db.scalar(select(func.coalesce(func.sum(StockMove.value_ngwee), 0)).where(
            StockMove.kind == "adjustment", StockMove.value_ngwee < 0, StockMove.created_at >= start,
            StockMove.created_at < end)) or 0)
        if lost >= (th or 0) and lost:
            return ("Stock counts found stock missing this week.", f"Value missing K{lost / 100:,.2f}.",
                    {"value": lost}, "/analytics/inventory")
        return None
    if key == "supplier_price_up":
        from app.services.analytics.sections_a import _ingredient_price_moves
        up = [m for m in _ingredient_price_moves(db, p) if (m["change"] or 0) >= (th or 10)]
        if up:
            return (f"{len(up)} ingredient price(s) rose by {th}% or more this month.",
                    ", ".join(f"{m['ingredient']} {m['change']}%" for m in up[:5]), {"items": up[:10]},
                    "/analytics/suppliers")
        return None
    if key == "accounting_tasks":
        n = len(F.unposted(db))
        if n > (th or 0):
            return (f"{n} posting(s) are missing from the books.", "Put them right under Spending, Month end.",
                    {"open": n}, "/expenses")
        return None
    if key == "supplier_overdue":
        from app.services.analytics.sections_b import _unpaid_purchases
        from app.services.analytics.settings import number
        terms = number(db, "suppliers.terms_days", 30)
        late = [u for u in _unpaid_purchases(db) if u["age_days"] > terms]
        if len(late) > (th or 0):
            return (f"{len(late)} supplier invoice(s) are overdue.",
                    f"K{sum(u['unpaid'] for u in late) / 100:,.2f} unpaid after {terms} days.",
                    {"count": len(late)}, "/analytics/finance")
        return None
    if key == "bank_difference":
        from app.models.banking import Reconciliation
        diff = db.scalar(select(func.max(func.abs(Reconciliation.difference_ngwee))).where(
            Reconciliation.status == "prepared")) or 0
        if diff > (th or 0):
            return ("A prepared bank reconciliation has an unexplained difference.", f"K{diff / 100:,.2f}.",
                    {"difference": diff}, "/bank")
        return None
    return None


def check(db: Session, force: bool = False) -> list[AnalyticsAlert]:
    stamp = db.get(Setting, "analytics.alerts_checked_at")
    now = datetime.now(timezone.utc)
    if not force and stamp and stamp.value:
        try:
            if now - datetime.fromisoformat(stamp.value) < timedelta(minutes=30):
                return []
        except ValueError:
            pass
    from app.services.accounts import owners
    owner_list = owners(db)
    if not owner_list:
        return []
    owner = owner_list[0]  # evaluated with full sight; recipients are chosen per rule
    raised = []
    for rule in rules(db):
        if not rule["enabled"]:
            continue
        period_key = _key(rule["frequency"])
        if db.scalar(select(AnalyticsAlert.id).where(AnalyticsAlert.rule_key == rule["key"],
                                                     AnalyticsAlert.period_key == period_key)):
            continue
        found = _evaluate(db, rule, owner)
        if not found:
            continue
        title, detail, figures, link = found
        alert = AnalyticsAlert(rule_key=rule["key"], period_key=period_key, severity=rule["severity"], title=title,
                               detail=detail, figures=json.dumps(figures, default=str), link=link)
        try:
            with db.begin_nested():
                db.add(alert)
                db.flush()
        except IntegrityError:
            continue  # raised a moment ago by another check
        level = {"critical": "danger", "warning": "warning"}.get(rule["severity"], "info")
        notify(db, people_who_can(db, rule["recipients"]), "analytics", title, detail, link=link, level=level)
        raised.append(alert)
    if stamp:
        stamp.value = now.isoformat()
    else:
        db.add(Setting(key="analytics.alerts_checked_at", value=now.isoformat(), label="Analytics alerts last checked"))
    db.commit()
    return raised
