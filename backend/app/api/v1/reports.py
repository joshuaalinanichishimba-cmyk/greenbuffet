"""Dashboards and reports.

Every report is built once as a table — headings and rows — and then either
returned as JSON for the screen or rendered as CSV, Excel or PDF. The numbers
on the screen and in the file are therefore the same numbers, because they come
from the same place.
"""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.books import NORMAL_SIDE, Account, JournalEntry, JournalLine
from app.models.kitchen import KitchenItem
from app.models.menu import Ingredient
from app.models.people import Attendance, Employee, PayrollRun
from app.models.sales import METHOD_LABELS, Order, OrderLine, Payment
from app.models.stock import StockLevel, StockMove

router = APIRouter(prefix="/reports", tags=["reports"])

can_see = requires("reports.view", "books.view")
LUSAKA = timezone(timedelta(hours=2))
FORMATS = ("csv", "xlsx", "pdf")


def _range(days: int) -> tuple[datetime, datetime]:
    today = datetime.now(LUSAKA).date()
    start = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), tzinfo=LUSAKA)
    end = datetime.combine(today, datetime.max.time(), tzinfo=LUSAKA)
    return start, end


def money(ngwee: int) -> str:
    return f"{ngwee / 100:,.2f}"


# ---------------------------------------------------------------------------
# the dashboard
# ---------------------------------------------------------------------------

@router.get("/dashboard")
def dashboard(days: int = Query(default=7, ge=1, le=92), db: Session = Depends(get_db), _: User = Depends(can_see)):
    # Every total is summed and grouped by PostgreSQL; nothing loads the
    # period's orders, lines or payments one by one, so 92 days of a busy
    # restaurant costs about as little as 7 days of a quiet one.
    start, end = _range(days)
    in_range = (Order.created_at >= start, Order.created_at <= end, Order.status == "paid")
    local = func.timezone("Africa/Lusaka", Order.created_at)
    order_count, sales, vat = (int(x) for x in db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.total_ngwee), 0),
               func.coalesce(func.sum(Order.vat_ngwee), 0)).where(*in_range)).one())

    # Sales by day, with every day present so the chart has no gaps.
    by_day: dict[str, dict] = {}
    for offset in range(days):
        day = (datetime.now(LUSAKA).date() - timedelta(days=days - 1 - offset)).isoformat()
        by_day[day] = {"date": day, "orders": 0, "sales_ngwee": 0}
    for d, n, v in db.execute(select(func.date(local), func.count(Order.id), func.sum(Order.total_ngwee))
                              .where(*in_range).group_by(func.date(local))):
        key = d.isoformat()
        if key in by_day:
            by_day[key]["orders"] += int(n)
            by_day[key]["sales_ngwee"] += int(v)

    # Busiest hours, for rostering.
    hours = {h: 0 for h in range(24)}
    hour = func.extract("hour", local)
    for h, v in db.execute(select(hour, func.sum(Order.total_ngwee)).where(*in_range).group_by(hour)):
        hours[int(h)] += int(v)

    # What sells.
    line_sales = func.sum(OrderLine.line_ngwee)
    top = [{"name": n, "quantity": int(q), "sales_ngwee": int(v)} for n, q, v in db.execute(
        select(OrderLine.product_name, func.sum(OrderLine.quantity), line_sales)
        .join(Order, Order.id == OrderLine.order_id).where(*in_range)
        .group_by(OrderLine.product_name).order_by(line_sales.desc(), OrderLine.product_name).limit(8))]

    methods: dict[str, int] = {}
    refunds = 0
    for method, refund, amount in db.execute(
            select(Payment.method, Payment.is_refund, func.sum(Payment.amount_ngwee))
            .where(Payment.status != "failed", Payment.created_at >= start, Payment.created_at <= end)
            .group_by(Payment.method, Payment.is_refund)):
        if refund:
            refunds += int(amount)
        else:
            methods[method] = methods.get(method, 0) + int(amount)

    cost = -(db.scalar(
        select(func.coalesce(func.sum(StockMove.value_ngwee), 0))
        .where(StockMove.kind == "sale", StockMove.created_at >= start, StockMove.created_at <= end)
    ) or 0)

    # How long the kitchen took, from paid to ready.
    kitchen_avg = db.scalar(
        select(func.avg(func.extract("epoch", KitchenItem.ready_at - KitchenItem.created_at) / 60))
        .where(KitchenItem.ready_at.isnot(None), KitchenItem.created_at >= start))

    levels = db.scalars(select(StockLevel)).all()
    ingredients = {i.id: i for i in db.scalars(select(Ingredient)).all()}
    low = [
        ingredients[l.ingredient_id].name
        for l in levels
        if l.ingredient_id in ingredients and l.quantity_milli <= l.reorder_milli
    ]
    stock_value = sum(
        round(ingredients[l.ingredient_id].cost_ngwee * l.quantity_milli / 1000)
        for l in levels if l.ingredient_id in ingredients
    )

    return {
        "days": days,
        "orders": order_count,
        "sales_ngwee": sales,
        "refunds_ngwee": refunds,
        "vat_ngwee": vat,
        "food_cost_ngwee": cost,
        "gross_margin_percent": round((sales - cost) / sales * 100, 1) if sales else 0,
        "average_order_ngwee": round(sales / order_count) if order_count else 0,
        "by_day": list(by_day.values()),
        "by_hour": [{"hour": h, "sales_ngwee": v} for h, v in hours.items() if v],
        "top_items": top,
        "by_method": [
            {"method": m, "label": METHOD_LABELS.get(m, m), "amount_ngwee": v}
            for m, v in sorted(methods.items(), key=lambda kv: -kv[1])
        ],
        "kitchen_minutes": round(float(kitchen_avg), 1) if kitchen_avg is not None else None,
        "stock_value_ngwee": stock_value,
        "low_stock": low,
        "staff_on_now": db.scalar(select(func.count(Attendance.id)).where(Attendance.clock_out.is_(None))) or 0,
    }


