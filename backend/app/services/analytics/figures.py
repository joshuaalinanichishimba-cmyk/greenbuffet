"""The core figures, from the records that are the truth.

Simple version: two families of figures, kept apart on purpose.

- Till figures (sales, orders, discounts, refunds) come from the orders and
  payments the till recorded. A sale counts once it is paid and not
  cancelled; refunds count on the day the money was given back; mobile money
  and card not yet confirmed are kept out of sales and shown on their own.
- Money figures (revenue, costs, profit, cash) come from the books, exactly as
  the Profit and loss statement and the Cash flow statement do. Revenue there
  has no VAT in it, so it is lower than the till's net sales.

Technical version: every function here is a read. `books()` reuses
`api.v1.books._balances`, the same function the statements use, so profit on
the analytics screen and on the Profit and loss statement cannot differ.
Sums are done in SQL and come back as whole ngwee. Open accounting recovery
tasks dated in a period are returned with it, so a screen can warn that the
books for that period are incomplete instead of quietly showing a lower cost.
"""
from __future__ import annotations

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models.books import Account, JournalEntry, JournalLine
from app.models.ops import AccountingTask
from app.models.sales import Order, Payment
from app.services.analytics.periods import Period

REVENUE = ("4000", "4100", "4200")
OTHER_INCOME = ("4900",)
COGS, WASTE = "5000", "5100"
PAYROLL = ("6000", "6010")
# Everything else in 6000-6999 is an operating expense. Supplier payments,
# stock purchases and owner drawings never reach an expense account in this
# chart, so they cannot be counted here.


def _sum(col):
    return func.coalesce(func.sum(col), 0)


def paid_orders(period: Period):
    """The rule for a completed sale, used everywhere."""
    start, end = period.bounds()
    return and_(Order.status == "paid", Order.paid_at >= start, Order.paid_at < end)


def till(db: Session, period: Period) -> dict:
    start, end = period.bounds()
    row = db.execute(select(
        func.count(Order.id), _sum(Order.subtotal_ngwee), _sum(Order.discount_ngwee), _sum(Order.total_ngwee),
        _sum(Order.promo_ngwee), _sum(Order.vat_ngwee),
    ).where(paid_orders(period))).one()
    orders, gross, discounts, after_discount, promo, vat = (int(x) for x in row)

    refunds = int(db.scalar(select(_sum(Payment.amount_ngwee)).where(
        Payment.is_refund.is_(True), Payment.status != "failed",
        Payment.created_at >= start, Payment.created_at < end)))
    refund_count = int(db.scalar(select(func.count(Payment.id)).where(
        Payment.is_refund.is_(True), Payment.status != "failed",
        Payment.created_at >= start, Payment.created_at < end)))
    # Waiting money on orders sold in this period.
    pending = int(db.scalar(select(_sum(Payment.amount_ngwee)).join(Order, Order.id == Payment.order_id).where(
        paid_orders(period), Payment.is_refund.is_(False), Payment.status == "pending")))
    cancelled = db.execute(select(func.count(Order.id), _sum(Order.total_ngwee)).where(
        Order.status == "cancelled", Order.cancelled_at >= start, Order.cancelled_at < end)).one()
    offline = int(db.scalar(select(func.count(Order.id)).where(paid_orders(period), Order.offline_id.is_not(None))))
    return {
        "orders": orders, "gross_sales": gross, "discounts": discounts, "promo": promo,
        "after_discount": after_discount, "vat": vat, "refunds": refunds, "refund_count": refund_count,
        "pending_confirmation": pending, "net_sales": after_discount - refunds - pending,
        "cancelled": int(cancelled[0]), "cancelled_value": int(cancelled[1]), "offline_orders": offline,
    }


def balances_by_code(db: Session, upto=None, since=None) -> dict[str, int]:
    from app.api.v1.books import _balances
    codes = {a.id: a.code for a in db.scalars(select(Account)).all()}
    return {codes[k]: v for k, v in _balances(db, upto=upto, since=since).items() if k in codes}


def books(db: Session, period: Period) -> dict:
    moved = balances_by_code(db, upto=period.end, since=period.start)
    closing = balances_by_code(db, upto=period.end)
    revenue = sum(moved.get(c, 0) for c in REVENUE)
    other_income = sum(moved.get(c, 0) for c in OTHER_INCOME)
    cogs, waste = moved.get(COGS, 0), moved.get(WASTE, 0)
    payroll = sum(moved.get(c, 0) for c in PAYROLL)
    expense_codes = {a.code: a.name for a in db.scalars(select(Account).where(Account.type == "expense")).all()}
    opex_by = {c: moved.get(c, 0) for c in expense_codes if c not in (COGS, WASTE) + PAYROLL and moved.get(c, 0)}
    opex = sum(opex_by.values())
    gross_profit = revenue - cogs - waste
    total_costs = sum(moved.get(c, 0) for c in expense_codes)
    net_profit = revenue + other_income - total_costs
    return {
        "revenue": revenue, "other_income": other_income, "cogs": cogs, "waste": waste,
        "gross_profit": gross_profit, "payroll": payroll, "operating_expenses": opex,
        "expenses_by_account": [{"code": c, "name": expense_codes[c], "amount": v}
                                for c, v in sorted(opex_by.items(), key=lambda x: -x[1])],
        "operating_profit": gross_profit - payroll - opex, "net_profit": net_profit,
        "owed_to_suppliers": closing.get("2000", 0), "owed_by_customers": closing.get("1100", 0),
        "stock_value": closing.get("1200", 0), "vat_owed": closing.get("2100", 0),
        "cash_balances": {c: closing.get(c, 0) for c in ("1000", "1005", "1010", "1020", "1030", "1040", "1050")},
    }


def cash(db: Session, period: Period) -> dict:
    """Money in and out of the real-money accounts. A move between two of
    them (drawer to safe, safe to bank) is neither in nor out: each entry is
    netted across those accounts first."""
    cash_ids = [a.id for a in db.scalars(select(Account).where(Account.is_cash.is_(True))).all()]
    if not cash_ids:
        return {"cash_in": 0, "cash_out": 0, "net_cash_flow": 0}
    per_entry = (select(JournalLine.entry_id, (_sum(JournalLine.debit_ngwee) - _sum(JournalLine.credit_ngwee)).label("net"))
                 .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
                 .where(JournalEntry.status == "posted", JournalEntry.entry_date >= period.start,
                        JournalEntry.entry_date <= period.end, JournalLine.account_id.in_(cash_ids))
                 .group_by(JournalLine.entry_id).subquery())
    came_in, went_out = db.execute(select(
        _sum(case((per_entry.c.net > 0, per_entry.c.net), else_=0)),
        _sum(case((per_entry.c.net < 0, -per_entry.c.net), else_=0)))).one()
    return {"cash_in": int(came_in), "cash_out": int(went_out), "net_cash_flow": int(came_in) - int(went_out)}


def unposted(db: Session, period: Period | None = None) -> list[dict]:
    """Open accounting recovery tasks, optionally only those belonging to the
    period. They mean the books are missing something. A task with no entry
    day belongs to the day it was raised."""
    from app.services.analytics.periods import LUSAKA
    out = []
    for t in db.scalars(select(AccountingTask).where(AccountingTask.status == "open")
                        .order_by(AccountingTask.created_at)).all():
        day = t.entry_day or t.created_at.astimezone(LUSAKA).date().isoformat()
        if period and not (period.start.isoformat() <= day <= period.end.isoformat()):
            continue
        out.append({"kind": t.kind, "reference": t.reference, "day": day, "error": t.error[:160]})
    return out
