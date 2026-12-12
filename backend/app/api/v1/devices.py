"""Offline devices and passes: register a till, approve it, give a cashier a
signed pass for it, take back what the device reports, and revoke.

Simple version:
1. On the till computer, signed in online, someone presses "Register this
   device". The browser makes its own key pair and sends only the public half.
2. An owner approves the device (or the owner registering it approves it at
   once).
3. Each cashier who will work offline on it presses "Prepare for offline" and
   chooses a PIN. The server signs a pass for that cashier on that device for
   12 hours (the owners can change that). The PIN never leaves the device.
4. With the internet down, the cashier unlocks the till with the PIN; the
   device checks the pass and the PIN itself.
5. When the internet is back, the device reports in, sends its sales and its
   record of what happened, and learns at once if it or the person was
   revoked.

What the server enforces, not the screen:
- A pass is only given to an active account holding offline.use, signed in
  online right now (two-step included, by the usual sign-in), on an approved
  device that proves it holds the registered key.
- A pass only ever says "sell cash" (and print). Nothing else can be done
  offline: there is no offline path into accounts, prices, refunds, payroll,
  approvals or settings, because those calls all need the server.
- Every offline sale that arrives is checked against its pass and the
  device's signature (see offline.py). A sale that fails the check is still
  kept, because the cash was taken, and is marked for the owners.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import current_user, requires
from app.models.access import Setting, User
from app.models.offline import OfflineDevice, OfflineEvent, OfflineGrant
from app.models.sales import Order
from app.services import offline_pass as op
from app.services.accounts import notify_owners
from app.services.approvals import setting_int
from app.services.audit import record

router = APIRouter(prefix="/offline", tags=["offline"])

HOURS_KEY = "offline.pass_hours"
# Whether a cashier may open a till while offline. Off unless the owners
# switch it on: a till opened offline has a float nobody checked online.
OPEN_TILL_KEY = "offline.open_till"
DEFAULT_HOURS = 12
MAX_HOURS = 72
POLICY_VERSION = 1
# What a pass allows. Deliberately short: selling for cash and printing.
SCOPE = ("cash_sale", "print")

can_manage = requires("offline.manage")
can_view = requires("offline.manage", "it.view")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _perms(user: User) -> set[str]:
    return set(user.permission_codes)


def _device_out(d: OfflineDevice, db: Session) -> dict:
    grants = db.scalars(select(OfflineGrant).where(OfflineGrant.device_id == d.id)
                        .order_by(OfflineGrant.issued_at.desc()).limit(20)).all()
    now = _now()
    people: dict[str, dict] = {}
    for g in grants:
        if g.user_id in people:
            continue
        u = db.get(User, g.user_id)
        people[g.user_id] = {
            "user_id": g.user_id, "name": u.name if u else "Unknown", "issued_at": g.issued_at.isoformat(),
            "expires_at": g.expires_at.isoformat(),
            "state": "revoked" if g.revoked_at else "in force" if g.expires_at > now else "expired",
        }
    return {
        "id": d.id, "name": d.name, "status": d.status, "key_print": d.key_print,
        "registered_by": d.registered_by, "registered_at": d.registered_at.isoformat(),
        "decided_by": d.decided_by, "decided_at": d.decided_at.isoformat() if d.decided_at else None,
        "revoke_reason": d.revoke_reason,
        "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
        "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
        "reported_at": d.reported_at.isoformat() if d.reported_at else None,
        "reported_waiting": d.reported_waiting, "reported_waiting_ngwee": d.reported_waiting_ngwee,
        "reported_problems": d.reported_problems, "app_version": d.app_version,
        "diagnostics": _diag(d.diagnostics),
        "people": list(people.values()),
    }


def _diag(text: str) -> dict:
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


# Only these facts are kept from a device's diagnostics; anything else it
# sends is dropped, so nothing personal or secret can be stored this way.
DIAG_KEYS = {"worker": 40, "worker_cache": 60, "update_waiting": 5, "installed": 5, "secure": 5, "db_version": 10,
             "storage_used_mb": 12, "storage_quota_mb": 12, "persisted": 5, "unsent_events": 10,
             "last_sync_error": 200, "browser": 120, "screen": 20, "online_flag": 5}


def _clean_diag(raw: dict) -> str:
    out = {}
    for k, limit in DIAG_KEYS.items():
        if k in raw and raw[k] is not None:
            v = raw[k]
            out[k] = v if isinstance(v, (bool, int, float)) else str(v)[:limit]
    return json.dumps(out, separators=(",", ":"))


# ---- the server's public key ------------------------------------------------------

@router.get("/key")
def server_key() -> dict:
    """The public half of the key that signs passes. Public on purpose: it
    lets a device check a pass, and cannot make one."""
    return {"jwk": op.public_jwk(), "policy_version": POLICY_VERSION}


# ---- registering and deciding ----------------------------------------------------

class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    public_key: dict


@router.post("/devices", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    perms = _perms(user)
    if not perms & {"offline.use", "offline.manage"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{user.role.label} accounts cannot register offline devices.")
    try:
        jwk = op.clean_jwk(body.public_key)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That is not a usable device key.")
    fingerprint = op.key_print(jwk)
    existing = db.scalar(select(OfflineDevice).where(OfflineDevice.key_print == fingerprint))
    if existing:
        return _device_out(existing, db)
    now = _now()
    owner_now = "offline.manage" in perms
    device = OfflineDevice(
        name=body.name.strip(), public_key=jwk, key_print=fingerprint,
        status="approved" if owner_now else "waiting",
        registered_by_id=user.id, registered_by=user.name, registered_at=now,
        decided_by=user.name if owner_now else "", decided_at=now if owner_now else None,
        user_agent=(request.headers.get("user-agent") or "")[:200], last_seen_at=now,
    )
    db.add(device)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return _device_out(db.scalar(select(OfflineDevice).where(OfflineDevice.key_print == fingerprint)), db)
    record(db, user.name, "security", "Offline device registered",
           f"{device.name} ({fingerprint}), {'approved by them' if owner_now else 'waiting for an owner'}", device.id)
    if not owner_now:
        notify_owners(db, "offline_devices", "A till wants to work offline",
                      f"{user.name} registered {device.name}. Approve or refuse it under Offline devices.",
                      link="/devices", level="info")
    db.commit()
    return _device_out(device, db)


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    devices = db.scalars(select(OfflineDevice).where(OfflineDevice.archived_at.is_(None))
                         .order_by(OfflineDevice.registered_at.desc())).all()
    since = _now() - timedelta(days=30)
    offline_orders = select(Order).where(Order.offline_id.is_not(None), Order.offline_synced_at >= since)
    rows = db.scalars(offline_orders).all()
    delays = [(o.offline_synced_at - o.offline_taken_at).total_seconds() for o in rows
              if o.offline_synced_at and o.offline_taken_at]
    review = db.scalars(select(Order).where(Order.offline_review != "").order_by(Order.created_at.desc()).limit(50)).all()
    events = db.scalars(select(OfflineEvent).order_by(OfflineEvent.at.desc()).limit(80)).all()
    return {
        "devices": [_device_out(d, db) for d in devices],
        "hours": setting_int(db, HOURS_KEY, DEFAULT_HOURS),
        "open_till": setting_int(db, OPEN_TILL_KEY, 0) == 1,
        "can_manage": "offline.manage" in _perms(user),
        "can_reauthorise": bool(_perms(user) & {"offline.manage", "it.repair"}),
        # From the records the server has. Sales still on a device it has not
        # heard from are not in these figures, and cannot be.
        "last_30_days": {
            "sales": len(rows), "value_ngwee": sum(o.total_ngwee for o in rows),
            "average_delay_minutes": round(sum(delays) / len(delays) / 60, 1) if delays else None,
            "longest_delay_minutes": round(max(delays) / 60, 1) if delays else None,
        },
        "to_review": [{"number": o.number, "total_ngwee": o.total_ngwee, "taken_at": o.offline_taken_at.isoformat()
                       if o.offline_taken_at else None, "why": o.offline_review, "by": o.created_by} for o in review],
        "events": [{"at": e.at.isoformat(), "received_at": e.received_at.isoformat(), "kind": e.kind,
                    "detail": e.detail, "user": e.user_name, "device_id": e.device_id} for e in events],
    }


class DecideIn(BaseModel):
    reason: str = Field(default="", max_length=300)


@router.post("/devices/{device_id}/approve")
def approve(device_id: str, db: Session = Depends(get_db), user: User = Depends(can_manage)) -> dict:
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    if d.status == "revoked":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A revoked device is never approved again. Register it afresh on that device.")
    if d.status != "approved":
        d.status, d.decided_by, d.decided_at = "approved", user.name, _now()
        record(db, user.name, "security", "Offline device approved", f"{d.name} ({d.key_print})", d.id)
        db.commit()
    return _device_out(d, db)


@router.post("/devices/{device_id}/revoke")
def revoke(device_id: str, body: DecideIn, db: Session = Depends(get_db), user: User = Depends(can_manage)) -> dict:
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    if not body.reason.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say why the device is revoked.")
    now = _now()
    if d.status != "revoked":
        d.status, d.decided_by, d.decided_at, d.revoke_reason = "revoked", user.name, now, body.reason.strip()
        for g in db.scalars(select(OfflineGrant).where(OfflineGrant.device_id == d.id,
                                                       OfflineGrant.revoked_at.is_(None))).all():
            g.revoked_at, g.revoked_why = now, "device revoked"
        record(db, user.name, "security", "Offline device revoked", f"{d.name}: {body.reason.strip()}", d.id)
        db.commit()
    return _device_out(d, db)


class RenameIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)


@router.patch("/devices/{device_id}")
def rename_device(device_id: str, body: RenameIn, db: Session = Depends(get_db), user: User = Depends(can_manage)) -> dict:
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    old, d.name = d.name, " ".join(body.name.split())
    record(db, user.name, "security", "Offline device renamed", f"{old} to {d.name}", d.id)
    db.commit()
    return _device_out(d, db)


@router.post("/devices/{device_id}/remove")
def remove_device(device_id: str, db: Session = Depends(get_db), user: User = Depends(can_manage)) -> dict:
    """Takes a device off the list (1.42.0). Only one that is revoked or was
    never approved, and that last reported no sales waiting: removing a till
    must never hide cash it still holds. Its record stays, so sales it signed
    can still be checked."""
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    if d.status == "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Revoke the device first (with a reason), then remove it.")
    if d.reported_waiting:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"This device last reported {d.reported_waiting} sale(s) not yet sent. Send them, or have a "
                            "manager deal with them, before removing it.")
    d.archived_at = _now()
    record(db, user.name, "security", "Offline device removed from the list", d.name, d.id)
    db.commit()
    return {"removed": True}


@router.post("/devices/{device_id}/reauthorise")
def reauthorise(device_id: str, body: DecideIn, db: Session = Depends(get_db),
                user: User = Depends(requires("offline.manage", "it.repair"))) -> dict:
    """Ends every pass on a device, so each person must sign in online and
    prepare again before working offline on it. Used after a repair, a
    suspicion or a change of staff. The device stays approved, and nothing
    on it is deleted: its waiting sales are still sent."""
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such device.")
    now = _now()
    ended = 0
    for g in db.scalars(select(OfflineGrant).where(OfflineGrant.device_id == d.id,
                                                   OfflineGrant.revoked_at.is_(None))).all():
        g.revoked_at, g.revoked_why = now, "re-authorisation asked for"
        ended += 1
    record(db, user.name, "security", "Offline device re-authorisation asked for",
           f"{d.name}: {ended} pass(es) ended. {body.reason.strip()}".strip(), d.id)
    db.commit()
    return _device_out(d, db) | {"passes_ended": ended}


class PolicyIn(BaseModel):
    hours: int = Field(ge=1, le=MAX_HOURS)
    open_till: bool | None = None


@router.put("/policy")
def set_policy(body: PolicyIn, db: Session = Depends(get_db), user: User = Depends(can_manage)) -> dict:
    row = db.get(Setting, HOURS_KEY)
    before = row.value if row else str(DEFAULT_HOURS)
    if row:
        row.value = str(body.hours)
    else:
        db.add(Setting(key=HOURS_KEY, value=str(body.hours), label="Hours an offline pass lasts"))
    record(db, user.name, "security", "Offline pass length changed", f"{before} to {body.hours} hours", HOURS_KEY)
    if body.open_till is not None:
        row = db.get(Setting, OPEN_TILL_KEY)
        value = "1" if body.open_till else "0"
        if row:
            row.value = value
        else:
            db.add(Setting(key=OPEN_TILL_KEY, value=value, label="Cashiers may open a till while offline"))
        record(db, user.name, "security", "Offline till opening " + ("allowed" if body.open_till else "not allowed"),
               "Passes issued from now on carry this rule", OPEN_TILL_KEY)
    db.commit()
    return {"hours": body.hours, "open_till": setting_int(db, OPEN_TILL_KEY, 0) == 1}


# ---- passes ----------------------------------------------------------------------

@router.get("/devices/{device_id}/challenge")
def challenge(device_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    if not db.get(OfflineDevice, device_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This device is not registered.")
    return {"challenge": op.make_challenge(device_id, user.id)}


class GrantIn(BaseModel):
    challenge: str = Field(max_length=100)
    signature: str = Field(max_length=200)


@router.post("/devices/{device_id}/pass")
def issue_pass(device_id: str, body: GrantIn, db: Session = Depends(get_db),
               user: User = Depends(current_user)) -> dict:
    """A signed pass for the signed-in person on this device. Needs the
    device to prove it holds its key, by signing a fresh challenge."""
    d = db.get(OfflineDevice, device_id)
    if not d:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This device is not registered.")
    if d.status == "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, "This device is waiting for an owner to approve it.")
    if d.status == "revoked":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"This device was revoked: {d.revoke_reason}")
    if "offline.use" not in _perms(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Offline selling is not switched on for your account. An owner can allow it on Roles.")
    if not op.challenge_ok(body.challenge, d.id, user.id) or \
            not op.device_signed(d.public_key, f"gb-offline-pass|{d.id}|{user.id}|{body.challenge}", body.signature):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "This browser could not prove it is the registered device. Register it again.")
    now = _now()
    hours = min(max(setting_int(db, HOURS_KEY, DEFAULT_HOURS), 1), MAX_HOURS)
    # One pass in force per person per device: the newest replaces the rest.
    for g in db.scalars(select(OfflineGrant).where(OfflineGrant.device_id == d.id, OfflineGrant.user_id == user.id,
                                                   OfflineGrant.revoked_at.is_(None))).all():
        g.revoked_at, g.revoked_why = now, "replaced by a newer pass"
    scope = list(SCOPE) + (["open_till"] if setting_int(db, OPEN_TILL_KEY, 0) == 1 else [])
    grant = OfflineGrant(device_id=d.id, user_id=user.id, issued_at=now, expires_at=now + timedelta(hours=hours),
                         scope=",".join(scope), policy_version=POLICY_VERSION)
    db.add(grant)
    db.flush()
    payload = {"v": 1, "gid": grant.id, "did": d.id, "uid": user.id, "name": user.name, "role": user.role.label,
               "scope": scope, "iat": int(now.timestamp()), "exp": int(grant.expires_at.timestamp()),
               "pv": POLICY_VERSION}
    d.last_seen_at = now
    record(db, user.name, "security", "Offline pass issued", f"{d.name}, {hours} hours", grant.id)
    db.commit()
    return {"pass": op.sign_pass(payload), "payload": payload, "server_time": now.isoformat()}


# ---- what a device reports when it reconnects ---------------------------------------

class ReportIn(BaseModel):
    waiting: int = Field(ge=0, le=100_000)
    waiting_ngwee: int = Field(ge=0, le=10**12)
    problems: int = Field(ge=0, le=100_000)
    app_version: str = Field(default="", max_length=40)
    synced: bool = False
    grant_id: str = Field(default="", max_length=32)
    diagnostics: dict = Field(default_factory=dict)


@router.post("/devices/{device_id}/report")
def report(device_id: str, body: ReportIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    """Called on reconnecting and after each send. The answer tells the
    device whether it, and this person's pass, may still be used."""
    d = db.get(OfflineDevice, device_id)
    if not d:
        return {"device": "unknown", "pass": "none", "server_time": _now().isoformat()}
    now = _now()
    d.last_seen_at, d.reported_at = now, now
    d.reported_waiting, d.reported_waiting_ngwee, d.reported_problems = body.waiting, body.waiting_ngwee, body.problems
    d.app_version = body.app_version
    if body.diagnostics:
        d.diagnostics = _clean_diag(body.diagnostics)
    if body.synced:
        d.last_sync_at = now
    grant_state = "none"
    if body.grant_id:
        g = db.get(OfflineGrant, body.grant_id)
        if not g or g.user_id != user.id or g.device_id != d.id:
            grant_state = "unknown"
        elif g.revoked_at:
            grant_state = "revoked"
        elif g.expires_at <= now:
            grant_state = "expired"
        elif "offline.use" not in _perms(user):
            g.revoked_at, g.revoked_why = now, "offline selling taken away from the account"
            grant_state = "revoked"
        else:
            grant_state = "in force"
    db.commit()
    return {"device": d.status, "revoke_reason": d.revoke_reason, "pass": grant_state,
            "server_time": now.isoformat()}


