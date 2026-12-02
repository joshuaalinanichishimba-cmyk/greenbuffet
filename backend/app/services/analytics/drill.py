"""The records behind a figure.

Simple version: pressing a bar, a heatmap cell, a table row or a KPI opens the
list of records that make it up: the orders of that hour, the refunds of the
period, the journal lines of an account, the stock movements of an
ingredient. The list uses exactly the same rules as the figure, so the rows
add up to it.

Technical version: `records(ctx, kind, filters, page)` returns {rows, total,
sum_ngwee, page, pages}. 50 rows a page. Filters come from the drill link the
section put on the chart (orders?hour={x} and so on).
"""
from __future__ import annotations

from sqlalchemy import extract, func, select

from app.models.books import Account, JournalEntry, JournalLine
from app.models.menu import Category, Product
from app.models.sales import METHOD_LABELS, Order, OrderLine, Payment
from app.models.stock import Purchase, StockMove, Supplier
from app.models.menu import Ingredient
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx
from app.services.analytics.periods import TZ_NAME

PAGE = 50
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _page(stmt, db, page):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.limit(PAGE).offset((page - 1) * PAGE)).all()
    return rows, int(total or 0)


def records(ctx: Ctx, kind: str, f: dict, page: int) -> dict:
    db, p = ctx.db, ctx.period
    start, end = p.bounds()
    local = func.timezone(TZ_NAME, Order.paid_at)
    if kind == "orders":
        cond = [Order.status == "cancelled", Order.cancelled_at >= start, Order.cancelled_at < end] \
            if f.get("cancelled") else [F.paid_orders(p)]
        stmt = select(Order).where(*cond)
        if f.get("hour") is not None:
            stmt = stmt.where(extract("hour", local) == int(str(f["hour"])[:2]))
        if f.get("dow"):
            d = f["dow"]
            stmt = stmt.where(extract("isodow", local) == (DAYS.index(d) + 1 if d in DAYS else int(d)))
        if f.get("method"):
            stmt = stmt.where(Order.id.in_(select(Payment.order_id).where(
                Payment.method == f["method"], Payment.is_refund.is_(False))))
        if f.get("cashier"):
            stmt = stmt.where(Order.created_by == f["cashier"])
        if f.get("discounted"):
            stmt = stmt.where(Order.discount_ngwee > 0)
        if f.get("offline"):
            stmt = stmt.where(Order.offline_id.is_not(None))
        if f.get("product"):
            stmt = stmt.where(Order.id.in_(select(OrderLine.order_id).where(OrderLine.product_name == f["product"])))
        if f.get("category"):
            stmt = stmt.where(Order.id.in_(select(OrderLine.order_id).join(Product, Product.id == OrderLine.product_id)
                                           .join(Category, Category.id == Product.category_id)
                                           .where(Category.name == f["category"])))
        rows, total = _page(stmt.order_by(Order.paid_at.desc()), db, page)
        out = [{"number": o.number, "when": (o.paid_at or o.cancelled_at).isoformat(), "taken_by": o.created_by,
                "type": o.order_type, "gross": o.subtotal_ngwee, "discount": o.discount_ngwee, "total": o.total_ngwee,
                "discount_reason": o.discount_reason, "cancel_reason": o.cancel_reason, "link": f"/orders?find={o.number}"}
               for (o,) in rows]
        sum_stmt = select(func.coalesce(func.sum(Order.total_ngwee), 0)).where(Order.id.in_(
            stmt.with_only_columns(Order.id).order_by(None)))
        return _out(out, total, page, db.scalar(sum_stmt), [
            ("number", "Order", "text"), ("when", "When", "date"), ("taken_by", "Taken by", "text"),
            ("gross", "Menu value", "ngwee"), ("discount", "Discount", "ngwee"), ("total", "Paid", "ngwee"),
            ("discount_reason" if not f.get("cancelled") else "cancel_reason", "Reason", "text")])
    if kind in ("refunds", "pending"):
        stmt = (select(Payment, Order.number).join(Order, Order.id == Payment.order_id))
        if kind == "refunds":
            stmt = stmt.where(Payment.is_refund.is_(True), Payment.status != "failed", Payment.created_at >= start,
                              Payment.created_at < end)
        else:
            stmt = stmt.where(F.paid_orders(p), Payment.is_refund.is_(False), Payment.status == "pending")
        rows, total = _page(stmt.order_by(Payment.created_at.desc()), db, page)
        sum_stmt = select(func.coalesce(func.sum(Payment.amount_ngwee), 0)).where(Payment.id.in_(
            stmt.with_only_columns(Payment.id).order_by(None)))
        return _out([{"order": n, "when": pay.created_at.isoformat(), "method": METHOD_LABELS.get(pay.method, pay.method),
                      "amount": pay.amount_ngwee, "by": pay.created_by, "note": pay.note, "status": pay.status}
                     for pay, n in rows], total, page, db.scalar(sum_stmt),
                    [("order", "Order", "text"), ("when", "When", "date"), ("method", "Method", "text"),
                     ("amount", "Amount", "ngwee"), ("by", "By", "text"), ("note", "Reason or note", "text"),
                     ("status", "Status", "text")])
    if kind == "journal":
        acct = db.scalar(select(Account).where(Account.code == (f.get("account") or "")))
        if not acct:
            return _out([], 0, page, 0, [])
        stmt = (select(JournalLine, JournalEntry).join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
                .where(JournalEntry.status == "posted", JournalLine.account_id == acct.id,
                       JournalEntry.entry_date >= p.start, JournalEntry.entry_date <= p.end))
        rows, total = _page(stmt.order_by(JournalEntry.entry_date.desc(), JournalEntry.number.desc()), db, page)
        return _out([{"entry": e.number, "date": e.entry_date.isoformat(), "memo": line.memo or e.memo,
                      "reference": e.reference, "source": e.source, "debit": line.debit_ngwee,
                      "credit": line.credit_ngwee, "link": f"/books?entry={e.number}"} for line, e in rows],
                    total, page, None, [("entry", "Entry", "text"), ("date", "Date", "date"), ("memo", "Memo", "text"),
                                        ("reference", "Reference", "text"), ("debit", "Debit", "ngwee"),
                                        ("credit", "Credit", "ngwee")], title=f"{acct.code} {acct.name}")
    if kind == "expenses":
        from app.models.operations import Expense
        stmt = select(Expense).where(Expense.spent_on >= p.start, Expense.spent_on <= p.end)
        if f.get("account"):
            stmt = stmt.where(Expense.account_code == f["account"])
        rows, total = _page(stmt.order_by(Expense.spent_on.desc()), db, page)
        return _out([{"number": e.number, "date": e.spent_on.isoformat(), "payee": e.payee, "what": e.description,
                      "amount": e.amount_ngwee, "status": e.status, "recorded_by": e.recorded_by,
                      "decided_by": e.decided_by or "", "receipt": "yes" if e.receipt_file_id else "no",
                      "link": "/expenses"} for (e,) in rows], total, page, None,
                    [("number", "Number", "text"), ("date", "Date", "date"), ("payee", "Paid to", "text"),
                     ("what", "For", "text"), ("amount", "Amount", "ngwee"), ("status", "Status", "text"),
                     ("recorded_by", "Recorded by", "text"), ("decided_by", "Approved by", "text"),
                     ("receipt", "Receipt", "text")])
    if kind == "stock":
        stmt = (select(StockMove, Ingredient.name, Ingredient.unit).join(Ingredient, Ingredient.id == StockMove.ingredient_id)
                .where(StockMove.created_at >= start, StockMove.created_at < end))
        if f.get("ingredient"):
            stmt = stmt.where(StockMove.ingredient_id == f["ingredient"])
        if f.get("move"):
            stmt = stmt.where(StockMove.kind == f["move"])
        rows, total = _page(stmt.order_by(StockMove.created_at.desc()), db, page)
        return _out([{"when": m.created_at.isoformat(), "ingredient": name, "unit": unit, "kind": m.kind,
                      "quantity": m.quantity_milli, "value": m.value_ngwee, "reference": m.reference, "note": m.note,
                      "by": m.created_by} for m, name, unit in rows], total, page, None,
                    [("when", "When", "date"), ("ingredient", "Ingredient", "text"), ("unit", "Unit", "text"),
                     ("kind", "Movement", "text"), ("quantity", "Quantity", "qty"), ("value", "Value", "ngwee"),
                     ("reference", "Reference", "text"), ("by", "By", "text")])
    if kind == "purchases":
        stmt = (select(Purchase, Supplier.name).join(Supplier, Supplier.id == Purchase.supplier_id)
                .where(Purchase.status == "received", Purchase.received_at >= start, Purchase.received_at < end))
        if f.get("supplier"):
            stmt = stmt.where(Supplier.name == f["supplier"])
        rows, total = _page(stmt.order_by(Purchase.received_at.desc()), db, page)
        return _out([{"number": pur.number, "supplier": s, "received": pur.received_at.isoformat(),
                      "invoice": pur.invoice_number, "total": pur.total_ngwee} for pur, s in rows], total, page, None,
                    [("number", "Delivery", "text"), ("supplier", "Supplier", "text"), ("received", "Received", "date"),
                     ("invoice", "Invoice", "text"), ("total", "Total", "ngwee")])
    return _out([], 0, page, None, [])


def _out(rows, total, page, sum_ngwee, columns, title: str = "") -> dict:
    return {"rows": rows, "total": total, "page": page, "pages": max(1, -(-total // PAGE)), "sum_ngwee": sum_ngwee,
            "columns": [{"key": k, "label": l, "unit": u} for k, l, u in columns], "title": title}
