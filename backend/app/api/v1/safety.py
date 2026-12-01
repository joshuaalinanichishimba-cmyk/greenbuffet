"""Food safety and equipment.

What a health inspector asks to see, kept as it happens rather than written
up afterwards:

- daily checklists (opening, closing, cleaning), ticked item by item;
- fridge and freezer temperatures, with what was done when one was out of
  range;
- prepared food with the time it must be used by, and what happened to it;
- the equipment, its faults and its repairs.

Recording is open to the counter and kitchen staff. Setting up the lists and
the equipment, and closing a fault, is for managers.
"""
import json
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import requires
from app.models.access import User
from app.models.operations import (
    CHECKLIST_TIMES, EQUIPMENT_KINDS, EQUIPMENT_STATES, ChecklistRun, ChecklistTemplate, Equipment,
    EquipmentFault, TemperatureReading, UseByLabel,
)
from app.services.accounts import LUSAKA, local_time, notify, people_who_can
from app.services.approvals import setting_int
from app.services.audit import record

router = APIRouter(prefix="/safety", tags=["food safety"])

can_record = requires("safety.record", "safety.manage")
can_manage = requires("safety.manage")

# Safe ranges to start from, in tenths of a degree, when equipment is added
# without one. Chilled food at 5 degrees or below; frozen at minus 18 or
# below; hot food held at 63 or above.
DEFAULT_RANGES = {"fridge": (0, 50), "freezer": (-250, -180), "hot_holding": (630, 1000)}
# A label turns amber this long before it runs out.
SOON = timedelta(hours=2)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> date:
    return datetime.now(LUSAKA).date()


def _degrees(tenths: int | None) -> str:
    return "" if tenths is None else f"{tenths / 10:.1f}°C"


# ---- checklists ----------------------------------------------------------

class TemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    timing: str = "opening"
    items: list[str] = Field(min_length=1, max_length=40)
    is_active: bool = True


class TemplateOut(BaseModel):
    id: str
    name: str
    timing: str
    items: list[str]
    is_active: bool


class TickIn(BaseModel):
    done: bool
    note: str = Field(default="", max_length=160)


class RunIn(BaseModel):
    results: list[TickIn]
    note: str = Field(default="", max_length=300)


class RunOut(BaseModel):
    id: str
    template_id: str
    template_name: str
    day: date
    results: list[dict]
    all_done: bool
    done_by: str
    at: datetime
    note: str


def _template_out(t: ChecklistTemplate) -> TemplateOut:
    return TemplateOut(id=t.id, name=t.name, timing=t.timing, items=[i for i in t.items.split("\n") if i.strip()],
                       is_active=t.is_active)


def _run_out(r: ChecklistRun, name: str) -> RunOut:
    return RunOut(id=r.id, template_id=r.template_id, template_name=name, day=r.day, results=json.loads(r.results),
                  all_done=r.all_done, done_by=r.done_by, at=r.created_at, note=r.note)


def _clean_items(items: list[str]) -> str:
    kept = [i.strip()[:160] for i in items if i.strip()]
    if not kept:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A checklist needs at least one item.")
    return "\n".join(kept)


@router.get("/checklists", response_model=list[TemplateOut])
def list_templates(db: Session = Depends(get_db), user: User = Depends(can_record)):
    return [_template_out(t) for t in db.scalars(select(ChecklistTemplate).order_by(ChecklistTemplate.sort,
                                                                                     ChecklistTemplate.name)).all()]