# ---------------------------------------------------------------------------
# the reports themselves
# ---------------------------------------------------------------------------

def _sales_by_day(db: Session, days: int):
    start, end = _range(days)
    orders = db.scalars(
        select(Order).where(Order.created_at >= start, Order.created_at <= end, Order.status == "paid")
    ).all()
    grouped: dict[str, dict] = {}
    for order in orders:
        key = order.created_at.astimezone(LUSAKA).date().isoformat()
        row = grouped.setdefault(key, {"orders": 0, "sales": 0, "vat": 0})
        row["orders"] += 1
        row["sales"] += order.total_ngwee
        row["vat"] += order.vat_ngwee
    rows = [
        [day, r["orders"], money(r["sales"]), money(r["vat"]), money(round(r["sales"] / r["orders"]))]
        for day, r in sorted(grouped.items())
    ]
    total = sum(r["sales"] for r in grouped.values())
    rows.append(["Total", sum(r["orders"] for r in grouped.values()), money(total),
                 money(sum(r["vat"] for r in grouped.values())), ""])
    return ["Day", "Orders", "Sales (K)", "VAT inside (K)", "Average order (K)"], rows


def _item_sales(db: Session, days: int):
    start, end = _range(days)
    lines = db.scalars(
        select(OrderLine).join(Order, Order.id == OrderLine.order_id)
        .where(Order.created_at >= start, Order.created_at <= end, Order.status == "paid")
    ).all()
    grouped: dict[str, dict] = {}
    for line in lines:
        row = grouped.setdefault(line.product_code, {"name": line.product_name, "qty": 0, "sales": 0})
        row["qty"] += line.quantity
        row["sales"] += line.line_ngwee
    rows = [
        [code, r["name"], r["qty"], money(r["sales"])]
        for code, r in sorted(grouped.items(), key=lambda kv: -kv[1]["sales"])
    ]
    rows.append(["", "Total", sum(r["qty"] for r in grouped.values()),
                 money(sum(r["sales"] for r in grouped.values()))])
    return ["Code", "Item", "Sold", "Sales (K)"], rows


def _payment_methods(db: Session, days: int):
    start, end = _range(days)
    payments = db.scalars(select(Payment).where(Payment.status != "failed", Payment.created_at >= start, Payment.created_at <= end)).all()
    grouped: dict[str, dict] = {}
    for payment in payments:
        row = grouped.setdefault(payment.method, {"count": 0, "taken": 0, "refunded": 0})
        if payment.is_refund:
            row["refunded"] += payment.amount_ngwee
        else:
            row["count"] += 1
            row["taken"] += payment.amount_ngwee
    rows = [
        [METHOD_LABELS.get(m, m), r["count"], money(r["taken"]), money(r["refunded"]),
         money(r["taken"] - r["refunded"])]
        for m, r in sorted(grouped.items(), key=lambda kv: -kv[1]["taken"])
    ]
    rows.append(["Total", sum(r["count"] for r in grouped.values()),
                 money(sum(r["taken"] for r in grouped.values())),
                 money(sum(r["refunded"] for r in grouped.values())),
                 money(sum(r["taken"] - r["refunded"] for r in grouped.values()))])
    return ["Method", "Payments", "Taken (K)", "Refunded (K)", "Net (K)"], rows


