"""Analytics sections: money position, people, kitchen, customers,
suppliers, loss prevention.

Read only, like sections_a. Personal details are kept out unless the person
asking already holds the permission that shows them elsewhere: no one's pay is
ever shown individually, staff names need attendance or HR access, customer
names need customer access, and a department with fewer than three people is
not shown on its own (its total would give away someone's pay).
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import extract, func, select

from app.models.banking import BankAccount, Reconciliation, StatementLine
from app.models.books import Account
from app.models.customers import Customer, PointsEntry
from app.models.hours import AttendanceCorrection, OvertimeRecord
from app.models.kitchen import KitchenItem
from app.models.operations import RotaShift
from app.models.people import Attendance, Employee, LeaveRequest, Payslip, PayrollRun
from app.models.sales import Order, OrderLine, Payment, Shift
from app.models.stock import Purchase, PurchaseLine, StockMove, Supplier, SupplierPayment
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx, series_chart, table
from app.services.analytics.metrics import div_ngwee, kpi, pct
from app.services.analytics.periods import LUSAKA, Period, each_day
from app.services.analytics.sections_a import _books_warning, _local
from app.services.analytics.settings import number

CURRENT_ASSETS = ("1000", "1005", "1010", "1020", "1030", "1040", "1050", "1100", "1200")
CURRENT_LIABILITIES = ("2000", "2100", "2150", "2200", "2210", "2220", "2230")


# ---------------------------------------------------------------------------
# 7. Money position (financial intelligence)
# ---------------------------------------------------------------------------

def finance(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    _books_warning(ctx)
    b, bq = F.books(db, p), (F.books(db, q) if q else None)
    c, cq = F.cash(db, p), (F.cash(db, q) if q else None)
    closing = F.balances_by_code(db, upto=p.end)
    names = {a.code: (a.name, a.type) for a in db.scalars(select(Account)).all()}
    ca = sum(closing.get(k, 0) for k in CURRENT_ASSETS)
    cl = sum(closing.get(k, 0) for k in CURRENT_LIABILITIES)
    current_ratio = float((Decimal(ca) / Decimal(cl)).quantize(Decimal("0.01"))) if cl > 0 else None

    # Supplier invoices: what is unpaid and how old.
    terms = number(db, "suppliers.terms_days", 30)
    unpaid = _unpaid_purchases(db)
    overdue = [u for u in unpaid if u["age_days"] > terms]
    if overdue:
        ctx.warn(f"{len(overdue)} supplier invoice(s) worth K{sum(u['unpaid'] for u in overdue) / 100:,.2f} are "
                 f"unpaid after more than {terms} days.", "warning", "/purchasing")

    # Tills: differences found when counting, in the period.
    start, end = p.bounds()
    shifts = db.scalars(select(Shift).where(Shift.closed_at >= start, Shift.closed_at < end)).all()
    short = sum(-s.variance_ngwee for s in shifts if (s.variance_ngwee or 0) < 0)
    over = sum(s.variance_ngwee for s in shifts if (s.variance_ngwee or 0) > 0)
    unreviewed = [s for s in shifts if s.variance_ngwee and not s.reviewed_by]
    if unreviewed:
        ctx.warn(f"{len(unreviewed)} till count difference(s) in this period have not been reviewed.", "warning", "/shifts")

    # Banks: the latest reconciliation per account, and lines not matched.
    bank_rows = []
    for acct in db.scalars(select(BankAccount).where(BankAccount.is_active.is_(True))).all():
        last = db.scalar(select(Reconciliation).where(Reconciliation.bank_account_id == acct.id,
                                                      Reconciliation.status != "superseded")
                         .order_by(Reconciliation.statement_date.desc()).limit(1))
        loose = db.execute(select(func.count(StatementLine.id), func.coalesce(func.sum(StatementLine.amount_ngwee), 0))
                           .where(StatementLine.bank_account_id == acct.id, StatementLine.status != "matched")).one()
        bank_rows.append({"account": acct.name, "books": closing.get(acct.ledger_code, 0),
                          "reconciled_to": last.statement_date.isoformat() if last else None,
                          "status": last.status if last else "never", "difference": last.difference_ngwee if last else None,
                          "unmatched_lines": int(loose[0]), "unmatched_value": int(loose[1])})
        if last and last.difference_ngwee:
            ctx.warn(f"{acct.name}: the last reconciliation has an unexplained difference of "
                     f"K{last.difference_ngwee / 100:,.2f}.", "warning", "/bank")
    pending = db.execute(select(func.count(Payment.id), func.coalesce(func.sum(Payment.amount_ngwee), 0))
                         .where(Payment.status == "pending", Payment.is_refund.is_(False))).one()
    stale = db.scalar(select(func.count(Payment.id)).where(
        Payment.status == "pending", Payment.created_at < datetime.now(timezone.utc) - timedelta(hours=24))) or 0
    if stale:
        ctx.warn(f"{stale} mobile money or card payment(s) have waited more than a day for confirmation.",
                 "warning", "/payments")
    open_tasks = F.unposted(db)

    cards = [
        kpi("net_profit", b["net_profit"], bq["net_profit"] if bq else None,
            note="Accrual basis: earned and owed, whether or not paid."),
        kpi("cash_in", c["cash_in"], cq["cash_in"] if cq else None, note="Cash basis."),
        kpi("cash_out", c["cash_out"], cq["cash_out"] if cq else None, note="Cash basis."),
        kpi("net_cash_flow", c["net_cash_flow"], cq["net_cash_flow"] if cq else None, note="Cash basis."),
        kpi("owed_to_suppliers", b["owed_to_suppliers"], bq["owed_to_suppliers"] if bq else None, "journal?account=2000"),
        kpi("owed_by_customers", b["owed_by_customers"], bq["owed_by_customers"] if bq else None, "journal?account=1100"),
        {**kpi("net_cash_flow", ca - cl, None, label="Working capital"), "good": "up",
         "how": "Money and stock the business holds (cash, bank, mobile money, money owed to it, stock) less what it "
                "owes in the short term (suppliers, VAT, wages, PAYE, NAPSA, NHIMA, deposits)."},
        {**kpi("net_cash_flow", current_ratio, None, label="Current ratio"), "unit": "ratio", "good": "up",
         "how": "Short-term assets divided by short-term debts. Above 1 means more is held than is owed soon."},
    ]
    balance = [{"code": k, "name": names.get(k, (k, ""))[0], "type": names.get(k, ("", ""))[1], "balance": v}
               for k, v in sorted(closing.items()) if v and names.get(k, ("", ""))[1] in ("asset", "liability", "equity")]
    cash_rows = [{"code": k, "name": names.get(k, (k,))[0], "balance": v} for k, v in b["cash_balances"].items() if v]
    tables = {
        "pnl": table("Profit and loss (accrual)", [("line", "", "text"), ("amount", "This period", "ngwee"),
                                                   ("previous", "Comparison", "ngwee")],
                     [{"line": l, "amount": b[k], "previous": bq[k] if bq else None} for l, k in [
                         ("Revenue", "revenue"), ("Gross profit", "gross_profit"), ("Payroll", "payroll"),
                         ("Operating expenses", "operating_expenses"), ("Net profit", "net_profit")]]),
        "cash": table("Money held at the end of the period", [("name", "Where", "text"), ("balance", "Balance", "ngwee")],
                      cash_rows, drill="journal?account={code}"),
        "balance": table("Assets, debts and capital", [("code", "Account", "text"), ("name", "Name", "text"),
                                                       ("type", "Kind", "text"), ("balance", "Balance", "ngwee")],
                         balance, drill="journal?account={code}"),
        "suppliers": table("Unpaid supplier invoices", [("supplier", "Supplier", "text"), ("number", "Delivery", "text"),
                                                         ("received", "Received", "date"), ("age_days", "Days", "count"),
                                                         ("unpaid", "Unpaid", "ngwee")], unpaid),
        "banks": table("Bank and mobile money reconciliation", [
            ("account", "Account", "text"), ("books", "Balance in the books", "ngwee"),
            ("reconciled_to", "Reconciled to", "date"), ("status", "Status", "text"),
            ("difference", "Difference", "ngwee"), ("unmatched_lines", "Lines not matched", "count"),
            ("unmatched_value", "Their value", "ngwee")], bank_rows),
        "tills": table("Till count differences", [("who", "Till", "text"), ("closed", "Closed", "date"),
                                                  ("variance", "Difference", "ngwee"), ("reviewed", "Reviewed by", "text")],
                       [{"who": s.opened_by, "closed": s.closed_at.isoformat(), "variance": s.variance_ngwee,
                         "reviewed": s.reviewed_by or ""} for s in shifts if s.variance_ngwee]),
        "tasks": table("Accounting to put right", [("kind", "What", "text"), ("reference", "Record", "text"),
                                                   ("day", "Belongs to", "date"), ("error", "Why it failed", "text")],
                       open_tasks, "Each of these is missing from the books until it is retried or resolved."),
    }
    extra = {"till_short": short, "till_over": over, "pending_payments": int(pending[0]),
             "pending_value": int(pending[1]), "open_tasks": len(open_tasks)}
    return ctx.out("finance", kpis=cards, tables=tables, extra=extra,
                   explain="Profit (accrual) counts what was earned and what is owed when it happens. Cash flow "
                           "(cash basis) counts money only when it moves. A month can be profitable and still short "
                           "of cash, for example after paying for a large delivery.")


def _unpaid_purchases(db) -> list[dict]:
    paid = dict(db.execute(select(SupplierPayment.purchase_id, func.sum(SupplierPayment.amount_ngwee))
                           .group_by(SupplierPayment.purchase_id)).all())
    names = dict(db.execute(select(Supplier.id, Supplier.name)).all())
    now = datetime.now(timezone.utc)
    out = []
    for pur in db.scalars(select(Purchase).where(Purchase.status == "received")).all():
        left = pur.total_ngwee - int(paid.get(pur.id, 0) or 0)
        if left > 0:
            out.append({"supplier": names.get(pur.supplier_id, ""), "supplier_id": pur.supplier_id,
                        "number": pur.number, "received": pur.received_at.isoformat() if pur.received_at else None,
                        "age_days": (now - pur.received_at).days if pur.received_at else 0, "unpaid": left})
    return sorted(out, key=lambda r: -r["age_days"])


# ---------------------------------------------------------------------------
# 8. People and payroll
# ---------------------------------------------------------------------------

def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def people(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    show_names = ctx.can("attendance.manage", "hr.view")
    late_after = number(db, "people.late_minutes", 10)
    staff = {e.id: e for e in db.scalars(select(Employee)).all()}
    alias = {}

    def who(eid):
        if show_names:
            return staff[eid].name if eid in staff else "Unknown"
        alias.setdefault(eid, f"Staff member {len(alias) + 1}")
        return alias[eid]

    rota = db.scalars(select(RotaShift).where(RotaShift.day >= p.start, RotaShift.day <= p.end)).all()
    att = db.scalars(select(Attendance).where(Attendance.day >= p.start, Attendance.day <= p.end)).all()
    leave = db.scalars(select(LeaveRequest).where(LeaveRequest.status == "approved", LeaveRequest.start <= p.end,
                                                  LeaveRequest.end >= p.start)).all()
    on_leave = {(l.employee_id, d) for l in leave for d in each_day(Period(max(l.start, p.start), min(l.end, p.end), ""))}
    worked = defaultdict(lambda: {"scheduled": 0, "actual": 0, "late": 0, "absent": 0, "shifts": 0, "open": 0})
    clocked = {(a.employee_id, a.day): a for a in att}
    today_local = datetime.now(LUSAKA).date()
    staffed_by_hour = [0] * 24
    for r in rota:
        w = worked[r.employee_id]
        mins = _minutes(r.ends) - _minutes(r.starts)
        w["scheduled"] += max(mins, 0)
        if r.day >= today_local:
            continue
        w["shifts"] += 1
        a = clocked.get((r.employee_id, r.day))
        if not a and (r.employee_id, r.day) not in on_leave:
            w["absent"] += 1
        elif a:
            started = a.clock_in.astimezone(LUSAKA)
            if started.hour * 60 + started.minute > _minutes(r.starts) + late_after:
                w["late"] += 1
    for a in att:
        w = worked[a.employee_id]
        if a.clock_out:
            w["actual"] += int((a.clock_out - a.clock_in).total_seconds() // 60)
            h, end_h = a.clock_in.astimezone(LUSAKA).hour, a.clock_out.astimezone(LUSAKA).hour
            for hh in range(h, min(end_h, 23) + 1):
                staffed_by_hour[hh] += 1
        else:
            w["open"] += 1
    ot = db.execute(select(func.coalesce(func.sum(OvertimeRecord.minutes), 0),
                           func.coalesce(func.sum(OvertimeRecord.pay_ngwee), 0))
                    .where(OvertimeRecord.status == "approved", OvertimeRecord.day >= p.start,
                           OvertimeRecord.day <= p.end)).one()
    corrections = db.scalar(select(func.count(AttendanceCorrection.id)).where(
        AttendanceCorrection.day >= p.start, AttendanceCorrection.day <= p.end)) or 0
    open_clock = sum(w["open"] for w in worked.values())
    if open_clock:
        ctx.warn(f"{open_clock} clocking(s) in this period have no clock-out, so their hours are not counted.",
                 "warning", "/hours")

    t = F.till(db, p)
    b = F.books(db, p) if ctx.can("analytics.finance") else None
    bq = F.books(db, q) if q and ctx.can("analytics.finance") else None
    actual_min = sum(w["actual"] for w in worked.values())
    sched_min = sum(w["scheduled"] for w in worked.values())
    shifts_due = sum(w["shifts"] for w in worked.values())
    absent = sum(w["absent"] for w in worked.values())
    late = sum(w["late"] for w in worked.values())
    _books_warning(ctx)
    cards = [
        {**kpi("payroll", round(sched_min / 60, 1), None, label="Rota hours"), "unit": "hours", "good": "neutral",
         "how": "Hours on the rota in the period."},
        {**kpi("payroll", round(actual_min / 60, 1), None, label="Hours clocked"), "unit": "hours", "good": "neutral",
         "how": "Hours between clock-in and clock-out, after approved corrections. Open clockings are left out."},
        {**kpi("payroll", round(int(ot[0]) / 60, 1), None, label="Approved overtime"), "unit": "hours", "good": "down",
         "how": "Overtime approved by a manager for days in the period."},
        {**kpi("payroll", int(ot[1]) if int(ot[1]) else None, None, label="Overtime pay"),
         "how": "Overtime pay worked out by payroll for days in the period. Empty until the owners set the overtime "
                "rate and the overtime is in a payroll."},
        {**kpi("payroll", pct(shifts_due - absent, shifts_due), None, label="Attendance"), "unit": "percent", "good": "up",
         "how": "Past rota shifts someone clocked in for, as a share of all past rota shifts (approved leave "
                "excluded)."},
        {**kpi("payroll", absent, None, label="Missed shifts"), "unit": "count", "good": "down",
         "how": "Past rota shifts with no clock-in and no approved leave."},
        {**kpi("payroll", late, None, label="Late starts"), "unit": "count", "good": "down",
         "how": f"Clock-ins more than {late_after} minutes after the rota start."},
        {**kpi("payroll", corrections, None, label="Clocking corrections asked"), "unit": "count", "good": "down",
         "how": "Requests to put a clocking right, in the period."},
        kpi("sales_per_labour_hour", div_ngwee(t["net_sales"] * 60, actual_min) if actual_min else None, None),
    ]
    if b:
        cards.insert(0, kpi("payroll", b["payroll"], bq["payroll"] if bq else None, "journal?account=6000"))
        cards.insert(1, kpi("labour_cost_percent", pct(b["payroll"], b["revenue"]),
                            pct(bq["payroll"], bq["revenue"]) if bq else None))
    ctx.warn("These figures show patterns for managers to look into. They are not grounds for discipline on their "
             "own: a missed shift may be a swap, a late start a rota change.", "info")
    dow = extract("hour", _local(Order.paid_at))
    demand = [0] * 24
    for h, n in db.execute(select(dow, func.count(Order.id)).where(F.paid_orders(p)).group_by(dow)).all():
        demand[int(h)] = int(n)
    hours = [h for h in range(24) if demand[h] or staffed_by_hour[h]] or list(range(8, 20))
    hours = list(range(min(hours), max(hours) + 1))
    charts = {"demand": series_chart("bar", "Orders and staff on the clock, by hour",
                                     [f"{h:02d}:00" for h in hours],
                                     [{"name": "Orders", "values": [demand[h] for h in hours]},
                                      {"name": "Staff clocked in (person-days)", "values": [staffed_by_hour[h] for h in hours]}],
                                     unit="count")}
    rows = [{"name": who(eid), "scheduled": round(w["scheduled"] / 60, 1), "actual": round(w["actual"] / 60, 1),
             "late": w["late"], "absent": w["absent"], "open": w["open"]} for eid, w in worked.items()]
    tables = {"staff": table("By person (hours only, never pay)", [
        ("name", "Person", "text"), ("scheduled", "Rota hours", "count"), ("actual", "Hours clocked", "count"),
        ("late", "Late starts", "count"), ("absent", "Missed shifts", "count"), ("open", "No clock-out", "count")],
        sorted(rows, key=lambda r: -r["actual"]),
        "" if show_names else "Names are hidden: they need attendance or HR access.")}
    # Payroll by department, from approved payroll runs whose month lies in the period.
    months = {d.strftime("%Y-%m") for d in each_day(p)}
    runs = db.scalars(select(PayrollRun).where(PayrollRun.period.in_(months),
                                               PayrollRun.status.in_(("approved", "paid")))).all()
    if runs and b:
        dept = defaultdict(lambda: {"people": set(), "gross": 0})
        for slip in db.scalars(select(Payslip).where(Payslip.run_id.in_([r.id for r in runs]))).all():
            e = staff.get(slip.employee_id)
            d = dept[(e.department if e and e.department else "Not set")]
            d["people"].add(slip.employee_id)
            d["gross"] += slip.gross_ngwee
        drows = [{"department": k, "people": len(v["people"]), "gross": v["gross"] if len(v["people"]) >= 3 else None}
                 for k, v in dept.items()]
        tables["departments"] = table("Gross pay by department", [("department", "Department", "text"),
                                                                  ("people", "People", "count"), ("gross", "Gross pay", "ngwee")],
                                      drows, "A department with fewer than three people is not totalled, so no one's "
                                             "pay can be worked out from it.")
    return ctx.out("people", kpis=cards, charts=charts, tables=tables)


# ---------------------------------------------------------------------------
# 9. Kitchen
# ---------------------------------------------------------------------------

def kitchen(ctx: Ctx) -> dict:
    db, p = ctx.db, ctx.period
    start, end = p.bounds()
    target = number(db, "kitchen.target_minutes", 12)
    items = db.execute(select(KitchenItem.product_name, KitchenItem.quantity, KitchenItem.status,
                              KitchenItem.created_at, KitchenItem.started_at, KitchenItem.ready_at)
                       .where(KitchenItem.created_at >= start, KitchenItem.created_at < end)).all()
    times, by_product, by_hour = [], defaultdict(list), defaultdict(list)
    load = [0] * 24
    missing = waiting = delayed = 0
    now = datetime.now(timezone.utc)
    for name, qty, status, made, started, ready in items:
        h = made.astimezone(LUSAKA).hour
        load[h] += qty
        if ready is None:
            if status in ("waiting", "preparing"):
                waiting += 1
                if (now - made).total_seconds() > target * 60:
                    delayed += 1
            else:
                missing += 1
            continue
        mins = (ready - made).total_seconds() / 60
        if mins < 0:
            missing += 1
            continue
        times.append(mins)
        by_product[name].append(mins)
        by_hour[h].append(mins)
        if mins > target:
            delayed += 1
    if missing:
        ctx.warn(f"{missing} kitchen item(s) have no ready time and are left out of the timings, not guessed.", "info")
    created = db.scalar(select(func.count(Order.id)).where(Order.created_at >= start, Order.created_at < end)) or 0
    cancelled = db.scalar(select(func.count(Order.id)).where(Order.status == "cancelled", Order.created_at >= start,
                                                              Order.created_at < end)) or 0
    r1 = lambda x: round(x, 1) if x is not None else None  # noqa: E731
    within = sum(1 for m in times if m <= target)
    cards = [
        kpi("prep_minutes", r1(statistics.fmean(times)) if times else None, None),
        {**kpi("prep_minutes", r1(statistics.median(times)) if times else None, None, label="Median ticket time"),
         "how": "Half of the items were ready faster than this."},
        {**kpi("prep_minutes", r1(max(times)) if times else None, None, label="Longest ticket"), "good": "down"},
        {**kpi("prep_minutes", pct(within, len(times)), None, label=f"Ready within {target} minutes"),
         "unit": "percent", "good": "up", "how": f"Share of items marked ready within {target} minutes of reaching "
                                                 "the kitchen. The target is set under analytics settings."},
        {**kpi("prep_minutes", len(times), None, label="Items completed"), "unit": "count", "good": "up",
         "how": "Kitchen items marked ready in the period."},
        {**kpi("prep_minutes", waiting, None, label="Still in the kitchen"), "unit": "count", "good": "down",
         "how": "Items sent in the period and not yet ready."},
        {**kpi("prep_minutes", delayed, None, label="Late"), "unit": "count", "good": "down",
         "how": f"Items that took longer than {target} minutes, or have been waiting longer than that."},
        {**kpi("cancelled", pct(cancelled, created), None, label="Cancellation rate"), "unit": "percent",
         "how": "Orders cancelled as a share of orders taken in the period."},
    ]
    hours = [h for h in range(24) if load[h]] or list(range(8, 20))
    hours = list(range(min(hours), max(hours) + 1))
    charts = {
        "load": series_chart("bar", "Items sent to the kitchen, by hour", [f"{h:02d}:00" for h in hours],
                             [{"name": "Items", "values": [load[h] for h in hours]}], unit="count"),
        "time_by_hour": series_chart("line", "Average ticket time by hour", [f"{h:02d}:00" for h in hours],
                                     [{"name": "Minutes", "values": [r1(statistics.fmean(by_hour[h])) if by_hour[h]
                                                                     else None for h in hours]}],
                                     unit="minutes", note=f"Target {target} minutes"),
    }
    prod_rows = sorted(({"product": k, "items": len(v), "average": r1(statistics.fmean(v)),
                         "median": r1(statistics.median(v)), "longest": r1(max(v)),
                         "late": sum(1 for m in v if m > target)} for k, v in by_product.items()),
                       key=lambda r: -r["average"])
    tables = {"products": table("By item", [("product", "Item", "text"), ("items", "Completed", "count"),
                                            ("average", "Average", "minutes"), ("median", "Median", "minutes"),
                                            ("longest", "Longest", "minutes"), ("late", "Late", "count")], prod_rows)}
    return ctx.out("kitchen", kpis=cards, charts=charts, tables=tables, target_minutes=target)


# ---------------------------------------------------------------------------
# 10. Customers
# ---------------------------------------------------------------------------

def customers(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    show = ctx.can("customers.view")
    t = F.till(db, p)
    rows = db.execute(select(Order.customer_id, func.count(Order.id), func.sum(Order.total_ngwee))
                      .where(F.paid_orders(p), Order.customer_id.is_not(None)).group_by(Order.customer_id)).all()
    active = {cid: (int(n), int(v)) for cid, n, v in rows}
    start, _ = p.bounds()
    earlier = {cid for (cid,) in db.execute(select(Order.customer_id).where(
        Order.status == "paid", Order.paid_at < start, Order.customer_id.in_(list(active) or [""])).distinct()).all()}
    new = [c for c in active if c not in earlier]
    identified_orders = sum(n for n, _ in active.values())
    repeaters = [c for c, (n, _) in active.items() if n >= 2]
    retention = None
    if q:
        before = {cid for (cid,) in db.execute(select(Order.customer_id).where(
            F.paid_orders(q), Order.customer_id.is_not(None)).distinct()).all()}
        retention = pct(len(before & set(active)), len(before)) if before else None
    spend = sum(v for _, v in active.values())
    months = Decimal(p.days) / Decimal("30.4")
    per_month = Decimal(identified_orders) / len(active) / months if active and months else None
    aov = Decimal(spend) / identified_orders if identified_orders else None
    clv = int((aov * per_month * 12).to_integral_value()) if aov is not None and per_month is not None else None
    ctx.warn("Only orders where the customer gave a phone number can be tied to a person. Walk-in orders without "
             "one are counted as anonymous, and an order is never assumed to be a new customer.", "info")
    cards = [
        {**kpi("orders", len(active), None, label="Customers who ordered"), "how": "Identified customers with at "
         "least one paid order in the period."},
        {**kpi("orders", len(new), None, label="New customers"), "how": "Identified customers whose first paid order "
         "was in the period."},
        {**kpi("orders", len(active) - len(new), None, label="Returning customers"), "how": "Identified customers "
         "who had ordered before the period."},
        {**kpi("orders", pct(identified_orders, t["orders"]), None, label="Orders from known customers"),
         "unit": "percent", "how": "Paid orders with a customer attached, as a share of all paid orders. The rest "
                                   "are anonymous walk-ins."},
        {**kpi("orders", pct(len(repeaters), len(active)), None, label="Repeat purchase rate"), "unit": "percent",
         "how": "Identified customers who ordered two or more times in the period."},
        {**kpi("average_order", div_ngwee(spend, len(active)), None, label="Spend per customer"),
         "how": "What identified customers paid in the period, divided by how many there were."},
        {**kpi("orders", float(per_month.quantize(Decimal("0.01"))) if per_month else None, None,
               label="Orders per customer a month"), "unit": "ratio", "how": "Identified orders per customer, scaled "
                                                                              "to a month."},
        {**kpi("orders", retention, None, label="Kept from the comparison period"), "unit": "percent", "good": "up",
         "how": "Of customers who ordered in the comparison period, the share who ordered again in this one."},
        {**kpi("average_order", clv, None, label="Value over a year (estimate)"), "good": "up",
         "how": "An estimate, not a promise: average order × orders a month × 12, from identified customers in the "
                "period."},
    ]
    returning = [c for c in active if c in earlier]
    fav = db.execute(select(OrderLine.product_name, func.sum(OrderLine.quantity)).join(Order, Order.id == OrderLine.order_id)
                     .where(F.paid_orders(p), Order.customer_id.in_(returning or [""]))
                     .group_by(OrderLine.product_name).order_by(func.sum(OrderLine.quantity).desc()).limit(10)).all()
    stamps_given = db.scalar(select(func.coalesce(func.sum(PointsEntry.points), 0)).where(
        PointsEntry.points > 0, PointsEntry.created_at >= start, PointsEntry.created_at < p.bounds()[1])) or 0
    redeemed = db.scalar(select(func.count(PointsEntry.id)).where(
        PointsEntry.points < 0, PointsEntry.created_at >= start, PointsEntry.created_at < p.bounds()[1])) or 0
    top = sorted(active.items(), key=lambda kv: -kv[1][1])[:15]
    names = {c.id: c for c in db.scalars(select(Customer).where(Customer.id.in_([k for k, _ in top] or [""]))).all()}
    week = func.date_trunc("week", _local(Order.paid_at))
    first_orders = db.execute(select(Order.customer_id, func.min(Order.paid_at)).where(
        Order.status == "paid", Order.customer_id.is_not(None)).group_by(Order.customer_id)).all()
    weekly_new = defaultdict(int)
    for _, first in first_orders:
        d = first.astimezone(LUSAKA).date()
        if p.start <= d <= p.end:
            weekly_new[(d - timedelta(days=d.weekday())).isoformat()] += 1
    del week
    charts = {"new": series_chart("bar", "New customers by week", sorted(weekly_new),
                                  [{"name": "New customers", "values": [weekly_new[k] for k in sorted(weekly_new)]}],
                                  unit="count")}
    tables = {
        "favourites": table("What returning customers order most", [("product", "Item", "text"),
                                                                     ("quantity", "Sold", "count")],
                            [{"product": n, "quantity": int(qq)} for n, qq in fav]),
        "loyalty": table("Stamp card", [("measure", "", "text"), ("value", "", "count")],
                         [{"measure": "Stamps given", "value": int(stamps_given)},
                          {"measure": "Free items claimed", "value": int(redeemed)}]),
        "top": table("Best customers in the period", [("customer", "Customer", "text"), ("orders", "Orders", "count"),
                                                      ("spent", "Spent", "ngwee")],
                     [{"customer": (names[k].name or "Customer") if show and k in names else f"Customer {i + 1}",
                       "orders": n, "spent": v} for i, (k, (n, v)) in enumerate(top)],
                     "" if show else "Names are hidden: they need customer access."),
    }
    return ctx.out("customers", kpis=cards, charts=charts, tables=tables,
                   extra={"anonymous_orders": t["orders"] - identified_orders})


# ---------------------------------------------------------------------------
# 11. Suppliers and purchasing
# ---------------------------------------------------------------------------

def suppliers(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    start, end = p.bounds()
    names = dict(db.execute(select(Supplier.id, Supplier.name)).all())
    got = db.scalars(select(Purchase).where(Purchase.status == "received", Purchase.received_at >= start,
                                            Purchase.received_at < end)).all()
    spend = defaultdict(lambda: {"total": 0, "deliveries": 0, "lead": []})
    for pur in got:
        s = spend[pur.supplier_id]
        s["total"] += pur.total_ngwee
        s["deliveries"] += 1
        if pur.received_at and pur.created_at and pur.received_at > pur.created_at:
            s["lead"].append((pur.received_at - pur.created_at).total_seconds() / 86400)
    total = sum(s["total"] for s in spend.values())
    before = 0
    if q:
        qs, qe = q.bounds()
        before = db.scalar(select(func.coalesce(func.sum(Purchase.total_ngwee), 0)).where(
            Purchase.status == "received", Purchase.received_at >= qs, Purchase.received_at < qe)) or 0
    paid = db.scalar(select(func.coalesce(func.sum(SupplierPayment.amount_ngwee), 0)).where(
        SupplierPayment.created_at >= start, SupplierPayment.created_at < end)) or 0
    unpaid = _unpaid_purchases(db)
    owed = defaultdict(lambda: {"unpaid": 0, "oldest": 0})
    for u in unpaid:
        o = owed[u["supplier_id"]]
        o["unpaid"] += u["unpaid"]
        o["oldest"] = max(o["oldest"], u["age_days"])
    terms = number(db, "suppliers.terms_days", 30)
    rows = []
    for sid in set(spend) | set(owed):
        s, o = spend.get(sid, {"total": 0, "deliveries": 0, "lead": []}), owed.get(sid, {"unpaid": 0, "oldest": 0})
        rows.append({"supplier": names.get(sid, "?"), "spent": s["total"], "share": pct(s["total"], total),
                     "deliveries": s["deliveries"], "lead_days": round(statistics.fmean(s["lead"]), 1) if s["lead"] else None,
                     "unpaid": o["unpaid"], "oldest_unpaid_days": o["oldest"] or None,
                     "overdue": o["oldest"] > terms})
    rows.sort(key=lambda r: -r["spent"])
    top_share = rows[0]["share"] if rows and rows[0]["share"] else None
    if top_share and top_share >= 50:
        ctx.warn(f"{rows[0]['supplier']} supplied {top_share}% of purchases: a disruption there would hit the "
                 "kitchen hard.", "warning")
    # The same ingredient from different suppliers: the latest price from each.
    latest = {}
    for iid, name, unit, sid, cost, when in db.execute(select(
            PurchaseLine.ingredient_id, PurchaseLine.ingredient_name, PurchaseLine.unit, Purchase.supplier_id,
            PurchaseLine.unit_cost_ngwee, Purchase.received_at).join(Purchase, Purchase.id == PurchaseLine.purchase_id)
            .where(Purchase.status == "received").order_by(Purchase.received_at)).all():
        latest[(iid, sid)] = (name, unit, cost, when)
    per_ing = defaultdict(list)
    for (iid, sid), (name, unit, cost, when) in latest.items():
        per_ing[iid].append({"ingredient": name, "unit": unit, "supplier": names.get(sid, "?"), "price": cost,
                             "when": when.date().isoformat() if when else None})
    compare = []
    for iid, offers in per_ing.items():
        if len(offers) < 2:
            continue
        offers.sort(key=lambda o: o["price"])
        for o in offers:
            o["vs_cheapest"] = pct(o["price"] - offers[0]["price"], offers[0]["price"])
        compare += offers
    returned = db.execute(select(func.count(StockMove.id), func.coalesce(func.sum(StockMove.value_ngwee), 0))
                          .where(StockMove.kind == "return", StockMove.created_at >= start,
                                 StockMove.created_at < end)).one()
    from app.services.analytics.sections_a import _ingredient_price_moves
    moves = _ingredient_price_moves(db, p)
    rising = [m for m in moves if (m["change"] or 0) >= 5]
    if rising:
        ctx.warn(f"{len(rising)} ingredient(s) cost 5% or more by the end of the period than at its start "
                 f"({', '.join(m['ingredient'] for m in rising[:4])}).", "warning")
    ctx.warn("Delivery dates promised by suppliers are not recorded, so on-time delivery cannot be measured. Lead "
             "time is from when a delivery was drafted to when it was received.", "info")
    cards = [
        {**kpi("cogs", total, before if q else None, label="Bought from suppliers"), "good": "neutral",
         "how": "Value of deliveries received in the period. Buying stock is not a cost until the stock is used.",
         "drill": "purchases"},
        {**kpi("cash_out", paid, None, label="Paid to suppliers"), "good": "neutral",
         "how": "Supplier payments recorded in the period."},
        kpi("owed_to_suppliers", sum(u["unpaid"] for u in unpaid), None),
        {**kpi("owed_to_suppliers", sum(u["unpaid"] for u in unpaid if u["age_days"] > terms), None,
               label=f"Unpaid after {terms} days"), "good": "down"},
        {**kpi("orders", sum(s["deliveries"] for s in spend.values()), None, label="Deliveries received"),
         "good": "neutral"},
        {**kpi("cogs", int(returned[1]) * -1 if returned[1] else 0, None, label="Returned to suppliers"),
         "how": "Value of stock sent back (damaged or wrong), in the period."},
    ]
    tables = {
        "suppliers": table("By supplier", [("supplier", "Supplier", "text"), ("spent", "Bought", "ngwee"),
                                           ("share", "Share", "percent"), ("deliveries", "Deliveries", "count"),
                                           ("lead_days", "Lead time (days)", "count"), ("unpaid", "Unpaid", "ngwee"),
                                           ("oldest_unpaid_days", "Oldest unpaid (days)", "count")], rows,
                           drill="purchases?supplier={supplier}"),
        "compare": table("Same ingredient, different suppliers (latest price each)", [
            ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"), ("supplier", "Supplier", "text"),
            ("price", "Latest price", "ngwee"), ("when", "On", "date"), ("vs_cheapest", "Above cheapest", "percent")],
            compare, "Prices per unit as delivered. Quality, reliability and terms are for the owners to weigh."),
        "prices": table("Price changes in the period", [("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"),
                                                        ("first", "First", "ngwee"), ("last", "Latest", "ngwee"),
                                                        ("change", "Change", "percent")], moves),
    }
    charts = {"spend": series_chart("bar", "Bought by supplier", [r["supplier"] for r in rows[:10]],
                                    [{"name": "Bought", "values": [r["spent"] for r in rows[:10]]}])}
    return ctx.out("suppliers", kpis=cards, charts=charts, tables=tables)


# ---------------------------------------------------------------------------
# 12. Discounts, refunds and loss prevention
# ---------------------------------------------------------------------------

def loss(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    start, end = p.bounds()
    t, tq = F.till(db, p), (F.till(db, q) if q else None)
    orders = db.execute(select(Order.created_by, Order.discount_ngwee, Order.promo_ngwee, Order.discount_reason,
                               Order.discount_approved_by, Order.subtotal_ngwee).where(F.paid_orders(p))).all()
    per = defaultdict(lambda: {"orders": 0, "discounted": 0, "discount": 0, "approved_over": 0, "refunds": 0,
                               "refund_value": 0, "cancels": 0, "failed": 0})
    reasons = defaultdict(lambda: [0, 0])
    for who, disc, promo, reason, approver, subtotal in orders:
        e = per[who or "Unknown"]
        e["orders"] += 1
        manual = disc - promo
        if reason:  # a discount typed at the till always carries its reason
            e["discounted"] += 1
            e["discount"] += max(manual, 0)
            if approver:
                e["approved_over"] += 1
    refunds = db.execute(select(Payment.created_by, Payment.note, Payment.amount_ngwee).where(
        Payment.is_refund.is_(True), Payment.status != "failed", Payment.created_at >= start, Payment.created_at < end)).all()
    for who, note, amount in refunds:
        e = per[who or "Unknown"]
        e["refunds"] += 1
        e["refund_value"] += amount
        r = reasons[(note or "No reason given").strip()[:80]]
        r[0] += 1
        r[1] += amount
    cancels = db.execute(select(Order.cancelled_by, Order.cancel_reason, Order.total_ngwee).where(
        Order.status == "cancelled", Order.cancelled_at >= start, Order.cancelled_at < end)).all()
    for who, _, _ in cancels:
        per[who or "Unknown"]["cancels"] += 1
    for who, n in db.execute(select(Payment.created_by, func.count(Payment.id)).where(
            Payment.status == "failed", Payment.created_at >= start, Payment.created_at < end)
            .group_by(Payment.created_by)).all():
        per[who or "Unknown"]["failed"] += int(n)
    shifts = db.scalars(select(Shift).where(Shift.closed_at >= start, Shift.closed_at < end)).all()
    short = sum(-s.variance_ngwee for s in shifts if (s.variance_ngwee or 0) < 0)
    over = sum(s.variance_ngwee for s in shifts if (s.variance_ngwee or 0) > 0)
    adj = db.execute(select(func.count(StockMove.id), func.coalesce(func.sum(StockMove.value_ngwee), 0)).where(
        StockMove.kind == "adjustment", StockMove.value_ngwee < 0, StockMove.created_at >= start,
        StockMove.created_at < end)).one()
    big_adjust = number(db, "loss.adjustment_ngwee", 20000)
    unusual = db.execute(select(StockMove.reference, StockMove.note, StockMove.value_ngwee, StockMove.created_by,
                                StockMove.created_at).where(
        StockMove.kind == "adjustment", func.abs(StockMove.value_ngwee) >= big_adjust,
        StockMove.created_at >= start, StockMove.created_at < end).order_by(StockMove.created_at)).all()
    pending_old = db.scalar(select(func.count(Payment.id)).where(
        Payment.status == "pending", Payment.created_at < datetime.now(timezone.utc) - timedelta(hours=24))) or 0

    # Flags for a human to look at: someone whose refund or discount rate is
    # at least twice the team's, with enough cases to mean something.
    flags = []
    team_orders = sum(e["orders"] for e in per.values())
    team_disc = sum(e["discounted"] for e in per.values())
    team_ref = sum(e["refunds"] for e in per.values())
    min_cases = number(db, "loss.min_cases", 3)
    for who, e in per.items():
        if e["orders"] < 5:
            continue
        for label, mine, team in (("discounts", e["discounted"], team_disc), ("refunds", e["refunds"], team_ref)):
            if mine >= min_cases and team and Decimal(mine) / e["orders"] >= 2 * Decimal(team) / team_orders:
                flags.append({"who": who, "what": label,
                              "detail": f"{mine} {label} on {e['orders']} orders, against a team rate of "
                                        f"{pct(team, team_orders)}%."})
    if flags:
        ctx.warn(f"{len(flags)} pattern(s) worth a look. A flag is a question, not an accusation: there is often an "
                 "ordinary reason, such as one person working the shift when a fault caused refunds.", "warning")
    cards = [
        kpi("discounts", t["discounts"], tq["discounts"] if tq else None, "orders?discounted=1"),
        {**kpi("discounts", pct(t["discounts"], t["gross_sales"]), pct(tq["discounts"], tq["gross_sales"]) if tq else None,
               label="Discounts as share of gross sales"), "unit": "percent"},
        {**kpi("discounts", pct(team_disc, team_orders), None, label="Orders with a till discount"), "unit": "percent",
         "how": "Paid orders where a discount was typed at the till (promotion codes and stamp cards not included)."},
        kpi("refunds", t["refunds"], tq["refunds"] if tq else None, "refunds"),
        {**kpi("refunds", t["refund_count"], tq["refund_count"] if tq else None, label="Refunds given"),
         "unit": "count"},
        kpi("cancelled", t["cancelled"], tq["cancelled"] if tq else None, "orders?cancelled=1"),
        {**kpi("refunds", short, None, label="Tills short"), "how": "Cash found missing when tills were counted."},
        {**kpi("refunds", over, None, label="Tills over"), "how": "Cash found extra when tills were counted. Also a "
                                                                   "sign of mistakes at the till."},
        {**kpi("waste", -int(adj[1]), None, "stock?move=adjustment", label="Stock found missing"),
         "how": "Value of stock counts that found less than the records said."},
        {**kpi("pending_confirmation", pending_old, None, label="Payments waiting over a day"), "unit": "count"},
    ]
    staff_rows = [{"who": w, **e, "discount_rate": pct(e["discounted"], e["orders"]),
                   "refund_rate": pct(e["refunds"], e["orders"])} for w, e in per.items()]
    tables = {
        "staff": table("By person at the till", [
            ("who", "Person", "text"), ("orders", "Orders", "count"), ("discounted", "Discounts", "count"),
            ("discount", "Discount value", "ngwee"), ("approved_over", "Approved over limit", "count"),
            ("refunds", "Refunds", "count"), ("refund_value", "Refund value", "ngwee"), ("cancels", "Cancellations", "count"),
            ("failed", "Failed payments", "count")], sorted(staff_rows, key=lambda r: -r["orders"]),
            drill="orders?cashier={who}"),
        "reasons": table("Refund reasons", [("reason", "Reason", "text"), ("count", "Times", "count"),
                                            ("value", "Value", "ngwee")],
                         sorted(({"reason": k, "count": v[0], "value": v[1]} for k, v in reasons.items()),
                                key=lambda r: -r["value"]), drill="refunds"),
        "flags": table("Worth a look", [("who", "Person", "text"), ("what", "About", "text"),
                                        ("detail", "Why it stands out", "text")], flags),
        "cancels": table("Cancelled orders", [("who", "Cancelled by", "text"), ("reason", "Reason", "text"),
                                              ("value", "Value", "ngwee")],
                         [{"who": w or "", "reason": r, "value": v} for w, r, v in cancels]),
        "adjustments": table(f"Stock corrections over K{big_adjust / 100:,.0f}", [
            ("when", "When", "date"), ("who", "By", "text"), ("note", "Note", "text"), ("value", "Value", "ngwee")],
            [{"when": w.isoformat(), "who": by or "", "note": n, "value": v} for _, n, v, by, w in unusual]),
    }
    return ctx.out("loss", kpis=cards, tables=tables)
