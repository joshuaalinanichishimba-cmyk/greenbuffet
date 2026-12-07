"""Business analytics: are the figures right?

    python -m pytest tests/test_analytics.py

Part 1 builds a small, known week of trade through the real API (orders, a
discount, a refund two days later, a mobile money payment still waiting, a
cancelled order), then moves those synthetic records into an empty week in
the past, so nothing else in the test database is in that week. Every
expected figure is worked out by hand from what was sold, or read straight
from the journal lines with plain SQL written here, not from the analytics
code. Part 2 checks the analytics figures for the current month against the
POS tables and the existing accounting statements. Part 3 covers
permissions, targets, alerts, exports, forecasts and missing data.

Only the isolated test database is touched (the guard in safety.py checks
this before the session, and setup checks the database name again).
"""
import csv
import io
import random
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.core.database import engine
from test_money_flows import OWNER, api, login, make_user, order, pay

LUSAKA = timezone(timedelta(hours=2))
PRICE = 5000


def _empty_week(conn) -> date:
    rnd = random.Random()
    for _ in range(50):
        monday = date(2012, 1, 2) + timedelta(weeks=rnd.randrange(0, 500))
        busy = conn.execute(text(
            "SELECT (SELECT count(*) FROM orders WHERE paid_at >= :a AND paid_at < :b) + "
            "(SELECT count(*) FROM journal_entries WHERE entry_date >= :d1 AND entry_date <= :d2) + "
            "(SELECT count(*) FROM payments WHERE created_at >= :a AND created_at < :b)"),
            {"a": datetime(monday.year, monday.month, monday.day, tzinfo=LUSAKA) - timedelta(days=7),
             "b": datetime(monday.year, monday.month, monday.day, tzinfo=LUSAKA) + timedelta(days=7),
             "d1": monday - timedelta(days=7), "d2": monday + timedelta(days=6)}).scalar()
        if not busy:
            return monday
    raise RuntimeError("No empty week found for the analytics scenario")


def _move(conn, number: str, when: datetime, refund_when: datetime | None = None):
    """Moves one synthetic order and everything made from it to `when`."""
    oid = conn.execute(text("SELECT id FROM orders WHERE number = :n"), {"n": number}).scalar()
    conn.execute(text("UPDATE orders SET created_at = :w, paid_at = CASE WHEN paid_at IS NULL THEN NULL ELSE :w END, "
                      "cancelled_at = CASE WHEN cancelled_at IS NULL THEN NULL ELSE :w END WHERE id = :o"),
                 {"w": when, "o": oid})
    conn.execute(text("UPDATE payments SET created_at = :w WHERE order_id = :o AND is_refund = false"), {"w": when, "o": oid})
    conn.execute(text("UPDATE kitchen_items SET created_at = :w WHERE order_id = :o"), {"w": when, "o": oid})
    conn.execute(text("UPDATE stock_moves SET created_at = :w WHERE reference = :n"), {"w": when, "n": number})
    conn.execute(text("UPDATE journal_entries SET entry_date = :d WHERE reference = :n"),
                 {"d": when.astimezone(LUSAKA).date(), "n": number})
    if refund_when:
        conn.execute(text("UPDATE payments SET created_at = :w WHERE order_id = :o AND is_refund = true"),
                     {"w": refund_when, "o": oid})
        conn.execute(text("UPDATE journal_entries SET entry_date = :d WHERE reference LIKE :n"),
                     {"d": refund_when.astimezone(LUSAKA).date(), "n": f"{number}-R%"})