def _stock_report(db: Session, days: int):
    levels = {l.ingredient_id: l for l in db.scalars(select(StockLevel)).all()}
    rows = []
    total = 0
    for item in db.scalars(select(Ingredient).where(Ingredient.is_active.is_(True)).order_by(Ingredient.name)).all():
        level = levels.get(item.id)
        quantity = level.quantity_milli if level else 0
        reorder = level.reorder_milli if level else 0
        value = round(item.cost_ngwee * quantity / 1000)
        total += value
        unit = "g" if item.unit == "kg" else "ml" if item.unit == "l" else item.unit
        shown = f"{quantity} {unit}" if item.unit in ("kg", "l") else f"{quantity / 1000:g}"
        rows.append([
            item.name, shown, f"{reorder}" if reorder else "",
            money(item.cost_ngwee), money(value),
            "order more" if quantity <= reorder else "",
        ])
    rows.append(["Total", "", "", "", money(total), ""])
    return ["Ingredient", "On hand", "Reorder at", f"Cost per unit (K)", "Value (K)", ""], rows


def _stock_moves(db: Session, days: int):
    start, _ = _range(days)
    names = {i.id: i for i in db.scalars(select(Ingredient)).all()}
    rows = []
    for move in db.scalars(
        select(StockMove).where(StockMove.created_at >= start).order_by(StockMove.created_at.desc())
    ).all():
        item = names.get(move.ingredient_id)
        rows.append([
            move.created_at.astimezone(LUSAKA).strftime("%d %b %H:%M"),
            item.name if item else "(removed)", move.kind,
            f"{move.quantity_milli:+}", f"{move.balance_milli}",
            move.reference or move.note, move.created_by or "",
        ])
    return ["When", "Ingredient", "What", "Change", "Left", "Reference", "By"], rows


def _owed_report(db: Session, days: int):
    """What is owed to each supplier, oldest first."""
    from app.api.v1.stock import owed as owed_rows

    rows = []
    total = overdue = 0
    for row in owed_rows(overdue_days=30, db=db, _=None):
        total += row.owed_ngwee
        overdue += row.overdue_ngwee
        rows.append([
            row.supplier_name, row.phone or "", row.purchases, f"{row.oldest_days}",
            money(row.owed_ngwee), money(row.overdue_ngwee) if row.overdue_ngwee else "",
        ])
    rows.append(["Total", "", "", "", money(total), money(overdue) if overdue else ""])
    return ["Supplier", "Phone", "Deliveries", "Oldest (days)", "Owed (K)", "Over 30 days (K)"], rows


def _staff_hours(db: Session, days: int):
    start, end = _range(days)
    names = {e.id: e for e in db.scalars(select(Employee)).all()}
    grouped: dict[str, dict] = {}
    for row in db.scalars(
        select(Attendance).where(Attendance.clock_in >= start, Attendance.clock_in <= end)
    ).all():
        employee = names.get(row.employee_id)
        if not employee:
            continue
        entry = grouped.setdefault(employee.id, {"name": employee.name, "job": employee.job_title, "days": set(), "hours": 0.0})
        entry["days"].add(row.day)
        if row.clock_out:
            entry["hours"] += row.worked_seconds() / 3600
    rows = [
        [r["name"], r["job"], len(r["days"]), f"{r['hours']:.1f}",
         f"{r['hours'] / len(r['days']):.1f}" if r["days"] else "0"]
        for r in sorted(grouped.values(), key=lambda r: r["name"])
    ]
    return ["Employee", "Job", "Days worked", "Hours", "Average a day"], rows


