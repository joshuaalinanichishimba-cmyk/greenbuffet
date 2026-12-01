"""Clocking corrections and overtime.

Simple version: anyone who forgot to clock in or out, or clocked the wrong
time, asks for a correction with a reason. A manager who is not them
approves it. The time first recorded is kept. Time worked beyond the rota
can be claimed as overtime, again approved by someone else, and is then paid
in the next payroll that has not been finalised.

Technical version:

- Requests: POST /hours/corrections and /hours/overtime. Staff ask for
  themselves (attendance.clock); managers (attendance.manage) can ask for
  anyone.
- Decisions: POST .../{id}/approve and .../{id}/reject, attendance.manage
  only, and never by the person who asked or the employee it is about.
- Applying a correction keeps Attendance.original_clock_in/out the first
  time and the full before-picture in AttendanceCorrection.original.
- A correction for a month whose payroll is approved or paid still corrects
  the record, but is marked after_payroll: that payroll is not reopened.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.hours import CORRECTION_KINDS, AttendanceCorrection, OvertimeRecord
from app.models.operations import RotaShift
from app.models.people import Attendance, Employee, PayrollRun
from app.services.accounts import LUSAKA, notify, people_who_can
from app.services.approvals import setting_int
from app.services.audit import record

router = APIRouter(prefix="/hours", tags=["people"])

can_ask = requires("attendance.clock", "attendance.manage")
can_decide = requires("attendance.manage")


def _today() -> date:
    return datetime.now(LUSAKA).date()


def _minutes(a: datetime | None, b: datetime | None) -> int:
    return int((b - a).total_seconds() // 60) if a and b and b > a else 0


def _shift_minutes(s: RotaShift) -> int:
    h1, m1 = (int(x) for x in s.starts.split(":"))
    h2, m2 = (int(x) for x in s.ends.split(":"))
    minutes = (h2 * 60 + m2) - (h1 * 60 + m1)
    return minutes if minutes > 0 else minutes + 24 * 60


def _employee_for(db: Session, user: User, employee_id: str | None) -> Employee:
    """Whose record this is. Staff only ever get their own."""
    mine = db.scalar(select(Employee).where(Employee.user_id == user.id))
    manager = "attendance.manage" in user.role.permission_codes
    if employee_id and (manager or (mine and mine.id == employee_id)):
        e = db.get(Employee, employee_id)
    elif employee_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only ask about your own hours.")
    else:
        e = mine
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "No staff record is linked to this account. A manager links it under Staff clocking.")
    return e


def _decider_allowed(user: User, requested_by_id: str, employee: Employee | None) -> None:
    if user.id == requested_by_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Someone other than the person who asked has to decide.")
    if employee and employee.user_id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot decide about your own hours.")


def _payroll_final(db: Session, day: date) -> bool:
    run = db.scalar(select(PayrollRun).where(PayrollRun.period == day.strftime("%Y-%m")))
    return bool(run and run.status in ("approved", "paid"))


def _at(day: date, hhmm: str) -> datetime:
    try:
        h, m = (int(x) for x in hhmm.strip().split(":"))
        return datetime(day.year, day.month, day.day, h, m, tzinfo=LUSAKA)
    except (ValueError, AttributeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Times look like 07:30.")


# ---- corrections ----------------------------------------------------------------

class CorrectionIn(BaseModel):
    employee_id: str | None = None
    day: date
    kind: str
    clock_in: str = ""   # "07:30"
    clock_out: str = ""
    rota_shift_id: str | None = None
    starts: str = ""
    ends: str = ""
    reason: str = Field(min_length=5, max_length=300)


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=300)


class CorrectionOut(BaseModel):
    id: str
    employee_id: str
    employee_name: str
    day: date
    kind: str
    proposed_in: datetime | None
    proposed_out: datetime | None
    proposed_starts: str
    proposed_ends: str
    original: dict
    reason: str
    status: str
    requested_by: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str
    after_payroll: bool
    can_decide: bool


def _correction_out(db: Session, c: AttendanceCorrection, viewer: User) -> CorrectionOut:
    e = db.get(Employee, c.employee_id)
    allowed = (c.status == "waiting" and "attendance.manage" in viewer.role.permission_codes
               and viewer.id != c.requested_by_id and not (e and e.user_id == viewer.id))
    return CorrectionOut(id=c.id, employee_id=c.employee_id, employee_name=e.name if e else "", day=c.day, kind=c.kind,
                         proposed_in=c.proposed_in, proposed_out=c.proposed_out, proposed_starts=c.proposed_starts,
                         proposed_ends=c.proposed_ends, original=json.loads(c.original or "{}"), reason=c.reason,
                         status=c.status, requested_by=c.requested_by, decided_by=c.decided_by,
                         decided_at=c.decided_at, decision_note=c.decision_note, after_payroll=c.after_payroll,
                         can_decide=allowed)


@router.post("/corrections", response_model=CorrectionOut, status_code=status.HTTP_201_CREATED)
def ask_correction(body: CorrectionIn, db: Session = Depends(get_db), user: User = Depends(can_ask)):
    if body.kind not in CORRECTION_KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown kind of correction.")
    e = _employee_for(db, user, body.employee_id)
    if body.day > _today():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That day has not happened yet.")
    if body.day < _today() - timedelta(days=62):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Corrections go back two months at most.")
    existing = db.scalar(select(Attendance).where(Attendance.employee_id == e.id, Attendance.day == body.day)
                         .order_by(Attendance.clock_in))
    c = AttendanceCorrection(employee_id=e.id, day=body.day, kind=body.kind, reason=body.reason.strip(),
                             requested_by_id=user.id, requested_by=user.name, created_by=user.name)
    now = datetime.now(timezone.utc)
    if body.kind == "wrong_shift":
        s = db.get(RotaShift, body.rota_shift_id) if body.rota_shift_id else None
        if not s or s.employee_id != e.id or s.day != body.day:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose the rota shift for that day.")
        _at(body.day, body.starts), _at(body.day, body.ends)
        c.rota_shift_id, c.proposed_starts, c.proposed_ends = s.id, body.starts.strip(), body.ends.strip()
        c.original = json.dumps({"starts": s.starts, "ends": s.ends})
    else:
        new_in = _at(body.day, body.clock_in) if body.clock_in.strip() else None
        new_out = _at(body.day, body.clock_out) if body.clock_out.strip() else None
        if new_out and new_in and new_out <= new_in:
            new_out += timedelta(days=1)  # a shift past midnight
        if (new_in and new_in > now) or (new_out and new_out > now):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A correction cannot be for a time still to come.")
        if body.kind == "missing_in":
            if existing:
                raise HTTPException(status.HTTP_409_CONFLICT, "There is already a clock-in that day; use wrong times.")
            if not new_in:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Give the time you started.")
        elif not existing:
            raise HTTPException(status.HTTP_409_CONFLICT, "There is no clock-in that day; use missing clock-in.")
        if body.kind == "missing_out":
            if existing.clock_out is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, "That day already has a clock-out; use wrong times.")
            if not new_out:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Give the time you finished.")
            if new_out <= existing.clock_in:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The finish has to be after the clock-in.")
        if body.kind == "wrong_times" and not (new_in or new_out):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Give the right start, finish or both.")
        c.attendance_id = existing.id if existing else None
        c.proposed_in, c.proposed_out = new_in, new_out
        c.original = json.dumps({"clock_in": existing.clock_in.isoformat() if existing else None,
                                 "clock_out": existing.clock_out.isoformat() if existing and existing.clock_out else None})
    db.add(c)
    db.flush()
    record(db, user.name, "people", "Clocking correction asked", f"{e.name} {body.day}: {body.kind}. {body.reason.strip()}", c.id)
    notify(db, [u for u in people_who_can(db, "attendance.manage", exclude=user.id) if u.id != e.user_id],
           "approvals", f"Clocking correction for {e.name}", f"{body.day:%a %d %b}: {body.reason.strip()}",
           link="/hours")
    db.commit()
    return _correction_out(db, c, user)


@router.get("/corrections", response_model=list[CorrectionOut])
def corrections(status_: str | None = None, db: Session = Depends(get_db), user: User = Depends(can_ask)):
    stmt = select(AttendanceCorrection).order_by(AttendanceCorrection.created_at.desc()).limit(300)
    if status_:
        stmt = stmt.where(AttendanceCorrection.status == status_)
    if "attendance.manage" not in user.role.permission_codes:
        mine = db.scalar(select(Employee).where(Employee.user_id == user.id))
        stmt = stmt.where(AttendanceCorrection.employee_id == (mine.id if mine else "-"))
    return [_correction_out(db, c, user) for c in db.scalars(stmt).all()]


@router.post("/corrections/{correction_id}/approve", response_model=CorrectionOut)
def approve_correction(correction_id: str, body: DecisionIn, db: Session = Depends(get_db),
                       user: User = Depends(can_decide)):
    c = db.scalar(select(AttendanceCorrection).where(AttendanceCorrection.id == correction_id).with_for_update())
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Correction not found.")
    if c.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been decided.")
    e = db.get(Employee, c.employee_id)
    _decider_allowed(user, c.requested_by_id, e)
    if c.kind == "wrong_shift":
        s = db.get(RotaShift, c.rota_shift_id)
        if not s:
            raise HTTPException(status.HTTP_409_CONFLICT, "That rota shift no longer exists.")
        s.starts, s.ends = c.proposed_starts, c.proposed_ends
        s.note = f"{s.note} (corrected, was {json.loads(c.original).get('starts')}-{json.loads(c.original).get('ends')})"[:160]
    elif c.kind == "missing_in":
        if db.scalar(select(Attendance).where(Attendance.employee_id == c.employee_id, Attendance.day == c.day)):
            raise HTTPException(status.HTTP_409_CONFLICT, "A clock-in for that day has been recorded since. Ask again.")
        db.add(Attendance(employee_id=c.employee_id, day=c.day, clock_in=c.proposed_in, clock_out=c.proposed_out,
                          note=f"Added by correction: {c.reason}"[:160], corrected=True, created_by=user.name))
    else:
        a = db.get(Attendance, c.attendance_id)
        if not a:
            raise HTTPException(status.HTTP_409_CONFLICT, "That clocking record no longer exists.")
        if not a.corrected:
            a.original_clock_in, a.original_clock_out, a.corrected = a.clock_in, a.clock_out, True
        new_in = c.proposed_in or a.clock_in
        new_out = c.proposed_out or a.clock_out
        if new_out and new_out <= new_in:
            raise HTTPException(status.HTTP_409_CONFLICT, "The finish would be before the start. Turn this down and ask again.")
        a.clock_in, a.clock_out = new_in, new_out
    c.status, c.decided_by, c.decided_at, c.decision_note = "approved", user.name, datetime.now(timezone.utc), body.note.strip()
    c.after_payroll = _payroll_final(db, c.day)
    record(db, user.name, "people", "Clocking correction approved",
           f"{e.name if e else ''} {c.day}: {c.kind}" + (" (payroll for that month was already final)" if c.after_payroll else ""),
           c.id)
    asker = db.get(User, c.requested_by_id)
    if asker:
        notify(db, [asker], "approvals", "Clocking correction approved", f"{c.day:%a %d %b}", link="/clock")
    db.commit()
    return _correction_out(db, c, user)


@router.post("/corrections/{correction_id}/reject", response_model=CorrectionOut)
def reject_correction(correction_id: str, body: DecisionIn, db: Session = Depends(get_db),
                      user: User = Depends(can_decide)):
    c = db.get(AttendanceCorrection, correction_id)
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Correction not found.")
    if c.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been decided.")
    _decider_allowed(user, c.requested_by_id, db.get(Employee, c.employee_id))
    if len(body.note.strip()) < 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say why, so the person knows.")
    c.status, c.decided_by, c.decided_at, c.decision_note = "rejected", user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "people", "Clocking correction turned down", f"{c.day}: {body.note.strip()}", c.id)
    asker = db.get(User, c.requested_by_id)
    if asker:
        notify(db, [asker], "approvals", "Clocking correction turned down", body.note.strip(), link="/clock")
    db.commit()
    return _correction_out(db, c, user)


# ---- overtime ----------------------------------------------------------------------

class OvertimeIn(BaseModel):
    employee_id: str | None = None
    day: date
    minutes: int = Field(gt=0, le=16 * 60)
    reason: str = Field(min_length=5, max_length=300)


class OvertimeOut(BaseModel):
    id: str
    employee_id: str
    employee_name: str
    day: date
    scheduled_minutes: int
    worked_minutes: int
    minutes: int
    rest_day: bool
    reason: str
    status: str
    requested_by: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str
    paid_in: str | None
    pay_ngwee: int
    can_decide: bool


class Candidate(BaseModel):
    employee_id: str
    employee_name: str
    day: date
    scheduled_minutes: int
    worked_minutes: int
    extra_minutes: int


def _day_figures(db: Session, employee_id: str, day: date) -> tuple[int, int]:
    """(scheduled, worked) minutes for one person on one day."""
    scheduled = sum(_shift_minutes(s) for s in db.scalars(
        select(RotaShift).where(RotaShift.employee_id == employee_id, RotaShift.day == day)).all())
    worked = sum(_minutes(a.clock_in, a.clock_out) for a in db.scalars(
        select(Attendance).where(Attendance.employee_id == employee_id, Attendance.day == day)).all())
    return scheduled, worked


def _overtime_out(db: Session, o: OvertimeRecord, viewer: User) -> OvertimeOut:
    e = db.get(Employee, o.employee_id)
    run = db.get(PayrollRun, o.payroll_run_id) if o.payroll_run_id else None
    allowed = (o.status == "waiting" and "attendance.manage" in viewer.role.permission_codes
               and viewer.id != o.requested_by_id and not (e and e.user_id == viewer.id))
    return OvertimeOut(id=o.id, employee_id=o.employee_id, employee_name=e.name if e else "", day=o.day,
                       scheduled_minutes=o.scheduled_minutes, worked_minutes=o.worked_minutes, minutes=o.minutes,
                       rest_day=o.rest_day, reason=o.reason, status=o.status, requested_by=o.requested_by,
                       decided_by=o.decided_by, decided_at=o.decided_at, decision_note=o.decision_note,
                       paid_in=run.period if run else None, pay_ngwee=o.pay_ngwee, can_decide=allowed)


@router.get("/overtime/candidates", response_model=list[Candidate])
def overtime_candidates(start: date | None = None, end: date | None = None, db: Session = Depends(get_db),
                        user: User = Depends(can_ask)):
    """Days where someone worked past their rota by more than the minimum,
    with nothing claimed yet. Managers see everyone; staff see themselves."""
    end = end or _today()
    start = start or end - timedelta(days=31)
    least = setting_int(db, "overtime.minimum_minutes", 15)
    stmt = select(Attendance).where(Attendance.day >= start, Attendance.day <= end, Attendance.clock_out.is_not(None))
    if "attendance.manage" not in user.role.permission_codes:
        mine = db.scalar(select(Employee).where(Employee.user_id == user.id))
        stmt = stmt.where(Attendance.employee_id == (mine.id if mine else "-"))
    seen, out = set(), []
    for a in db.scalars(stmt.order_by(Attendance.day.desc())).all():
        key = (a.employee_id, a.day)
        if key in seen:
            continue
        seen.add(key)
        scheduled, worked = _day_figures(db, a.employee_id, a.day)
        if not scheduled or worked - scheduled < least:
            continue
        if db.scalar(select(OvertimeRecord.id).where(OvertimeRecord.employee_id == a.employee_id,
                                                     OvertimeRecord.day == a.day,
                                                     OvertimeRecord.status != "rejected")):
            continue
        e = db.get(Employee, a.employee_id)
        out.append(Candidate(employee_id=a.employee_id, employee_name=e.name if e else "", day=a.day,
                             scheduled_minutes=scheduled, worked_minutes=worked, extra_minutes=worked - scheduled))
    return out


@router.post("/overtime", response_model=OvertimeOut, status_code=status.HTTP_201_CREATED)
def claim_overtime(body: OvertimeIn, db: Session = Depends(get_db), user: User = Depends(can_ask)):
    e = _employee_for(db, user, body.employee_id)
    if body.day > _today():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Overtime is claimed after it is worked.")
    scheduled, worked = _day_figures(db, e.id, body.day)
    if not worked:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "There is no complete clock-in and clock-out that day. Ask for a clocking correction first.")
    if not scheduled:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "There is no rota shift that day, and overtime is time beyond the rota. If the shift was "
                            "left off, a manager adds it or a clocking correction fixes it first.")
    most = worked - scheduled
    if body.minutes > most:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"That day shows {worked} minutes worked against {scheduled} on the rota, so at most "
                            f"{max(most, 0)} minutes of overtime.")
    if db.scalar(select(OvertimeRecord.id).where(OvertimeRecord.employee_id == e.id, OvertimeRecord.day == body.day,
                                                 OvertimeRecord.status != "rejected")):
        raise HTTPException(status.HTTP_409_CONFLICT, "Overtime for that day has already been claimed.")
    o = OvertimeRecord(employee_id=e.id, day=body.day, scheduled_minutes=scheduled, worked_minutes=worked,
                       minutes=body.minutes, rest_day=body.day.weekday() == 6, reason=body.reason.strip(),
                       requested_by_id=user.id, requested_by=user.name, created_by=user.name)
    db.add(o)
    db.flush()
    record(db, user.name, "people", "Overtime claimed", f"{e.name} {body.day}: {body.minutes} minutes. {body.reason.strip()}", o.id)
    notify(db, [u for u in people_who_can(db, "attendance.manage", exclude=user.id) if u.id != e.user_id],
           "approvals", f"Overtime to approve for {e.name}", f"{body.day:%a %d %b}: {body.minutes} minutes", link="/hours")
    db.commit()
    return _overtime_out(db, o, user)


@router.get("/overtime", response_model=list[OvertimeOut])
def overtime(status_: str | None = None, db: Session = Depends(get_db), user: User = Depends(can_ask)):
    stmt = select(OvertimeRecord).order_by(OvertimeRecord.day.desc(), OvertimeRecord.created_at.desc()).limit(300)
    if status_:
        stmt = stmt.where(OvertimeRecord.status == status_)
    if "attendance.manage" not in user.role.permission_codes:
        mine = db.scalar(select(Employee).where(Employee.user_id == user.id))
        stmt = stmt.where(OvertimeRecord.employee_id == (mine.id if mine else "-"))
    return [_overtime_out(db, o, user) for o in db.scalars(stmt).all()]


def _decide_overtime(db: Session, overtime_id: str, user: User) -> OvertimeRecord:
    o = db.scalar(select(OvertimeRecord).where(OvertimeRecord.id == overtime_id).with_for_update())
    if not o:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Overtime not found.")
    if o.status != "waiting":
        raise HTTPException(status.HTTP_409_CONFLICT, "That has already been decided.")
    _decider_allowed(user, o.requested_by_id, db.get(Employee, o.employee_id))
    return o


@router.post("/overtime/{overtime_id}/approve", response_model=OvertimeOut)
def approve_overtime(overtime_id: str, body: DecisionIn, db: Session = Depends(get_db),
                     user: User = Depends(can_decide)):
    o = _decide_overtime(db, overtime_id, user)
    o.status, o.decided_by, o.decided_at, o.decision_note = "approved", user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "people", "Overtime approved", f"{o.day}: {o.minutes} minutes", o.id)
    asker = db.get(User, o.requested_by_id)
    if asker:
        notify(db, [asker], "approvals", "Overtime approved", f"{o.day:%a %d %b}: {o.minutes} minutes", link="/clock")
    db.commit()
    return _overtime_out(db, o, user)


@router.post("/overtime/{overtime_id}/reject", response_model=OvertimeOut)
def reject_overtime(overtime_id: str, body: DecisionIn, db: Session = Depends(get_db),
                    user: User = Depends(can_decide)):
    o = _decide_overtime(db, overtime_id, user)
    if len(body.note.strip()) < 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say why, so the person knows.")
    o.status, o.decided_by, o.decided_at, o.decision_note = "rejected", user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "people", "Overtime turned down", f"{o.day}: {body.note.strip()}", o.id)
    asker = db.get(User, o.requested_by_id)
    if asker:
        notify(db, [asker], "approvals", "Overtime turned down", body.note.strip(), link="/clock")
    db.commit()
    return _overtime_out(db, o, user)


@router.get("/policy")
def policy(db: Session = Depends(get_db), user: User = Depends(can_ask)):
    """The overtime rules as set, for the screens. Nothing is assumed."""
    from app.api.v1.people import overtime_policy
    p = overtime_policy(db)
    return {**p, "minimum_minutes": setting_int(db, "overtime.minimum_minutes", 15)}
