"""Business analytics routes.

Simple version: one route per analytics section, each given a period and a
comparison; drill-down routes that list the records behind a figure; reports
to download; targets, alert rules and alerts; and each person's own layout.
Every route checks permissions on the server. Reading analytics never changes
a business record: section and drill-down queries run in a read-only
transaction with a time limit, so a heavy report cannot hold up the till.

Technical version:

    GET  /analytics/meta                       sections this person may open, periods, settings
    GET  /analytics/sections/{key}             ?period=&start=&end=&compare=
    GET  /analytics/drill/{kind}               records behind a figure (paged)
    GET  /analytics/reports                    the report catalogue
    GET  /analytics/reports/{id}/download      ?fmt=pdf|xlsx|csv&period=...
    GET  /analytics/sections/{key}/download    one section as a file
    POST /analytics/targets                    set a target from today or later (analytics.targets)
    GET  /analytics/alerts, /alerts/rules      alerts and their rules
    PUT  /analytics/alerts/rules/{key}         change a rule (analytics.targets)
    POST /analytics/alerts/check               run the checks now
    POST /analytics/alerts/{id}/acknowledge|resolve
    GET|PUT|DELETE /analytics/layout           this person's arrangement
    PUT  /analytics/settings                   thresholds such as the kitchen target (analytics.targets)
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, get_db
from app.core.permissions import requires
from app.models.access import Setting, User
from app.models.analytics import AlertRule, AnalyticsAlert, AnalyticsLayout
from app.services.analytics import alerts as A
from app.services.analytics import forecast as FC
from app.services.analytics import insights as INS
from app.services.analytics import sections_a as SA
from app.services.analytics import sections_b as SB
from app.services.analytics import sections_c as SC
from app.services.analytics import targets as T
from app.services.analytics.context import Ctx
from app.services.analytics.periods import COMPARISONS, PRESETS, PeriodError, comparison, resolve
from app.services.analytics.settings import DEFAULTS, all_settings
from app.services.audit import record

router = APIRouter(prefix="/analytics", tags=["analytics"])
can_view = requires("analytics.view", "analytics.finance", "analytics.people", "analytics.customers")
can_export = requires("analytics.export")
can_set = requires("analytics.targets")

# key: (label, function, permissions needed (any of), group)
SECTIONS = {
    "overview": ("Executive overview", SA.overview, ("analytics.view",)),
    "sales": ("Sales", SA.sales, ("analytics.view",)),
    "profitability": ("Profitability", SA.profitability, ("analytics.finance",)),
    "menu": ("Menu engineering", SA.menu, ("analytics.view",)),
    "inventory": ("Stock and food cost", SA.inventory, ("analytics.view",)),
    "expenses": ("Expenses", SA.expenses, ("analytics.finance",)),
    "finance": ("Money position", SB.finance, ("analytics.finance",)),
    "people": ("People and payroll", SB.people, ("analytics.people",)),
    "kitchen": ("Kitchen", SB.kitchen, ("analytics.view",)),
    "customers": ("Customers", SB.customers, ("analytics.customers",)),
    "suppliers": ("Suppliers and purchasing", SB.suppliers, ("analytics.finance",)),
    "loss": ("Discounts, refunds and loss", SB.loss, ("analytics.view",)),
    "offline": ("Offline selling and outages", SC.offline, ("analytics.view",)),
    "forecast": ("Forecasts", FC.section, ("analytics.view",)),
    "targets": ("Targets and budgets", T.section, ("analytics.view",)),
    "insights": ("Business insights", INS.section, ("analytics.view",)),
}
REPORTS = {
    "executive": ("Executive performance report", ["overview", "insights"], "this_month"),
    "daily-sales": ("Daily sales report", ["sales"], "today"),
    "weekly-review": ("Weekly business review", ["overview", "sales", "insights"], "last_week"),
    "monthly-review": ("Monthly business review", ["overview", "sales", "profitability", "expenses", "insights"],
                       "last_month"),
    "profitability": ("Profitability report", ["profitability"], "this_month"),
    "menu": ("Menu engineering report", ["menu"], "this_month"),
    "food-cost": ("Food cost report", ["inventory", "profitability"], "this_month"),
    "inventory": ("Inventory performance report", ["inventory"], "this_month"),
    "expenses": ("Expense analysis report", ["expenses"], "this_month"),
    "payroll": ("Payroll cost report", ["people"], "last_month"),
    "suppliers": ("Supplier performance report", ["suppliers"], "this_month"),
    "cash-flow": ("Cash flow report", ["finance"], "this_month"),
    "loss": ("Loss prevention report", ["loss"], "this_month"),
    "budget": ("Budget performance report", ["targets"], "this_month"),
}

_CACHE: dict[tuple, tuple[float, dict]] = {}
CACHE_SECONDS = 60


def read_db() -> Iterator[Session]:
    """A read-only transaction with a time limit, for analytics reads."""
    db = SessionLocal()
    try:
        if db.bind.dialect.name == "postgresql":
            from sqlalchemy import text
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout = '20s'"))
        yield db
    finally:
        db.rollback()
        db.close()


def _codes(user: User) -> set[str]:
    return set(user.permission_codes)


def _allowed(user: User, key: str) -> bool:
    return bool(set(SECTIONS[key][2]) & _codes(user))


def _ctx(db: Session, user: User, period: str, start: date | None, end: date | None, compare: str) -> Ctx:
    if compare not in COMPARISONS:
        raise HTTPException(422, "Compare with previous, last_year or none.")
    try:
        p = resolve(period, start, end)
    except PeriodError as problem:
        raise HTTPException(422, str(problem))
    return Ctx(db, p, comparison(p, period, compare), user, _codes(user))


def run_section(db: Session, user: User, key: str, period: str, start, end, compare: str) -> dict:
    if key not in SECTIONS:
        raise HTTPException(404, "No such analytics section.")
    if not _allowed(user, key):
        raise HTTPException(403, f"{SECTIONS[key][0]} needs a business analytics permission you do not have.")
    ctx = _ctx(db, user, period, start, end, compare)
    cache_key = (key, ctx.period.start, ctx.period.end, ctx.prev.start if ctx.prev else None,
                 frozenset(ctx.codes))
    hit = _CACHE.get(cache_key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    out = SECTIONS[key][1](ctx)
    out["title"] = SECTIONS[key][0]
    _CACHE[cache_key] = (time.monotonic(), out)
    if len(_CACHE) > 400:
        for k in sorted(_CACHE, key=lambda k: _CACHE[k][0])[:200]:
            _CACHE.pop(k, None)
    return out


def _maybe_check_alerts(user: User) -> None:
    """Throttled alert checks when someone opens analytics; never blocks the
    page if it fails."""
    if not set(_codes(user)) & {"analytics.view", "analytics.finance"}:
        return
    db = SessionLocal()
    try:
        A.check(db)
    except Exception:  # noqa: BLE001  (logged by the IT error log middleware elsewhere; the page still loads)
        db.rollback()
    finally:
        db.close()


@router.get("/meta")
def meta(db: Session = Depends(get_db), user: User = Depends(can_view)):
    codes = _codes(user)
    return {
        "sections": [{"key": k, "label": v[0], "allowed": bool(set(v[2]) & codes)} for k, v in SECTIONS.items()],
        "periods": [{"key": k, "label": v} for k, v in PRESETS.items()],
        "comparisons": [{"key": k, "label": v} for k, v in COMPARISONS.items()],
        "reports": [{"key": k, "label": v[0], "default_period": v[2],
                     "allowed": all(_allowed(user, s) for s in v[1])} for k, v in REPORTS.items()],
        "settings": all_settings(db),
        "can_export": "analytics.export" in codes, "can_set": "analytics.targets" in codes,
        "timezone": "Africa/Lusaka", "currency": "ZMW",
    }


@router.get("/sections/{key}")
def section(key: str, period: str = "this_month", start: date | None = None, end: date | None = None,
            compare: str = "previous", db: Session = Depends(read_db), user: User = Depends(can_view)):
    if key in ("overview", "insights"):
        _maybe_check_alerts(user)
    return run_section(db, user, key, period, start, end, compare)


@router.get("/sections/{key}/download")
def section_download(key: str, fmt: str = "pdf", period: str = "this_month", start: date | None = None,
                     end: date | None = None, compare: str = "previous", db: Session = Depends(read_db),
                     user: User = Depends(can_export)):
    out = run_section(db, user, key, period, start, end, compare)
    return _file(SECTIONS[key][0], [out], fmt, user, db)


@router.get("/reports")
def reports(user: User = Depends(can_view)):
    return [{"key": k, "label": v[0], "sections": v[1], "default_period": v[2],
             "allowed": all(_allowed(user, s) for s in v[1])} for k, v in REPORTS.items()]


@router.get("/reports/{report_id}/download")
def report_download(report_id: str, fmt: str = "pdf", period: str | None = None, start: date | None = None,
                    end: date | None = None, compare: str = "previous", db: Session = Depends(read_db),
                    user: User = Depends(can_export)):
    if report_id not in REPORTS:
        raise HTTPException(404, "No such report.")
    title, keys, default = REPORTS[report_id]
    parts = [run_section(db, user, k, period or default, start, end, compare) for k in keys]
    return _file(title, parts, fmt, user, db)


def _file(title: str, parts: list[dict], fmt: str, user: User, db: Session) -> Response:
    if fmt not in ("pdf", "xlsx", "csv"):
        raise HTTPException(422, "Choose pdf, xlsx or csv.")
    first = parts[0]
    m = {"period": f"{first['period']['label']} ({first['period']['start']} to {first['period']['end']})",
         "compare": (f"{first['compare']['label']} ({first['compare']['start']} to {first['compare']['end']})"
                     if first.get("compare") else None), "who": user.name}
    content, media, name = build(title, parts, m, fmt)
    # Downloads are recorded; the audit log is append-only.
    w = SessionLocal()
    try:
        record(w, user.name, "reports", "Analytics report downloaded", f"{title} ({fmt}), {m['period']}")
        w.commit()
    finally:
        w.close()
    return Response(content=content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------------------
# drill-down
# ---------------------------------------------------------------------------

@router.get("/drill/{kind}")
def drill(kind: str, period: str = "this_month", start: date | None = None, end: date | None = None,
          day: date | None = None, hour: str | None = None, dow: str | None = None, method: str | None = None,
          category: str | None = None, product: str | None = None, cashier: str | None = None,
          discounted: bool = False, cancelled: bool = False, account: str | None = None,
          ingredient: str | None = None, supplier: str | None = None, move: str | None = None,
          page: int = Query(1, ge=1),
          db: Session = Depends(read_db), user: User = Depends(can_view)):
    from app.services.analytics.drill import records
    codes = _codes(user)
    need = {"orders": ("analytics.view",), "refunds": ("analytics.view",), "pending": ("analytics.view",),
            "stock": ("analytics.view",), "journal": ("analytics.finance",), "expenses": ("analytics.finance",),
            "purchases": ("analytics.finance",)}
    if kind not in need:
        raise HTTPException(404, "Nothing to show for that.")
    if not set(need[kind]) & codes:
        raise HTTPException(403, "That needs a business analytics permission you do not have.")
    if kind == "journal" and account in ("6000", "6010") and "analytics.people" not in codes:
        raise HTTPException(403, "Payroll entries need the people analytics permission.")
    ctx = _ctx(db, user, period if not day else "custom", start if not day else day, end if not day else day, "none")
    return records(ctx, kind, dict(hour=hour, dow=dow, method=method, category=category, product=product,
                                   cashier=cashier, discounted=discounted, cancelled=cancelled, account=account,
                                   ingredient=ingredient, supplier=supplier, move=move), page)


# ---------------------------------------------------------------------------
# targets, settings, alerts, layout
# ---------------------------------------------------------------------------

class TargetIn(BaseModel):
    metric: str
    value: int | None = Field(default=None, ge=0)
    effective_from: date
    reason: str = Field(min_length=5, max_length=300)


@router.post("/targets", status_code=status.HTTP_201_CREATED)
def set_target(body: TargetIn, db: Session = Depends(get_db), user: User = Depends(can_set)):
    row = T.set_target(db, user, body.metric, body.value, body.effective_from, body.reason)
    db.commit()
    _CACHE.clear()
    return {"id": row.id, "metric": row.metric, "value": row.value, "effective_from": row.effective_from.isoformat()}


class SettingsIn(BaseModel):
    values: dict[str, int]


@router.put("/settings")
def set_settings(body: SettingsIn, db: Session = Depends(get_db), user: User = Depends(can_set)):
    for key, value in body.values.items():
        if key not in DEFAULTS:
            raise HTTPException(422, f"Unknown analytics setting {key}.")
        if value < 0 or value > 10_000_000:
            raise HTTPException(422, f"{DEFAULTS[key][1]}: that value is out of range.")
        row = db.get(Setting, f"analytics.{key}")
        before = row.value if row else None
        if row:
            row.value = str(value)
        else:
            db.add(Setting(key=f"analytics.{key}", value=str(value), label=DEFAULTS[key][1]))
        record(db, user.name, "settings", "Analytics setting changed", f"{key}: {before} to {value}", key)
    db.commit()
    _CACHE.clear()
    return all_settings(db)


@router.get("/alerts")
def alerts(state: str = "open", db: Session = Depends(get_db), user: User = Depends(can_view)):
    codes = _codes(user)
    rules = {r["key"]: r for r in A.rules(db)}
    stmt = select(AnalyticsAlert).order_by(AnalyticsAlert.created_at.desc()).limit(200)
    if state != "all":
        stmt = stmt.where(AnalyticsAlert.status.in_(("open", "acknowledged") if state == "open" else (state,)))
    out = []
    for a in db.scalars(stmt).all():
        if rules.get(a.rule_key, {}).get("recipients") not in codes and "analytics.targets" not in codes:
            continue
        out.append({"id": a.id, "rule": a.rule_key, "label": rules.get(a.rule_key, {}).get("label", a.rule_key),
                    "period_key": a.period_key, "severity": a.severity, "title": a.title, "detail": a.detail,
                    "link": a.link, "status": a.status, "created_at": a.created_at.isoformat(),
                    "acknowledged_by": a.acknowledged_by, "resolved_by": a.resolved_by,
                    "resolution_note": a.resolution_note})
    return out


@router.get("/alerts/rules")
def alert_rules(db: Session = Depends(get_db), _: User = Depends(can_view)):
    return A.rules(db)


class RuleIn(BaseModel):
    enabled: bool
    threshold: int | None = Field(default=None, ge=0)
    severity: str = "warning"
    recipients: str = "analytics.view"
    frequency: str = "daily"


@router.put("/alerts/rules/{key}")
def set_rule(key: str, body: RuleIn, db: Session = Depends(get_db), user: User = Depends(can_set)):
    from app.core.permissions import ALL_PERMISSIONS
    if key not in A.RULES:
        raise HTTPException(404, "No such alert rule.")
    if body.severity not in ("info", "warning", "critical") or body.frequency not in ("daily", "weekly", "monthly"):
        raise HTTPException(422, "Severity is info, warning or critical; frequency daily, weekly or monthly.")
    if body.recipients not in ALL_PERMISSIONS:
        raise HTTPException(422, "Recipients are the people holding one permission.")
    row = db.get(AlertRule, key) or AlertRule(key=key)
    before = {"enabled": row.enabled, "threshold": row.threshold} if row.key and db.get(AlertRule, key) else None
    row.enabled, row.threshold, row.severity = body.enabled, body.threshold, body.severity
    row.recipients, row.frequency = body.recipients, body.frequency
    row.updated_by, row.updated_at = user.name, datetime.now(timezone.utc)
    db.merge(row)
    record(db, user.name, "settings", "Analytics alert rule changed", key, key, before=before, after=body.model_dump())
    db.commit()
    return next(r for r in A.rules(db) if r["key"] == key)


@router.post("/alerts/check")
def check_now(db: Session = Depends(get_db), _: User = Depends(can_view)):
    raised = A.check(db, force=True)
    return {"raised": [{"rule": a.rule_key, "title": a.title} for a in raised]}


class ResolveIn(BaseModel):
    note: str = Field(default="", max_length=400)


def _alert(db: Session, alert_id: str) -> AnalyticsAlert:
    a = db.scalar(select(AnalyticsAlert).where(AnalyticsAlert.id == alert_id).with_for_update())
    if not a:
        raise HTTPException(404, "No such alert.")
    return a


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: str, db: Session = Depends(get_db), user: User = Depends(can_view)):
    a = _alert(db, alert_id)
    if a.status != "open":
        raise HTTPException(409, "That alert has already been acknowledged.")
    a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", user.name, datetime.now(timezone.utc)
    record(db, user.name, "analytics", "Alert acknowledged", a.title, a.id)
    db.commit()
    return {"status": a.status}


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: str, body: ResolveIn, db: Session = Depends(get_db), user: User = Depends(can_view)):
    a = _alert(db, alert_id)
    if a.status == "resolved":
        raise HTTPException(409, "That alert is already resolved.")
    if len(body.note.strip()) < 5:
        raise HTTPException(422, "Say what was done about it.")
    a.status, a.resolved_by, a.resolved_at, a.resolution_note = "resolved", user.name, datetime.now(timezone.utc), body.note.strip()
    record(db, user.name, "analytics", "Alert resolved", f"{a.title}: {a.resolution_note}", a.id)
    db.commit()
    return {"status": a.status}


PRESET_LAYOUTS = {
    "owner": {"sections": ["overview", "insights", "profitability", "sales", "finance", "targets"], "period": "this_month"},
    "analyst": {"sections": ["overview", "sales", "menu", "profitability", "forecast", "insights"], "period": "last_month"},
    "manager": {"sections": ["overview", "sales", "kitchen", "inventory", "people", "loss"], "period": "this_week"},
    "accountant": {"sections": ["profitability", "finance", "expenses", "suppliers", "targets"], "period": "last_month"},
}


class LayoutIn(BaseModel):
    layout: dict


@router.get("/layout")
def get_layout(db: Session = Depends(get_db), user: User = Depends(can_view)):
    row = db.get(AnalyticsLayout, user.id)
    preset = PRESET_LAYOUTS.get(user.role_id, PRESET_LAYOUTS["analyst"])
    saved = json.loads(row.layout) if row else {}
    return {"layout": saved or preset, "preset": preset, "presets": PRESET_LAYOUTS, "saved": bool(saved)}


@router.put("/layout")
def put_layout(body: LayoutIn, db: Session = Depends(get_db), user: User = Depends(can_view)):
    raw = json.dumps(body.layout)
    if len(raw) > 20_000:
        raise HTTPException(422, "That layout is too large.")
    row = db.get(AnalyticsLayout, user.id)
    if row:
        row.layout, row.updated_at = raw, datetime.now(timezone.utc)
    else:
        db.add(AnalyticsLayout(user_id=user.id, layout=raw, updated_at=datetime.now(timezone.utc)))
    db.commit()
    return {"layout": body.layout, "saved": True}


@router.delete("/layout")
def reset_layout(db: Session = Depends(get_db), user: User = Depends(can_view)):
    row = db.get(AnalyticsLayout, user.id)
    if row:
        db.delete(row)
        db.commit()
    return get_layout(db, user)



def build(*args, **kwargs):
    """Loaded on first export only (1.48.0): see reports.render."""
    from app.services.analytics.export import build as _build
    return _build(*args, **kwargs)
