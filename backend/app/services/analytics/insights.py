"""Business insights: plain rules over the figures, each one explained.

Simple version: a set of checks a careful owner would make every week, run by
the system. "Sales went up but gross profit went down." "Refunds are twice
what they were." Each finding says what happened, the figures behind it, what
it was compared with, why it matters, a few possible reasons (clearly marked
as possibilities, not conclusions), what management might do, how urgent it
is, and where to look. No outside AI service is used and no business data
leaves the server.

Technical version: each rule is a function taking the period's figures and
returning zero or more Insight dictionaries. Figures are computed once per
request from figures.py and the section functions, so an insight can never
disagree with the screen it links to.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from app.models.menu import PriceChange
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx
from app.services.analytics.metrics import pct
from app.services.analytics.periods import Period, today

SEVERITY = {"high": 3, "medium": 2, "low": 1}


def insight(key, severity, title, what, figures, comparison, why, maybe, action, link):
    return {"key": key, "severity": severity, "title": title, "what": what, "figures": figures,
            "comparison": comparison, "why": why, "hypotheses": maybe, "action": action, "link": link}


def fig(label, value, unit="ngwee"):
    return {"label": label, "value": value, "unit": unit}


def _change(now, before):
    if before in (None, 0) or now is None:
        return None
    return float((Decimal(now - before) / abs(Decimal(before)) * 100).quantize(Decimal("0.1")))


def run(ctx: Ctx) -> list[dict]:
    db, p, q = ctx.db, ctx.period, ctx.prev
    out: list[dict] = []
    if not q:
        ctx.warn("Insights compare two periods; choose a comparison to see them.", "info")
        return out
    t, tq = F.till(db, p), F.till(db, q)
    cmp = f"{p.label} ({p.start:%d %b} to {p.end:%d %b}) against {q.label.lower()} ({q.start:%d %b} to {q.end:%d %b})"
    fin = ctx.can("analytics.finance")
    b = F.books(db, p) if fin else None
    bq = F.books(db, q) if fin else None

    # 1. Sales up, gross profit down.
    if fin and t["net_sales"] > tq["net_sales"] and b["gross_profit"] < bq["gross_profit"]:
        out.append(insight(
            "sales_up_profit_down", "high", "Sales went up but gross profit went down",
            "More was sold, but less was left after the cost of the food.",
            [fig("Net sales", t["net_sales"]), fig("Net sales before", tq["net_sales"]),
             fig("Gross profit", b["gross_profit"]), fig("Gross profit before", bq["gross_profit"]),
             fig("Gross margin", pct(b["gross_profit"], b["revenue"]), "percent"),
             fig("Gross margin before", pct(bq["gross_profit"], bq["revenue"]), "percent")], cmp,
            "Growth that earns less on each sale can hide a falling business.",
            ["Ingredient prices may have risen without menu prices following.",
             "The mix may have moved towards items that earn less.",
             "More discounts or waste may be eating into the margin."],
            "Look at Menu engineering for items with weak contribution, and at ingredient price rises.",
            "/analytics/menu"))

    # 2. Ingredient costs rising faster than menu prices.
    from app.services.analytics.sections_a import _ingredient_price_moves
    moves = [m for m in _ingredient_price_moves(db, p) if m["change"] is not None]
    start, end = p.bounds()
    menu_moves = db.execute(select(PriceChange.old_ngwee, PriceChange.new_ngwee).where(
        PriceChange.created_at >= start, PriceChange.created_at < end)).all()
    ing_avg = sum(m["change"] for m in moves) / len(moves) if moves else None
    menu_avg = (sum(float(Decimal(n - o) / o * 100) for o, n in menu_moves if o) / len(menu_moves)) if menu_moves else 0.0
    if ing_avg is not None and ing_avg >= 3 and ing_avg > menu_avg + 2:
        rising = sorted(moves, key=lambda m: -m["change"])[:4]
        out.append(insight(
            "costs_outpace_prices", "medium", "Ingredient costs rose faster than menu prices",
            f"Ingredients bought in the period rose {ing_avg:.1f}% on average; menu prices moved {menu_avg:.1f}%.",
            [fig(f"{m['ingredient']} ({m['unit']})", m["change"], "percent") for m in rising], p.label,
            "If costs keep rising and prices do not, every sale earns a little less.",
            ["Supplier prices may have gone up.", "A cheaper brand or size may no longer be available.",
             "Prices may have been chosen deliberately to hold customers."],
            "Review the items using these ingredients, the suppliers' prices, and whether a price review is due.",
            "/analytics/suppliers"))

    # 3. Weekends against weekdays.
    from app.services.analytics.sections_a import daily_net_sales
    daily = daily_net_sales(db, p)
    wd = [v for i, v in enumerate(daily) if (p.start.weekday() + i) % 7 < 5]
    we = [v for i, v in enumerate(daily) if (p.start.weekday() + i) % 7 >= 5]
    if wd and we and sum(wd) > 0 and sum(we) > 0 and len(wd) >= 3:
        wd_avg, we_avg = Decimal(sum(wd)) / len(wd), Decimal(sum(we)) / len(we)
        if we_avg >= wd_avg * Decimal("1.3") or wd_avg >= we_avg * Decimal("1.3"):
            busier = "weekends" if we_avg > wd_avg else "weekdays"
            out.append(insight(
                "weekend_weekday", "low", f"Sales are much higher on {busier}",
                f"An average {'weekend' if busier == 'weekends' else 'weekday'} day sells "
                f"{float(max(we_avg, wd_avg) / min(we_avg, wd_avg)):.1f} times the other.",
                [fig("Average weekday", int(wd_avg)), fig("Average weekend day", int(we_avg))], p.label,
                "Staffing, prep and stock that suit one kind of day may not suit the other.",
                ["Mall footfall differs between weekdays and weekends.", "Opening hours differ on Sunday."],
                "Compare the rota and prep quantities with the busier days.", "/analytics/sales"))

    # 4. Payroll up while revenue flat.
    if fin and ctx.can("analytics.people") and bq["payroll"]:
        pay_ch, rev_ch = _change(b["payroll"], bq["payroll"]), _change(b["revenue"], bq["revenue"])
        if pay_ch is not None and pay_ch >= 10 and (rev_ch is None or rev_ch < 3):
            out.append(insight(
                "payroll_up_revenue_flat", "medium", "Payroll rose while revenue did not",
                f"Payroll is up {pay_ch}% and revenue {'is up only ' + str(rev_ch) + '%' if rev_ch is not None else 'did not grow'}.",
                [fig("Payroll", b["payroll"]), fig("Payroll before", bq["payroll"]), fig("Revenue", b["revenue"]),
                 fig("Revenue before", bq["revenue"])], cmp,
                "Labour is usually the largest cost after food.",
                ["New staff may have started ahead of expected growth.", "Overtime may have been approved.",
                 "A payroll for part of the comparison period may not have been approved yet."],
                "Compare the rota with demand by hour on the People screen.", "/analytics/people"))

    # 5. Waste over its target, and 12. behind the monthly sales target.
    from app.services.analytics.targets import progress
    for row in progress(ctx, only=("waste_month", "revenue_month", "food_cost", "expense_budget")):
        if row["on_track"] is not False:
            continue
        if row["metric"] == "waste_month":
            out.append(insight("waste_over_target", "medium", "Waste is over its target",
                               "Stock written off as waste is above the target the owners set.",
                               [fig("Wasted", row["actual"]), fig("Target for the period", row["target"])], p.label,
                               "Waste is money spent on food nobody paid for.",
                               ["Over-preparation for quiet days.", "Stock past its use-by.", "Breakages or spills."],
                               "Look at the most wasted items on the Stock screen.", "/analytics/inventory"))
        elif row["metric"] == "revenue_month":
            out.append(insight("behind_sales_target", "high", "Behind the sales target",
                               f"Net sales are {row['achieved']}% of the target for the period.",
                               [fig("Net sales", row["actual"]), fig("Target for the period", row["target"]),
                                fig("Still to reach", row["remaining"])], p.label,
                               "The month's plan, and what it pays for, rests on this target.",
                               ["Quieter trading days than planned.", "The target may have been set high."],
                               "Look at Sales for the days and hours that fell short.", "/analytics/sales"))
        elif row["metric"] == "food_cost":
            out.append(insight("food_cost_over_target", "high", "Food cost is above its target",
                               "Ingredients are taking a bigger share of revenue than the owners planned.",
                               [fig("Food cost", row["actual"] / 10, "percent"),
                                fig("Target", row["target"] / 10, "percent")], p.label,
                               "Each point of food cost over target comes straight off profit.",
                               ["Ingredient prices rose.", "Portions are larger than the recipes.",
                                "Waste or unrecorded use."], "Check consumption against recipes on the Stock screen.",
                               "/analytics/inventory"))
        elif row["metric"] == "expense_budget":
            out.append(insight("over_budget", "medium", "Spending is over budget",
                               "Operating expenses are above the budget for the period.",
                               [fig("Spent", row["actual"]), fig("Budget", row["target"])], p.label,
                               "Spending over budget reduces profit unless sales rise to match.",
                               ["A one-off repair or purchase.", "A price rise from a utility or landlord."],
                               "Look at the largest kinds of spending on the Expenses screen.", "/analytics/expenses"))

    # 6. Popular items that earn little.
    from app.services.analytics.sections_a import _product_rows
    rows = _product_rows(ctx)
    known = [r for r in rows if r["unit_contribution"] is not None]
    if known:
        total_qty = sum(r["quantity"] for r in rows)
        avg_cm = Decimal(sum(r["contribution"] for r in known)) / max(sum(r["quantity"] for r in known), 1)
        weak = [r for r in known if r["quantity"] >= Decimal(total_qty) / len(rows) and r["unit_contribution"] < avg_cm * Decimal("0.7")]
        if weak:
            out.append(insight(
                "popular_weak_margin", "medium", "Popular items with a weak contribution",
                f"{len(weak)} item(s) sell well but earn well below the menu's average each.",
                [fig(f"{r['product']}: contribution each", r["unit_contribution"]) for r in weak[:4]]
                + [fig("Menu average", int(avg_cm))], p.label,
                "Selling a lot of something that earns little keeps the kitchen busy without much to show for it.",
                ["The price has not moved while its ingredients have.", "The portion may be generous.",
                 "It may be priced to bring customers in, on purpose."],
                "Review price, portion or recipe cost. Nothing is changed automatically.", "/analytics/menu"))

    # 8. Refunds unusually high.
    if t["refunds"] and t["gross_sales"]:
        now_rate, before_rate = Decimal(t["refunds"]) / t["gross_sales"], (
            Decimal(tq["refunds"]) / tq["gross_sales"] if tq["gross_sales"] else Decimal(0))
        if t["refund_count"] >= 3 and (now_rate >= before_rate * 2 or now_rate >= Decimal("0.02")):
            out.append(insight(
                "refunds_high", "high" if now_rate >= Decimal("0.05") else "medium", "Refunds are unusually high",
                f"Refunds came to {float(now_rate * 100):.1f}% of gross sales, against {float(before_rate * 100):.1f}% before.",
                [fig("Refunds", t["refunds"]), fig("Refunds given", t["refund_count"], "count"),
                 fig("Refunds before", tq["refunds"])], cmp,
                "Every refund is a sale lost and usually an unhappy customer.",
                ["A problem with one item or a supplier's batch.", "Payment errors at the till.",
                 "Mistakes in taking orders at busy times."],
                "Look at refund reasons and who gave them on Loss prevention. A pattern is a question, not an accusation.",
                "/analytics/loss"))

    # 9. Kitchen slower at peak.
    from app.services.analytics.sections_b import kitchen
    k = kitchen(Ctx(db, p, None, ctx.user, ctx.codes))
    by_hour = k["charts"]["time_by_hour"]["series"][0]["values"]
    load = k["charts"]["load"]["series"][0]["values"]
    pairs = [(l, m) for l, m in zip(load, by_hour) if m is not None]
    if len(pairs) >= 4:
        pairs.sort(key=lambda x: -x[0])
        peak = pairs[: max(1, len(pairs) // 4)]
        rest = pairs[len(peak):]
        peak_avg = sum(m for _, m in peak) / len(peak)
        rest_avg = sum(m for _, m in rest) / len(rest)
        if peak_avg > k["target_minutes"] and peak_avg >= rest_avg * 1.3:
            out.append(insight(
                "kitchen_peak", "medium", "The kitchen slows down at its busiest hours",
                f"Tickets take {peak_avg:.1f} minutes on average in the busiest hours, against {rest_avg:.1f} otherwise.",
                [fig("Busiest hours", round(peak_avg, 1), "minutes"), fig("Other hours", round(rest_avg, 1), "minutes"),
                 fig("Target", k["target_minutes"], "minutes")], p.label,
                "Slow service at the peak is when most customers see it.",
                ["Too few people on the line at the peak.", "Prep not finished before the rush.",
                 "One station holding up the rest."], "Compare the rota with the busiest hours; look at the slowest items.",
                "/analytics/kitchen"))

    # 10. Consumption above what recipes say.
    from app.services.analytics.sections_a import inventory
    inv = inventory(Ctx(db, p, None, ctx.user, ctx.codes))
    over = [r for r in inv["tables"]["ingredients"]["rows"]
            if r["variance_pct"] is not None and r["variance_pct"] >= 10 and r["theoretical"]]
    if over:
        out.append(insight(
            "consumption_over_recipe", "medium", "More stock used than the recipes account for",
            f"{len(over)} ingredient(s) were used at least 10% more than the recipes of what was sold say.",
            [fig(f"{r['ingredient']} over recipe", r["variance_pct"], "percent") for r in over[:5]], p.label,
            "Unexplained use is food paid for and not sold.",
            ["Portions larger than the recipe.", "Waste not recorded as waste.", "A recipe that is out of date.",
             "Counting mistakes."], "Check the recipe, the portion and the count for these ingredients.",
            "/analytics/inventory"))

    # 11 and 13. Things left unresolved.
    if fin:
        from app.models.sales import Shift
        open_diff = db.scalar(select(func.count(Shift.id)).where(Shift.variance_ngwee != 0, Shift.reviewed_by.is_(None),
                                                                 Shift.closed_at.is_not(None))) or 0
        if open_diff:
            out.append(insight("till_differences", "medium", "Till count differences are waiting for review",
                               f"{open_diff} till count(s) with a difference have not been reviewed.",
                               [fig("Waiting for review", open_diff, "count")], "Now",
                               "An unreviewed difference is money unaccounted for.",
                               ["Change given wrongly.", "A payment recorded under the wrong method."],
                               "Review them on the Tills screen.", "/shifts"))
        tasks = F.unposted(db)
        if tasks:
            out.append(insight("accounting_tasks", "high", "Postings missing from the books",
                               f"{len(tasks)} sale, refund or stock posting(s) failed and are not in the books.",
                               [fig("Missing postings", len(tasks), "count")], "Now",
                               "Profit and stock figures for those days are incomplete until they are put right.",
                               ["A missing account in the chart.", "A temporary database problem."],
                               "Retry or resolve them under Spending, Month end.", "/expenses"))

    # Discounts rising.
    if tq["gross_sales"] and t["gross_sales"]:
        d_now, d_before = Decimal(t["discounts"]) / t["gross_sales"], Decimal(tq["discounts"]) / tq["gross_sales"]
        if d_now >= Decimal("0.05") and d_now >= d_before * Decimal("1.5"):
            out.append(insight("discounts_rising", "medium", "Discounts are taking a bigger share of sales",
                               f"Discounts were {float(d_now * 100):.1f}% of gross sales, up from {float(d_before * 100):.1f}%.",
                               [fig("Discounts", t["discounts"]), fig("Discounts before", tq["discounts"])], cmp,
                               "Discounts come straight off profit.",
                               ["A promotion running.", "More stamp-card rewards claimed.", "More till discounts given."],
                               "See discounts by person and reason on Loss prevention.", "/analytics/loss"))

    out.sort(key=lambda i: -SEVERITY[i["severity"]])
    return out


def section(ctx: Ctx) -> dict:
    found = run(ctx)
    return ctx.out("insights", insights=found,
                   note="Each insight comes from a fixed rule over the figures. Possible explanations are only "
                        "possibilities: they are there to help look, not to conclude.")


def month_so_far() -> Period:
    t = today()
    return Period(t.replace(day=1), t, "This month")
