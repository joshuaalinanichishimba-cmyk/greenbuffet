"""Analytics sections: overview, sales, profitability, menu, stock, expenses.

Each function takes a Ctx and returns the section as a dictionary of KPI
cards, charts and tables. Nothing is written. The plain-language definition of
every KPI lives in metrics.py; the rule for what counts as a sale lives in
figures.py. Sections only arrange those.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import Date, cast, extract, func, select

from app.models.books import Account
from app.models.menu import Category, Ingredient, Product, RecipeLine
from app.models.operations import Expense, UseByLabel
from app.models.sales import METHOD_LABELS, Order, OrderLine, OrderLineOption, Payment, Shift
from app.models.stock import PurchaseLine, Purchase, StockLevel, StockMove
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx, series_chart, table
from app.services.analytics.metrics import div_ngwee, kpi, pct, restricted
from app.services.analytics.periods import TZ_NAME, Period, each_day

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _local(col):
    return func.timezone(TZ_NAME, col)


def daily_net_sales(db, period: Period) -> list[int]:
    """Sales after discounts per day (refunds dated on their own day), for
    sparklines and trend charts. Waiting money is left out, as in net sales."""
    start, end = period.bounds()
    day = cast(_local(Order.paid_at), Date)
    sold = dict(db.execute(select(day, func.sum(Order.total_ngwee)).where(F.paid_orders(period)).group_by(day)).all())
    pday = cast(_local(Payment.created_at), Date)
    back = dict(db.execute(select(pday, func.sum(Payment.amount_ngwee)).where(
        Payment.is_refund.is_(True), Payment.status != "failed", Payment.created_at >= start,
        Payment.created_at < end).group_by(pday)).all())
    oday = cast(_local(Order.paid_at), Date)
    waiting = dict(db.execute(select(oday, func.sum(Payment.amount_ngwee)).join(Order, Order.id == Payment.order_id)
                              .where(F.paid_orders(period), Payment.is_refund.is_(False), Payment.status == "pending")
                              .group_by(oday)).all())
    return [int(sold.get(d, 0) or 0) - int(back.get(d, 0) or 0) - int(waiting.get(d, 0) or 0) for d in each_day(period)]


def _books_warning(ctx: Ctx) -> None:
    open_tasks = F.unposted(ctx.db, ctx.period)
    if open_tasks:
        days = sorted({t["day"] for t in open_tasks})
        ctx.warn(f"{len(open_tasks)} posting(s) failed and are not yet in the books for "
                 f"{days[0]}{' to ' + days[-1] if len(days) > 1 else ''}. Book figures for this period are "
                 "incomplete until they are put right under Spending, Month end.", "critical", "/expenses")


def _till_warnings(ctx: Ctx, t: dict) -> None:
    if t["pending_confirmation"]:
        ctx.warn(f"K{t['pending_confirmation'] / 100:,.2f} of mobile money or card is still waiting for "
                 "confirmation and is not counted in net sales.", "warning", "/payments")
    if t["offline_orders"]:
        ctx.warn(f"{t['offline_orders']} sale(s) in this period were taken offline and synced later; each is "
                 "counted once.", "info")


# ---------------------------------------------------------------------------
# 1. Executive overview
# ---------------------------------------------------------------------------

def overview(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    t, tq = F.till(db, p), (F.till(db, q) if q else None)
    _till_warnings(ctx, t)
    g = lambda d, k: d[k] if d else None  # noqa: E731
    spark = daily_net_sales(db, p) if p.days <= 92 else None
    cards = [
        kpi("gross_sales", t["gross_sales"], g(tq, "gross_sales"), "orders"),
        kpi("net_sales", t["net_sales"], g(tq, "net_sales"), "orders", spark=spark),
        kpi("orders", t["orders"], g(tq, "orders"), "orders"),
        kpi("average_order", div_ngwee(t["after_discount"], t["orders"]),
            div_ngwee(tq["after_discount"], tq["orders"]) if tq else None, "orders"),
        kpi("discounts", t["discounts"], g(tq, "discounts"), "orders?discounted=1"),
        kpi("refunds", t["refunds"], g(tq, "refunds"), "refunds"),
    ]
    if t["pending_confirmation"]:
        cards.append(kpi("pending_confirmation", t["pending_confirmation"], g(tq, "pending_confirmation"), "pending"))
    if ctx.can("analytics.finance"):
        _books_warning(ctx)
        b, bq = F.books(db, p), (F.books(db, q) if q else None)
        c, cq = F.cash(db, p), (F.cash(db, q) if q else None)
        cards += [
            kpi("revenue", b["revenue"], g(bq, "revenue"), "journal?account=4000"),
            kpi("cogs", b["cogs"], g(bq, "cogs"), "journal?account=5000"),
            kpi("gross_profit", b["gross_profit"], g(bq, "gross_profit")),
            kpi("gross_margin", pct(b["gross_profit"], b["revenue"]),
                pct(bq["gross_profit"], bq["revenue"]) if bq else None),
            kpi("operating_expenses", b["operating_expenses"], g(bq, "operating_expenses"), "expenses"),
            kpi("net_profit", b["net_profit"], g(bq, "net_profit")),
            kpi("net_margin", pct(b["net_profit"], b["revenue"]), pct(bq["net_profit"], bq["revenue"]) if bq else None),
            kpi("waste", b["waste"], g(bq, "waste"), "stock?move=waste"),
            kpi("net_cash_flow", c["net_cash_flow"], g(cq, "net_cash_flow")),
            kpi("owed_to_suppliers", b["owed_to_suppliers"], g(bq, "owed_to_suppliers"), "journal?account=2000"),
            kpi("owed_by_customers", b["owed_by_customers"], g(bq, "owed_by_customers"), "journal?account=1100"),
            kpi("stock_value", b["stock_value"], g(bq, "stock_value"), "journal?account=1200"),
        ]
    else:
        cards.append(restricted("net_profit", "Profit and costs need the business analytics finance permission."))
    if ctx.can("analytics.people") and ctx.can("analytics.finance"):
        cards.append(kpi("payroll", b["payroll"], g(bq, "payroll"), "journal?account=6000"))
    from app.services.analytics.targets import progress
    targets = progress(ctx, only=("revenue_month", "net_sales_day", "gross_margin", "food_cost", "labour_cost",
                                  "expense_budget", "average_order"))
    chart = series_chart("line", "Net sales by day", [d.isoformat() for d in each_day(p)],
                         [{"name": "Net sales", "values": spark or daily_net_sales(db, p)}],
                         drill="orders?day={x}") if p.days <= 400 else None
    return ctx.out("overview", kpis=cards, charts={"trend": chart} if chart else {}, targets=targets)


# ---------------------------------------------------------------------------
# 2. Sales
# ---------------------------------------------------------------------------

def _group(db, period, key, value=None):
    value = value if value is not None else func.sum(Order.total_ngwee)
    return db.execute(select(key, value, func.count(Order.id)).where(F.paid_orders(period)).group_by(key)).all()


def sales(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    t, tq = F.till(db, p), (F.till(db, q) if q else None)
    _till_warnings(ctx, t)
    g = lambda k: tq[k] if tq else None  # noqa: E731
    cards = [
        kpi("net_sales", t["net_sales"], g("net_sales"), "orders"),
        kpi("orders", t["orders"], g("orders"), "orders"),
        kpi("average_order", div_ngwee(t["after_discount"], t["orders"]),
            div_ngwee(tq["after_discount"], tq["orders"]) if tq else None, "orders"),
        kpi("discounts", t["discounts"], g("discounts"), "orders?discounted=1"),
        kpi("refunds", t["refunds"], g("refunds"), "refunds"),
        kpi("cancelled", t["cancelled"], g("cancelled"), "orders?cancelled=1"),
    ]
    days = each_day(p)
    daily = daily_net_sales(db, p)
    charts = {}
    if p.days <= 400:
        series = [{"name": p.label, "values": daily}]
        if q and q.days == p.days:
            series.append({"name": q.label, "values": daily_net_sales(db, q), "compare": True})
        charts["trend"] = series_chart("line", "Net sales by day", [d.isoformat() for d in days], series,
                                       drill="orders?day={x}")
    else:
        months = defaultdict(int)
        for d, v in zip(days, daily):
            months[d.strftime("%Y-%m")] += v
        charts["trend"] = series_chart("bar", "Net sales by month", list(months), [{"name": "Net sales",
                                       "values": list(months.values())}])

    # Hour by weekday heatmap (local time).
    dow = extract("isodow", _local(Order.paid_at))
    hour = extract("hour", _local(Order.paid_at))
    grid = [[0] * 24 for _ in range(7)]
    counts = [[0] * 24 for _ in range(7)]
    for d, h, v, n in db.execute(select(dow, hour, func.sum(Order.total_ngwee), func.count(Order.id))
                                 .where(F.paid_orders(p)).group_by(dow, hour)).all():
        grid[int(d) - 1][int(h)] = int(v)
        counts[int(d) - 1][int(h)] = int(n)
    used_hours = [h for h in range(24) if any(grid[d][h] for d in range(7))] or list(range(8, 20))
    hours = list(range(min(used_hours), max(used_hours) + 1))
    charts["heatmap"] = {"kind": "heatmap", "title": "Sales by hour and day of the week", "unit": "ngwee",
                         "x": [f"{h:02d}:00" for h in hours], "y": DAYS,
                         "values": [[grid[d][h] for h in hours] for d in range(7)],
                         "counts": [[counts[d][h] for h in hours] for d in range(7)],
                         "drill": "orders?dow={y}&hour={x}"}
    by_hour = [sum(grid[d][h] for d in range(7)) for h in hours]
    if any(by_hour):
        peak = hours[by_hour.index(max(by_hour))]
        open_hours = [(h, v) for h, v in zip(hours, by_hour) if v]
        slow = min(open_hours, key=lambda x: x[1])[0]
        ctx.warn(f"Busiest hour: {peak:02d}:00 to {peak + 1:02d}:00. Quietest trading hour: "
                 f"{slow:02d}:00 to {slow + 1:02d}:00.", "info")

    by_dow = [sum(grid[d]) for d in range(7)]
    orders_dow = [sum(counts[d]) for d in range(7)]
    charts["weekday"] = series_chart("bar", "Sales by day of the week", DAYS, [{"name": "Sales", "values": by_dow}],
                                     drill="orders?dow={x}")
    weekdays, weekend = sum(by_dow[:5]), sum(by_dow[5:])
    wd_days = sum(1 for d in days if d.weekday() < 5) or 1
    we_days = sum(1 for d in days if d.weekday() >= 5)

    # Payment methods: money actually taken, by method, net of refunds.
    start, end = p.bounds()
    methods = defaultdict(lambda: {"taken": 0, "refunded": 0, "pending": 0})
    for method, is_refund, status, amount in db.execute(select(
            Payment.method, Payment.is_refund, Payment.status, func.sum(Payment.amount_ngwee))
            .where(Payment.created_at >= start, Payment.created_at < end, Payment.status != "failed")
            .group_by(Payment.method, Payment.is_refund, Payment.status)).all():
        m = methods[method]
        if is_refund:
            m["refunded"] += int(amount)
        elif status == "pending":
            m["pending"] += int(amount)
        else:
            m["taken"] += int(amount)
    method_rows = [{"method": METHOD_LABELS.get(k, k), "key": k, "taken": v["taken"], "refunded": v["refunded"],
                    "pending": v["pending"], "net": v["taken"] - v["refunded"]} for k, v in methods.items()]
    method_rows.sort(key=lambda r: -r["net"])
    total_net = sum(r["net"] for r in method_rows)
    for r in method_rows:
        r["share"] = pct(r["net"], total_net)
    charts["methods"] = series_chart("bar", "Money taken by payment method", [r["method"] for r in method_rows],
                                     [{"name": "Confirmed, less refunds", "values": [r["net"] for r in method_rows]}],
                                     drill="orders?method={key}")

    # Category and product (menu value of lines, before the order's discount).
    cat_rows = db.execute(select(Category.name, func.sum(OrderLine.line_ngwee), func.sum(OrderLine.quantity))
                          .join(Order, Order.id == OrderLine.order_id).join(Product, Product.id == OrderLine.product_id)
                          .join(Category, Category.id == Product.category_id)
                          .where(F.paid_orders(p)).group_by(Category.name)).all()
    cats = sorted(({"category": c, "sales": int(v), "items": int(n)} for c, v, n in cat_rows), key=lambda r: -r["sales"])
    charts["categories"] = series_chart("bar", "Sales by menu category (menu value)", [r["category"] for r in cats],
                                        [{"name": "Sales", "values": [r["sales"] for r in cats]}],
                                        drill="orders?category={x}")

    cashier_rows = _group(db, p, Order.created_by)
    shift_rows = db.execute(select(Shift.opened_by, Shift.opened_at, func.sum(Order.total_ngwee), func.count(Order.id))
                            .join(Order, Order.shift_id == Shift.id).where(F.paid_orders(p))
                            .group_by(Shift.id, Shift.opened_by, Shift.opened_at).order_by(Shift.opened_at)).all()
    type_rows = _group(db, p, Order.order_type)

    tables = {
        "methods": table("Payment methods", [("method", "Method", "text"), ("taken", "Taken and confirmed", "ngwee"),
                                             ("pending", "Waiting", "ngwee"), ("refunded", "Refunded", "ngwee"),
                                             ("net", "Net", "ngwee"), ("share", "Share", "percent")], method_rows,
                         "Dated when the money was taken. Waiting money is not in Net."),
        "categories": table("Menu categories", [("category", "Category", "text"), ("items", "Items sold", "count"),
                                                ("sales", "Menu value", "ngwee")], cats,
                            "Menu value is before the order's discount, so these add up to gross sales."),
        "cashiers": table("By cashier", [("cashier", "Taken by", "text"), ("orders", "Orders", "count"),
                                         ("sales", "After discounts", "ngwee"), ("average", "Average order", "ngwee")],
                          sorted(({"cashier": c or "Unknown", "orders": int(n), "sales": int(v),
                                   "average": div_ngwee(int(v), int(n))} for c, v, n in cashier_rows),
                                 key=lambda r: -r["sales"]), drill="orders?cashier={cashier}"),
        "shifts": table("By till shift", [("shift", "Shift", "text"), ("orders", "Orders", "count"),
                                          ("sales", "After discounts", "ngwee")],
                        [{"shift": f"{who}, {opened.astimezone().strftime('%d %b %H:%M')}", "orders": int(n),
                          "sales": int(v)} for who, opened, v, n in shift_rows]),
        "order_types": table("By order type", [("type", "Type", "text"), ("orders", "Orders", "count"),
                                               ("sales", "After discounts", "ngwee")],
                             [{"type": (k or "").replace("_", " ").capitalize(), "orders": int(n), "sales": int(v)}
                              for k, v, n in type_rows]),
        "weekday_weekend": table("Weekdays and weekends", [("part", "", "text"), ("sales", "Sales", "ngwee"),
                                                           ("days", "Days", "count"), ("per_day", "Per day", "ngwee")],
                                 [{"part": "Monday to Friday", "sales": weekdays, "days": wd_days,
                                   "per_day": div_ngwee(weekdays, wd_days)},
                                  {"part": "Saturday and Sunday", "sales": weekend, "days": we_days,
                                   "per_day": div_ngwee(weekend, we_days) if we_days else None}]),
    }
    return ctx.out("sales", kpis=cards, charts=charts, tables=tables,
                   extra={"orders_by_weekday": orders_dow, "gross_sales": t["gross_sales"]})


# ---------------------------------------------------------------------------
# 3. Profitability
# ---------------------------------------------------------------------------

def profitability(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    _books_warning(ctx)
    b, bq = F.books(db, p), (F.books(db, q) if q else None)
    t = F.till(db, p)
    tq = F.till(db, q) if q else None
    g = lambda k: bq[k] if bq else None  # noqa: E731
    margin = Decimal(b["gross_profit"]) / Decimal(b["revenue"]) if b["revenue"] else None
    fixed = b["payroll"] + b["operating_expenses"]
    break_even = int((Decimal(fixed) / margin).to_integral_value()) if margin and margin > 0 else None
    if margin is not None and margin <= 0:
        ctx.warn("Gross margin is zero or below, so no level of sales would break even at these costs.", "critical")
    if not b["revenue"]:
        ctx.warn("No revenue is in the books for this period, so margins cannot be worked out.", "info")
    cards = [
        kpi("revenue", b["revenue"], g("revenue"), "journal?account=4000"),
        kpi("cogs", b["cogs"], g("cogs"), "journal?account=5000"),
        kpi("waste", b["waste"], g("waste"), "journal?account=5100"),
        kpi("gross_profit", b["gross_profit"], g("gross_profit")),
        kpi("gross_margin", pct(b["gross_profit"], b["revenue"]), pct(bq["gross_profit"], bq["revenue"]) if bq else None),
        kpi("food_cost_percent", pct(b["cogs"], b["revenue"]), pct(bq["cogs"], bq["revenue"]) if bq else None),
        kpi("operating_expenses", b["operating_expenses"], g("operating_expenses"), "expenses"),
        kpi("operating_profit", b["operating_profit"], g("operating_profit")),
        kpi("net_profit", b["net_profit"], g("net_profit")),
        kpi("net_margin", pct(b["net_profit"], b["revenue"]), pct(bq["net_profit"], bq["revenue"]) if bq else None),
        kpi("break_even", break_even, None),
        kpi("profit_per_order", div_ngwee(b["net_profit"], t["orders"]),
            div_ngwee(bq["net_profit"], tq["orders"]) if bq and tq else None),
    ]
    if ctx.can("analytics.people"):
        cards.insert(7, kpi("payroll", b["payroll"], g("payroll"), "journal?account=6000"))
    else:
        cards.insert(7, restricted("payroll", "Payroll needs the people analytics permission. It is still inside "
                                   "operating profit and net profit."))
    # Waterfall: revenue down to net profit.
    steps = [("Revenue", b["revenue"]), ("Food cost", -b["cogs"]), ("Waste", -b["waste"]),
             ("Payroll", -b["payroll"]), ("Running costs", -b["operating_expenses"]),
             ("Other income", b["other_income"])]
    charts = {"waterfall": {"kind": "waterfall", "title": "From revenue to net profit", "unit": "ngwee",
                            "steps": [{"label": l, "value": v} for l, v in steps if v or l == "Revenue"],
                            "total": {"label": "Net profit", "value": b["net_profit"]}}}
    if p.days > 31:
        charts["monthly"] = _monthly_profit(db, p)
    menu_rows = _product_rows(ctx)
    cat_profit = defaultdict(lambda: {"revenue": 0, "cost": 0})
    for r in menu_rows:
        cat_profit[r["category"]]["revenue"] += r["revenue"]
        cat_profit[r["category"]]["cost"] += r["cost"] or 0
    tables = {
        "statement": table("Profit and loss", [("line", "", "text"), ("amount", "This period", "ngwee"),
                                               ("previous", "Comparison", "ngwee")],
                           [{"line": l, "amount": v, "previous": (bq or {}).get(k)} for l, k, v in [
                               ("Revenue", "revenue", b["revenue"]), ("Cost of food sold", "cogs", b["cogs"]),
                               ("Wasted stock", "waste", b["waste"]), ("Gross profit", "gross_profit", b["gross_profit"]),
                               ("Payroll", "payroll", b["payroll"]),
                               ("Operating expenses", "operating_expenses", b["operating_expenses"]),
                               ("Operating profit", "operating_profit", b["operating_profit"]),
                               ("Other income (cash over and short)", "other_income", b["other_income"]),
                               ("Net profit", "net_profit", b["net_profit"])]],
                           "From the books, the same as the Profit and loss statement. Revenue is without VAT."),
        "categories": table("Contribution by category (at today's ingredient costs)",
                            [("category", "Category", "text"), ("revenue", "Sales without VAT", "ngwee"),
                             ("cost", "Ingredients", "ngwee"), ("contribution", "Contribution", "ngwee"),
                             ("margin", "Margin", "percent")],
                            sorted(({"category": c, "revenue": v["revenue"], "cost": v["cost"],
                                     "contribution": v["revenue"] - v["cost"],
                                     "margin": pct(v["revenue"] - v["cost"], v["revenue"])}
                                    for c, v in cat_profit.items()), key=lambda r: -r["contribution"]),
                            "Uses each recipe at today's ingredient costs; the books use the cost at the time."),
    }
    return ctx.out("profitability", kpis=cards, charts=charts, tables=tables,
                   explain="Revenue, profit and cash are different things. Revenue is what was earned; profit is "
                           "what is left after the costs of earning it; cash is money that actually moved. Buying "
                           "stock, paying a supplier, repaying a loan or the owners taking money out move cash but "
                           "are not costs here.")


def _monthly_profit(db, p: Period) -> dict:
    labels, revenue, profit = [], [], []
    m = p.start.replace(day=1)
    while m <= p.end:
        nxt = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
        span = Period(max(m, p.start), min(nxt - timedelta(days=1), p.end), m.strftime("%b %Y"))
        b = F.books(db, span)
        labels.append(m.strftime("%b %Y"))
        revenue.append(b["revenue"])
        profit.append(b["net_profit"])
        m = nxt
    return series_chart("bar", "Revenue and net profit by month", labels,
                        [{"name": "Revenue", "values": revenue}, {"name": "Net profit", "values": profit}])


# ---------------------------------------------------------------------------
# 4. Menu engineering
# ---------------------------------------------------------------------------

def recipe_costs(db) -> tuple[dict[str, int], dict[str, int], set[str]]:
    """Cost of one of each product and each option at today's ingredient
    costs, in whole ngwee, and the products with no recipe (cost unknown)."""
    prod, opt = defaultdict(Decimal), defaultdict(Decimal)
    has_recipe = set()
    for r, ing in db.execute(select(RecipeLine, Ingredient).join(Ingredient, Ingredient.id == RecipeLine.ingredient_id)).all():
        cost = Decimal(ing.cost_ngwee) * Decimal(r.quantity_milli) / 1000
        if r.product_id:
            prod[r.product_id] += cost
            has_recipe.add(r.product_id)
        elif r.option_item_id:
            opt[r.option_item_id] += cost
    rnd = lambda d: {k: int(v.to_integral_value()) for k, v in d.items()}  # noqa: E731
    all_products = {pid for (pid,) in db.execute(select(Product.id)).all()}
    return rnd(prod), rnd(opt), all_products - has_recipe


def _product_rows(ctx: Ctx, period: Period | None = None) -> list[dict]:
    db, p = ctx.db, period or ctx.period
    prod_cost, opt_cost, no_recipe = recipe_costs(db)
    lines = db.execute(select(OrderLine.id, OrderLine.product_id, OrderLine.product_name, OrderLine.quantity,
                              OrderLine.line_ngwee, OrderLine.vat_rate, Order.subtotal_ngwee, Order.discount_ngwee,
                              Order.id).join(Order, Order.id == OrderLine.order_id).where(F.paid_orders(p))).all()
    options = defaultdict(list)
    if lines:
        for line_id, item_id in db.execute(select(OrderLineOption.line_id, OrderLineOption.option_item_id).join(
                OrderLine, OrderLine.id == OrderLineOption.line_id).join(Order, Order.id == OrderLine.order_id)
                .where(F.paid_orders(p))).all():
            options[line_id].append(item_id)
    names = {pid: (n, c) for pid, n, c in db.execute(select(Product.id, Product.name, Category.name)
                                                       .join(Category, Category.id == Product.category_id)).all()}
    prices = dict(db.execute(select(Product.id, Product.price_ngwee)).all())
    rows: dict[str, dict] = {}
    for line_id, pid, pname, qty, line_ngwee, vat_rate, subtotal, discount, oid in lines:
        r = rows.setdefault(pid, {"product_id": pid, "product": names.get(pid, (pname, ""))[0],
                                  "category": names.get(pid, ("", "Other"))[1], "quantity": 0, "menu_value": 0,
                                  "discount": 0, "revenue": 0, "cost": 0, "price": prices.get(pid),
                                  "orders_discounted": 0, "cost_known": pid not in no_recipe})
        share = Decimal(discount) * Decimal(line_ngwee) / Decimal(subtotal) if subtotal else Decimal(0)
        after = Decimal(line_ngwee) - share
        # VAT is inside the price; revenue is measured without it, as in the books.
        ex_vat = after * 100 / (100 + Decimal(vat_rate or 0))
        r["quantity"] += qty
        r["menu_value"] += line_ngwee
        r["discount"] += int(share.to_integral_value())
        r["revenue"] += int(ex_vat.to_integral_value())
        r["cost"] += (prod_cost.get(pid, 0) + sum(opt_cost.get(o, 0) for o in options.get(line_id, []))) * qty
        if discount:
            r["orders_discounted"] += qty  # items sold on an order that had any discount
    for r in rows.values():
        if not r["cost_known"]:
            r["cost"] = None
        r["contribution"] = r["revenue"] - r["cost"] if r["cost"] is not None else None
        r["unit_contribution"] = div_ngwee(r["contribution"], r["quantity"]) if r["contribution"] is not None else None
        r["margin"] = pct(r["contribution"], r["revenue"]) if r["contribution"] is not None else None
    return sorted(rows.values(), key=lambda r: -r["revenue"])


def menu(ctx: Ctx) -> dict:
    from app.services.analytics.settings import number
    db, p, q = ctx.db, ctx.period, ctx.prev
    rows = _product_rows(ctx)
    before = {r["product_id"]: r for r in _product_rows(ctx, q)} if q else {}
    refunds = _refunded_products(db, p)
    known = [r for r in rows if r["unit_contribution"] is not None]
    total_qty = sum(r["quantity"] for r in rows)
    n = len(rows) or 1
    # Classic menu engineering: popularity against 70% of an even share, and
    # contribution against the average, both adjustable under the analytics
    # settings.
    pop_pct = number(db, "menu.popularity_percent", 70)
    popular_line = Decimal(total_qty) / n * Decimal(pop_pct) / 100
    avg_cm = (Decimal(sum(r["contribution"] for r in known)) / sum(r["quantity"] for r in known)
              if known and sum(r["quantity"] for r in known) else None)
    cm_factor = Decimal(number(db, "menu.contribution_percent", 100)) / 100
    labels = {"star": "Star", "plowhorse": "Plowhorse", "puzzle": "Puzzle", "dog": "Dog"}
    advice = {"star": "Keep it prominent and its quality steady.",
              "plowhorse": "Popular but earns little each: review the price or the portion and recipe cost.",
              "puzzle": "Earns well each but sells little: try better placement, a photo or staff suggesting it.",
              "dog": "Sells little and earns little: consider reworking or replacing it."}
    for r in rows:
        prev = before.get(r["product_id"])
        r["previous_quantity"] = prev["quantity"] if prev else (0 if q else None)
        r["refunds"] = refunds.get(r["product_id"], 0)
        r["discount_rate"] = pct(r["orders_discounted"], r["quantity"])
        r["popular"] = Decimal(r["quantity"]) >= popular_line
        if r["unit_contribution"] is None or avg_cm is None:
            r["class"], r["class_label"], r["advice"] = None, "No recipe cost", "Add a recipe so its cost is known."
            continue
        high = Decimal(r["unit_contribution"]) >= avg_cm * cm_factor
        cls = ("star" if high else "plowhorse") if r["popular"] else ("puzzle" if high else "dog")
        r["class"], r["class_label"], r["advice"] = cls, labels[cls], advice[cls]
        if prev and prev["quantity"] and r["quantity"] < prev["quantity"] * Decimal("0.8"):
            r["advice"] += " Sales are down more than 20% on the comparison period."
    missing = [r["product"] for r in rows if r["cost"] is None]
    if missing:
        ctx.warn(f"{len(missing)} item(s) sold have no recipe, so their cost and contribution are unknown: "
                 f"{', '.join(missing[:6])}{'…' if len(missing) > 6 else ''}.", "warning", "/menu")
    ctx.warn("Recommendations here never change prices, recipes or what is on the menu. Those stay with the owners.",
             "info")
    chart = {"kind": "scatter", "title": "Menu engineering: popularity against contribution", "unit": "ngwee",
             "x_label": "Number sold", "y_label": "Contribution each (without VAT)",
             "x_line": float(popular_line), "y_line": float(avg_cm * cm_factor) if avg_cm is not None else None,
             "points": [{"label": r["product"], "x": r["quantity"], "y": r["unit_contribution"], "group": r["class"]}
                        for r in rows if r["unit_contribution"] is not None],
             "drill": "orders?product={label}"}
    counts = defaultdict(int)
    for r in rows:
        if r["class"]:
            counts[r["class"]] += 1
    cards = [kpi("orders", sum(r["quantity"] for r in rows), sum(r["quantity"] for r in before.values()) if q else None,
                 label="Items sold")]
    price_moves = _ingredient_price_moves(db, p)
    tables = {
        "items": table("Every item sold", [
            ("product", "Item", "text"), ("category", "Category", "text"), ("quantity", "Sold", "count"),
            ("previous_quantity", "Before", "count"), ("price", "Price now", "ngwee"),
            ("revenue", "Sales without VAT", "ngwee"), ("cost", "Ingredients", "ngwee"),
            ("unit_contribution", "Contribution each", "ngwee"), ("contribution", "Total contribution", "ngwee"),
            ("margin", "Margin", "percent"), ("discount_rate", "On discounted orders", "percent"),
            ("refunds", "Refunded", "count"), ("class_label", "Class", "text"), ("advice", "Worth considering", "text")],
            rows, "Ingredient cost is each recipe at today's ingredient prices. Packaging is not recorded per item.",
            drill="orders?product={product}"),
        "costs_rising": table("Ingredients whose price went up", [
            ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"), ("first", "First price paid", "ngwee"),
            ("last", "Latest price paid", "ngwee"), ("change", "Change", "percent"), ("used_in", "Used in", "text")],
            [m for m in price_moves if (m["change"] or 0) > 0],
            "Prices per unit from deliveries received in the period."),
    }
    return ctx.out("menu", kpis=cards, charts={"matrix": chart}, tables=tables, classes=dict(counts),
                   thresholds={"popularity_percent": pop_pct,
                               "contribution_percent": int(cm_factor * 100)})


def _refunded_products(db, p: Period) -> dict[str, int]:
    """Items on orders that had a refund in the period (refunds are against
    the order, not a line, so this counts every item on those orders)."""
    start, end = p.bounds()
    ids = select(Payment.order_id).where(Payment.is_refund.is_(True), Payment.created_at >= start,
                                         Payment.created_at < end)
    return {pid: int(n) for pid, n in db.execute(select(OrderLine.product_id, func.sum(OrderLine.quantity))
                                                  .where(OrderLine.order_id.in_(ids)).group_by(OrderLine.product_id)).all()}


def _ingredient_price_moves(db, p: Period) -> list[dict]:
    start, end = p.bounds()
    got = db.execute(select(PurchaseLine.ingredient_id, PurchaseLine.ingredient_name, PurchaseLine.unit,
                            PurchaseLine.unit_cost_ngwee, Purchase.received_at)
                     .join(Purchase, Purchase.id == PurchaseLine.purchase_id)
                     .where(Purchase.status == "received", Purchase.received_at >= start, Purchase.received_at < end)
                     .order_by(Purchase.received_at)).all()
    first, last, meta = {}, {}, {}
    for iid, name, unit, cost, _ in got:
        first.setdefault(iid, cost)
        last[iid] = cost
        meta[iid] = (name, unit)
    used = defaultdict(list)
    for iid, pname in db.execute(select(RecipeLine.ingredient_id, Product.name).join(
            Product, Product.id == RecipeLine.product_id)).all():
        used[iid].append(pname)
    out = [{"ingredient_id": iid, "ingredient": meta[iid][0], "unit": meta[iid][1], "first": first[iid],
            "last": last[iid], "change": pct(last[iid] - first[iid], first[iid]),
            "used_in": ", ".join(sorted(set(used[iid]))[:5])} for iid in first]
    return sorted(out, key=lambda r: -(r["change"] or 0))


# ---------------------------------------------------------------------------
# 5. Stock and food cost
# ---------------------------------------------------------------------------

def inventory(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    start, end = p.bounds()
    ings = {i.id: i for i in db.scalars(select(Ingredient)).all()}
    levels = {l.ingredient_id: l for l in db.scalars(select(StockLevel)).all()}
    moves = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # ingredient -> kind -> [qty, value]
    for iid, kind, qty, val in db.execute(select(StockMove.ingredient_id, StockMove.kind, func.sum(StockMove.quantity_milli),
                                                 func.sum(StockMove.value_ngwee))
                                          .where(StockMove.created_at >= start, StockMove.created_at < end)
                                          .group_by(StockMove.ingredient_id, StockMove.kind)).all():
        moves[iid][kind] = [int(qty), int(val)]
    # Days in which stock of each ingredient was at or below zero after a move.
    outs = dict(db.execute(select(StockMove.ingredient_id, func.count(func.distinct(cast(_local(StockMove.created_at), Date))))
                           .where(StockMove.created_at >= start, StockMove.created_at < end, StockMove.balance_milli <= 0)
                           .group_by(StockMove.ingredient_id)).all())
    rows = []
    for iid, ing in ings.items():
        m = moves.get(iid, {})
        level = levels.get(iid)
        on_hand = level.quantity_milli if level else 0
        theoretical = -m.get("sale", [0, 0])[0]
        wasted = -m.get("waste", [0, 0])[0]
        adjusted = m.get("adjustment", [0, 0])[0]
        bought = m.get("purchase", [0, 0])[0] - (-m.get("return", [0, 0])[0])
        actual = theoretical + wasted - adjusted  # a count that found less adds to what was used
        if not (theoretical or wasted or adjusted or bought or on_hand) and not ing.is_active:
            continue
        per_day = Decimal(theoretical) / p.days if p.days else Decimal(0)
        rows.append({
            "ingredient_id": iid, "ingredient": ing.name, "unit": ing.unit, "on_hand": on_hand,
            "value": int((Decimal(ing.cost_ngwee) * on_hand / 1000).to_integral_value()),
            "theoretical": theoretical, "actual": actual, "variance": actual - theoretical,
            "variance_value": -m.get("adjustment", [0, 0])[1],
            "variance_pct": pct(actual - theoretical, theoretical) if theoretical else None,
            "wasted": wasted, "waste_value": -m.get("waste", [0, 0])[1], "bought": bought,
            "days_left": float((Decimal(on_hand) / per_day).quantize(Decimal("0.1"))) if per_day > 0 and on_hand > 0 else None,
            "stockout_days": int(outs.get(iid, 0)), "used_per_day": int(per_day.to_integral_value()),
            "reorder": level.reorder_milli if level else 0,
        })
    used = [r for r in rows if r["theoretical"] > 0]
    used.sort(key=lambda r: -r["used_per_day"])
    third = max(1, len(used) // 3)
    fast = {r["ingredient_id"] for r in used[:third]}
    slow = {r["ingredient_id"] for r in used[-third:]} if len(used) >= 3 else set()
    for r in rows:
        r["movement"] = ("Dead stock" if r["on_hand"] > 0 and r["theoretical"] == 0 and r["bought"] == 0
                         else "Fast" if r["ingredient_id"] in fast else "Slow" if r["ingredient_id"] in slow else "")
    rows.sort(key=lambda r: -r["value"])
    counted_value = sum(r["value"] for r in rows if r["value"] > 0)
    waste_value = sum(r["waste_value"] for r in rows)
    variance_value = sum(r["variance_value"] for r in rows)
    sold_value = -sum(m.get("sale", [0, 0])[1] for m in moves.values())
    cards = [kpi("stock_value_counted", counted_value, None, "stock")]
    if ctx.can("analytics.finance"):
        b, bq = F.books(db, p), (F.books(db, q) if q else None)
        cards += [kpi("stock_value", b["stock_value"], bq["stock_value"] if bq else None, "journal?account=1200"),
                  kpi("food_cost_percent", pct(b["cogs"], b["revenue"]), pct(bq["cogs"], bq["revenue"]) if bq else None)]
        avg_stock = (b["stock_value"] + (bq["stock_value"] if bq else b["stock_value"])) / 2
        turnover = float((Decimal(b["cogs"]) / Decimal(avg_stock)).quantize(Decimal("0.01"))) if avg_stock > 0 else None
        cards.append({**kpi("cogs", turnover, None, label="Stock turnover"), "unit": "ratio",
                      "how": "Cost of food sold in the period divided by the average stock value in the books "
                             "(start and end). Higher means stock is used faster.", "good": "up"})
    cards += [kpi("waste", waste_value, None, "stock?move=waste", label="Wasted (store room)"),
              {**kpi("waste", variance_value, None, "stock?move=adjustment", label="Lost in counts"),
               "how": "Value of stock found missing when counted (counted and corrected), less any found extra."}]
    labels = db.scalars(select(UseByLabel).where(UseByLabel.status == "in_use")).all()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    expired = [l for l in labels if l.use_by < now]
    soon = [l for l in labels if now <= l.use_by < now + timedelta(hours=24)]
    if expired:
        ctx.warn(f"{len(expired)} use-by label(s) are past their time and still marked in use.", "critical", "/safety")
    big_var = [r for r in rows if r["variance_pct"] is not None and abs(r["variance_pct"]) >= 10 and r["theoretical"]]
    if big_var:
        ctx.warn(f"{len(big_var)} ingredient(s) used 10% or more away from what the recipes say "
                 f"({', '.join(r['ingredient'] for r in big_var[:4])}).", "warning")
    ctx.warn("Quantities are in each ingredient's own unit (kg, litre, piece, bottle ...). They are never added "
             "across ingredients; only money values are.", "info")
    tables = {
        "ingredients": table("Ingredients", [
            ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"), ("on_hand", "On hand", "qty"),
            ("value", "Value now", "ngwee"), ("theoretical", "Recipes say used", "qty"), ("actual", "Actually used", "qty"),
            ("variance", "Difference", "qty"), ("variance_pct", "Difference %", "percent"),
            ("wasted", "Wasted", "qty"), ("waste_value", "Waste value", "ngwee"), ("bought", "Bought", "qty"),
            ("days_left", "Days left", "count"), ("stockout_days", "Days at zero", "count"),
            ("movement", "Movement", "text")], rows,
            "Recipes say used comes from the recipes behind every paid order. Actually used adds waste and what "
            "counts found missing. Days left is stock on hand at the period's daily usage.",
            drill="stock?ingredient={ingredient_id}"),
        "price_trends": table("Purchase prices in the period", [
            ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"), ("first", "First price", "ngwee"),
            ("last", "Latest price", "ngwee"), ("change", "Change", "percent")], _ingredient_price_moves(db, p)),
        "use_by": table("Use-by labels", [("item", "Item", "text"), ("use_by", "Use by", "date"),
                                          ("state", "", "text")],
                        [{"item": l.item if hasattr(l, "item") else "", "use_by": l.use_by.isoformat(),
                          "state": "Past its time" if l in expired else "Within 24 hours"}
                         for l in expired + soon]),
    }
    waste_chart = sorted((r for r in rows if r["waste_value"]), key=lambda r: -r["waste_value"])[:10]
    charts = {"waste": series_chart("bar", "Most wasted by value", [r["ingredient"] for r in waste_chart],
                                    [{"name": "Waste", "values": [r["waste_value"] for r in waste_chart]}])}
    return ctx.out("inventory", kpis=cards, charts=charts, tables=tables,
                   extra={"sold_value": sold_value})


# ---------------------------------------------------------------------------
# 6. Expenses
# ---------------------------------------------------------------------------

FIXED = {"6100", "6700", "6800"}  # rent, licences, depreciation


def expenses(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    _books_warning(ctx)
    b, bq = F.books(db, p), (F.books(db, q) if q else None)
    t = F.till(db, p)
    names = {a.code: a.name for a in db.scalars(select(Account).where(Account.type == "expense")).all()}
    before = {r["code"]: r["amount"] for r in (bq["expenses_by_account"] if bq else [])}
    rows = []
    for r in b["expenses_by_account"]:
        prev = before.get(r["code"], 0) if bq else None
        rows.append({**r, "previous": prev, "change": pct(r["amount"] - prev, prev) if prev else None,
                     "kind": "Fixed" if r["code"] in FIXED else "Variable",
                     "of_sales": pct(r["amount"], b["revenue"])})
    for code, amount in before.items():
        if not any(r["code"] == code for r in rows):
            rows.append({"code": code, "name": names.get(code, code), "amount": 0, "previous": amount,
                         "change": -100.0, "kind": "Fixed" if code in FIXED else "Variable", "of_sales": None})
    fixed = sum(r["amount"] for r in rows if r["kind"] == "Fixed")
    waiting = db.execute(select(func.count(Expense.id), func.coalesce(func.sum(Expense.amount_ngwee), 0))
                         .where(Expense.status == "waiting")).one()
    if waiting[0]:
        ctx.warn(f"{waiting[0]} spending record(s) worth K{int(waiting[1]) / 100:,.2f} are waiting for approval and "
                 "are not in the books yet.", "warning", "/expenses")
    jumps = [r for r in rows if r["previous"] and r["change"] is not None and r["change"] >= 25 and r["amount"] >= 10000]
    for r in jumps[:3]:
        ctx.warn(f"{r['name']} is up {r['change']}% on the comparison period.", "warning")
    from app.services.analytics.targets import progress
    cards = [
        kpi("operating_expenses", b["operating_expenses"], bq["operating_expenses"] if bq else None, "expenses"),
        {**kpi("operating_expenses", pct(b["operating_expenses"], b["revenue"]),
               pct(bq["operating_expenses"], bq["revenue"]) if bq else None, label="Expenses to revenue"),
         "unit": "percent", "how": "Operating expenses as a share of revenue."},
        {**kpi("operating_expenses", fixed, None, label="Fixed costs"), "how": "Rent, licences and depreciation."},
        {**kpi("operating_expenses", b["operating_expenses"] - fixed, None, label="Variable costs"),
         "how": "Every other operating expense."},
    ]
    if ctx.can("analytics.people"):
        cards.append(kpi("payroll", b["payroll"], bq["payroll"] if bq else None, "journal?account=6000"))
    monthly = _monthly_expenses(db, p)
    tables = {"accounts": table("By kind of spending", [
        ("code", "Account", "text"), ("name", "Spending", "text"), ("kind", "Fixed or variable", "text"),
        ("amount", "This period", "ngwee"), ("previous", "Comparison", "ngwee"), ("change", "Change", "percent"),
        ("of_sales", "Of revenue", "percent")], sorted(rows, key=lambda r: -r["amount"]),
        "From the books. Payroll, food cost and waste are shown elsewhere and are not repeated here, so nothing is "
        "counted twice.", drill="journal?account={code}"),
        "recurring": table("Paid every month in the period", [("name", "Spending", "text"),
                                                               ("months", "Months", "count"),
                                                               ("average", "Average a month", "ngwee")],
                           monthly["recurring"])}
    charts = {"accounts": series_chart("bar", "Largest kinds of spending", [r["name"] for r in rows[:10]],
                                       [{"name": "This period", "values": [r["amount"] for r in rows[:10]]}],
                                       drill="journal?account={x}")}
    if monthly["chart"]:
        charts["monthly"] = monthly["chart"]
    return ctx.out("expenses", kpis=cards, charts=charts, tables=tables,
                   budget=progress(ctx, only=("expense_budget",)), extra={"orders": t["orders"]})


def _monthly_expenses(db, p: Period) -> dict:
    if p.days < 45:
        return {"chart": None, "recurring": []}
    months, per_code = [], defaultdict(dict)
    m = p.start.replace(day=1)
    while m <= p.end:
        nxt = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
        span = Period(max(m, p.start), min(nxt - timedelta(days=1), p.end), "")
        months.append(m.strftime("%b %Y"))
        for r in F.books(db, span)["expenses_by_account"]:
            per_code[(r["code"], r["name"])][m.strftime("%b %Y")] = r["amount"]
        m = nxt
    # Three named kinds and the rest as Other: more colours than that cannot be
    # told apart reliably, least of all by colour-blind readers.
    ranked = sorted(per_code, key=lambda k: -sum(per_code[k].values()))
    top, rest = ranked[:3], ranked[3:]
    series = [{"name": name, "values": [per_code[(c, name)].get(mo, 0) for mo in months]} for c, name in top]
    if rest:
        series.append({"name": "Other", "other": True,
                       "values": [sum(per_code[k].get(mo, 0) for k in rest) for mo in months]})
    chart = {"kind": "stacked", "title": "Spending by month", "unit": "ngwee", "x": months, "series": series}
    recurring = [{"name": name, "months": len(v), "average": div_ngwee(sum(v.values()), len(v))}
                 for (c, name), v in per_code.items() if len(v) == len(months) and len(months) >= 2]
    return {"chart": chart, "recurring": sorted(recurring, key=lambda r: -r["average"])}