class EventIn(BaseModel):
    id: str = Field(min_length=16, max_length=36, pattern=r"^[0-9a-fA-F-]+$")
    at: datetime
    kind: str = Field(max_length=30)
    detail: str = Field(default="", max_length=300)
    user_id: str = Field(default="", max_length=32)
    user_name: str = Field(default="", max_length=80)
    # An outage's length; a day at most, longer ones are cut there.
    seconds: int = Field(default=0, ge=0, le=7 * 86400)


class EventsIn(BaseModel):
    events: list[EventIn] = Field(max_length=500)


@router.post("/devices/{device_id}/events")
def take_events(device_id: str, body: EventsIn, db: Session = Depends(get_db),
                user: User = Depends(current_user)) -> dict:
    """The device's own record of what happened while it was cut off. Kept
    as sent, with the server's time of arrival beside it. Sending the same
    events again changes nothing."""
    if not db.get(OfflineDevice, device_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This device is not registered.")
    now = _now()
    ids = [e.id.lower() for e in body.events]
    known = set(db.scalars(select(OfflineEvent.id).where(OfflineEvent.id.in_(ids))).all()) if ids else set()
    added = 0
    failed_pins = 0
    for e in body.events:
        if e.id.lower() in known:
            continue
        at = e.at if e.at.tzinfo else e.at.replace(tzinfo=timezone.utc)
        db.add(OfflineEvent(id=e.id.lower(), device_id=device_id, user_id=e.user_id, user_name=e.user_name,
                            kind=e.kind, detail=e.detail, at=at, seconds=e.seconds if e.kind == "outage" else 0,
                            received_at=now, sent_by=user.name))
        known.add(e.id.lower())
        added += 1
        if e.kind in ("pin_failed", "pin_locked"):
            failed_pins += 1
    if failed_pins >= 3:
        d = db.get(OfflineDevice, device_id)
        notify_owners(db, "offline_devices", "Wrong offline PINs on a till",
                      f"{failed_pins} wrong PIN attempts were made on {d.name} while it was offline.",
                      link="/devices", level="warning")
    db.commit()
    return {"received": added}


def check_sale_pass(db: Session, user: User, *, device_id: str | None, grant_id: str | None, signature: str | None,
                    sale_id: str, charged: int, taken_at: datetime) -> str:
    """Why an offline sale's pass does not check out, or "" when it does.
    Used by offline.py; never refuses the sale, only explains."""
    if not device_id and not grant_id:
        return ""
    d = db.get(OfflineDevice, device_id) if device_id else None
    g = db.get(OfflineGrant, grant_id) if grant_id else None
    if not d:
        return "Taken on a device the server does not know."
    if not g or g.device_id != d.id:
        return "The offline pass on this sale is not one the server issued for that device."
    if g.user_id != user.id:
        return "The offline pass on this sale belongs to someone else."
    slack = timedelta(minutes=10)
    if taken_at < g.issued_at - slack or taken_at > g.expires_at + slack:
        return "Taken outside the time the offline pass was valid."
    if g.revoked_at and g.revoked_at < taken_at and g.revoked_why != "replaced by a newer pass":
        return f"Taken after the offline pass was revoked ({g.revoked_why})."
    if d.status == "revoked" and d.decided_at and d.decided_at < taken_at:
        return "Taken after the device was revoked."
    message = f"gb-offline-sale|{sale_id}|{charged}|{taken_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}"
    if not signature or not op.device_signed(d.public_key, message, signature):
        return "The device's signature on this sale does not match."
    d.last_sync_at = _now()
    return ""


def check_clock_pass(db: Session, user: User, *, device_id: str | None, grant_id: str | None,
                     signature: str | None, event_id: str, kind: str, at: datetime) -> str:
    """Why an offline clock-in or clock-out does not check out, or "".

    Stricter than a sale: a sale is cash already in the drawer and is always
    kept, but a clocking without a valid pass and signature changes nothing.
    """
    if not device_id or not grant_id or not signature:
        return "Not made under an offline pass on an approved till."
    d = db.get(OfflineDevice, device_id)
    g = db.get(OfflineGrant, grant_id)
    if not d or d.status != "approved" and not (d.status == "revoked" and d.decided_at and d.decided_at > at):
        return "Made on a till that is not approved."
    if not g or g.device_id != d.id or g.user_id != user.id:
        return "The offline pass is not this person's pass on this till."
    slack = timedelta(minutes=10)
    if at < g.issued_at - slack or at > g.expires_at + slack:
        return "Made outside the time the offline pass was valid."
    if g.revoked_at and g.revoked_at < at and g.revoked_why != "replaced by a newer pass":
        return f"Made after the offline pass was revoked ({g.revoked_why})."
    message = f"gb-offline-clock|{event_id}|{kind}|{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}"
    if not op.device_signed(d.public_key, message, signature):
        return "The till's signature on this clocking does not match."
    d.last_sync_at = _now()
    return ""


def has_offline_devices(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(OfflineDevice)) or 0