def _payroll_report(db: Session, days: int):
    rows = []
    for run in db.scalars(select(PayrollRun).order_by(PayrollRun.period.desc())).all():
        for slip in sorted(run.payslips, key=lambda p: p.employee_name):
            rows.append([
                run.period, slip.employee_number, slip.employee_name, slip.job_title,
                money(slip.gross_ngwee), money(slip.paye_ngwee),
                money(slip.napsa_employee_ngwee), money(slip.nhima_employee_ngwee),
                money(slip.net_ngwee), run.status,
            ])
    return ["Month", "Number", "Employee", "Job", "Gross (K)", "PAYE (K)", "NAPSA (K)", "NHIMA (K)", "Net (K)", "State"], rows


def _trial_balance(db: Session, days: int):
    from app.services.ledger import account_sums
    raw = account_sums(db)
    accounts = {a.id: a for a in db.scalars(select(Account)).all()}
    rows = []
    total_debit = total_credit = 0
    for account_id, debit, credit in raw:
        account = accounts.get(account_id)
        if not account:
            continue
        net = debit - credit
        d, c = (net, 0) if net > 0 else (0, -net)
        if not d and not c:
            continue
        total_debit += d
        total_credit += c
        rows.append([account.code, account.name, money(d) if d else "", money(c) if c else ""])
    rows.sort(key=lambda r: r[0])
    rows.append(["", "Totals", money(total_debit), money(total_credit)])
    return ["Code", "Account", "Debit (K)", "Credit (K)"], rows


def _vat_report(db: Session, days: int):
    """What was collected inside prices, for the ZRA return."""
    start, end = _range(days)
    orders = db.scalars(
        select(Order).where(Order.created_at >= start, Order.created_at <= end, Order.status == "paid")
    ).all()
    grouped: dict[str, dict] = {}
    for order in orders:
        key = order.created_at.astimezone(LUSAKA).strftime("%Y-%m")
        row = grouped.setdefault(key, {"gross": 0, "vat": 0, "orders": 0})
        row["gross"] += order.total_ngwee
        row["vat"] += order.vat_ngwee
        row["orders"] += 1
    rows = [
        [month, r["orders"], money(r["gross"] - r["vat"]), money(r["vat"]), money(r["gross"])]
        for month, r in sorted(grouped.items())
    ]
    rows.append(["Total", sum(r["orders"] for r in grouped.values()),
                 money(sum(r["gross"] - r["vat"] for r in grouped.values())),
                 money(sum(r["vat"] for r in grouped.values())),
                 money(sum(r["gross"] for r in grouped.values()))])
    return ["Month", "Orders", "Sales before VAT (K)", "VAT (K)", "Total (K)"], rows


def _discounts(db: Session, days: int):
    """Every discount given at the till: who gave it, why, who approved it.
    Totals per person at the bottom, so a pattern is easy to see."""
    start, end = _range(days)
    orders = db.scalars(
        select(Order).where(Order.created_at >= start, Order.created_at <= end, Order.discount_ngwee > 0,
                            Order.status.in_(("paid", "refunded", "part_refunded")))
        .order_by(Order.created_at)
    ).all()
    rows, by_person = [], {}
    for o in orders:
        rows.append([o.created_at.astimezone(LUSAKA).strftime("%Y-%m-%d %H:%M"), o.number, o.created_by or "",
                     o.discount_reason or "", o.discount_approved_by or "", money(o.subtotal_ngwee),
                     money(o.discount_ngwee)])
        person = by_person.setdefault(o.created_by or "", [0, 0])
        person[0] += 1
        person[1] += o.discount_ngwee
    for name, (count, total) in sorted(by_person.items(), key=lambda kv: -kv[1][1]):
        rows.append([f"Total for {name}", f"{count} order(s)", "", "", "", "", money(total)])
    rows.append(["Total", f"{len(orders)} order(s)", "", "", "", money(sum(o.subtotal_ngwee for o in orders)),
                 money(sum(o.discount_ngwee for o in orders))])
    return ["When", "Order", "Given by", "Reason", "Approved by", "Before discount (K)", "Discount (K)"], rows


