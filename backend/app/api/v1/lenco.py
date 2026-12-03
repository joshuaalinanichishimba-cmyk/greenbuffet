"""Lenco mobile money at the till.

Simple version: the cashier enters the customer's number and network; the
customer gets a prompt on their own phone and approves it there with their
own PIN. The till shows "waiting" until this server has asked Lenco and
Lenco says the money arrived. Nothing here works until the business has
Lenco keys and LENCO_MODE is set; until then every route says it is off.

Technical version:

- GET  /lenco/status                  is it switched on, and in which mode
- POST /lenco/collections             start one (pos.use, Idempotency-Key)
- GET  /lenco/collections/{id}        where it stands; asks Lenco if not final
- GET  /lenco/collections             recent ones (payments.confirm)
- POST /lenco/webhook                 Lenco's notice; signature checked,
                                      then Lenco's status API is asked
                                      before anything is changed

The request body refuses unknown fields, so a PIN (or anything else) sent
by a careless client is rejected rather than stored.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.lenco import FINAL_STATES, WAITING_STATES, LencoCollection
from app.models.sales import Order
from app.services import lenco
from app.services.audit import record

router = APIRouter(prefix="/lenco", tags=["payments"])
can_sell = requires("pos.use")
can_check = requires("pos.use", "payments.confirm")
can_review = requires("payments.confirm")


class CollectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=1, max_length=32)
    phone: str = Field(min_length=9, max_length=20)
    operator: str
    amount_ngwee: int = Field(gt=0, le=100_000_000)


class CollectionOut(BaseModel):
    id: str
    order_id: str
    order_number: str
    reference: str
    operator: str
    phone_last4: str
    amount_ngwee: int
    status: str
    reason: str
    payment_id: str | None
    mode: str
    created_at: datetime
    created_by: str | None


def _out(db: Session, c: LencoCollection) -> CollectionOut:
    o = db.get(Order, c.order_id)
    return CollectionOut(id=c.id, order_id=c.order_id, order_number=o.number if o else "", reference=c.reference,
                         operator=c.operator, phone_last4=c.phone_last4, amount_ngwee=c.amount_ngwee, status=c.status,
                         reason=c.reason, payment_id=c.payment_id, mode=c.mode, created_at=c.created_at,
                         created_by=c.created_by)


def _need_enabled() -> None:
    if not lenco.enabled():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Lenco payments are not switched on. Take mobile money by hand with its reference.")


@router.get("/status")
def lenco_status(_: User = Depends(can_check)):
    return {"enabled": lenco.enabled(), "mode": settings.LENCO_MODE, "operators": list(lenco.OPERATORS)}


@router.post("/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
def collect(body: CollectIn, db: Session = Depends(get_db), user: User = Depends(can_sell),
            idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    _need_enabled()
    if body.operator not in lenco.OPERATORS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose Airtel, MTN or Zamtel.")
    phone = lenco.clean_phone(body.phone)
    network = lenco.network_of(phone)
    if network is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "That is not a Zambian mobile money number. Airtel numbers start 097 or 077, "
                            "MTN 096 or 076, Zamtel 095 or 075.")
    if network != body.operator:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"That number is on {lenco.NETWORK_NAMES[network]}, not "
                            f"{lenco.NETWORK_NAMES[body.operator]}. Choose {lenco.NETWORK_NAMES[network]}.")
    if not idempotency_key or len(idempotency_key) < 8:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The till must send an Idempotency-Key.")
    # The reference is made from the key, so the same request sent twice
    # (a double tap, a retry after a dropped connection) finds the first one
    # instead of asking the customer to pay again.
    reference = "GB-" + "".join(ch for ch in idempotency_key if ch.isalnum() or ch in "-_")[:40]
    earlier = db.scalar(select(LencoCollection).where(LencoCollection.reference == reference))
    if earlier:
        if earlier.order_id != body.order_id or earlier.amount_ngwee != body.amount_ngwee \
                or earlier.phone_last4 != phone[-4:]:
            raise HTTPException(status.HTTP_409_CONFLICT, "That request key was already used for something else.")
        if earlier.status == "requested":
            # The first try never got an answer from Lenco. Ask whether it
            # arrived; if Lenco has never heard of it, send it now, under the
            # same reference, so it can still only ever be paid once.
            try:
                data = lenco.fetch_status(reference)
            except lenco.LencoError:
                try:
                    data = lenco.initiate(reference, earlier.amount_ngwee, phone, earlier.operator)
                except lenco.LencoError as problem:
                    earlier.reason = str(problem)[:300]
                    db.commit()
                    raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                        f"{problem} The request is kept; try again in a moment.")
            if data.get("status") in ("pending", "pay-offline", "failed"):
                earlier = lenco.apply(db, earlier.id, data)
            else:
                earlier = _check(db, earlier)
        return _out(db, earlier)
    order = db.scalar(select(Order).where(Order.id == body.order_id).with_for_update())
    if not order or order.status == "cancelled":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found.")
    if body.amount_ngwee > order.outstanding_ngwee:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That is more than the order owes.")
    waiting = db.scalar(select(LencoCollection).where(
        LencoCollection.order_id == order.id, LencoCollection.status.in_(WAITING_STATES)))
    if waiting:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A mobile money request for this order is still waiting. Check it before sending another.")
    from app.services.ops import control
    if not control(db, "electronic_payments"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Mobile money and card are switched off for now.")
    col = LencoCollection(order_id=order.id, reference=reference, operator=body.operator, phone_last4=phone[-4:],
                          amount_ngwee=body.amount_ngwee, requested_by_id=user.id, mode=settings.LENCO_MODE,
                          created_by=user.name)
    db.add(col)
    record(db, user.name, "money", "Mobile money requested",
           f"{order.number}: K{lenco.kwacha_text(body.amount_ngwee)} {body.operator} …{phone[-4:]}", order.number)
    db.commit()  # the request exists before Lenco is asked, so it is never lost
    try:
        data = lenco.initiate(reference, body.amount_ngwee, phone, body.operator)
    except lenco.LencoError as problem:
        # Not marked failed: Lenco may have received it. A check asks again.
        col.reason = str(problem)[:300]
        db.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            f"{problem} The request is kept; use Check to see whether it reached the customer.")
    col = lenco.apply(db, col.id, data) if data.get("status") in ("pending", "pay-offline", "failed") else col
    if col.status == "requested":
        # Lenco answered "successful" straight away, or something unexpected:
        # either way the status API decides, never the first answer.
        col = _check(db, col)
    return _out(db, col)


def _check(db: Session, col: LencoCollection) -> LencoCollection:
    if col.status in FINAL_STATES or not lenco.enabled():
        return col
    try:
        data = lenco.fetch_status(col.reference)
    except lenco.LencoError as problem:
        col.reason = str(problem)[:300]
        db.commit()
        return col
    return lenco.apply(db, col.id, data)


@router.get("/collections/{collection_id}", response_model=CollectionOut)
def collection(collection_id: str, db: Session = Depends(get_db), _: User = Depends(can_check)):
    col = db.get(LencoCollection, collection_id)
    if not col:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return _out(db, _check(db, col))


# How long the customer gets before the cashier may stop waiting. Lenco and
# the networks time a prompt out after about a minute; this leaves room.
GIVE_UP_AFTER = timedelta(seconds=90)


@router.post("/collections/{collection_id}/stop", response_model=CollectionOut)
def stop_waiting(collection_id: str, db: Session = Depends(get_db), user: User = Depends(can_sell)):
    """The customer did not answer. Lenco is asked once more first; if it is
    still waiting, the till is freed to try again or take another method.
    The request is not forgotten: a late approval is still checked and either
    put on the order or reported for a refund."""
    col = db.get(LencoCollection, collection_id)
    if not col:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    col = _check(db, col)
    if col.status not in ("requested", "pending", "pay-offline"):
        return _out(db, col)
    waited = datetime.now(timezone.utc) - col.created_at
    if waited < GIVE_UP_AFTER:
        left = int((GIVE_UP_AFTER - waited).total_seconds()) + 1
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Give the customer a little longer to answer on their phone ({left} seconds).")
    col.status, col.reason = "abandoned", f"Stopped waiting by {user.name}: the customer did not answer."
    record(db, user.name, "money", "Stopped waiting for mobile money", col.reference, col.reference)
    db.commit()
    return _out(db, col)


@router.get("/network")
def network(phone: str, _: User = Depends(can_sell)):
    """Which network a number is on, so the till can choose it for the cashier."""
    cleaned = lenco.clean_phone(phone)
    found = lenco.network_of(cleaned)
    return {"network": found, "name": lenco.NETWORK_NAMES.get(found or "", "")}


@router.get("/collections", response_model=list[CollectionOut])
def collections(days: int = 7, db: Session = Depends(get_db), _: User = Depends(can_review)):
    since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 62)))
    rows = db.scalars(select(LencoCollection).where(LencoCollection.created_at >= since)
                      .order_by(LencoCollection.created_at.desc()).limit(300)).all()
    return [_out(db, c) for c in rows]


@router.post("/webhook", status_code=status.HTTP_200_OK)
async def webhook(request: Request, db: Session = Depends(get_db),
                  signature: str | None = Header(default=None, alias="X-Lenco-Signature")):
    """Lenco's notice that something changed. Believed only as far as its
    signature, and even then only as a reason to ask Lenco's status API."""
    if not lenco.enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    raw = await request.body()
    # The rest reads and writes the database and may ask Lenco's status API
    # over the network: on a worker thread, so it never holds up the event
    # loop every other request shares.
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_webhook, db, raw, signature)


def _webhook(db: Session, raw: bytes, signature: str | None) -> dict:
    if len(raw) > 64_000 or not lenco.signature_ok(raw, signature):
        record(db, "Lenco", "security", "Lenco notice refused", "Bad or missing signature")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Signature not valid.")
    try:
        event = json.loads(raw)
        reference = str((event.get("data") or {}).get("reference") or "")
    except (ValueError, AttributeError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not JSON.")
    col = db.scalar(select(LencoCollection).where(LencoCollection.reference == reference)) if reference else None
    if not col:
        # Not one of ours (a collection made elsewhere on the account): noted, nothing changed.
        record(db, "Lenco", "money", "Lenco notice for an unknown reference", reference[:60] or "(none)")
        db.commit()
        return {"ok": True}
    _check(db, col)
    return {"ok": True}
