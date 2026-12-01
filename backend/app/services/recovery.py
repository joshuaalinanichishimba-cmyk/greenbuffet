"""Accounting that could not be posted is kept, shown and retried.

Simple version: the till must not stop because the books could not be
written, but the books must never silently miss a sale either. So when a
journal entry fails, the sale, refund or delivery is kept exactly as it was,
and an "accounting task" is saved saying what still has to be posted and why
it failed. Owners and accountants are told, the task shows on the Month end
screen, the month cannot be closed while it is open, and it can be retried
once the cause is fixed.

Technical version:

- post_safely() runs one posting inside a SAVEPOINT. If it raises anything,
  only that savepoint is rolled back (no half-written journal lines), the
  business record in the outer transaction is untouched, and an
  AccountingTask row is added in the same transaction, so it is committed
  with the sale or not at all.
- One open task per (kind, object), enforced by a partial unique index.
- retry() reloads the business record by id and calls the same posting
  function. Every posting function checks already_posted() for its
  reference first, so a retry after a partial success cannot double post.
- Tasks live in the database: they survive restarts and are audited.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.ops import AccountingTask

log = logging.getLogger("greenbuffet.accounting")

KINDS = {
    "sale": "Sale",
    "cost_of_sales": "Cost of the food sold",
    "refund": "Refund",
    "shift_variance": "Till over or short",
    "cash_movement": "Cash into or out of a till",
    "cash_reversal": "Cash movement turned down",
    "debt_collected": "Money collected on an owing order",
    "failed_payment": "Payment that failed after the sale",
    "waste": "Stock thrown away",
    "purchase": "Delivery from a supplier",
    "supplier_payment": "Payment to a supplier",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def post_safely(db: Session, kind: str, object_id: str, reference: str, attempt: Callable[[], object],
                day: date | None = None, detail: dict | None = None, who: str = "system") -> bool:
    """Runs attempt() inside a savepoint. True if it posted (or had nothing
    to post); False if it failed and a task was kept instead."""
    savepoint = db.begin_nested()
    try:
        attempt()
        savepoint.commit()
        return True
    except Exception as exc:  # any failure: kept as a task, never swallowed
        savepoint.rollback()
        _keep(db, kind, object_id, reference, exc, day, detail or {}, who)
        return False


def _keep(db: Session, kind: str, object_id: str, reference: str, exc: Exception, day: date | None,
          detail: dict, who: str) -> None:
    from app.services.accounts import notify, people_who_can
    from app.services.audit import record
    from app.services.ops import clean

    message = clean(f"{type(exc).__name__}: {exc}", 400)
    log.error("Accounting not posted: %s %s (%s): %s", kind, reference, object_id, message)
    task = db.scalar(select(AccountingTask).where(AccountingTask.kind == kind, AccountingTask.object_id == object_id,
                                                  AccountingTask.status == "open"))
    if task:
        task.attempts += 1
        task.error, task.last_attempt_at = message, _now()
        return
    db.add(AccountingTask(created_at=_now(), kind=kind, object_id=object_id, reference=reference[:60],
                          entry_day=day.isoformat() if day else "", detail=json.dumps(detail), error=message,
                          last_attempt_at=_now()))
    record(db, who, "money", "Accounting not posted",
           f"{KINDS.get(kind, kind)} {reference}: kept for retry. {message}", reference)
    people = {u.id: u for u in people_who_can(db, "journal.approve") + people_who_can(db, "periods.close")}
    notify(db, list(people.values()), "accounting", f"Not in the books yet: {KINDS.get(kind, kind).lower()} {reference}",
           "The record itself is safe. Open Month end to see why and retry.", link="/expenses/month-end",
           level="warning")


# ---- putting it right ----------------------------------------------------------

def _run(db: Session, task: AccountingTask) -> object:
    """Calls the same posting function the original action called, with the
    business record reloaded from the database."""
    from app.models.sales import CashMovement, Order, Payment, Shift
    from app.models.menu import Ingredient
    from app.models.stock import Purchase, StockMove, SupplierPayment
    from app.services import posting

    detail = json.loads(task.detail or "{}")
    when = date.fromisoformat(task.entry_day) if task.entry_day else None
    kind = task.kind
    if kind == "sale":
        return posting.post_sale(db, _need(db.get(Order, task.object_id)), when)
    if kind == "cost_of_sales":
        order = _need(db.get(Order, task.object_id))
        used = db.scalar(select(func.coalesce(func.sum(StockMove.value_ngwee), 0)).where(
            StockMove.kind == "sale", StockMove.reference == order.number)) or 0
        return posting.post_cost_of_sales(db, order, abs(int(used)))
    if kind == "refund":
        payment = _need(db.get(Payment, task.object_id))
        return posting.post_refund(db, _need(db.get(Order, payment.order_id)), payment)
    if kind == "shift_variance":
        return posting.post_shift_variance(db, _need(db.get(Shift, task.object_id)))
    if kind in ("cash_movement", "cash_reversal"):
        return posting.post_cash_movement(db, _need(db.get(CashMovement, task.object_id)),
                                          who=detail.get("who", "system"), reverse=kind == "cash_reversal")
    if kind == "debt_collected":
        payment = _need(db.get(Payment, task.object_id))
        return posting.post_debt_collected(db, _need(db.get(Order, payment.order_id)), payment,
                                           who=detail.get("who", "system"))
    if kind == "failed_payment":
        payment = _need(db.get(Payment, task.object_id))
        return posting.post_failed_payment(db, _need(db.get(Order, payment.order_id)), payment,
                                           who=detail.get("who", "system"))
    if kind == "waste":
        move = _need(db.get(StockMove, task.object_id))
        ingredient = db.get(Ingredient, move.ingredient_id)
        return posting.post_waste(db, ingredient.name if ingredient else "stock", move.value_ngwee,
                                  task.reference, detail.get("who"))
    if kind == "purchase":
        return posting.post_purchase(db, _need(db.get(Purchase, task.object_id)))
    if kind == "supplier_payment":
        payment = _need(db.get(SupplierPayment, task.object_id))
        return posting.post_supplier_payment(db, _need(db.get(Purchase, payment.purchase_id)), payment)
    raise ValueError(f"Unknown kind of accounting task: {kind}")


def _need(row):
    if row is None:
        raise LookupError("The business record this belongs to is missing.")
    return row


def retry(db: Session, task: AccountingTask, who: str) -> bool:
    """Tries the posting again. True if it is now in the books."""
    from app.services.audit import record
    from app.services.ops import clean

    if task.status != "open":
        return task.status == "resolved"
    savepoint = db.begin_nested()
    try:
        entry = _run(db, task)
        savepoint.commit()
    except Exception as exc:
        savepoint.rollback()
        task.attempts += 1
        task.error, task.last_attempt_at = clean(f"{type(exc).__name__}: {exc}", 400), _now()
        return False
    task.status, task.resolved_by, task.resolved_at = "resolved", who, _now()
    task.resolution = (f"Posted as {entry.number}" if entry is not None and hasattr(entry, "number")
                       else "Already in the books, or nothing to post")
    record(db, who, "money", "Accounting posted on retry",
           f"{KINDS.get(task.kind, task.kind)} {task.reference}: {task.resolution}", task.reference)
    return True


def open_count(db: Session, first: date | None = None, last: date | None = None) -> int:
    stmt = select(func.count(AccountingTask.id)).where(AccountingTask.status == "open")
    if first and last:
        stmt = stmt.where(AccountingTask.entry_day >= first.isoformat(), AccountingTask.entry_day <= last.isoformat())
    return db.scalar(stmt) or 0