def _spending(db: Session, days: int):
    from app.models.operations import Expense

    start, end = _range(days)
    names = {a.code: a.name for a in db.scalars(select(Account)).all()}
    items = db.scalars(select(Expense).where(Expense.spent_on >= start.astimezone(LUSAKA).date(),
                                             Expense.spent_on <= end.astimezone(LUSAKA).date())
                       .order_by(Expense.spent_on)).all()
    rows = [[e.spent_on.isoformat(), e.number, names.get(e.account_code, e.account_code), e.payee, e.description,
             names.get(e.paid_from, e.paid_from), e.status, e.recorded_by, e.decided_by or "", money(e.amount_ngwee)]
            for e in items]
    by: dict[str, int] = {}
    for e in items:
        if e.status == "posted":
            by[names.get(e.account_code, e.account_code)] = by.get(names.get(e.account_code, e.account_code), 0) + e.amount_ngwee
    for name, total in sorted(by.items(), key=lambda kv: -kv[1]):
        rows.append([f"Total: {name}", "", "", "", "", "", "", "", "", money(total)])
    rows.append(["Total in the books", "", "", "", "", "", "", "", "", money(sum(by.values()))])
    return ["Date", "Number", "Spent on", "Paid to", "What", "Paid from", "Status", "Recorded by", "Approved by",
            "Amount (K)"], rows


def _temperatures(db: Session, days: int):
    """The temperature log an inspector asks for."""
    from app.models.operations import Equipment, TemperatureReading

    start, end = _range(days)
    names = {e.id: e.name for e in db.scalars(select(Equipment)).all()}
    readings = db.scalars(select(TemperatureReading).where(TemperatureReading.at >= start, TemperatureReading.at <= end)
                          .order_by(TemperatureReading.at)).all()
    return ["When", "Equipment", "Reading (C)", "In range", "What was done", "Recorded by"], [
        [r.at.astimezone(LUSAKA).strftime("%Y-%m-%d %H:%M"), names.get(r.equipment_id, ""), f"{r.tenths / 10:.1f}",
         "Yes" if r.in_range else "NO", r.action, r.recorded_by] for r in readings]


def _checklists(db: Session, days: int):
    import json as _json

    from app.models.operations import ChecklistRun, ChecklistTemplate

    start, end = _range(days)
    names = {t.id: t.name for t in db.scalars(select(ChecklistTemplate)).all()}
    runs = db.scalars(select(ChecklistRun).where(ChecklistRun.day >= start.astimezone(LUSAKA).date(),
                                                 ChecklistRun.day <= end.astimezone(LUSAKA).date())
                      .order_by(ChecklistRun.day, ChecklistRun.created_at)).all()
    rows = []
    for r in runs:
        results = _json.loads(r.results)
        missed = "; ".join(f"{x['item']} ({x['note']})" for x in results if not x["done"])
        rows.append([r.day.isoformat(), names.get(r.template_id, ""), r.done_by,
                     f"{sum(1 for x in results if x['done'])}/{len(results)}", missed, r.note])
    return ["Day", "Checklist", "Done by", "Ticked", "Not done, and why", "Note"], rows


def _unposted(db: Session, days: int):
    """Business records whose journal entries are missing, open or put right,
    for reconciling the books against sales and payments."""
    from app.models.ops import AccountingTask
    from app.services.recovery import KINDS

    start, _ = _range(days)
    tasks = db.scalars(select(AccountingTask).where(
        (AccountingTask.status == "open") | (AccountingTask.created_at >= start)).order_by(AccountingTask.created_at)).all()
    return ["Noticed", "What", "Reference", "Belongs to day", "Status", "Attempts", "Why", "Put right"], [
        [t.created_at.astimezone(LUSAKA).strftime("%Y-%m-%d %H:%M"), KINDS.get(t.kind, t.kind), t.reference,
         t.entry_day, "OPEN" if t.status == "open" else "Resolved", t.attempts, t.error, t.resolution] for t in tasks]


def _overtime(db: Session, days: int):
    """Overtime claimed, approved, turned down and paid, with the cost."""
    from app.models.hours import OvertimeRecord
    from app.models.people import Employee, PayrollRun

    start, _ = _range(days)
    names = {e.id: e.name for e in db.scalars(select(Employee)).all()}
    runs = {r.id: r.period for r in db.scalars(select(PayrollRun)).all()}
    rows_ = db.scalars(select(OvertimeRecord).where(OvertimeRecord.day >= start.astimezone(LUSAKA).date())
                       .order_by(OvertimeRecord.day)).all()
    rows = [[o.day.isoformat(), names.get(o.employee_id, ""), o.scheduled_minutes, o.worked_minutes, o.minutes,
             "Sunday" if o.rest_day else "", o.status, o.decided_by or "", runs.get(o.payroll_run_id, ""),
             money(o.pay_ngwee)] for o in rows_]
    rows.append(["Total", "", "", "", sum(o.minutes for o in rows_ if o.status == "approved"), "", "approved", "",
                 "", money(sum(o.pay_ngwee for o in rows_))])
    return ["Day", "Who", "On the rota (min)", "Worked (min)", "Overtime (min)", "Rest day", "Status",
            "Decided by", "Paid in", "Paid (K)"], rows


