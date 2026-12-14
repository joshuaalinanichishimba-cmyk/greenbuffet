"""The owner's security summary: one card, on the dashboard, that answers
"is anything wrong with who can get in?" without opening five screens.

It counts and lists; it does not accuse anyone. Each line links to the screen
where the detail is.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import current_user, requires, require_fresh
from app.models.access import LoginAttempt, Setting, User, UserSession
from app.models.ops import Incident, SecurityEvent
from app.services.accounts import has_two_step

router = APIRouter(prefix="/owner", tags=["owner"])


@router.get("/security-summary")
def security_summary(db: Session = Depends(get_db), user: User = Depends(requires("security.manage"))):
    now = datetime.now(timezone.utc)
    week = now - timedelta(days=7)

    failed = db.execute(
        select(LoginAttempt.email, func.count(LoginAttempt.id))
        .where(LoginAttempt.succeeded.is_(False), LoginAttempt.at >= week)
        .group_by(LoginAttempt.email).order_by(func.count(LoginAttempt.id).desc())
    ).all()
    people = db.scalars(select(User)).all()
    active = [u for u in people if u.is_active and not u.archived_at]
    must_have = [u for u in active if u.role_id in ("owner", "it")]
    test_mode = db.get(Setting, "signin.fill_passwords")
    test_on = bool(test_mode and test_mode.value == "true")

    sessions = db.scalar(select(func.count(UserSession.id)).where(
        UserSession.ended_at.is_(None), UserSession.expires_at > now)) or 0
    new_sessions = db.scalar(select(func.count(UserSession.id)).where(UserSession.started_at >= week)) or 0
    events = db.execute(
        select(SecurityEvent.severity, func.count(SecurityEvent.id))
        .where(SecurityEvent.status == "open", SecurityEvent.at >= week).group_by(SecurityEvent.severity)
    ).all()
    incidents = db.scalar(select(func.count(Incident.id)).where(Incident.status.notin_(("resolved", "closed")))) or 0

    warnings = []
    if test_on:
        warnings.append("Test sign-in mode is on: two-step sign-in is not being asked for. Switch it off before real use.")
    missing = [u.name for u in must_have if not has_two_step(u)]
    if missing:
        warnings.append(f"Two-step sign-in not set up: {', '.join(missing)}.")
    if any(n >= 10 for _, n in failed):
        warnings.append("An account had ten or more wrong passwords this week.")
    from app.services.recovery import open_count
    unposted = open_count(db)
    if unposted:
        warnings.append(f"{unposted} record{'' if unposted == 1 else 's'} not yet in the books. "
                        "See Spending, Month end, Accounting to put right.")
    if settings.ENVIRONMENT in ("staging", "production") and not settings.EMAIL_MODE == "smtp":
        warnings.append("Email is not set up, so password resets and security notices cannot be sent.")

    return {
        "warnings": warnings,
        "failed_sign_ins": {"total": sum(n for _, n in failed),
                            "accounts": [{"email": e, "count": n} for e, n in failed[:5]]},
        "accounts": {
            "active": len(active),
            "suspended": sum(1 for u in people if not u.is_active and not u.archived_at),
            "archived": sum(1 for u in people if u.archived_at),
        },
        "two_step": {"required": len(must_have), "set_up": len(must_have) - len(missing), "missing": missing,
                     "test_mode": test_on},
        "sessions": {"open": sessions, "started_this_week": new_sessions},
        "security_events": {sev: n for sev, n in events},
        "open_incidents": incidents,
    }


# ---- requests that need both owners ----------------------------------------------------

from app.models.approvals import OwnerApproval, OwnerRequest  # noqa: E402
from app.services import dual  # noqa: E402


class RequestOut(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime
    action: str
    label: str
    summary: str
    reason: str
    requested_by: str
    approvals_needed: int
    approved_by: list[str]
    status: str
    decided_by: str | None
    decided_at: datetime | None
    result: str
    # For the person looking: what they may do with it.
    can_approve: bool
    can_cancel: bool


class RejectIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


def _request_out(db: Session, r: OwnerRequest, viewer: User) -> RequestOut:
    approvals = db.scalars(select(OwnerApproval).where(OwnerApproval.request_id == r.id)).all()
    waiting = r.status == "waiting"
    return RequestOut(
        id=r.id, created_at=r.created_at, expires_at=r.expires_at, action=r.action,
        label=dual.ACTIONS.get(r.action, (r.action,))[0], summary=r.summary, reason=r.reason,
        requested_by=r.requested_by, approvals_needed=r.approvals_needed,
        approved_by=[a.owner_name for a in approvals], status=r.status, decided_by=r.decided_by,
        decided_at=r.decided_at, result=r.result,
        can_approve=waiting and viewer.role_id == "owner" and viewer.id != r.requested_by_id
        and all(a.owner_id != viewer.id for a in approvals),
        can_cancel=waiting and viewer.id == r.requested_by_id,
    )


@router.get("/requests", response_model=list[RequestOut])
def owner_requests(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Owners see every request; anyone else sees only their own."""
    dual._expire_old(db)
    db.commit()
    stmt = select(OwnerRequest).order_by(OwnerRequest.created_at.desc()).limit(200)
    if user.role_id != "owner":
        stmt = stmt.where(OwnerRequest.requested_by_id == user.id)
    return [_request_out(db, r, user) for r in db.scalars(stmt).all()]


@router.post("/requests/{request_id}/approve", response_model=RequestOut)
def approve_request(request_id: str, db: Session = Depends(get_db), user: User = Depends(require_fresh("approvals"))):
    r = dual.approve(db, request_id, user)
    db.commit()
    return _request_out(db, r, user)


@router.post("/requests/{request_id}/reject", response_model=RequestOut)
def reject_request(request_id: str, body: RejectIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    r = dual.reject(db, request_id, user, body.reason)
    db.commit()
    return _request_out(db, r, user)


@router.post("/requests/{request_id}/cancel", response_model=RequestOut)
def cancel_request(request_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    r = dual.cancel(db, request_id, user)
    db.commit()
    return _request_out(db, r, user)