@router.post("/checklists", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
def add_template(body: TemplateIn, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    if body.timing not in CHECKLIST_TIMES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown time of day.")
    t = ChecklistTemplate(name=body.name.strip(), timing=body.timing, items=_clean_items(body.items),
                          is_active=body.is_active, sort=100, created_by=user.name)
    db.add(t)
    record(db, user.name, "safety", "Checklist made", t.name)
    db.commit()
    return _template_out(t)


@router.put("/checklists/{template_id}", response_model=TemplateOut)
def edit_template(template_id: str, body: TemplateIn, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    t = db.get(ChecklistTemplate, template_id)
    if not t:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Checklist not found.")
    if body.timing not in CHECKLIST_TIMES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown time of day.")
    # Runs already done keep their own copy of the items, so changing the
    # list never rewrites what someone ticked last week.
    t.name, t.timing, t.items, t.is_active = body.name.strip(), body.timing, _clean_items(body.items), body.is_active
    record(db, user.name, "safety", "Checklist changed", t.name)
    db.commit()
    return _template_out(t)


@router.post("/checklists/{template_id}/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def do_checklist(template_id: str, body: RunIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    t = db.get(ChecklistTemplate, template_id)
    if not t or not t.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Checklist not found.")
    items = [i for i in t.items.split("\n") if i.strip()]
    if len(body.results) != len(items):
        raise HTTPException(status.HTTP_409_CONFLICT, "The checklist changed while it was open. Open it again.")
    missed = [items[n] for n, r in enumerate(body.results) if not r.done and len(r.note.strip()) < 3]
    if missed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Tick each item, or write why it was not done: {missed[0]}")
    results = [{"item": items[n], "done": r.done, "note": r.note.strip()} for n, r in enumerate(body.results)]
    run = ChecklistRun(template_id=t.id, day=_today(), results=json.dumps(results),
                       all_done=all(r.done for r in body.results), done_by=user.name, note=body.note.strip(),
                       created_by=user.name)
    db.add(run)
    record(db, user.name, "safety", "Checklist done", f"{t.name}: {sum(r['done'] for r in results)}/{len(results)}")
    db.commit()
    db.refresh(run)
    return _run_out(run, t.name)


@router.get("/checklists/runs", response_model=list[RunOut])
def checklist_history(start: date | None = None, end: date | None = None, db: Session = Depends(get_db),
                      user: User = Depends(can_record)):
    end = end or _today()
    start = start or end - timedelta(days=30)
    names = {t.id: t.name for t in db.scalars(select(ChecklistTemplate)).all()}
    rows = db.scalars(select(ChecklistRun).where(ChecklistRun.day >= start, ChecklistRun.day <= end)
                      .order_by(ChecklistRun.day.desc(), ChecklistRun.created_at.desc())).all()
    return [_run_out(r, names.get(r.template_id, "")) for r in rows]


# ---- equipment --------------------------------------------------------------

class EquipmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    kind: str = "other"
    location: str = Field(default="", max_length=60)
    serial: str = Field(default="", max_length=60)
    temp_min: float | None = Field(default=None, ge=-40, le=120)
    temp_max: float | None = Field(default=None, ge=-40, le=120)
    service_due: date | None = None
    note: str = Field(default="", max_length=200)
    is_active: bool = True


class EquipmentOut(BaseModel):
    id: str
    name: str
    kind: str
    location: str
    serial: str
    temp_min: float | None
    temp_max: float | None
    service_due: date | None
    service_overdue: bool
    state: str
    note: str
    is_active: bool
    holds_food: bool
    last_reading: float | None
    last_reading_at: datetime | None
    last_in_range: bool | None
    reading_due: bool
    open_faults: int


def _equipment_out(db: Session, e: Equipment) -> EquipmentOut:
    last = db.scalar(select(TemperatureReading).where(TemperatureReading.equipment_id == e.id)
                     .order_by(TemperatureReading.at.desc()))
    holds = e.temp_min is not None or e.temp_max is not None
    every = timedelta(hours=setting_int(db, "safety.reading_every_hours", 4))
    faults = len(db.scalars(select(EquipmentFault.id).where(EquipmentFault.equipment_id == e.id,
                                                             EquipmentFault.status == "open")).all())
    return EquipmentOut(
        id=e.id, name=e.name, kind=e.kind, location=e.location, serial=e.serial,
        temp_min=None if e.temp_min is None else e.temp_min / 10, temp_max=None if e.temp_max is None else e.temp_max / 10,
        service_due=e.service_due, service_overdue=bool(e.service_due and e.service_due < _today()),
        state=e.state, note=e.note, is_active=e.is_active, holds_food=holds,
        last_reading=None if not last else last.tenths / 10, last_reading_at=last.at if last else None,
        last_in_range=last.in_range if last else None,
        reading_due=bool(holds and e.is_active and e.state != "out_of_service" and (not last or _now() - last.at > every)),
        open_faults=faults,
    )


def _range(body: EquipmentIn) -> tuple[int | None, int | None]:
    low = None if body.temp_min is None else round(body.temp_min * 10)
    high = None if body.temp_max is None else round(body.temp_max * 10)
    if low is None and high is None and body.kind in DEFAULT_RANGES:
        low, high = DEFAULT_RANGES[body.kind]
    if low is not None and high is not None and low >= high:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The lowest safe temperature must be below the highest.")
    return low, high


@router.get("/equipment", response_model=list[EquipmentOut])
def list_equipment(include_retired: bool = False, db: Session = Depends(get_db), user: User = Depends(can_record)):
    stmt = select(Equipment).order_by(Equipment.name)
    if not include_retired:
        stmt = stmt.where(Equipment.is_active.is_(True))
    return [_equipment_out(db, e) for e in db.scalars(stmt).all()]


@router.post("/equipment", response_model=EquipmentOut, status_code=status.HTTP_201_CREATED)
def add_equipment(body: EquipmentIn, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    if body.kind not in EQUIPMENT_KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown kind of equipment.")
    low, high = _range(body)
    e = Equipment(name=body.name.strip(), kind=body.kind, location=body.location.strip(), serial=body.serial.strip(),
                  temp_min=low, temp_max=high, service_due=body.service_due, note=body.note.strip(),
                  is_active=body.is_active, created_by=user.name)
    db.add(e)
    record(db, user.name, "safety", "Equipment added", e.name)
    db.commit()
    return _equipment_out(db, e)


@router.put("/equipment/{equipment_id}", response_model=EquipmentOut)
def edit_equipment(equipment_id: str, body: EquipmentIn, db: Session = Depends(get_db),
                   user: User = Depends(can_manage)):
    e = db.get(Equipment, equipment_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipment not found.")
    if body.kind not in EQUIPMENT_KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown kind of equipment.")
    low, high = _range(body)
    e.name, e.kind, e.location, e.serial = body.name.strip(), body.kind, body.location.strip(), body.serial.strip()
    e.temp_min, e.temp_max, e.service_due, e.note, e.is_active = low, high, body.service_due, body.note.strip(), body.is_active
    record(db, user.name, "safety", "Equipment changed", e.name)
    db.commit()
    return _equipment_out(db, e)


class StateIn(BaseModel):
    state: str
    note: str = Field(default="", max_length=200)


@router.post("/equipment/{equipment_id}/state", response_model=EquipmentOut)
def set_state(equipment_id: str, body: StateIn, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    e = db.get(Equipment, equipment_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipment not found.")
    if body.state not in EQUIPMENT_STATES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown state.")
    before, e.state = e.state, body.state
    record(db, user.name, "safety", "Equipment state changed", f"{e.name}: {before} to {body.state}. {body.note.strip()}")
    db.commit()
    return _equipment_out(db, e)


# ---- temperatures -------------------------------------------------------------

class ReadingIn(BaseModel):
    celsius: float = Field(ge=-40, le=120)
    action: str = Field(default="", max_length=200)


class ReadingOut(BaseModel):
    id: str
    equipment_id: str
    equipment_name: str
    at: datetime
    celsius: float
    in_range: bool
    safe_range: str
    action: str
    recorded_by: str


def _reading_out(r: TemperatureReading, e: Equipment) -> ReadingOut:
    safe = f"{_degrees(e.temp_min) or 'any'} to {_degrees(e.temp_max) or 'any'}"
    return ReadingOut(id=r.id, equipment_id=e.id, equipment_name=e.name, at=r.at, celsius=r.tenths / 10,
                      in_range=r.in_range, safe_range=safe, action=r.action, recorded_by=r.recorded_by)


@router.post("/equipment/{equipment_id}/readings", response_model=ReadingOut, status_code=status.HTTP_201_CREATED)
def add_reading(equipment_id: str, body: ReadingIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    e = db.get(Equipment, equipment_id)
    if not e or not e.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipment not found.")
    if e.temp_min is None and e.temp_max is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{e.name} has no safe range, so it is not read. A manager can set one.")
    tenths = round(body.celsius * 10)
    in_range = (e.temp_min is None or tenths >= e.temp_min) and (e.temp_max is None or tenths <= e.temp_max)
    if not in_range and len(body.action.strip()) < 5:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"{_degrees(tenths)} is outside the safe range for {e.name}. Write what you did about it: moved the "
            "food, checked the door, threw food away, called for repair.",
        )
    r = TemperatureReading(equipment_id=e.id, at=_now(), tenths=tenths, in_range=in_range, action=body.action.strip(),
                           recorded_by=user.name, created_by=user.name)
    db.add(r)
    record(db, user.name, "safety", "Temperature recorded" if in_range else "Temperature out of range",
           f"{e.name}: {_degrees(tenths)}" + ("" if in_range else f". {body.action.strip()}"))
    if not in_range:
        notify(db, people_who_can(db, "safety.manage", exclude=user.id), "food_safety",
               f"{e.name} at {_degrees(tenths)}", f"Out of range. {user.name}: {body.action.strip()}",
               link="/safety", level="warning")
    db.commit()
    db.refresh(r)
    return _reading_out(r, e)


@router.get("/readings", response_model=list[ReadingOut])
def readings(equipment_id: str | None = None, start: date | None = None, end: date | None = None,
             db: Session = Depends(get_db), user: User = Depends(can_record)):
    end = end or _today()
    start = start or end - timedelta(days=30)
    lo = datetime(start.year, start.month, start.day, tzinfo=LUSAKA)
    hi = datetime(end.year, end.month, end.day, tzinfo=LUSAKA) + timedelta(days=1)
    stmt = select(TemperatureReading).where(TemperatureReading.at >= lo, TemperatureReading.at < hi)
    if equipment_id:
        stmt = stmt.where(TemperatureReading.equipment_id == equipment_id)
    equipment = {e.id: e for e in db.scalars(select(Equipment)).all()}
    return [_reading_out(r, equipment[r.equipment_id])
            for r in db.scalars(stmt.order_by(TemperatureReading.at.desc()).limit(1000)).all()]


# ---- faults -----------------------------------------------------------------

class FaultIn(BaseModel):
    description: str = Field(min_length=5, max_length=300)
    out_of_service: bool = False


class FixIn(BaseModel):
    note: str = Field(min_length=3, max_length=300)


class FaultOut(BaseModel):
    id: str
    equipment_id: str
    equipment_name: str
    description: str
    reported_by: str
    at: datetime
    status: str
    fixed_by: str | None
    fixed_at: datetime | None
    fix_note: str


def _fault_out(f: EquipmentFault, name: str) -> FaultOut:
    return FaultOut(id=f.id, equipment_id=f.equipment_id, equipment_name=name, description=f.description,
                    reported_by=f.reported_by, at=f.created_at, status=f.status, fixed_by=f.fixed_by,
                    fixed_at=f.fixed_at, fix_note=f.fix_note)


@router.post("/equipment/{equipment_id}/faults", response_model=FaultOut, status_code=status.HTTP_201_CREATED)
def report_fault(equipment_id: str, body: FaultIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    e = db.get(Equipment, equipment_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipment not found.")
    f = EquipmentFault(equipment_id=e.id, description=body.description.strip(), reported_by=user.name,
                       created_by=user.name)
    db.add(f)
    e.state = "out_of_service" if body.out_of_service else "fault"
    record(db, user.name, "safety", "Equipment fault reported", f"{e.name}: {body.description.strip()}")
    notify(db, people_who_can(db, "safety.manage", exclude=user.id), "food_safety", f"{e.name} has a fault",
           f"{user.name}: {body.description.strip()}", link="/safety", level="warning")
    db.commit()
    db.refresh(f)
    return _fault_out(f, e.name)


@router.get("/faults", response_model=list[FaultOut])
def list_faults(status_: str | None = Query("open", alias="status"), db: Session = Depends(get_db),
                user: User = Depends(can_record)):
    stmt = select(EquipmentFault).order_by(EquipmentFault.created_at.desc()).limit(300)
    if status_:
        stmt = stmt.where(EquipmentFault.status == status_)
    names = {e.id: e.name for e in db.scalars(select(Equipment)).all()}
    return [_fault_out(f, names.get(f.equipment_id, "")) for f in db.scalars(stmt).all()]


@router.post("/faults/{fault_id}/fix", response_model=FaultOut)
def fix_fault(fault_id: str, body: FixIn, db: Session = Depends(get_db), user: User = Depends(can_manage)):
    f = db.get(EquipmentFault, fault_id)
    if not f:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fault not found.")
    if f.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "That fault is already closed.")
    f.status, f.fixed_by, f.fixed_at, f.fix_note = "fixed", user.name, _now(), body.note.strip()
    e = db.get(Equipment, f.equipment_id)
    db.flush()
    still_open = db.scalar(select(EquipmentFault.id).where(EquipmentFault.equipment_id == f.equipment_id,
                                                           EquipmentFault.status == "open"))
    if e and not still_open:
        e.state = "working"
    record(db, user.name, "safety", "Equipment fault fixed", f"{e.name if e else ''}: {body.note.strip()}")
    db.commit()
    return _fault_out(f, e.name if e else "")


# ---- use-by labels ------------------------------------------------------------

class LabelIn(BaseModel):
    item: str = Field(min_length=2, max_length=80)
    quantity: str = Field(default="", max_length=40)
    hours: float | None = Field(default=None, gt=0, le=24 * 14)
    use_by: datetime | None = None


class CloseLabelIn(BaseModel):
    outcome: str  # used | discarded
    note: str = Field(default="", max_length=160)


class LabelOut(BaseModel):
    id: str
    item: str
    quantity: str
    made_at: datetime
    use_by: datetime
    made_by: str
    status: str
    state: str  # fine | soon | expired | used | discarded
    closed_by: str | None
    closed_at: datetime | None
    close_note: str


def _label_out(lab: UseByLabel) -> LabelOut:
    if lab.status != "in_use":
        state = lab.status
    elif lab.use_by <= _now():
        state = "expired"
    elif lab.use_by - _now() <= SOON:
        state = "soon"
    else:
        state = "fine"
    return LabelOut(id=lab.id, item=lab.item, quantity=lab.quantity, made_at=lab.made_at, use_by=lab.use_by,
                    made_by=lab.made_by, status=lab.status, state=state, closed_by=lab.closed_by,
                    closed_at=lab.closed_at, close_note=lab.close_note)


@router.get("/use-by", response_model=list[LabelOut])
def list_labels(include_closed: bool = False, db: Session = Depends(get_db), user: User = Depends(can_record)):
    stmt = select(UseByLabel).order_by(UseByLabel.use_by)
    if include_closed:
        stmt = stmt.where(UseByLabel.made_at >= _now() - timedelta(days=14))
    else:
        stmt = stmt.where(UseByLabel.status == "in_use")
    return [_label_out(lab) for lab in db.scalars(stmt.limit(500)).all()]


@router.post("/use-by", response_model=LabelOut, status_code=status.HTTP_201_CREATED)
def add_label(body: LabelIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    made = _now()
    if body.use_by:
        use_by = body.use_by if body.use_by.tzinfo else body.use_by.replace(tzinfo=LUSAKA)
    elif body.hours:
        use_by = made + timedelta(hours=body.hours)
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say how long it keeps, or when it must be used by.")
    if use_by <= made:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The use-by time must be later than now.")
    lab = UseByLabel(item=body.item.strip(), quantity=body.quantity.strip(), made_at=made, use_by=use_by,
                     made_by=user.name, created_by=user.name)
    db.add(lab)
    record(db, user.name, "safety", "Use-by label", f"{lab.item}, use by {local_time(use_by)}")
    db.commit()
    db.refresh(lab)
    return _label_out(lab)


@router.post("/use-by/{label_id}/close", response_model=LabelOut)
def close_label(label_id: str, body: CloseLabelIn, db: Session = Depends(get_db), user: User = Depends(can_record)):
    lab = db.get(UseByLabel, label_id)
    if not lab:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Label not found.")
    if lab.status != "in_use":
        raise HTTPException(status.HTTP_409_CONFLICT, "That label is already closed.")
    if body.outcome not in ("used", "discarded"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose used or thrown away.")
    if body.outcome == "used" and lab.use_by <= _now():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{lab.item} passed its use-by time at {local_time(lab.use_by)}. It cannot be marked as used: "
                            "throw it away and record it.")
    lab.status, lab.closed_by, lab.closed_at, lab.close_note = body.outcome, user.name, _now(), body.note.strip()
    record(db, user.name, "safety", "Use-by label closed", f"{lab.item}: {body.outcome}")
    db.commit()
    return _label_out(lab)


# ---- the day at a glance -----------------------------------------------------

@router.get("/today")
def today(db: Session = Depends(get_db), user: User = Depends(can_record)):
    """For the top of the Food safety screen and the dashboard: what is done,
    what is due, what is out of range."""
    day = _today()
    templates = db.scalars(select(ChecklistTemplate).where(ChecklistTemplate.is_active.is_(True))
                           .order_by(ChecklistTemplate.sort, ChecklistTemplate.name)).all()
    runs = db.scalars(select(ChecklistRun).where(ChecklistRun.day == day).order_by(ChecklistRun.created_at.desc())).all()
    latest: dict[str, ChecklistRun] = {}
    for r in runs:
        latest.setdefault(r.template_id, r)
    equipment = [_equipment_out(db, e) for e in db.scalars(select(Equipment).where(Equipment.is_active.is_(True))
                                                            .order_by(Equipment.name)).all()]
    labels = [_label_out(lab) for lab in db.scalars(select(UseByLabel).where(UseByLabel.status == "in_use")
                                                    .order_by(UseByLabel.use_by)).all()]
    return {
        "day": day.isoformat(),
        "checklists": [{
            "id": t.id, "name": t.name, "timing": t.timing,
            "items": [i for i in t.items.split("\n") if i.strip()],
            "done_by": latest[t.id].done_by if t.id in latest else None,
            "done_at": latest[t.id].created_at if t.id in latest else None,
            "all_done": latest[t.id].all_done if t.id in latest else None,
        } for t in templates],
        "equipment": [e.model_dump() for e in equipment],
        "readings_due": sum(1 for e in equipment if e.reading_due),
        "out_of_range": sum(1 for e in equipment if e.last_in_range is False),
        "faults_open": sum(e.open_faults for e in equipment),
        "labels": [lab.model_dump() for lab in labels],
        "labels_expired": sum(1 for lab in labels if lab.state == "expired"),
        "labels_soon": sum(1 for lab in labels if lab.state == "soon"),
    }