def _bank(db: Session, days: int):
    """Bank reconciliations: each one prepared, its figures, and who approved it."""
    from app.models.banking import BankAccount, Reconciliation

    start, _ = _range(days)
    names = {a.id: a.name for a in db.scalars(select(BankAccount)).all()}
    recs = db.scalars(select(Reconciliation).where(Reconciliation.created_at >= start)
                      .order_by(Reconciliation.statement_date)).all()
    return ["Account", "Statement date", "Statement balance (K)", "Books balance (K)", "On statement, not in books (K)",
            "In books, not on statement (K)", "Difference (K)", "Status", "Prepared by", "Approved by", "Note"], [
        [names.get(r.bank_account_id, ""), r.statement_date.isoformat(), money(r.statement_balance_ngwee),
         money(r.ledger_balance_ngwee), money(r.unmatched_statement_ngwee), money(r.unmatched_ledger_ngwee),
         money(r.difference_ngwee), r.status, r.prepared_by, r.approved_by or "", r.note] for r in recs]


REPORTS = {
    "sales-by-day": ("Sales by day", _sales_by_day, "reports.view"),
    "item-sales": ("What sells", _item_sales, "reports.view"),
    "payment-methods": ("How people paid", _payment_methods, "reports.view"),
    "stock-on-hand": ("Stock on hand", _stock_report, "inventory.view"),
    "stock-movements": ("Stock movements", _stock_moves, "inventory.view"),
    "money-owed": ("Money we owe suppliers", _owed_report, "purchases.manage"),
    "staff-hours": ("Hours worked", _staff_hours, "hr.view"),
    "payroll": ("Payroll", _payroll_report, "payroll.view"),
    "trial-balance": ("Trial balance", _trial_balance, "books.view"),
    "vat": ("VAT collected", _vat_report, "books.view"),
    "discounts": ("Discounts given", _discounts, "reports.view"),
    "spending": ("Spending", _spending, "expenses.approve"),
    "temperatures": ("Temperature log", _temperatures, "safety.record"),
    "checklists": ("Checklists done", _checklists, "safety.record"),
    "unposted": ("Not yet in the books", _unposted, "books.view"),
    "overtime": ("Overtime", _overtime, "attendance.manage"),
    "bank": ("Bank reconciliations", _bank, "bank.reconcile"),
}


@router.get("/list")
def list_reports(_: User = Depends(can_see)):
    return [
        {"id": key, "name": name, "permission": permission}
        for key, (name, _builder, permission) in REPORTS.items()
    ]


def _check(user: User, permission: str) -> None:
    allowed = set(user.permission_codes)
    if permission not in allowed and "reports.view" not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{user.role.label} accounts cannot see this report.")


@router.get("/{report_id}")
def report(
    report_id: str, days: int = Query(default=30, ge=1, le=366),
    db: Session = Depends(get_db), user: User = Depends(can_see),
):
    if report_id not in REPORTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such report.")
    name, builder, permission = REPORTS[report_id]
    _check(user, permission)
    headings, rows = builder(db, days)
    return {"id": report_id, "name": name, "days": days, "headings": headings, "rows": rows}


@router.get("/{report_id}/download")
def download(
    report_id: str, fmt: str = Query(default="pdf"), days: int = Query(default=30, ge=1, le=366),
    db: Session = Depends(get_db), user: User = Depends(can_see),
):
    if report_id not in REPORTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such report.")
    if fmt not in FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose csv, xlsx or pdf.")
    name, builder, permission = REPORTS[report_id]
    _check(user, permission)
    headings, rows = builder(db, days)
    note = f"The last {days} days." if report_id not in ("stock-on-hand", "trial-balance", "payroll") else ""
    content, media, filename = render(fmt, headings, rows, name, note)
    return Response(
        content=content, media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def render(*args, **kwargs):
    """The spreadsheet and PDF libraries take a noticeable share of start-up
    on a small server, and only exports need them: load them on first use
    (1.48.0)."""
    from app.services.exports import render as _render
    return _render(*args, **kwargs)
