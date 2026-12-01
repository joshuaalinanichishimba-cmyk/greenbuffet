"""Forecasts, from the restaurant's own history, and nothing cleverer than
the data supports.

Simple version: to guess next Tuesday's sales, look at the last eight
Tuesdays, give the recent ones more say, and show a range from the quieter to
the busier of them. The same idea works out how many of each item and how much
of each ingredient the next week may need. Every forecast says how much
history it stands on, and the screen shows how close past forecasts came. A
forecast is a guide, not a promise.

Technical version: a weighted moving average per weekday (weights 8 down to 1
over the last eight same weekdays; days before the restaurant's first sale are
not counted as zero). The range is the lowest and highest of those days. The
back-test re-runs the same method for each of the last 14 days using only
history before that day, and reports the mean absolute percentage error.
Expenses and cash flow use the average of the last three whole months in the
books.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.models.menu import Ingredient, RecipeLine
from app.models.sales import Order, OrderLine
from app.models.stock import StockLevel
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx, table
from app.services.analytics.periods import LUSAKA, Period, today
from app.services.analytics.sections_a import _local, daily_net_sales

WEEKS = 8
MIN_WEEKS = 3


def _history(db, end: date, days: int) -> tuple[dict[date, int], date | None]:
    span = Period(end - timedelta(days=days - 1), end, "")
    values = daily_net_sales(db, span)
    # The first sale inside the window: days before it are "not trading yet",
    # not days with no sales. An old, separate run of history (a previous
    # owner, imported data) does not stretch the window.
    first = db.scalar(select(func.min(Order.paid_at)).where(Order.status == "paid",
                                                           Order.paid_at >= span.bounds()[0]))
    first_day = first.astimezone(LUSAKA).date() if first else None
    return {span.start + timedelta(days=i): v for i, v in enumerate(values)}, first_day


def predict(history: dict[date, int], first_day: date | None, day: date) -> dict:
    same = [day - timedelta(weeks=w) for w in range(1, WEEKS + 1)]
    same = [d for d in same if d in history and (first_day is None or d >= first_day)]
    if not same:
        return {"day": day.isoformat(), "value": None, "low": None, "high": None, "weeks": 0}
    weights = [WEEKS + 1 - ((day - d).days // 7) for d in same]
    value = sum(Decimal(history[d]) * w for d, w in zip(same, weights)) / sum(weights)
    vals = [history[d] for d in same]
    return {"day": day.isoformat(), "value": int(value.to_integral_value()), "low": min(vals), "high": max(vals),
            "weeks": len(same)}


def section(ctx: Ctx, ahead: int = 14) -> dict:
    db = ctx.db
    t = today()
    history, first_day = _history(db, t - timedelta(days=1), WEEKS * 7 + 21)
    weeks_of_data = ((t - first_day).days // 7) if first_day else 0
    if weeks_of_data < MIN_WEEKS:
        ctx.warn(f"Only {weeks_of_data} week(s) of sales history. Forecasts need at least {MIN_WEEKS} weeks to mean "
                 "anything and are shown as not available until then.", "warning")
    days = [predict(history, first_day, t + timedelta(days=i)) for i in range(ahead)]
    if weeks_of_data < MIN_WEEKS:
        for d in days:
            d.update({"value": None, "low": None, "high": None})

    # Back-test: what this method would have said for each of the last 14 days.
    test = []
    for i in range(14, 0, -1):
        d = t - timedelta(days=i)
        known = {k: v for k, v in history.items() if k < d}
        guess = predict(known, first_day, d)
        if guess["value"] is not None and guess["weeks"] >= MIN_WEEKS and d in history:
            test.append({"day": d.isoformat(), "forecast": guess["value"], "actual": history[d]})
    errors = [abs(r["actual"] - r["forecast"]) / r["actual"] for r in test if r["actual"]]
    mape = round(sum(errors) / len(errors) * 100, 1) if errors else None

    # This month: actual so far plus forecast for the rest.
    month_start = t.replace(day=1)
    nxt = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    so_far = F.till(db, Period(month_start, t - timedelta(days=1), ""))["net_sales"] if t > month_start else 0
    rest = [predict(history, first_day, month_start + timedelta(days=i)) for i in range((t - month_start).days,
                                                                                       (nxt - month_start).days)]
    month_forecast = (so_far + sum(r["value"] or 0 for r in rest)) if weeks_of_data >= MIN_WEEKS else None

    products, ingredients = _demand(db, t, ahead=7) if weeks_of_data >= MIN_WEEKS else ([], [])
    hours = _hourly(db, t) if weeks_of_data >= MIN_WEEKS else []
    money = _monthly_money(ctx) if ctx.can("analytics.finance") else None

    cards = [
        {"key": "forecast_week", "label": "Next 7 days (forecast)", "unit": "ngwee", "good": "neutral",
         "value": sum(d["value"] or 0 for d in days[:7]) if weeks_of_data >= MIN_WEEKS else None,
         "how": "Sum of the daily forecasts for the next seven days.", "forecast": True},
        {"key": "forecast_month", "label": f"{t:%B} (actual so far + forecast)", "unit": "ngwee", "good": "neutral",
         "value": month_forecast, "how": "Net sales so far this month plus the forecast for the remaining days.",
         "forecast": True},
        {"key": "forecast_error", "label": "Typical forecast error", "unit": "percent", "good": "down", "value": mape,
         "how": "How far the method's forecasts for the last 14 days were from what actually happened, on average."},
        {"key": "forecast_history", "label": "History used", "unit": "count", "good": "neutral",
         "value": weeks_of_data, "how": "Weeks of sales since the first recorded sale (up to eight are used)."},
    ]
    if money:
        cards += money["cards"]
    charts = {
        "daily": {"kind": "forecast", "title": "Net sales: last two weeks and the next two (forecast)", "unit": "ngwee",
                  "x": [r["day"] for r in test] + [d["day"] for d in days],
                  "actual": [r["actual"] for r in test] + [None] * len(days),
                  "forecast": [r["forecast"] for r in test] + [d["value"] for d in days],
                  "low": [None] * len(test) + [d["low"] for d in days],
                  "high": [None] * len(test) + [d["high"] for d in days], "split": len(test)},
    }
    tables = {
        "days": table("Daily forecast", [("day", "Day", "date"), ("value", "Forecast", "ngwee"), ("low", "Low", "ngwee"),
                                         ("high", "High", "ngwee"), ("weeks", "Weeks used", "count")], days,
                      "Low and high are the quietest and busiest of the same weekdays used."),
        "products": table("Items likely to be sold in the next 7 days", [("product", "Item", "text"),
                                                                         ("quantity", "Forecast", "count")], products),
        "ingredients": table("Ingredients the next 7 days may need", [
            ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"), ("need", "Needed", "qty"),
            ("on_hand", "On hand", "qty"), ("short", "Short by", "qty")], ingredients,
            "From the item forecast and today's recipes. Waste and counts are not included."),
        "hours": table("Orders by hour, next 7 days (average a day)", [("hour", "Hour", "text"),
                                                                       ("orders", "Orders", "count")], hours,
                       "Compare with how many people are rostered for those hours on the Rota screen."),
        "backtest": table("How past forecasts did", [("day", "Day", "date"), ("forecast", "Forecast", "ngwee"),
                                                     ("actual", "Actual", "ngwee")], test),
    }
    if money:
        tables["money"] = money["table"]
    return ctx.out("forecast", kpis=cards, charts=charts, tables=tables,
                   method="Weighted average of the same weekday over the last eight weeks (recent weeks count more). "
                          "A forecast is an estimate from past sales, not a guarantee of future sales or profit.")


def _demand(db, t: date, ahead: int):
    start = t - timedelta(days=28)
    span = Period(start, t - timedelta(days=1), "")
    dow = func.extract("isodow", _local(Order.paid_at))
    rows = db.execute(select(OrderLine.product_id, OrderLine.product_name, dow, func.sum(OrderLine.quantity))
                      .join(Order, Order.id == OrderLine.order_id).where(F.paid_orders(span))
                      .group_by(OrderLine.product_id, OrderLine.product_name, dow)).all()
    per = defaultdict(lambda: [Decimal(0)] * 7)
    names = {}
    for pid, name, d, qty in rows:
        per[pid][int(d) - 1] += Decimal(int(qty)) / 4  # four of each weekday in 28 days
        names[pid] = name
    upcoming = [(t + timedelta(days=i)).weekday() for i in range(ahead)]
    products = sorted(({"product_id": pid, "product": names[pid],
                        "quantity": int(sum(v[w] for w in upcoming).to_integral_value())} for pid, v in per.items()),
                      key=lambda r: -r["quantity"])
    need = defaultdict(Decimal)
    for r in products:
        for line in db.scalars(select(RecipeLine).where(RecipeLine.product_id == r["product_id"])).all():
            need[line.ingredient_id] += Decimal(line.quantity_milli) * r["quantity"]
    ings = {i.id: i for i in db.scalars(select(Ingredient).where(Ingredient.id.in_(list(need) or [""]))).all()}
    levels = {l.ingredient_id: l.quantity_milli for l in db.scalars(select(StockLevel)).all()}
    ingredients = []
    for iid, n in need.items():
        if iid not in ings:
            continue
        have = levels.get(iid, 0)
        ingredients.append({"ingredient": ings[iid].name, "unit": ings[iid].unit, "need": int(n), "on_hand": have,
                            "short": max(int(n) - have, 0)})
    return [{k: v for k, v in r.items() if k != "product_id"} for r in products], \
        sorted(ingredients, key=lambda r: -r["short"])


def _hourly(db, t: date):
    span = Period(t - timedelta(days=28), t - timedelta(days=1), "")
    hour = func.extract("hour", _local(Order.paid_at))
    rows = db.execute(select(hour, func.count(Order.id)).where(F.paid_orders(span)).group_by(hour)).all()
    return [{"hour": f"{int(h):02d}:00", "orders": round(int(n) / 28, 1)} for h, n in sorted(rows)]


def _monthly_money(ctx: Ctx):
    db, t = ctx.db, today()
    months = []
    d = t.replace(day=1)
    for _ in range(3):
        end = d - timedelta(days=1)
        d = end.replace(day=1)
        months.append(Period(d, end, d.strftime("%b %Y")))
    rows = []
    for m in months:
        b, c = F.books(db, m), F.cash(db, m)
        rows.append({"month": m.label, "expenses": b["operating_expenses"] + b["payroll"],
                     "net_cash_flow": c["net_cash_flow"]})
    filled = [r for r in rows if r["expenses"] or r["net_cash_flow"]]
    if not filled:
        return None
    avg = lambda k: int(sum(Decimal(r[k]) for r in filled) / len(filled))  # noqa: E731
    cards = [
        {"key": "forecast_expenses", "label": "Expected costs next month", "unit": "ngwee", "good": "neutral",
         "value": avg("expenses"), "forecast": True,
         "how": f"Average of payroll and operating expenses over the last {len(filled)} whole month(s)."},
        {"key": "forecast_cash", "label": "Expected net cash flow next month", "unit": "ngwee", "good": "neutral",
         "value": avg("net_cash_flow"), "forecast": True,
         "how": f"Average net cash flow over the last {len(filled)} whole month(s)."},
    ]
    return {"cards": cards, "table": table("Recent months behind the cost and cash estimates", [
        ("month", "Month", "text"), ("expenses", "Payroll and expenses", "ngwee"),
        ("net_cash_flow", "Net cash flow", "ngwee")], rows)}
