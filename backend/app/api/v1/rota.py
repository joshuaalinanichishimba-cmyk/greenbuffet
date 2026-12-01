"""The staff rota: who is meant to work when.

A manager plans the week. Each person sees their own shifts. Once a day has
started, each shift is set against the clock-in record, so lateness and no-
shows are plain to see without anyone keeping a separate book. Nobody is
marked "absent" by the system before their shift has started, and a late
mark is a fact about the clock, not a judgement: the manager adds the reason.
"""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.operations import RotaShift
from app.models.people import Attendance, Employee, LeaveRequest
from app.services.accounts import LUSAKA, notify
from app.services.audit import record

router = APIRouter(prefix="/rota", tags=["people"])

can_see = requires("attendance.clock", "attendance.manage")
can_plan = requires("attendance.manage")

# Clocking in up to this long after the start counts as on time.
GRACE = timedelta(minutes=10)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _at(day: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=LUSAKA)


def _valid_time(value: str) -> str:
    try:
        h, m = (int(x) for x in value.strip().split(":"))
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Times look like 07:30.")
    return f"{h:02d}:{m:02d}"


class ShiftIn(BaseModel):
    employee_id: str
    day: date
    starts: str
    ends: str
    station: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=160)


class CopyIn(BaseModel):
    from_week: date
    to_week: date


class ShiftOut(BaseModel):
    id: str
    employee_id: str
    employee_name: str
    day: date
    starts: str
    ends: str
    station: str
    note: str
    # upcoming | on_time | late | not_in | on_leave | in_now
    state: str
    clocked_in: datetime | None
    minutes_late: int | None


def _state(db: Session, s: RotaShift, now: datetime) -> tuple[str, datetime | None, int | None]:
    start, end = _at(s.day, s.starts), _at(s.day, s.ends)
    if end <= start:
        end += timedelta(days=1)  # a shift past midnight
    leave = db.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == s.employee_id,
                                                 LeaveRequest.status == "approved",
                                                 LeaveRequest.start <= s.day, LeaveRequest.end >= s.day))
    if leave:
        return "on_leave", None, None
    clock = db.scalar(select(Attendance).where(Attendance.employee_id == s.employee_id, Attendance.day == s.day)
                      .order_by(Attendance.clock_in))
    if clock:
        late = int((clock.clock_in - start).total_seconds() // 60)
        if clock.clock_in - start > GRACE:
            return "late", clock.clock_in, late
        return ("in_now" if clock.clock_out is None and now < end else "on_time"), clock.clock_in, None
    if now < start:
        return "upcoming", None, None
    return "not_in", None, None


def _out(db: Session, s: RotaShift, names: dict[str, str], now: datetime) -> ShiftOut:
    state, clocked, late = _state(db, s, now)
    return ShiftOut(id=s.id, employee_id=s.employee_id, employee_name=names.get(s.employee_id, ""), day=s.day,
                    starts=s.starts, ends=s.ends, station=s.station, note=s.note, state=state, clocked_in=clocked,
                    minutes_late=late)


@router.get("", response_model=list[ShiftOut])
def week(start: date | None = None, db: Session = Depends(get_db), user: User = Depends(can_see)):
    """One week from Monday. Managers see everyone; everyone else sees their
    own shifts."""
    monday = _monday(start or datetime.now(LUSAKA).date())
    stmt = select(RotaShift).where(RotaShift.day >= monday, RotaShift.day < monday + timedelta(days=7))
    if "attendance.manage" not in user.role.permission_codes:
        me = db.scalar(select(Employee).where(Employee.user_id == user.id))
        if not me:
            return []
        stmt = stmt.where(RotaShift.employee_id == me.id)
    names = {e.id: e.name for e in db.scalars(select(Employee)).all()}
    now = datetime.now(LUSAKA)
    rows = db.scalars(stmt.order_by(RotaShift.day, RotaShift.starts)).all()
    return [_out(db, s, names, now) for s in rows]


@router.post("", response_model=ShiftOut, status_code=status.HTTP_201_CREATED)
def add_shift(body: ShiftIn, db: Session = Depends(get_db), user: User = Depends(can_plan)):
    employee = db.get(Employee, body.employee_id)
    if not employee or not employee.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found.")
    starts, ends = _valid_time(body.starts), _valid_time(body.ends)
    if starts == ends:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A shift has to end at a different time from its start.")
    if body.day < datetime.now(LUSAKA).date() - timedelta(days=1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Shifts are planned for today onwards.")
    for other in db.scalars(select(RotaShift).where(RotaShift.employee_id == employee.id, RotaShift.day == body.day)).all():
        if starts < other.ends and other.starts < ends:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{employee.name} already works {other.starts} to {other.ends} that day.")
    s = RotaShift(employee_id=employee.id, day=body.day, starts=starts, ends=ends, station=body.station.strip(),
                  note=body.note.strip(), created_by=user.name)
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"{employee.name} already has a shift starting then.")
    record(db, user.name, "people", "Rota shift added", f"{employee.name}: {body.day} {starts} to {ends}")
    if employee.user_id:
        person = db.get(User, employee.user_id)
        if person:
            notify(db, [person], "rota", "New shift on the rota", f"{body.day:%a %d %b}, {starts} to {ends}", link="/rota")
    db.commit()
    return _out(db, s, {employee.id: employee.name}, datetime.now(LUSAKA))


@router.delete("/{shift_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_shift(shift_id: str, db: Session = Depends(get_db), user: User = Depends(can_plan)):
    s = db.get(RotaShift, shift_id)
    if not s:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shift not found.")
    if _at(s.day, s.starts) <= datetime.now(LUSAKA):
        raise HTTPException(status.HTTP_409_CONFLICT, "A shift that has started stays on the rota, as a record.")
    employee = db.get(Employee, s.employee_id)
    record(db, user.name, "people", "Rota shift removed", f"{employee.name if employee else ''}: {s.day} {s.starts}")
    if employee and employee.user_id:
        person = db.get(User, employee.user_id)
        if person:
            notify(db, [person], "rota", "Shift taken off the rota", f"{s.day:%a %d %b}, {s.starts} to {s.ends}", link="/rota")
    db.delete(s)
    db.commit()


@router.post("/copy-week")
def copy_week(body: CopyIn, db: Session = Depends(get_db), user: User = Depends(can_plan)):
    """Repeats one week's shifts in another, skipping any that would clash
    with what is already there."""
    src, dst = _monday(body.from_week), _monday(body.to_week)
    if dst <= _monday(datetime.now(LUSAKA).date()) - timedelta(days=7) or dst == src:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Copy into this week or a later one.")
    shift = dst - src
    added = skipped = 0
    for s in db.scalars(select(RotaShift).where(RotaShift.day >= src, RotaShift.day < src + timedelta(days=7))).all():
        day = s.day + shift
        employee = db.get(Employee, s.employee_id)
        clash = db.scalars(select(RotaShift).where(RotaShift.employee_id == s.employee_id, RotaShift.day == day)).all()
        if not employee or not employee.is_active or any(s.starts < c.ends and c.starts < s.ends for c in clash):
            skipped += 1
            continue
        db.add(RotaShift(employee_id=s.employee_id, day=day, starts=s.starts, ends=s.ends, station=s.station,
                         note=s.note, created_by=user.name))
        added += 1
    record(db, user.name, "people", "Rota week copied", f"{src} to {dst}: {added} added, {skipped} skipped")
    db.commit()
    return {"added": added, "skipped": skipped}