@pytest.fixture(scope="module")
def week():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 50000}).status_code == 201
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["price_ngwee"] == PRICE and not p["option_groups"])
    t = cashier["token"]
    o1 = order(t, drink, qty=2).json()
    assert pay(t, o1["id"], method="cash", amount_ngwee=10000).json()["status"] == "paid"
    # A discount is typed by the owner, who may give any discount.
    o2 = api("POST", "/sales/orders", owner, key=True, json={
        "order_type": "takeaway", "discount_ngwee": 1500, "discount_reason": "Regular customer",
        "lines": [{"product_id": drink["id"], "quantity": 3, "options": []}]}).json()
    assert o2["total_ngwee"] == 13500, o2
    assert pay(owner, o2["id"], method="cash", amount_ngwee=13500).json()["status"] == "paid"
    o3 = order(t, drink, qty=1).json()
    paid3 = pay(t, o3["id"], method="mtn", amount_ngwee=5000, reference="AN" + uuid.uuid4().hex[:8]).json()
    assert paid3["payments"][-1]["status"] == "pending"
    o4 = order(t, drink, qty=1).json()
    assert api("POST", f"/sales/orders/{o4['id']}/cancel", owner, json={"reason": "Customer left"}).status_code == 200
    refund = api("POST", f"/sales/orders/{o1['id']}/refund", owner, key=True,
                 json={"method": "cash", "amount_ngwee": 2000, "reason": "Cold drink"})
    assert refund.status_code == 200, refund.text

    with engine.begin() as conn:
        assert conn.execute(text("SELECT current_database()")).scalar().startswith("greenbuffet_test_")
        monday = _empty_week(conn)
        tuesday_noon = datetime(monday.year, monday.month, monday.day, 12, 15, tzinfo=LUSAKA) + timedelta(days=1)
        thursday = tuesday_noon + timedelta(days=2, hours=-2)
        _move(conn, o1["number"], tuesday_noon, refund_when=thursday)
        for o in (o2, o3, o4):
            _move(conn, o["number"], tuesday_noon)
        books = dict(conn.execute(text(
            "SELECT a.code, sum(l.credit_ngwee) - sum(l.debit_ngwee) FROM journal_lines l "
            "JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id "
            "WHERE e.status = 'posted' AND e.entry_date BETWEEN :a AND :b GROUP BY a.code"),
            {"a": monday, "b": monday + timedelta(days=6)}).all())
    return {"owner": owner, "cashier": cashier, "monday": monday, "orders": (o1, o2, o3, o4), "books": books,
            "params": {"period": "custom", "start": monday.isoformat(),
                       "end": (monday + timedelta(days=6)).isoformat()}}


