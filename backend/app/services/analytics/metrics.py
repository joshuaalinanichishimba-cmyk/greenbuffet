"""Every figure the analytics screens show, defined once.

Simple version: each number on the analytics screens has a name, a plain
sentence saying how it is worked out and where it comes from, and a note
saying whether going up is good, bad, or neither. The same definition is used
on every screen and in every export, so the same figure can never come out
two different ways.

Technical version: METRICS maps a key to a Metric. `kpi()` builds the card
dictionary the screens draw: value, previous value, change, whether the
change is good, the definition and where to drill down. Money is whole ngwee
(int) throughout; percentages and ratios are worked with Decimal and rounded
half-up only for display. A value of None means "not available" (data
missing, or not permitted) and is never shown as zero.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: str          # ngwee | percent | count | minutes | ratio | hours
    good: str          # up | down | neutral
    how: str           # how it is worked out, in plain words
    source: str        # the records it comes from


def _m(key, label, unit, good, how, source):
    return key, Metric(key, label, unit, good, how, source)


POS = "Till records: paid orders, their lines and payments (orders, order_lines, payments)"
BOOKS = "The books: posted journal entries (journal_entries, journal_lines)"
OFFLINE = "What registered tills report when they reconnect (offline_events, offline_devices)"
STOCK = "Stock movements and levels (stock_moves, stock_levels, ingredients)"

METRICS: dict[str, Metric] = dict([
    _m("gross_sales", "Gross sales", "ngwee", "up",
       "Menu value of every paid order in the period, before discounts, VAT included. Cancelled orders and "
       "orders whose payment failed are not counted.", POS),
    _m("discounts", "Discounts", "ngwee", "down",
       "Everything taken off paid orders: discounts given at the till, promotion codes and free stamp-card items.",
       POS),
    _m("refunds", "Refunds", "ngwee", "down",
       "Money given back in the period, dated when it was given back (which may be a later day than the sale).",
       POS),
    _m("net_sales", "Net sales", "ngwee", "up",
       "Gross sales, less discounts, less refunds. VAT included. Mobile money and card still waiting for "
       "confirmation are left out and shown separately.", POS),
    _m("pending_confirmation", "Awaiting confirmation", "ngwee", "down",
       "Mobile money and card on orders paid in the period that nobody has yet seen arrive. Not counted as sales "
       "until confirmed.", POS),
    _m("orders", "Completed orders", "count", "up", "Paid orders in the period. One order is not one customer.", POS),
    _m("average_order", "Average order value", "ngwee", "up",
       "What paid orders came to after discounts, divided by the number of paid orders.", POS),
    _m("cancelled", "Cancelled orders", "count", "down", "Orders cancelled in the period.", POS),
    _m("revenue", "Revenue (books)", "ngwee", "up",
       "Food and drink, catering and delivery income in the books for the period, after refunds and without VAT. "
       "This is the figure profit is measured against.", BOOKS),
    _m("cogs", "Cost of food sold", "ngwee", "down",
       "Ingredients used in what was sold, at the cost recorded for each ingredient (account 5000).", BOOKS),
    _m("waste", "Wasted stock", "ngwee", "down", "Stock written off as wasted or spoiled (account 5100).", BOOKS),
    _m("gross_profit", "Gross profit", "ngwee", "up", "Revenue less cost of food sold and wasted stock.", BOOKS),
    _m("gross_margin", "Gross margin", "percent", "up", "Gross profit as a share of revenue.", BOOKS),
    _m("payroll", "Payroll cost", "ngwee", "down",
       "Gross wages and the employer's NAPSA and NHIMA in the books for the period (accounts 6000 and 6010). "
       "Only payroll that has been approved is in the books.", BOOKS),
    _m("operating_expenses", "Operating expenses", "ngwee", "down",
       "Every running cost in the books except payroll: rent, utilities, gas, packaging, cleaning, repairs, "
       "marketing, charges, licences, depreciation and other costs (accounts 6100 to 6950). Paying a supplier, "
       "buying stock, and money the owners take out are not expenses and are not here.", BOOKS),
    _m("operating_profit", "Operating profit", "ngwee", "up",
       "Gross profit less payroll and operating expenses.", BOOKS),
    _m("net_profit", "Net profit", "ngwee", "up",
       "All income in the books less all costs, for the period. The same figure as the Profit and loss statement.",
       BOOKS),
    _m("net_margin", "Net margin", "percent", "up", "Net profit as a share of revenue.", BOOKS),
    _m("food_cost_percent", "Food cost", "percent", "down", "Cost of food sold as a share of revenue.", BOOKS),
    _m("labour_cost_percent", "Labour cost", "percent", "down", "Payroll cost as a share of revenue.", BOOKS),
    _m("cash_in", "Money in", "ngwee", "up",
       "Money that came into the drawer, safe, bank, mobile money and card accounts in the period.", BOOKS),
    _m("cash_out", "Money out", "ngwee", "down", "Money that left those accounts in the period.", BOOKS),
    _m("net_cash_flow", "Net cash flow", "ngwee", "up",
       "Money in less money out. Different from profit: buying stock is money out but not a cost until it is used, "
       "and an unpaid supplier invoice is a cost not yet paid.", BOOKS),
    _m("owed_to_suppliers", "Owed to suppliers", "ngwee", "neutral",
       "Balance of Money we owe suppliers (2000) at the end of the period.", BOOKS),
    _m("owed_by_customers", "Owed by customers", "ngwee", "neutral",
       "Balance of Money owed to us (1100) at the end of the period.", BOOKS),
    _m("stock_value", "Stock value (books)", "ngwee", "neutral",
       "Balance of Stock on hand (1200) at the end of the period.", BOOKS),
    _m("stock_value_counted", "Stock value (store room)", "ngwee", "neutral",
       "Each ingredient's quantity on hand now times its current cost. Differs from the books when costs have "
       "changed or stock was counted and corrected.", STOCK),
    _m("break_even", "Break-even revenue", "ngwee", "down",
       "Revenue needed to cover payroll and operating expenses at the period's gross margin: (payroll + operating "
       "expenses) / gross margin.", BOOKS),
    _m("profit_per_order", "Net profit per order", "ngwee", "up", "Net profit divided by completed orders.",
       BOOKS + "; " + POS),
    _m("prep_minutes", "Average ticket time", "minutes", "down",
       "From the moment an item reached the kitchen display to the moment it was marked ready. Items with no "
       "ready time are left out and counted separately.", "Kitchen display (kitchen_items)"),
    _m("sales_per_labour_hour", "Sales per labour hour", "ngwee", "up",
       "Net sales divided by hours clocked by staff in the period.", POS + "; clocking (attendance)"),
    _m("outages", "Internet outages", "count", "down",
       "Times a registered till lost the server for a minute or more, as each till reported when it came back. "
       "A till that never reconnected has not reported its outage yet.", OFFLINE),
    _m("outage_minutes", "Time without the server", "minutes", "down",
       "Total minutes the tills spent unable to reach the server, added across tills.", OFFLINE),
    _m("offline_sales", "Sales taken offline", "ngwee", "neutral",
       "Paid orders taken while the till was offline and received since. Already inside sales: not counted again.",
       POS),
    _m("sync_delay", "Average time to arrive", "minutes", "down",
       "From the moment an offline sale was taken to the moment the server received it.", POS),
    _m("offline_review", "Offline sales marked for a look", "count", "down",
       "Offline sales whose pass or device signature did not check out, or that a manager sent for someone else.",
       POS),
])


def info(key: str) -> dict:
    m = METRICS[key]
    return {"key": m.key, "label": m.label, "unit": m.unit, "good": m.good, "how": m.how, "source": m.source}


def ratio(part: int | None, whole: int | None) -> Decimal | None:
    """part / whole as a Decimal, or None when it cannot be worked out."""
    if part is None or not whole:
        return None
    return Decimal(part) / Decimal(whole)


def pct(part: int | None, whole: int | None, places: int = 1) -> float | None:
    r = ratio(part, whole)
    if r is None:
        return None
    return float((r * 100).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def div_ngwee(amount: int | None, by: int | None) -> int | None:
    """Whole ngwee, rounded half up."""
    r = ratio(amount, by)
    return None if r is None else int(r.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def change(now: float | int | None, before: float | int | None) -> dict:
    """Absolute and percentage change. A percentage from zero is not shown:
    'up from nothing' is said instead of an infinite percentage."""
    if now is None or before is None:
        return {"absolute": None, "percent": None}
    absolute = now - before
    if before == 0:
        return {"absolute": absolute, "percent": None}
    p = (Decimal(str(now)) - Decimal(str(before))) / abs(Decimal(str(before))) * 100
    return {"absolute": absolute, "percent": float(p.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))}


def verdict(key: str, now, before) -> str:
    """good | bad | flat | unknown, from the metric's own direction, so a rise
    in costs is never shown as good just because a number went up."""
    if now is None or before is None:
        return "unknown"
    if now == before:
        return "flat"
    good = METRICS[key].good if key in METRICS else "neutral"
    if good == "neutral":
        return "flat"
    up = now > before
    return "good" if (up and good == "up") or (not up and good == "down") else "bad"


def kpi(key: str, value, previous=None, drill: str | None = None, note: str = "", spark: list | None = None,
        label: str | None = None) -> dict:
    out = info(key)
    if label:
        out["label"] = label
    out.update({"value": value, "previous": previous, "change": change(value, previous),
                "verdict": verdict(key, value, previous), "drill": drill, "note": note})
    if spark is not None:
        out["spark"] = spark
    return out


def restricted(key: str, why: str) -> dict:
    out = info(key)
    out.update({"value": None, "previous": None, "change": {"absolute": None, "percent": None},
                "verdict": "unknown", "drill": None, "note": why, "restricted": True})
    return out
