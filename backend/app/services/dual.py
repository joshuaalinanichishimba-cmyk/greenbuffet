"""Dual-owner approval: making a request, approving it, and running it.

How it fits together:

1. An endpoint that does something sensitive calls ask() instead of doing it
   when dual approval applies. ask() saves an OwnerRequest with the exact
   payload and returns it; the endpoint answers 202 with the request.
2. Owners see waiting requests (GET /owner/requests) and approve or reject.
3. approve() checks every rule, records the approval, and when enough owners
   have approved runs the action through ACTIONS[action], inside the same
   transaction. If the action fails (say the order was refunded meanwhile),
   nothing it did is kept and the request is marked failed with the reason.

The rules are enforced here and in the database (one approval per owner per
request), never only on screen.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.access import User
from app.models.approvals import OwnerApproval, OwnerRequest

LIFETIME = timedelta(hours=72)

# Filled in by the modules that own each action, at import time:
#   ACTIONS["reopen_month"] = (label, run(db, payload, approver, requester) -> str)
ACTIONS: dict[str, tuple[str, Callable[[Session, dict, User, User], str]]] = {}


def register(action: str, label: str):
    def wrap(fn):
        ACTIONS[action] = (label, fn)
        return fn
    return wrap


def _now() -> datetime:
    return datetime.now(timezone.utc)


def active_owners(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role_id == "owner", User.is_active.is_(True),
                                              User.archived_at.is_(None))).all())


def ask(db: Session, requester: User, action: str, target: str, summary: str, payload: dict,
        reason: str = "") -> OwnerRequest:
    """Saves the request and tells the owners. Does not run anything."""
    from app.services.accounts import notify
    from app.services.audit import record

    if action not in ACTIONS:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Unknown kind of owner request.")
    _expire_old(db)
    waiting = db.scalar(select(OwnerRequest).where(OwnerRequest.action == action, OwnerRequest.target == target,
                                                   OwnerRequest.status == "waiting"))
    if waiting:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"This already has a request waiting for the owners ({waiting.summary}). "
                            "Approve, reject or cancel that one first.")
    owners = active_owners(db)
    needed = 1 if requester.role_id == "owner" else 2
    eligible = [o for o in owners if o.id != requester.id]
    if len(eligible) < needed:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This needs both owners, and there are not enough active owner accounts to approve it. "
            "Add the second owner's account first.",
        )
    req = OwnerRequest(created_at=_now(), expires_at=_now() + LIFETIME, action=action, target=target[:80],
                       summary=summary[:300], payload=json.dumps(payload, default=str), reason=reason.strip()[:300],
                       requested_by_id=requester.id, requested_by=requester.name, approvals_needed=needed)
    db.add(req)
    db.flush()
    record(db, requester.name, "security", "Owner approval requested", f"{ACTIONS[action][0]}: {summary}", req.id,
           after=payload)
    notify(db, eligible, "owner_requests", "Needs your approval", f"{requester.name}: {summary}",
           link="/owner-approvals", level="warning", optional=False)
    return req


def _expire_old(db: Session) -> None:
    for r in db.scalars(select(OwnerRequest).where(OwnerRequest.status == "waiting",
                                                   OwnerRequest.expires_at < _now())).all():
        r.status, r.decided_at, r.result = "expired", _now(), "Not approved within 72 hours."


def approve(db: Session, request_id: str, owner: User) -> OwnerRequest:
    from app.services.audit import record

    req = _open_request(db, request_id, owner)
    if req.requested_by_id == owner.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You made this request, so the other owner has to approve it.")
    if db.scalar(select(OwnerApproval).where(OwnerApproval.request_id == req.id, OwnerApproval.owner_id == owner.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "You have already approved this. It is waiting for the other owner.")
    db.add(OwnerApproval(request_id=req.id, owner_id=owner.id, owner_name=owner.name, at=_now()))
    db.flush()
    count = db.scalar(select(func.count(OwnerApproval.id)).where(OwnerApproval.request_id == req.id)) or 0
    record(db, owner.name, "security", "Owner approval given", f"{ACTIONS[req.action][0]}: {req.summary}", req.id)
    if count < req.approvals_needed:
        return req
    _run(db, req, owner)
    return req


def _run(db: Session, req: OwnerRequest, final_owner: User) -> None:
    from app.services.audit import record

    label, fn = ACTIONS[req.action]
    requester = db.get(User, req.requested_by_id)
    savepoint = db.begin_nested()
    try:
        outcome = fn(db, json.loads(req.payload), final_owner, requester)
        savepoint.commit()
        req.status, req.result = "done", (outcome or "Done.")[:400]
    except HTTPException as problem:
        savepoint.rollback()
        req.status, req.result = "failed", str(problem.detail)[:400]
    except Exception as problem:  # recorded, never half-done
        savepoint.rollback()
        req.status, req.result = "failed", f"{type(problem).__name__}: {problem}"[:400]
    req.decided_at, req.decided_by = _now(), final_owner.name
    record(db, final_owner.name, "security", f"Owner request {req.status}", f"{label}: {req.summary}. {req.result}",
           req.id)


def reject(db: Session, request_id: str, owner: User, reason: str) -> OwnerRequest:
    from app.services.audit import record

    req = _open_request(db, request_id, owner)
    if req.requested_by_id == owner.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cancel your own request instead of rejecting it.")
    req.status, req.decided_at, req.decided_by, req.result = "rejected", _now(), owner.name, reason.strip()[:400]
    record(db, owner.name, "security", "Owner request rejected", f"{req.summary}: {reason.strip()}", req.id)
    return req


def cancel(db: Session, request_id: str, user: User) -> OwnerRequest:
    from app.services.audit import record

    req = db.get(OwnerRequest, request_id)
    if not req:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found.")
    if req.requested_by_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the person who asked can cancel a request.")
    if req.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, f"That request is already {req.status}.")
    req.status, req.decided_at, req.decided_by, req.result = "cancelled", _now(), user.name, "Cancelled by the person who asked."
    record(db, user.name, "security", "Owner request cancelled", req.summary, req.id)
    return req


def _open_request(db: Session, request_id: str, owner: User) -> OwnerRequest:
    if owner.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can decide owner requests.")
    _expire_old(db)
    # Locked, so two owners clicking at the same moment cannot both run it.
    req = db.scalar(select(OwnerRequest).where(OwnerRequest.id == request_id).with_for_update())
    if not req:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found.")
    if req.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, f"That request is already {req.status}.")
    return req


def pending(request: OwnerRequest) -> dict:
    """What an endpoint returns (with status 202) instead of doing the action."""
    return {"pending_request": {"id": request.id, "summary": request.summary, "approvals_needed": request.approvals_needed,
                                "expires_at": request.expires_at.isoformat()},
            "message": ("Sent to the other owner to approve." if request.approvals_needed == 1
                        else "Sent to both owners to approve.")}