def section(token, key, **params):
    r = api("GET", f"/analytics/sections/{key}", token, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def card(data, label):
    return next(k for k in data["kpis"] if k["label"] == label)


# ---- Part 1: a known week ----------------------------------------------------

def test_till_figures_match_the_hand_worked_week(week):
    s = section(week["owner"], "sales", **week["params"])
    # 6 drinks at K50 on paid orders; K15 discount; K20 refunded; K50 waiting.
    assert card(s, "Net sales")["value"] == 30000 - 1500 - 2000 - 5000
    assert card(s, "Completed orders")["value"] == 3
    assert card(s, "Average order value")["value"] == (30000 - 1500) // 3
    assert card(s, "Discounts")["value"] == 1500
    assert card(s, "Refunds")["value"] == 2000
    assert card(s, "Cancelled orders")["value"] == 1
    assert s["extra"]["gross_sales"] == 30000
    assert any("waiting for confirmation" in w["text"] for w in s["warnings"])


def test_comparison_with_an_empty_week_is_not_a_percentage(week):
    s = section(week["owner"], "overview", **week["params"])
    net = card(s, "Net sales")
    assert net["previous"] == 0 and net["change"]["percent"] is None and net["verdict"] == "good"
    assert card(s, "Refunds")["verdict"] == "bad"  # a rise in refunds is never shown as good


def test_heatmap_weekday_and_methods(week):
    s = section(week["owner"], "sales", **week["params"])
    heat = s["charts"]["heatmap"]
    row = heat["values"][1]  # Tuesday
    assert row[heat["x"].index("12:00")] == 28500
    assert sum(sum(r) for r in heat["values"]) == 28500
    assert s["charts"]["weekday"]["series"][0]["values"][1] == 28500
    methods = {r["key"]: r for r in s["tables"]["methods"]["rows"]}
    assert methods["cash"]["taken"] == 23500 and methods["cash"]["refunded"] == 2000 and methods["cash"]["net"] == 21500
    assert methods["mtn"]["pending"] == 5000 and methods["mtn"]["net"] == 0


def test_book_figures_equal_the_journal_lines(week):
    p = section(week["owner"], "profitability", **week["params"])
    b = week["books"]
    revenue = sum(int(b.get(c, 0)) for c in ("4000", "4100", "4200"))
    cogs = -int(b.get("5000", 0))
    assert revenue > 0
    assert card(p, "Revenue (books)")["value"] == revenue
    assert card(p, "Cost of food sold")["value"] == cogs
    assert card(p, "Gross profit")["value"] == revenue - cogs - (-int(b.get("5100", 0)))


def test_drill_down_adds_up_to_the_figure(week):
    params = week["params"]
    orders = api("GET", "/analytics/drill/orders", week["owner"], params=params).json()
    assert orders["total"] == 3 and orders["sum_ngwee"] == 28500
    refunds = api("GET", "/analytics/drill/refunds", week["owner"], params=params).json()
    assert refunds["total"] == 1 and refunds["sum_ngwee"] == 2000
    pending = api("GET", "/analytics/drill/pending", week["owner"], params=params).json()
    assert pending["sum_ngwee"] == 5000
    tuesday = (week["monday"] + timedelta(days=1)).isoformat()
    noon = api("GET", "/analytics/drill/orders", week["owner"], params={**params, "dow": "Tue", "hour": "12:00"}).json()
    assert noon["total"] == 3
    day = api("GET", "/analytics/drill/orders", week["owner"], params={"day": tuesday}).json()
    assert day["total"] == 3
    cancelled = api("GET", "/analytics/drill/orders", week["owner"], params={**params, "cancelled": True}).json()
    assert cancelled["total"] == 1


def test_menu_counts_and_refunds(week):
    m = section(week["owner"], "menu", **week["params"])
    rows = m["tables"]["items"]["rows"]
    assert len(rows) == 1 and rows[0]["quantity"] == 6
    assert rows[0]["discount"] == 1500
    assert rows[0]["refunds"] == 2  # the two drinks on the refunded order


def test_loss_prevention_counts(week):
    s = section(week["owner"], "loss", **week["params"])
    assert card(s, "Refunds given")["value"] == 1
    reasons = s["tables"]["reasons"]["rows"]
    assert reasons[0]["reason"] == "Cold drink" and reasons[0]["value"] == 2000
    assert card(s, "Orders with a till discount")["value"] == round(100 / 3, 1)


# ---- Part 2: the current month against the POS and the statements ----------

def test_this_month_matches_pos_tables_and_statements():
    owner = login(**OWNER)
    s = section(owner, "overview", period="this_month")
    start = date.today().replace(day=1)
    a = datetime(start.year, start.month, 1, tzinfo=LUSAKA)
    end = datetime.now(LUSAKA).date() + timedelta(days=1)
    b = datetime(end.year, end.month, end.day, tzinfo=LUSAKA)
    with engine.connect() as conn:
        gross, after = conn.execute(text("SELECT coalesce(sum(subtotal_ngwee),0), coalesce(sum(total_ngwee),0) "
                                         "FROM orders WHERE status='paid' AND paid_at >= :a AND paid_at < :b"),
                                    {"a": a, "b": b}).one()
        refunds = conn.execute(text("SELECT coalesce(sum(amount_ngwee),0) FROM payments WHERE is_refund AND "
                                    "status <> 'failed' AND created_at >= :a AND created_at < :b"), {"a": a, "b": b}).scalar()
        pending = conn.execute(text("SELECT coalesce(sum(p.amount_ngwee),0) FROM payments p JOIN orders o ON "
                                    "o.id = p.order_id WHERE NOT p.is_refund AND p.status='pending' AND "
                                    "o.status='paid' AND o.paid_at >= :a AND o.paid_at < :b"), {"a": a, "b": b}).scalar()
    assert card(s, "Gross sales")["value"] == gross
    assert card(s, "Net sales")["value"] == after - refunds - pending
    # Net profit is the statement's profit for the same dates. Gross profit
    # differs only by cash over and short (4900), which the statement counts
    # as income and analytics keeps out of sales revenue.
    with engine.connect() as conn:
        future = conn.execute(text("SELECT count(*) FROM journal_entries WHERE entry_date > :t AND entry_date <= :e"),
                              {"t": datetime.now(LUSAKA).date(), "e": start.replace(day=28) + timedelta(days=4)}).scalar()
    if not future:
        pnl = api("GET", "/books/profit-and-loss", owner, params={"month": start.strftime("%Y-%m")}).json()
        assert card(s, "Net profit")["value"] == pnl["profit_ngwee"]
        over_short = sum(r["amount_ngwee"] for r in pnl["income"] if r["code"] == "4900")
        assert card(s, "Gross profit")["value"] == pnl["gross_profit_ngwee"] - over_short


def test_every_section_and_period_answers():
    owner = login(**OWNER)
    meta = api("GET", "/analytics/meta", owner).json()
    for sec in meta["sections"]:
        for period in ("today", "this_week", "last_month", "this_quarter"):
            r = api("GET", f"/analytics/sections/{sec['key']}", owner, params={"period": period, "compare": "last_year"})
            assert r.status_code == 200, (sec["key"], period, r.text[:200])
    bad = api("GET", "/analytics/sections/sales", owner, params={"period": "custom", "start": "2026-02-10",
                                                                  "end": "2026-02-01"})
    assert bad.status_code == 422


# ---- Part 3: permissions, targets, alerts, exports, forecasts ---------------

def test_who_sees_what():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    analyst = make_user(owner, "analyst")
    manager = make_user(owner, "manager")
    assert api("GET", "/analytics/sections/sales", cashier["token"]).status_code == 403
    assert api("GET", "/analytics/sections/profitability", manager["token"]).status_code == 403
    assert api("GET", "/analytics/sections/kitchen", manager["token"]).status_code == 200
    assert api("GET", "/analytics/sections/profitability", analyst["token"]).status_code == 200
    # The analyst reads; they change nothing.
    a = analyst["token"]
    assert api("POST", "/analytics/targets", a, json={"metric": "revenue_month", "value": 1,
                                                      "effective_from": date.today().isoformat(),
                                                      "reason": "Trying"}).status_code == 403
    products = api("GET", "/menu/products", owner).json()
    assert api("PATCH", f"/menu/products/{products[0]['id']}", a, json={"price_ngwee": 1}).status_code in (403, 405)
    assert api("GET", "/admin/roles", a).status_code == 403
    assert api("GET", "/books/journal", a).status_code == 403
    assert api("POST", "/sales/shifts", a, key=True, json={"float_ngwee": 0}).status_code == 403
    # Customer names are hidden without customer access.
    c = section(a, "customers", period="this_year")
    assert all(r["customer"].startswith("Customer ") for r in c["tables"]["top"]["rows"])


def test_targets_keep_history_and_never_reach_back():
    owner = login(**OWNER)
    business_today = datetime.now(LUSAKA).date()
    yesterday = (business_today - timedelta(days=1)).isoformat()
    past = api("POST", "/analytics/targets", owner, json={"metric": "average_order", "value": 9000,
                                                          "effective_from": yesterday, "reason": "Back-dating"})
    assert past.status_code == 422
    first = api("POST", "/analytics/targets", owner, json={"metric": "average_order", "value": 9000,
                                                           "effective_from": business_today.isoformat(),
                                                           "reason": "Owners' plan for the month"})
    second = api("POST", "/analytics/targets", owner, json={"metric": "average_order", "value": 9500,
                                                            "effective_from": business_today.isoformat(),
                                                            "reason": "Raised after review"})
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    t = section(owner, "targets", period="today")
    assert [c["value"] for c in t["changes"] if c["metric"] == "average_order"][:2] == [9500, 9000]
    row = next(r for r in t["progress"] if r["metric"] == "average_order")
    assert row["target"] == 9500
    # A past period has no target: the change does not reach back.
    old = section(owner, "targets", period="last_month")
    assert not any(r["metric"] == "average_order" for r in old["progress"])


def test_alerts_are_raised_once_and_can_be_closed():
    owner = login(**OWNER)
    api("POST", "/analytics/alerts/check", owner)
    again = api("POST", "/analytics/alerts/check", owner).json()
    assert again["raised"] == []
    listed = api("GET", "/analytics/alerts", owner).json()
    with engine.connect() as conn:
        dupes = conn.execute(text("SELECT count(*) FROM (SELECT rule_key, period_key FROM analytics_alerts "
                                  "GROUP BY rule_key, period_key HAVING count(*) > 1) d")).scalar()
    assert dupes == 0
    if listed:
        a = listed[0]
        if a["status"] == "open":
            assert api("POST", f"/analytics/alerts/{a['id']}/acknowledge", owner).status_code == 200
        assert api("POST", f"/analytics/alerts/{a['id']}/resolve", owner, json={"note": "x"}).status_code == 422
        assert api("POST", f"/analytics/alerts/{a['id']}/resolve", owner,
                   json={"note": "Looked into it with the manager"}).status_code == 200


def test_exports_carry_their_context(week):
    owner = week["owner"]
    r = api("GET", "/analytics/sections/sales/download", owner, params={**week["params"], "fmt": "csv"})
    assert r.status_code == 200
    body = r.content.decode("utf-8-sig")
    assert "The Green Buffet" in body and "Currency: ZMW" in body and "Period:" in body and "Data note:" in body
    rows = list(csv.reader(io.StringIO(body)))
    assert any(row and row[0] == "Net sales" and row[1] == "215.0" for row in rows)
    for fmt in ("pdf", "xlsx"):
        assert api("GET", "/analytics/reports/weekly-review/download", owner,
                   params={**week["params"], "fmt": fmt}).status_code == 200
    manager = make_user(owner, "manager")
    assert api("GET", "/analytics/reports/monthly-review/download", manager["token"],
               params={"fmt": "csv"}).status_code == 403  # profitability is not theirs to export


def test_forecast_shows_its_method_and_history():
    owner = login(**OWNER)
    f = section(owner, "forecast")
    assert "not a guarantee" in f["method"]
    history = next(k for k in f["kpis"] if k["key"] == "forecast_history")["value"]
    week = next(k for k in f["kpis"] if k["key"] == "forecast_week")["value"]
    if history < 3:
        assert week is None and any("Forecasts need" in w["text"] for w in f["warnings"])


def test_missing_cost_is_unknown_not_zero(week):
    owner = week["owner"]
    m = section(owner, "menu", period="this_year")
    for r in m["tables"]["items"]["rows"]:
        if not r["cost_known"]:
            assert r["cost"] is None and r["contribution"] is None and r["class"] is None


def test_analytics_reads_cannot_write():
    from sqlalchemy.exc import DBAPIError
    from app.api.v1.analytics import read_db
    gen = read_db()
    db = next(gen)
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE settings SET value = value WHERE key = 'business.name'"))
    gen.close()


def test_periods():
    from app.services.analytics.periods import comparison, resolve
    on = date(2026, 3, 10)
    p = resolve("this_month", on=on)
    assert (p.start, p.end) == (date(2026, 3, 1), on)
    q = comparison(p, "this_month")
    assert (q.start, q.end) == (date(2026, 2, 1), date(2026, 2, 10))
    lw = resolve("last_week", on=on)
    assert lw.start.weekday() == 0 and lw.days == 7 and lw.end < on
    ly = comparison(resolve("this_year", on=on), "this_year")
    assert ly.start == date(2025, 1, 1) and ly.end == date(2025, 3, 10)
    c = resolve("custom", date(2026, 1, 1), date(2026, 1, 10))
    assert comparison(c, "custom").end == date(2025, 12, 31)


# ---- Part 4: a large year -----------------------------------------------------

PERF_YEAR = 2011
PERF_ORDERS = 20000


def _ensure_large_year():
    """Copies one real paid order (and its lines) 20,000 times across 2011,
    once. Synthetic, in the isolated test database, in a year nothing else
    uses."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT current_database()")).scalar().startswith("greenbuffet_test_")
        have = conn.execute(text("SELECT count(*) FROM orders WHERE number LIKE 'PERF-%'")).scalar()
        if have >= PERF_ORDERS:
            _ensure_payments(conn)
            return
        src = conn.execute(text("SELECT id FROM orders WHERE status='paid' AND offline_id IS NULL AND number NOT LIKE "
                                "'PERF-%' ORDER BY paid_at DESC LIMIT 1")).scalar()
        cols = [c for (c,) in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='orders' ORDER BY ordinal_position"))]
        over = {"id": "md5('perf' || g)::varchar(32)", "number": "'PERF-' || g",
                "created_at": f"timestamptz '{PERF_YEAR}-01-01 06:00+02' + (g * interval '26 minutes')",
                "paid_at": f"timestamptz '{PERF_YEAR}-01-01 06:00+02' + (g * interval '26 minutes')",
                "offline_id": "NULL", "customer_id": "NULL", "shift_id": "NULL"}
        sel = ", ".join(over.get(c, c) for c in cols)
        conn.execute(text(f"INSERT INTO orders ({', '.join(cols)}) SELECT {sel} FROM orders, "
                          f"generate_series({have + 1}, {PERF_ORDERS}) g WHERE orders.id = :src"), {"src": src})
        lcols = [c for (c,) in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='order_lines' ORDER BY ordinal_position"))]
        lover = {"id": "md5('perfline' || g || l.id)::varchar(32)", "order_id": "md5('perf' || g)::varchar(32)"}
        lsel = ", ".join(lover.get(c, "l." + c) for c in lcols)
        conn.execute(text(f"INSERT INTO order_lines ({', '.join(lcols)}) SELECT {lsel} FROM order_lines l, "
                          f"generate_series({have + 1}, {PERF_ORDERS}) g WHERE l.order_id = :src"), {"src": src})
        _ensure_payments(conn)


def _ensure_payments(conn):
    """Each synthetic order gets the payment its source order had, so the
    copies are whole sales (paid in full), not orders that look unpaid to
    the IT integrity checks."""
    missing = conn.execute(text("SELECT count(*) FROM orders o WHERE o.number LIKE 'PERF-%' AND NOT EXISTS "
                                "(SELECT 1 FROM payments p WHERE p.order_id = o.id)")).scalar()
    if not missing:
        return
    pcols = [c for (c,) in conn.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='payments' ORDER BY ordinal_position"))]
    over = {"id": "md5('perfpay' || o.id)::varchar(32)", "order_id": "o.id", "created_at": "o.paid_at",
            "shift_id": "NULL", "method": "'cash'", "status": "'confirmed'", "is_refund": "false",
            "amount_ngwee": "o.total_ngwee", "reference": "''", "tendered_ngwee": "NULL", "change_ngwee": "NULL"}
    sel = ", ".join(over.get(c, "p." + c) for c in pcols)
    src_pay = conn.execute(text("SELECT id FROM payments WHERE is_refund = false AND status = 'confirmed' LIMIT 1")).scalar()
    conn.execute(text(f"INSERT INTO payments ({', '.join(pcols)}) SELECT {sel} FROM orders o, payments p "
                      "WHERE o.number LIKE 'PERF-%' AND p.id = :src AND NOT EXISTS "
                      "(SELECT 1 FROM payments x WHERE x.order_id = o.id)"), {"src": src_pay})


def test_a_year_of_twenty_thousand_orders_answers_quickly():
    import time
    _ensure_large_year()
    owner = login(**OWNER)
    params = {"period": "custom", "start": f"{PERF_YEAR}-01-01", "end": f"{PERF_YEAR}-12-31", "compare": "none"}
    for key in ("sales", "menu", "overview"):
        began = time.monotonic()
        r = api("GET", f"/analytics/sections/{key}", owner, params=params)
        took = time.monotonic() - began
        assert r.status_code == 200, r.text[:200]
        assert took < 8, f"{key} took {took:.1f}s"
    s = r.json()
    assert card(s, "Completed orders")["value"] == PERF_ORDERS
