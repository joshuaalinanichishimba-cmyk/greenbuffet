"""The IT workspace: system health, diagnostics, integrity checks, controlled
repairs, emergency controls, incidents, support tickets, errors and
security events.

Rules this module keeps:

- Every status comes from a check that actually ran. Something that cannot
  be checked from here says "not configured" or "unknown", never "ok".
- Repairs are a fixed list. Each one says what it touches, how risky it is,
  what it needs, and is checked afterwards; the dashboard cannot send
  commands, SQL or code of its own.
- The IT role has no access to money, pay, prices or refunds. A repair that
  touches business records goes through the same code the till uses.
"""
from __future__ import annotations

import os
import platform
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, Response
from app.services import object_storage
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, inspect as sa_inspect, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import engine, get_db
from app.core.permissions import current_user, requires, check_fresh
from app.core.security import verify_password
from app.models.access import AuditLog, User, UserSession
from app.models.base import Base, new_id
from app.models.books import Account, JournalEntry, JournalLine
from app.models.kitchen import KitchenItem
from app.models.ops import (
    INCIDENT_STATES, PRIORITIES, SEVERITIES, TICKET_STATES, CaseNote, ErrorRecord, FeatureControl, Incident,
    RepairRun, SecurityEvent, Ticket,
)
from app.models.sales import Order, Payment, Shift
from app.services.accounts import describe_device, end_sessions, notify, notify_owners, owners
from app.services.audit import record
from app.services.numbering import numbered
from app.services.ops import APP_VERSION, CONTROLS, all_controls, clean, forget_controls

router = APIRouter(tags=["it"])
can_view = requires("it.view")
can_repair = requires("it.repair")
can_control = requires("it.control")
can_report = requires("tickets.report")

STARTED = time.time()
LUSAKA = timezone(timedelta(hours=2))


def now() -> datetime:
    return datetime.now(timezone.utc)


def _check(key: str, label: str, state: str, detail: str, **extra) -> dict:
    """state: operational, degraded, critical, offline, unknown, not_configured."""
    return {"key": key, "label": label, "status": state, "detail": detail,
            "measured_at": now().isoformat(), **extra}


# ---- health -------------------------------------------------------------------

def _database(db: Session) -> dict:
    started = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
        ms = round((time.perf_counter() - started) * 1000, 1)
        state = "operational" if ms < 300 else "degraded"
        return _check("database", "Database", state, f"Answered in {ms} ms", ms=ms)
    except Exception as exc:
        return _check("database", "Database", "offline", clean(str(exc).splitlines()[0]))


def _schema(db: Session) -> dict:
    """Every table and column the code expects is in the database."""
    try:
        inspector = sa_inspect(db.connection())
        missing = []
        tables = set(inspector.get_table_names())
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                missing.append(table.name)
                continue
            have = {c["name"] for c in inspector.get_columns(table.name)}
            missing += [f"{table.name}.{c.name}" for c in table.columns if c.name not in have]
        if missing:
            return _check("schema", "Database structure", "critical",
                          f"Missing: {', '.join(missing[:6])}{'…' if len(missing) > 6 else ''}. "
                          "Restart the server; it adds missing columns on start.")
        return _check("schema", "Database structure", "operational",
                      f"All {len(Base.metadata.tables)} tables match the code")
    except Exception as exc:
        return _check("schema", "Database structure", "unknown", clean(str(exc)))


def _books(db: Session) -> dict:
    debit, credit = db.execute(select(func.coalesce(func.sum(JournalLine.debit_ngwee), 0),
                                      func.coalesce(func.sum(JournalLine.credit_ngwee), 0))).one()
    if debit == credit:
        return _check("books", "Books in balance", "operational", "Debits equal credits")
    return _check("books", "Books in balance", "critical",
                  f"Out by K{abs(debit - credit) / 100:,.2f}. See Integrity for the entries.")


def _kitchen_link() -> dict:
    from app.api.v1.kitchen import board
    watching = len(board._watchers)
    return _check("realtime", "Kitchen live link", "operational" if watching else "unknown",
                  f"{watching} screen(s) connected" if watching else
                  "No kitchen screen is connected right now, so the link cannot be checked",
                  connected=watching)


def _backups(db: Session | None = None) -> dict:
    if db is not None:
        from app.api.v1.backups import summary
        s = summary(db)
        state = {"operational": "operational", "verification_required": "degraded"}.get(s["state"], "critical")
        return _check("backups", "Backups", state, s["words"] + " Render's point-in-time recovery is checked in Render.",
                      last=s["last"]["finished_at"] if s["last"] else None)
    from app.api.v1.settings_api import BACKUPS
    files = sorted(BACKUPS.glob("*.dump"), key=lambda p: p.stat().st_mtime, reverse=True) if BACKUPS.exists() else []
    if not files:
        return _check("backups", "Backups", "critical",
                      "No backup file on this server. Run a backup, and keep a copy off this machine.")
    newest = files[0]
    age_h = (time.time() - newest.stat().st_mtime) / 3600
    state = "operational" if age_h < 26 else "degraded" if age_h < 72 else "critical"
    return _check("backups", "Backups", state,
                  f"Newest {newest.name}, {age_h:.0f} h old, {newest.stat().st_size / 1e6:.1f} MB. "
                  "Only a restore test proves a backup works (scripts\\restore.ps1).",
                  last=datetime.fromtimestamp(newest.stat().st_mtime, timezone.utc).isoformat())


def _frontend() -> dict:
    from app.main import BUILT
    if (BUILT / "index.html").exists():
        return _check("frontend", "Screens (front end)", "operational", "Built and served by this server")
    return _check("frontend", "Screens (front end)", "unknown",
                  "Not served by this server (development, or hosted separately)")


def _configuration() -> list[dict]:
    out = []
    weak = settings.JWT_SECRET in ("change-me-in-env", "") or len(settings.JWT_SECRET) < 32
    out.append(_check("secrets", "Sign-in signing secret", "critical" if weak else "operational",
                      "Too short or still the example value; set JWT_SECRET in .env" if weak
                      else "Set and long enough"))
    out.append(_check("environment", "Environment", "operational" if settings.ENVIRONMENT != "development"
                      else "degraded",
                      f"{settings.ENVIRONMENT}" + (" (test sign-in mode allowed)" if settings.test_sign_in_allowed
                                                    else "")))
    # Integrations not built or not set up yet: said plainly, never "ok".
    from app.services import email as mail
    from app.models.access import EmailMessage
    info = mail.status()
    if not info["configured"]:
        out.append(_check("email", "Email delivery", "not_configured",
                          "No email provider is set up yet, so codes and alerts are in the system only"))
    else:
        with __import__("app.core.database", fromlist=["SessionLocal"]).SessionLocal() as db2:
            day = now() - timedelta(hours=24)
            sent = db2.scalar(select(func.count(EmailMessage.id)).where(EmailMessage.at >= day, EmailMessage.status == "sent")) or 0
            failed = db2.scalar(select(func.count(EmailMessage.id)).where(EmailMessage.at >= day, EmailMessage.status == "failed")) or 0
        state = "operational" if not failed else ("critical" if not sent else "degraded")
        if not sent and not failed:
            state = "unknown"
        out.append(_check("email", "Email delivery", state,
                          f"{info['mode']} via {info['host'] or 'files'} from {info['from']}. Last 24 h: {sent} sent, {failed} failed"
                          + ("" if sent or failed else " (nothing sent yet, so not proven; use Send a test email)")))
    if not settings.lenco_enabled:
        out.append(_check("lenco", "Lenco payments", "not_configured",
                          "Not connected yet; mobile money and card are recorded by hand with their reference"))
    else:
        from app.models.lenco import LencoCollection
        with __import__("app.core.database", fromlist=["SessionLocal"]).SessionLocal() as db3:
            stuck = db3.scalar(select(func.count(LencoCollection.id)).where(
                LencoCollection.status.in_(("requested", "pending", "pay-offline", "applying")),
                LencoCollection.created_at < now() - timedelta(minutes=30))) or 0
            attention = db3.scalar(select(func.count(LencoCollection.id)).where(
                LencoCollection.status == "needs_attention")) or 0
        state = "critical" if attention else ("degraded" if stuck else "operational")
        out.append(_check("lenco", "Lenco payments", state,
                          f"{settings.LENCO_MODE} mode. {attention} needing attention, {stuck} waiting over 30 minutes"))
    out.append(_check("storage", "File storage", "degraded" if os.environ.get("RENDER") else "operational",
                      "Photos and documents are on this server's disk"
                      + (", which a cloud host may wipe on restart" if os.environ.get("RENDER") else "")))
    return out


def _counts(db: Session) -> dict:
    day = now() - timedelta(hours=24)
    return {
        "errors_24h": db.scalar(select(func.coalesce(func.sum(ErrorRecord.count), 0)).where(ErrorRecord.last_seen >= day)) or 0,
        "error_groups_open": db.scalar(select(func.count(ErrorRecord.id)).where(ErrorRecord.status == "new")) or 0,
        "security_open": db.scalar(select(func.count(SecurityEvent.id)).where(SecurityEvent.status == "open")) or 0,
        "security_high": db.scalar(select(func.count(SecurityEvent.id)).where(
            SecurityEvent.status == "open", SecurityEvent.severity.in_(("high", "critical")))) or 0,
        "incidents_open": db.scalar(select(func.count(Incident.id)).where(
            Incident.status.notin_(("resolved", "closed")))) or 0,
        "tickets_open": db.scalar(select(func.count(Ticket.id)).where(Ticket.status.notin_(("resolved", "closed")))) or 0,
        "sessions_open": db.scalar(select(func.count(UserSession.id)).where(
            UserSession.ended_at.is_(None), UserSession.expires_at > now())) or 0,
    }


@router.get("/it/overview")
def overview(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    checks = [_database(db), _books(db), _kitchen_link(), _backups(db), _frontend()] + _configuration()
    counts = _counts(db)
    worst = "operational"
    for c in checks:
        if c["status"] in ("critical", "offline"):
            worst = "critical"
        elif c["status"] == "degraded" and worst == "operational":
            worst = "degraded"
    return {
        "overall": worst, "checks": checks, "counts": counts, "controls": all_controls(db),
        "version": APP_VERSION, "environment": settings.ENVIRONMENT,
        "uptime_minutes": round((time.time() - STARTED) / 60), "server_time": now().isoformat(),
    }


# ---- integrity checks (read-only) ------------------------------------------------

# The checks look at recent business, where a problem can still be put right
# the same week: the last 90 days of orders, payments and journal entries,
# and the last year of payment references. Checking every row since the first
# day took over two minutes on four years of trade (1,000,000 orders), longer
# than any screen may take. The full-history check of the ledger is
# "ledger_totals" below, and a restored backup is checked in full by
# tests/test_backup_restore.py.
RECENT_DAYS = 90
LEDGER_DAYS = 365


def _paid_sums(db: Session, since=None):
    stmt = select(Payment.order_id, func.sum(Payment.amount_ngwee).label("paid")).where(Payment.status != "failed")
    if since is not None:
        stmt = stmt.where(Payment.created_at >= since)
    return stmt.group_by(Payment.order_id).subquery()


CHECKS: dict[str, tuple[str, str, str | None]] = {
    # key: (label, what it means, repair that fixes it)
    "unbalanced_journals": ("Journal entries that do not balance",
                            "Each entry's debits must equal its credits. Needs the accountant: reverse and re-post.", None),
    "ledger_totals": ("Ledger summary differs from the journal",
                      "The per-day totals the statements read must equal the journal. Tell IT straight away; "
                      "the journal itself is the record.", None),
    "sales_without_journal": ("Paid orders missing from the books",
                              "The sale was paid but never posted. Safe to post now.", "post_missing_sale_journals"),
    "paid_but_short": ("Orders marked paid that are not fully paid",
                       "A mobile money payment later marked failed. The order owes money and should show at "
                       "the till as waiting for payment.", "reopen_orders_owing"),
    "fully_paid_still_open": ("Orders fully paid but still open",
                              "Payments cover the total but the order did not close.", None),
    "duplicate_references": ("Mobile money or card references used twice",
                             "The same transaction number on two payments. Check the statement.", None),
    "paid_without_kitchen": ("Paid orders in the last 3 hours with no kitchen ticket",
                             "The kitchen may not know about them.", "create_missing_kitchen_tickets"),
    "inactive_with_sessions": ("Switched-off accounts still signed in somewhere",
                               "Their token is already refused; this tidies the device list.", "end_sessions_of_inactive_accounts"),
    "expired_sessions_open": ("Expired sign-ins still listed as open",
                              "Housekeeping only.", "close_expired_sessions"),
    "old_open_tills": ("Tills open for more than 24 hours",
                       "Someone forgot to close. A manager should count and close it.", None),
    "accounts_without_staff_record": ("Active accounts with no staff record",
                                      "These people cannot clock in, ask for leave or be paid until their account has "
                                      "a staff record. The repair makes or links it.", "repair_staff_records"),
    "staff_records_out_of_step": ("Staff records out of step with their account",
                                  "An archived or suspended account whose staff record is still active, or the "
                                  "other way round, or a different name on each. Shown for checking; change it "
                                  "on the person's profile.", None),
    "duplicate_staff_names": ("Two or more unlinked staff records with the same name",
                              "The repair cannot tell which one belongs to the account. An owner links the right "
                              "one under Staff and archives the other.", None),
    "uploads_sharing_one_file": ("Uploaded files saved over one another before 1.35.0",
                                 "Before 1.35.0 every upload of one kind was saved under the same file name, so each "
                                 "replaced the one before: these records all show the last picture uploaded. The "
                                 "originals cannot be recovered from the server. Upload each one again (menu photos, "
                                 "receipts, problem report pictures).", None),
}


def _integrity(db: Session, key: str, limit: int = 50) -> list[dict]:
    moment = now()
    if key == "unbalanced_journals":
        # Totals per entry from the lines alone (one table, no join), then the
        # numbers of only the entries that do not balance: the join over every
        # entry was the slowest part of the check on a large ledger.
        bad = select(JournalLine.entry_id, func.sum(JournalLine.debit_ngwee).label("dr"),
                     func.sum(JournalLine.credit_ngwee).label("cr")).join(
            JournalEntry, JournalEntry.id == JournalLine.entry_id).where(
            JournalEntry.entry_date >= (moment - timedelta(days=RECENT_DAYS)).date()).group_by(JournalLine.entry_id).having(
            func.sum(JournalLine.debit_ngwee) != func.sum(JournalLine.credit_ngwee))
        # MATERIALIZED keeps PostgreSQL from walking every line in id order
        # to stop early at the limit (26 s on four years); grouping first and
        # then taking the few rows found is about a second.
        bad = bad.cte("unbalanced").prefix_with("MATERIALIZED")
        rows = db.execute(select(JournalEntry.number, JournalEntry.entry_date, bad.c.dr, bad.c.cr)
                          .join(bad, bad.c.entry_id == JournalEntry.id).limit(limit)).all()
        return [{"ref": n, "detail": f"{d}: debits K{dr / 100:,.2f}, credits K{cr / 100:,.2f}"} for n, d, dr, cr in rows]
    if key == "sales_without_journal":
        # NOT EXISTS uses the index on journal_entries.reference for each
        # order; NOT IN made PostgreSQL build the list of every sale posting.
        posted = select(JournalEntry.id).where(JournalEntry.source == "sale", JournalEntry.reference == Order.number)
        rows = db.execute(select(Order.id, Order.number, Order.total_ngwee).where(
            Order.status == "paid", Order.total_ngwee > 0, Order.created_at >= moment - timedelta(days=90),
            ~posted.exists()).limit(limit)).all()
        return [{"id": i, "ref": n, "detail": f"K{t / 100:,.2f}"} for i, n, t in rows]
    if key == "ledger_totals":
        from app.services.ledger import check_against_journal
        names = {a.id: a.name for a in db.scalars(select(Account)).all()}
        return [{"ref": names.get(acc, acc), "detail": f"summary Dr K{sd / 100:,.2f} Cr K{sc / 100:,.2f}; "
                                                       f"journal Dr K{jd / 100:,.2f} Cr K{jc / 100:,.2f}"}
                for acc, sd, jd, sc, jc in check_against_journal(db)][:limit]
    if key in ("paid_but_short", "fully_paid_still_open"):
        since = moment - timedelta(days=RECENT_DAYS)
        sums = _paid_sums(db, since)
        paid = func.coalesce(sums.c.paid, 0)
        cond = and_(Order.status == "paid", paid < Order.total_ngwee) if key == "paid_but_short" else \
            and_(Order.status == "open", paid >= Order.total_ngwee, Order.total_ngwee > 0)
        cond = and_(cond, Order.created_at >= since)
        rows = db.execute(select(Order.number, Order.total_ngwee, paid).outerjoin(sums, sums.c.order_id == Order.id)
                          .where(cond).limit(limit)).all()
        return [{"ref": n, "detail": f"Total K{t / 100:,.2f}, paid K{p / 100:,.2f}"} for n, t, p in rows]
    if key == "duplicate_references":
        rows = db.execute(select(Payment.reference, func.count(Payment.id)).where(
            Payment.reference != "", Payment.status != "failed", Payment.is_refund.is_(False),
            Payment.created_at >= moment - timedelta(days=LEDGER_DAYS))
            .group_by(Payment.reference).having(func.count(Payment.id) > 1).limit(limit)).all()
        return [{"ref": r, "detail": f"Used {c} times"} for r, c in rows]
    if key == "paid_without_kitchen":
        has = select(KitchenItem.id).where(KitchenItem.order_id == Order.id)
        rows = db.execute(select(Order.id, Order.number).where(
            Order.status == "paid", Order.created_at >= moment - timedelta(hours=3), ~has.exists()).limit(limit)).all()
        return [{"id": i, "ref": n, "detail": "No kitchen ticket"} for i, n in rows]
    if key == "inactive_with_sessions":
        rows = db.execute(select(UserSession.id, User.name, UserSession.device, UserSession.browser)
                          .join(User, User.id == UserSession.user_id)
                          .where(User.is_active.is_(False), UserSession.ended_at.is_(None)).limit(limit)).all()
        return [{"id": i, "ref": n, "detail": f"{d}, {b}"} for i, n, d, b in rows]
    if key == "expired_sessions_open":
        rows = db.execute(select(UserSession.id, UserSession.expires_at).where(
            UserSession.ended_at.is_(None), UserSession.expires_at <= moment).limit(limit)).all()
        return [{"id": i, "ref": i[:8], "detail": f"Expired {e.astimezone(LUSAKA):%d %b %H:%M}"} for i, e in rows]
    if key == "old_open_tills":
        rows = db.execute(select(Shift.id, Shift.opened_by, Shift.opened_at).where(
            Shift.closed_at.is_(None), Shift.opened_at < moment - timedelta(hours=24)).limit(limit)).all()
        return [{"id": i, "ref": who, "detail": f"Open since {at.astimezone(LUSAKA):%d %b %H:%M}"} for i, who, at in rows]
    if key == "accounts_without_staff_record":
        from app.models.people import Employee
        linked = select(Employee.id).where(Employee.user_id == User.id)
        rows = db.execute(select(User.id, User.name, User.role_id).where(
            User.is_active.is_(True), User.archived_at.is_(None), ~linked.exists()).limit(limit)).all()
        return [{"id": i, "ref": n, "detail": f"role {r}"} for i, n, r in rows]
    if key == "staff_records_out_of_step":
        from app.models.people import Employee
        rows = db.execute(select(User.name, User.is_active, User.archived_at, Employee.name, Employee.is_active,
                                 Employee.number).join(Employee, Employee.user_id == User.id).where(
            ((User.is_active.is_(False) | User.archived_at.is_not(None)) & Employee.is_active.is_(True))
            | (User.is_active.is_(True) & User.archived_at.is_(None) & Employee.is_active.is_(False))
            | (User.name != Employee.name)).limit(limit)).all()
        out = []
        for un, ua, arch, en, ea, num in rows:
            why = []
            if (not ua or arch) and ea:
                why.append("account off, staff record active")
            if ua and not arch and not ea:
                why.append("account on, staff record inactive")
            if un != en:
                why.append(f"names differ ({un} / {en})")
            out.append({"ref": f"{num} {en}", "detail": "; ".join(why)})
        return out
    if key == "duplicate_staff_names":
        from app.models.people import Employee
        rows = db.execute(select(func.lower(func.trim(Employee.name)), func.count(Employee.id)).where(
            Employee.user_id.is_(None), Employee.is_active.is_(True)).group_by(
            func.lower(func.trim(Employee.name))).having(func.count(Employee.id) > 1).limit(limit)).all()
        return [{"ref": n, "detail": f"{c} records"} for n, c in rows]
    if key == "uploads_sharing_one_file":
        from app.models.files import Document
        rows = db.execute(select(Document.id, Document.name, Document.path).where(
            Document.path.like("%/None.%")).limit(limit)).all()
        return [{"id": i, "ref": name, "detail": path} for i, name, path in rows]
    raise HTTPException(status.HTTP_404_NOT_FOUND, "No such check.")


@router.get("/it/integrity")
def integrity(db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    out = []
    for key, (label, meaning, repair) in CHECKS.items():
        found = _integrity(db, key)
        out.append({"key": key, "label": label, "meaning": meaning, "repair": repair,
                    "count": len(found), "examples": found[:5], "more": len(found) >= 50,
                    "status": "operational" if not found else ("critical" if key in (
                        "unbalanced_journals", "paid_but_short", "ledger_totals") else "degraded")})
    return out


@router.post("/it/diagnostics")
def diagnostics(db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    """The full check: health, structure, configuration and every integrity check."""
    started = time.perf_counter()
    results = [_database(db), _schema(db), _books(db), _kitchen_link(), _backups(db), _frontend()] + _configuration()
    for item in integrity(db, user):
        results.append(_check(f"integrity.{item['key']}", item["label"], item["status"],
                              f"{item['count']} found. {item['meaning']}" if item["count"] else "None found",
                              repair=item["repair"]))
    took = round(time.perf_counter() - started, 2)
    bad = [r for r in results if r["status"] in ("critical", "offline", "degraded")]
    record(db, user.name, "it", "Diagnostics run", f"{len(results)} checks, {len(bad)} need attention, {took}s")
    db.commit()
    return {"ran_at": now().isoformat(), "seconds": took, "results": results}


# ---- repairs ---------------------------------------------------------------------

class RepairIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)
    email: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=200)


REPAIRS = {
    "post_missing_sale_journals": {
        "label": "Post paid sales missing from the books", "risk": "moderate", "check": "sales_without_journal",
        "does": "Posts each paid order's sale and cost of ingredients, exactly as the till would have. "
                "An order already in the books is skipped, so running it twice changes nothing.",
        "touches": "Journal (books)",
    },
    "reopen_orders_owing": {
        "label": "Show owing orders at the till again", "risk": "low", "check": "paid_but_short",
        "does": "Orders whose mobile money failed after hand-over go back to Waiting for payment, so the "
                "money can be taken. The books already hold the debt; nothing else changes.",
        "touches": "Order status",
    },
    "create_missing_kitchen_tickets": {
        "label": "Send recent paid orders to the kitchen", "risk": "moderate", "check": "paid_without_kitchen",
        "does": "Puts orders paid in the last 3 hours that have no kitchen ticket onto the board.",
        "touches": "Kitchen board",
    },
    "end_sessions_of_inactive_accounts": {
        "label": "Sign out switched-off accounts", "risk": "low", "check": "inactive_with_sessions",
        "does": "Marks the sign-ins of suspended or archived accounts as ended.", "touches": "Devices list",
    },
    "close_expired_sessions": {
        "label": "Tidy expired sign-ins", "risk": "low", "check": "expired_sessions_open",
        "does": "Marks sign-ins past their expiry as ended.", "touches": "Devices list",
    },
    "revoke_account_sessions": {
        "label": "Sign one account out everywhere", "risk": "moderate", "check": None, "needs_email": True,
        "does": "Ends every sign-in of one staff account, for a lost phone or a suspected break-in. "
                "Owner accounts are excluded: owners do this for each other from the Team page.",
        "touches": "That account's devices",
    },
    "repair_staff_records": {
        "label": "Give every account its staff record", "risk": "moderate", "check": "accounts_without_staff_record",
        "does": "Makes the missing staff record (with a staff number) for each active account, or links the one "
                "record already typed in under Staff with exactly the same name. Never invents pay; never touches "
                "archived accounts; two records with the same name are left for an owner. Running it again "
                "changes nothing.",
        "touches": "Staff list",
    },
}

# Things the brief asks for that this server cannot do by itself. Listed so
# the screen says so, instead of showing a button that does nothing.
NOT_AVAILABLE = [
    ("Restart the server", "Needs the hosting provider's API key (Render). On the restaurant PC: scripts\\update.ps1."),
    ("Roll back a deployment", "Needs the hosting provider's API and a deployed copy; not set up yet."),
    ("Re-check pending Lenco payments", "Each one is re-checked from the till or Payments with Check; Lenco's own notice also triggers a check."),
    ("Retry failed emails", "Not offered on purpose: codes expire in minutes, so a person asks for a new one instead. Use Email, Send a test to check the settings."),
    ("Restore a backup", "Never from this screen. A backup is restored into a separate, empty database with "
                         "python -m app.restore_backup (it refuses the live one), checked, and only then "
                         "switched over. See documentation/DISASTER-RECOVERY.md."),
    ("Restart or redeploy the server, roll back the screens", "This server holds no Render or Vercel key (on purpose). "
                         "Done in the Render and Vercel dashboards; see documentation/DISASTER-RECOVERY.md."),
]


@router.get("/it/repairs")
def repairs(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    out = []
    for key, r in REPAIRS.items():
        pending = len(_integrity(db, r["check"])) if r["check"] else None
        out.append({"key": key, **{k: v for k, v in r.items() if k != "check"}, "check": r["check"],
                    "pending": pending, "needs_password": r["risk"] in ("high", "critical")})
    history = db.scalars(select(RepairRun).order_by(RepairRun.started_at.desc()).limit(30)).all()
    return {
        "repairs": out,
        "not_available": [{"label": a, "why": b} for a, b in NOT_AVAILABLE],
        "history": [{"id": h.id, "operation": h.operation, "label": REPAIRS.get(h.operation, {}).get("label", h.operation),
                     "risk": h.risk, "status": h.status, "affected": h.affected, "reason": h.reason,
                     "result": h.result, "verification": h.verification, "by": h.started_by,
                     "at": h.started_at.isoformat(),
                     "finished_at": h.finished_at.isoformat() if h.finished_at else None} for h in history],
    }


@router.post("/it/repairs/{key}/preview")
def preview(key: str, body: RepairIn | None = None, db: Session = Depends(get_db), _: User = Depends(can_repair)) -> dict:
    """A dry run: what the repair would touch, without touching it."""
    r = REPAIRS.get(key)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such repair.")
    if key == "revoke_account_sessions":
        target = _account_for_revoke(db, (body.email if body else "") or "")
        rows = db.scalars(select(UserSession).where(UserSession.user_id == target.id, UserSession.ended_at.is_(None))).all()
        return {"affected": len(rows), "items": [{"ref": f"{s.device}, {s.browser}", "detail": f"since {s.started_at.astimezone(LUSAKA):%d %b %H:%M}"} for s in rows]}
    items = _integrity(db, r["check"], limit=500)
    return {"affected": len(items), "items": items[:50]}


def _account_for_revoke(db: Session, email: str) -> User:
    target = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No account with that email.")
    if target.role_id == "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Owner accounts are signed out by the other owner, not from IT.")
    return target


@router.post("/it/repairs/{key}/run")
def run_repair(key: str, body: RepairIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(can_repair)) -> dict:
    r = REPAIRS.get(key)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such repair.")
    if r["risk"] in ("high", "critical") and not (body.password and verify_password(body.password, user.password_hash)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Type your password to confirm a high-risk repair.")
    if r["risk"] in ("high", "critical"):
        check_fresh(db, request, "it_repair")      # confirm it's you (1.49.0)
    if r["risk"] in ("high", "critical"):
        # A recovery point first (1.46.0): no high-risk work without a backup
        # taken in the last 24 hours.
        from app.api.v1.backups import recent_backup
        if not recent_backup(db, 24):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "Take a backup first (IT, Backups): high-risk repairs need one from the last 24 hours.")
    # Preconditions are checked before anything is recorded as started.
    if key == "revoke_account_sessions":
        _account_for_revoke(db, body.email or "")
    # One at a time: a second press while the first is running does nothing.
    running = db.scalar(select(RepairRun).where(RepairRun.operation == key, RepairRun.status == "running",
                                                RepairRun.started_at > now() - timedelta(minutes=10)))
    if running:
        raise HTTPException(status.HTTP_409_CONFLICT, "This repair is already running. Wait for it to finish.")
    run = RepairRun(operation=key, risk=r["risk"], reason=body.reason.strip(), status="running",
                    started_by=user.name, started_at=now())
    db.add(run)
    db.commit()

    done, notes = 0, []
    try:
        if key == "post_missing_sale_journals":
            from app.services.posting import post_sale
            for item in _integrity(db, "sales_without_journal", limit=500):
                order = db.get(Order, item["id"])
                # Dated on the day of the sale, so each month's books stay right.
                day = (order.paid_at or order.created_at).astimezone(LUSAKA).date() if order else None
                if order and post_sale(db, order, when=day) is not None:
                    done += 1
            db.flush()
        elif key == "reopen_orders_owing":
            for item in _integrity(db, "paid_but_short", limit=500):
                order = db.scalar(select(Order).where(Order.number == item["ref"]))
                if order and order.outstanding_ngwee > 0:
                    order.status = "open"
                    done += 1
        elif key == "create_missing_kitchen_tickets":
            from app.api.v1.kitchen import send_to_kitchen
            for item in _integrity(db, "paid_without_kitchen", limit=500):
                order = db.get(Order, item["id"])
                if order and send_to_kitchen(db, order) > 0:
                    done += 1
        elif key == "end_sessions_of_inactive_accounts":
            for item in _integrity(db, "inactive_with_sessions", limit=500):
                s = db.get(UserSession, item["id"])
                s.ended_at, s.end_reason, s.ended_by = now(), "suspended", user.name
                done += 1
        elif key == "close_expired_sessions":
            for item in _integrity(db, "expired_sessions_open", limit=5000):
                s = db.get(UserSession, item["id"])
                s.ended_at, s.end_reason, s.ended_by = s.expires_at, "", "expiry"
                done += 1
        elif key == "revoke_account_sessions":
            target = _account_for_revoke(db, body.email or "")
            done = end_sessions(db, target, "revoked", user.name)
            notes.append(f"{target.name}: {done} device(s)")
            notify(db, [target], "security", "You were signed out of all devices",
                   f"By IT ({user.name}): {body.reason.strip()}", "/profile/security", "warn", optional=False)
            notify_owners(db, "access_changed", f"IT signed {target.name} out everywhere",
                          f"{user.name}: {body.reason.strip()}", f"/team/{target.id}")
        elif key == "repair_staff_records":
            from app.services import staffrecord
            result = staffrecord.repair(db)
            c = result["counts"]
            done = c["created"] + c["linked existing"] + c.get("reactivated", 0)
            notes.append(f"{c['created']} made, {c['linked existing']} linked, {c['left']} left for an owner")
            notes.extend(result["flagged"][:5])
        db.commit()
        run.status = "succeeded"
        run.result = f"{done} record(s) handled." + (" " + "; ".join(notes) if notes else "")
    except HTTPException as exc:
        db.rollback()
        run = db.get(RepairRun, run.id)
        run.status, run.result = "failed", str(exc.detail)
    except Exception as exc:
        db.rollback()
        run = db.get(RepairRun, run.id)
        run.status, run.result = "failed", clean(f"{type(exc).__name__}: {exc}")

    # Checked afterwards, by running the same check again, not assumed.
    if r["check"] and run.status == "succeeded":
        left = len(_integrity(db, r["check"], limit=500))
        run.verification = "Checked again: none left." if not left else f"Checked again: {left} still found."
        if left:
            run.status = "partial"
    elif run.status == "succeeded":
        run.verification = "Nothing further to check."
    run.affected, run.finished_at = done, now()
    record(db, user.name, "it", "Repair run", f"{r['label']}: {run.status}. {run.result} {run.verification}".strip(),
           run.id)
    db.commit()
    return {"id": run.id, "status": run.status, "result": run.result, "verification": run.verification,
            "affected": run.affected}


# ---- emergency controls --------------------------------------------------------------

class ControlIn(BaseModel):
    enabled: bool
    reason: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.get("/it/controls")
def controls(db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    return all_controls(db)


@router.post("/it/controls/{key}")
def set_control(key: str, body: ControlIn, db: Session = Depends(get_db), user: User = Depends(can_control)) -> list[dict]:
    """High risk: changes what everyone at the restaurant can do. Needs the password again."""
    if key not in CONTROLS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such control.")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password is not right.")
    row = db.get(FeatureControl, key)
    before = CONTROLS[key][0] if row is None else row.enabled
    if row is None:
        row = FeatureControl(key=key, enabled=body.enabled)
        db.add(row)
    row.enabled, row.reason, row.changed_by, row.changed_at = body.enabled, body.reason.strip(), user.name, now()
    label = CONTROLS[key][1]
    state = "on" if body.enabled else "off"
    record(db, user.name, "it", "Emergency control changed", f"{label}: {state}. {body.reason.strip()}", key,
           before={"enabled": before}, after={"enabled": body.enabled})
    if before != body.enabled:
        notify_owners(db, "security_changed", f"{label} switched {state}", f"By {user.name}: {body.reason.strip()}",
                      "/it/controls", level="warn", exclude=user.id)
    db.commit()
    forget_controls()
    return all_controls(db)


# ---- incidents ------------------------------------------------------------------------

class IncidentIn(BaseModel):
    title: str = Field(min_length=4, max_length=140)
    service: str = Field(default="", max_length=40)
    severity: str = Field(default="medium")
    impact: str = Field(default="", max_length=300)


class IncidentPatch(BaseModel):
    status: str | None = None
    severity: str | None = None
    assigned_to: str | None = Field(default=None, max_length=80)
    root_cause: str | None = Field(default=None, max_length=4000)
    resolution: str | None = Field(default=None, max_length=4000)
    prevention: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=2000)


def _notes(db: Session, kind: str, case_id: str) -> list[dict]:
    return [{"at": n.at.isoformat(), "by": n.by, "note": n.note} for n in db.scalars(
        select(CaseNote).where(CaseNote.case_kind == kind, CaseNote.case_id == case_id).order_by(CaseNote.at)).all()]


def _incident_out(db: Session, i: Incident, notes: bool = False) -> dict:
    out = {"id": i.id, "number": i.number, "title": i.title, "service": i.service, "severity": i.severity,
           "status": i.status, "impact": i.impact, "detected_at": i.detected_at.isoformat(),
           "reported_by": i.reported_by, "assigned_to": i.assigned_to, "root_cause": i.root_cause,
           "resolution": i.resolution, "prevention": i.prevention,
           "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
           "tickets": db.scalar(select(func.count(Ticket.id)).where(Ticket.incident_id == i.id)) or 0}
    if notes:
        out["notes"] = _notes(db, "incident", i.id)
    return out


@router.get("/it/incidents")
def incidents(open_only: bool = False, db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    stmt = select(Incident).order_by(Incident.detected_at.desc()).limit(200)
    if open_only:
        stmt = stmt.where(Incident.status.notin_(("resolved", "closed")))
    return [_incident_out(db, i) for i in db.scalars(stmt).all()]


@router.post("/it/incidents", status_code=status.HTTP_201_CREATED)
def open_incident(body: IncidentIn, db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    if body.severity not in SEVERITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown severity.")
    i = Incident(number=numbered(db, "INC", width=4), title=body.title.strip(), service=body.service.strip(),
                 severity=body.severity, impact=body.impact.strip(), detected_at=now(), reported_by=user.name,
                 assigned_to=user.name if user.role_id == "it" else "")
    db.add(i)
    db.flush()
    record(db, user.name, "it", "Incident opened", f"{i.number} {i.title} ({i.severity})", i.id)
    if i.severity in ("high", "critical"):
        notify_owners(db, "security_changed", f"{i.severity.title()} incident: {i.title}", i.impact,
                      f"/it/incidents/{i.id}", level="warn", exclude=user.id)
    db.commit()
    return _incident_out(db, i, notes=True)


@router.get("/it/incidents/{incident_id}")
def incident(incident_id: str, db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    i = db.get(Incident, incident_id)
    if not i:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such incident.")
    return _incident_out(db, i, notes=True)


@router.patch("/it/incidents/{incident_id}")
def update_incident(incident_id: str, body: IncidentPatch, db: Session = Depends(get_db),
                    user: User = Depends(can_view)) -> dict:
    i = db.get(Incident, incident_id)
    if not i:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such incident.")
    if body.status and body.status not in INCIDENT_STATES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown status.")
    if body.severity and body.severity not in SEVERITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown severity.")
    if body.status in ("resolved", "closed") and not ((body.resolution or i.resolution).strip()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Write what fixed it before resolving.")
    changes = []
    for field in ("status", "severity", "assigned_to", "root_cause", "resolution", "prevention"):
        value = getattr(body, field)
        if value is not None and value != getattr(i, field):
            changes.append(field.replace("_", " "))
            setattr(i, field, value.strip() if isinstance(value, str) else value)
    if body.status in ("resolved", "closed") and not i.resolved_at:
        i.resolved_at = now()
    if body.note and body.note.strip():
        db.add(CaseNote(case_kind="incident", case_id=i.id, at=now(), by=user.name, note=body.note.strip()))
        changes.append("note")
    if changes:
        record(db, user.name, "it", "Incident updated", f"{i.number}: {', '.join(changes)}" +
               (f" now {i.status}" if body.status else ""), i.id)
    db.commit()
    return _incident_out(db, i, notes=True)


# ---- support tickets ------------------------------------------------------------------

class TicketIn(BaseModel):
    module: str = Field(default="", max_length=40)
    description: str = Field(min_length=5, max_length=4000)
    page: str = Field(default="", max_length=160)
    app_version: str = Field(default="", max_length=40)
    error_reference: str = Field(default="", max_length=40)
    priority: str = "normal"


class TicketPatch(BaseModel):
    status: str | None = None
    priority: str | None = None
    assigned_to: str | None = Field(default=None, max_length=80)
    resolution: str | None = Field(default=None, max_length=4000)
    incident_id: str | None = None
    note: str | None = Field(default=None, max_length=2000)


def _ticket_out(db: Session, t: Ticket, notes: bool = False) -> dict:
    out = {"id": t.id, "number": t.number, "reporter": t.reporter, "module": t.module, "description": t.description,
           "page": t.page, "device": t.device, "app_version": t.app_version, "error_reference": t.error_reference,
           "priority": t.priority, "status": t.status, "assigned_to": t.assigned_to, "resolution": t.resolution,
           "incident_id": t.incident_id, "created_at": t.created_at.isoformat(), "updated_at": t.updated_at.isoformat()}
    if notes:
        out["notes"] = _notes(db, "ticket", t.id)
    out["screenshots"] = [d.id for d in _shots(db, t.id)]
    return out


# ---- screenshots on a problem report ----
# A picture of the problem, from the person who reported it. Re-drawn from
# its pixels before it is stored, so only a real image is kept and anything
# hidden in the file (location, camera details, a disguised script) is
# dropped. Seen only by the person who reported it and by IT.
SHOT_LIMIT = 3
SHOT_BYTES = 6 * 1024 * 1024


def _shots(db: Session, ticket_id: str):
    from app.models.files import Document
    return db.scalars(select(Document).where(Document.attached_to == "ticket", Document.attached_id == ticket_id)
                      .order_by(Document.created_at)).all()


def _ticket_for(db: Session, ticket_id: str, user: User) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if not t or (t.reporter_id != user.id and "it.view" not in user.permission_codes):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such problem report.")
    return t


@router.post("/tickets/{ticket_id}/screenshots", status_code=status.HTTP_201_CREATED)
def add_screenshot(ticket_id: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                         user: User = Depends(can_report)) -> dict:
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    from app.api.v1.settings_api import UPLOADS
    from app.models.files import Document
    t = _ticket_for(db, ticket_id, user)
    if t.reporter_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the person who reported the problem adds pictures to it.")
    if len(_shots(db, t.id)) >= SHOT_LIMIT:
        raise HTTPException(status.HTTP_409_CONFLICT, f"A report can have up to {SHOT_LIMIT} pictures.")
    # A plain def, not async: FastAPI runs it on a worker thread, so the
    # database and disk work here never holds up the event loop.
    content = file.file.read(SHOT_BYTES + 1)
    if not content:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That file is empty.")
    if len(content) > SHOT_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Pictures can be up to 6 MB.")
    try:
        image = Image.open(BytesIO(content))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That is not a picture. Use a PNG or JPEG screenshot.")
    if image.width * image.height > 40_000_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That picture is too large.")
    image.thumbnail((2400, 2400))
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    # The id is given here, not left to the database: the file is named after
    # it before the row is saved. Left to the default, it was still None at
    # this point, so every picture was written to ticket/None.jpg and each
    # new one replaced the last, on every report (fixed in 1.35.0).
    doc = Document(id=new_id(), name=f"{t.number} screenshot", kind="photo", attached_to="ticket",
                   attached_id=t.id, media_type="image/jpeg", size_bytes=0, created_by=user.name, path="")
    out = BytesIO()
    image.save(out, "JPEG", quality=85)
    content = out.getvalue()
    doc.path, doc.size_bytes = f"ticket/{doc.id}.jpg", len(content)
    from app.services import filestore
    try:
        filestore.save(doc, content, "image/jpeg")
    except Exception:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Screenshot storage is temporarily unavailable. Try again.")
    db.add(doc)
    t.updated_at = now()
    record(db, user.name, "it", "Screenshot added to a problem report", t.number, t.id)
    db.commit()
    return _ticket_out(db, t, notes=True)


@router.get("/tickets/{ticket_id}/screenshots/{doc_id}")
def screenshot(ticket_id: str, doc_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    from app.api.v1.settings_api import UPLOADS
    t = _ticket_for(db, ticket_id, user)
    doc = next((d for d in _shots(db, t.id) if d.id == doc_id), None)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such picture.")
    from app.services import filestore
    try:
        content = filestore.load(doc, UPLOADS)
    except Exception:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Screenshot storage is temporarily unavailable.")
    if content is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That picture is no longer available.")
    return Response(content, media_type="image/jpeg", headers={"Cache-Control": "private, no-store",
                                                               "X-Content-Type-Options": "nosniff"})


@router.post("/tickets", status_code=status.HTTP_201_CREATED)
def report_problem(body: TicketIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(can_report)) -> dict:
    """Anyone can report a problem. The device is taken from the browser, not typed."""
    if body.priority not in PRIORITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown priority.")
    device, browser = describe_device(request.headers.get("user-agent", ""))
    moment = now()
    t = Ticket(number=numbered(db, "TKT", width=4), reporter_id=user.id, reporter=user.name,
               module=body.module.strip(), description=body.description.strip(), page=body.page.strip(),
               device=f"{device}, {browser}", app_version=body.app_version.strip() or APP_VERSION,
               error_reference=body.error_reference.strip(), priority=body.priority, created_at=moment,
               updated_at=moment)
    db.add(t)
    db.flush()
    record(db, user.name, "it", "Problem reported", f"{t.number}: {t.description[:80]}", t.id)
    it_people = db.scalars(select(User).where(User.role_id == "it", User.is_active.is_(True))).all()
    notify(db, list(it_people), "ticket", f"New problem report {t.number}", f"{user.name}: {t.description[:120]}",
           f"/it/tickets/{t.id}", "warn" if t.priority in ("high", "urgent") else "info", optional=False)
    db.commit()
    return _ticket_out(db, t)


@router.get("/tickets/mine")
def my_tickets(db: Session = Depends(get_db), user: User = Depends(can_report)) -> list[dict]:
    rows = db.scalars(select(Ticket).where(Ticket.reporter_id == user.id).order_by(Ticket.created_at.desc()).limit(50)).all()
    return [_ticket_out(db, t, notes=True) for t in rows]


@router.get("/it/tickets")
def tickets(open_only: bool = False, db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    stmt = select(Ticket).order_by(Ticket.created_at.desc()).limit(300)
    if open_only:
        stmt = stmt.where(Ticket.status.notin_(("resolved", "closed")))
    return [_ticket_out(db, t) for t in db.scalars(stmt).all()]


@router.get("/it/tickets/{ticket_id}")
def ticket(ticket_id: str, db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    t = db.get(Ticket, ticket_id)
    if not t:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such ticket.")
    return _ticket_out(db, t, notes=True)


@router.patch("/it/tickets/{ticket_id}")
def update_ticket(ticket_id: str, body: TicketPatch, db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    t = db.get(Ticket, ticket_id)
    if not t:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such ticket.")
    if body.status and body.status not in TICKET_STATES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown status.")
    if body.priority and body.priority not in PRIORITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown priority.")
    if body.incident_id and not db.get(Incident, body.incident_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such incident.")
    if body.status in ("resolved", "closed") and not ((body.resolution or t.resolution).strip()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Write what was done before resolving.")
    changes = []
    for field in ("status", "priority", "assigned_to", "resolution", "incident_id"):
        value = getattr(body, field)
        if value is not None and value != getattr(t, field):
            changes.append(field.replace("_", " "))
            setattr(t, field, value.strip() if isinstance(value, str) else value)
    if body.note and body.note.strip():
        db.add(CaseNote(case_kind="ticket", case_id=t.id, at=now(), by=user.name, note=body.note.strip()))
        changes.append("note")
    if changes:
        t.updated_at = now()
        record(db, user.name, "it", "Ticket updated", f"{t.number}: {', '.join(changes)}", t.id)
        reporter = db.get(User, t.reporter_id)
        if reporter and reporter.id != user.id and (body.status or body.note):
            notify(db, [reporter], "ticket", f"Your problem report {t.number}: {t.status}",
                   (body.note or body.resolution or "")[:200], "/profile/support", optional=False)
    db.commit()
    return _ticket_out(db, t, notes=True)


# ---- errors and security events ---------------------------------------------------------

@router.get("/it/errors")
def errors(show: str = Query(default="new"), db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    stmt = select(ErrorRecord).order_by(ErrorRecord.last_seen.desc()).limit(200)
    if show in ("new", "resolved"):
        stmt = stmt.where(ErrorRecord.status == show)
    return [{"id": e.id, "reference": e.reference, "kind": e.kind, "module": e.module, "path": e.path,
             "method": e.method, "message": e.message, "where": e.where, "count": e.count,
             "first_seen": e.first_seen.isoformat(), "last_seen": e.last_seen.isoformat(), "status": e.status,
             "version": e.version} for e in db.scalars(stmt).all()]


@router.post("/it/errors/{error_id}/resolve")
def resolve_error(error_id: str, db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    e = db.get(ErrorRecord, error_id)
    if not e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such error.")
    e.status = "resolved"
    record(db, user.name, "it", "Error marked resolved", f"{e.kind} at {e.path}", e.id)
    db.commit()
    return {"ok": True}


# Plain names for the sign-in events added in 1.40.0 (others read fine as they are).
EVENT_NAMES = {
    "pin_failed": "Wrong staff PIN", "pin_locked": "Staff PIN locked", "pin_blocked": "Staff PIN switched off",
    "pin_reset": "Staff PIN reset", "till_paused": "Till paused after wrong PINs",
    "till_proof_failed": "Till could not prove itself", "unapproved_device": "PIN tried on an unapproved device",
    "till_settings": "Till sign-in settings changed", "passkey_added": "Passkey added",
    "passkey_removed": "Passkey removed", "passkey_used": "Signed in with a passkey",
    "passkey_failed": "Passkey refused", "access_code_issued": "Access code given",
    "access_code_wrong": "Wrong access code", "help_requested": "Sign-in help asked for",
    "policy_changed": "Sign-in rules changed",
}


@router.get("/it/security")
def security_events(show: str = Query(default="open"), db: Session = Depends(get_db),
                    _: User = Depends(can_view)) -> list[dict]:
    stmt = select(SecurityEvent).order_by(SecurityEvent.at.desc()).limit(300)
    if show in ("open", "reviewed"):
        stmt = stmt.where(SecurityEvent.status == show)
    return [{"id": s.id, "at": s.at.isoformat(), "kind": s.kind, "name": EVENT_NAMES.get(s.kind, ""),
             "severity": s.severity, "detail": s.detail,
             "account": s.account, "ip": s.ip, "path": s.path, "status": s.status, "note": s.note,
             "reviewed_by": s.reviewed_by} for s in db.scalars(stmt).all()]


class ReviewIn(BaseModel):
    note: str = Field(min_length=3, max_length=300)


@router.post("/it/security/{event_id}/review")
def review_event(event_id: str, body: ReviewIn, db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    s = db.get(SecurityEvent, event_id)
    if not s:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such event.")
    s.status, s.note, s.reviewed_by = "reviewed", body.note.strip(), user.name
    record(db, user.name, "it", "Security event reviewed", f"{s.kind}: {body.note.strip()}", s.id)
    db.commit()
    return {"ok": True}


# ---- technical audit and resources --------------------------------------------------------

@router.get("/it/audit")
def technical_audit(db: Session = Depends(get_db), _: User = Depends(can_view)) -> list[dict]:
    """What IT and security-related actions happened. IT cannot change or remove these rows."""
    rows = db.scalars(select(AuditLog).where(AuditLog.area.in_(("it", "security", "settings")))
                      .order_by(AuditLog.at.desc()).limit(300)).all()
    return [{"at": a.at.isoformat(), "actor": a.actor, "area": a.area, "action": a.action, "detail": a.detail,
             "reference": a.reference} for a in rows]


@router.get("/it/resources")
def resources(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    size = db.scalar(text("SELECT pg_database_size(current_database())"))
    tables = db.execute(text(
        "SELECT relname, n_live_tup FROM pg_stat_user_tables ORDER BY n_live_tup DESC LIMIT 12")).all()
    connections = db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"))
    from app.api.v1.settings_api import UPLOADS
    uploads = sum(p.stat().st_size for p in Path(UPLOADS).rglob("*") if p.is_file()) if Path(UPLOADS).exists() else 0
    try:
        import resource
        rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        rss_mb = None
    return {
        "database_mb": round((size or 0) / 1e6, 1), "connections": connections,
        "largest_tables": [{"table": t, "rows": n} for t, n in tables],
        "uploads_mb": round(uploads / 1e6, 1), "server_memory_mb": rss_mb,
        "python": sys.version.split()[0], "platform": platform.platform(terse=True),
        "uptime_minutes": round((time.time() - STARTED) / 60), "version": APP_VERSION,
        "hosting_costs": "Not connected to a hosting account. See documentation\\HOSTING-COSTS.md for the estimate.",
    }



@router.get("/it/performance")
def performance(minutes: int = Query(60, ge=5, le=1440), db: Session = Depends(get_db),
                _: User = Depends(can_view)) -> dict:
    """Response times from the server's own memory (no extra load), one timed
    database round trip, and how long email took to hand to the provider."""
    from app.models.access import EmailMessage
    from app.services import perf
    out = perf.summary(minutes)
    started = time.perf_counter()
    db.execute(text("SELECT 1"))
    out["database_ms"] = round((time.perf_counter() - started) * 1000, 1)
    out["database_connections"] = db.scalar(text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"))
    since = datetime.now(timezone.utc) - timedelta(days=1)
    mails = db.scalars(select(EmailMessage.ms).where(EmailMessage.at >= since, EmailMessage.ms > 0)).all()
    out["email_provider_avg_ms"] = round(sum(mails) / len(mails)) if mails else None
    out["email_sent_24h"] = len(mails)
    try:
        import resource
        out["server_memory_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        out["server_memory_mb"] = None
    out["plan_note"] = ("On Render's free plan the server sleeps after 15 minutes without requests and needs up to a "
                        "minute to wake, and it has a tenth of a CPU, so password checks take about 1.5 s. A paid "
                        "plan (Starter) removes both.")
    # Where the last start-up's time went (1.48.0): loading the code, then
    # each start-up step. Measured by this process; nothing estimated.
    from app.core import readiness
    t = readiness.timings()
    loaded = getattr(readiness, "APP_LOADED", None)
    out["startup"] = {
        "process_started": datetime.fromtimestamp(readiness.PROCESS_STARTED, timezone.utc),
        "code_load_s": round(loaded - readiness.PROCESS_STARTED, 1) if loaded else None,
        "startup_work_s": t.get("total_s"),
        "steps": [{"step": n, "seconds": d} for n, d in (t.get("steps") or [])],
        "ready_at": datetime.fromtimestamp(t["ready_at"], timezone.utc) if t.get("ready_at") else None,
    }
    from app.services import jobs
    out["jobs"] = jobs.summary(db)
    return out


# ---- background jobs (1.48.0) ------------------------------------------------------

@router.get("/it/jobs")
def job_list(status_: str = Query("", alias="status"), kind: str = "", limit: int = Query(50, ge=1, le=200),
             db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    """Queued, running, failed and finished background jobs, newest first.
    The payload (which can hold a customer's address) is never shown here."""
    from app.models.jobs import BackgroundJob
    from app.services import jobs
    stmt = select(BackgroundJob)
    if status_:
        stmt = stmt.where(BackgroundJob.status == status_)
    if kind:
        stmt = stmt.where(BackgroundJob.kind == kind)
    rows = db.scalars(stmt.order_by(BackgroundJob.created_at.desc()).limit(limit)).all()
    return {"summary": jobs.summary(db), "jobs": [jobs.describe(j) for j in rows]}


@router.post("/it/jobs/{job_id}/retry")
def job_retry(job_id: str, db: Session = Depends(get_db), user: User = Depends(can_repair)) -> dict:
    """Runs a failed or waiting job again now. It does the same thing it was
    asked to do (send that receipt); it never changes a sale or a payment."""
    from app.models.jobs import BackgroundJob
    from app.services import jobs
    job = db.get(BackgroundJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    try:
        jobs.retry_now(db, job, user.name)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    record(db, user.name, "it", "Background job retried", f"{job.kind} {job.ref}", job.id)
    db.commit()
    return jobs.describe(job)


@router.post("/it/jobs/{job_id}/cancel")
def job_cancel(job_id: str, db: Session = Depends(get_db), user: User = Depends(can_repair)) -> dict:
    """Stops a job that has not run yet. A job already running finishes."""
    from app.models.jobs import BackgroundJob
    from app.services import jobs
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    if job.status not in ("queued", "retrying"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a job that is still waiting can be cancelled.")
    job.status, job.finished_at = "cancelled", datetime.now(timezone.utc)
    job.last_error = f"cancelled by {user.name}"[:300]
    record(db, user.name, "it", "Background job cancelled", f"{job.kind} {job.ref}", job.id)
    db.commit()
    return jobs.describe(job)


@router.get("/it/receipts")
def receipt_diagnostics(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    """Customer receipts for IT: links made, emails queued, sent, failed,
    and why (failure categories, never addresses)."""
    from app.models.jobs import BackgroundJob
    from app.models.sales import ReceiptShare
    from app.services import email as mail
    since = datetime.now(timezone.utc) - timedelta(days=7)
    by_status = dict(db.execute(select(BackgroundJob.status, func.count()).where(
        BackgroundJob.kind == "receipt_email", BackgroundJob.created_at >= since).group_by(BackgroundJob.status)).all())
    reasons = dict(db.execute(select(BackgroundJob.last_error, func.count()).where(
        BackgroundJob.kind == "receipt_email", BackgroundJob.status == "failed",
        BackgroundJob.created_at >= since).group_by(BackgroundJob.last_error)).all())
    links = dict(db.execute(select(ReceiptShare.channel, func.count()).where(
        ReceiptShare.created_at >= since).group_by(ReceiptShare.channel)).all())
    return {"days": 7, "emails": by_status, "failure_reasons": reasons, "links": links,
            "email": mail.status(), "worker_running": __import__("app.services.jobs", fromlist=["x"]).worker_running()}


# ---- management sign-in (1.49.0) -----------------------------------------------------

@router.get("/it/auth")
def auth_diagnostics(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    """How management accounts sign in, as counts over the last 7 days: no
    names, addresses, secrets or device identifiers. Cashier and kitchen
    sign-ins are not part of this."""
    from app.models.access import TrustedDevice
    from app.models.staffauth import PasskeyCredential
    from app.services.accounts import PRIVILEGED, management_trust_days
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=7)
    mgmt = select(User.id).where(User.role_id.in_(PRIVILEGED))
    methods = dict(db.execute(select(UserSession.method, func.count()).where(
        UserSession.user_id.in_(mgmt), UserSession.started_at >= since).group_by(UserSession.method)).all())
    remembered = db.scalar(select(func.count()).select_from(UserSession).where(
        UserSession.user_id.in_(mgmt), UserSession.started_at >= since, UserSession.strong_at.is_(None))) or 0
    kinds = ("failed_sign_in", "sign_in_locked", "network_locked", "passkey_failed", "passkey_added",
             "passkey_removed", "passkey_used")
    events = dict(db.execute(select(SecurityEvent.kind, func.count()).where(
        SecurityEvent.at >= since, SecurityEvent.kind.in_(kinds)).group_by(SecurityEvent.kind)).all())
    days = management_trust_days(db)
    trusted = db.scalars(select(TrustedDevice).where(TrustedDevice.user_id.in_(mgmt))).all()
    active = expired = revoked = 0
    for t in trusted:
        if t.revoked_at:
            revoked += 1
            continue
        created = t.created_at if t.created_at.tzinfo else t.created_at.replace(tzinfo=timezone.utc)
        ends = t.expires_at if t.expires_at.tzinfo else t.expires_at.replace(tzinfo=timezone.utc)
        if ends > now and created + timedelta(days=days) > now and days > 0:
            active += 1
        else:
            expired += 1
    passkeys = db.scalar(select(func.count()).select_from(PasskeyCredential).where(
        PasskeyCredential.user_id.in_(mgmt), PasskeyCredential.revoked_at.is_(None))) or 0
    people_with = db.scalar(select(func.count(func.distinct(PasskeyCredential.user_id))).where(
        PasskeyCredential.user_id.in_(mgmt), PasskeyCredential.revoked_at.is_(None))) or 0
    people = db.scalar(select(func.count()).select_from(User).where(
        User.role_id.in_(PRIVILEGED), User.is_active.is_(True), User.archived_at.is_(None))) or 0
    audit = dict(db.execute(select(AuditLog.action, func.count()).where(
        AuditLog.at >= since, AuditLog.area == "security",
        AuditLog.action.in_(("Screen locked", "Screen unlocked", "Identity confirmed"))).group_by(AuditLog.action)).all())
    locked_now = db.scalar(select(func.count()).select_from(UserSession).where(
        UserSession.user_id.in_(mgmt), UserSession.ended_at.is_(None), UserSession.locked_at.is_not(None))) or 0
    return {"days": 7, "sign_ins_by_method": methods, "sign_ins_on_remembered_device": remembered,
            "events": events, "trusted_devices": {"active": active, "expired": expired, "revoked": revoked,
                                                   "limit_days": days},
            "passkeys": {"active": passkeys, "accounts_with": people_with, "management_accounts": people},
            "screen_locks": audit.get("Screen locked", 0), "unlocks": audit.get("Screen unlocked", 0),
            "identity_confirmations": audit.get("Identity confirmed", 0), "locked_now": locked_now}


# ---- email ----------------------------------------------------------------------------

@router.get("/it/email")
def email_overview(db: Session = Depends(get_db), _: User = Depends(can_view)) -> dict:
    """Delivery records without bodies: no code or link is ever shown here.
    "accepted" means Brevo took the message; only Brevo's own events make it
    "delivered"."""
    from app.services import email as mail
    from app.models.access import EmailMessage
    rows = db.scalars(select(EmailMessage).order_by(EmailMessage.at.desc()).limit(100)).all()
    since = datetime.now(timezone.utc) - timedelta(days=7)
    week = [m for m in rows if m.at >= since]

    def failures(*purposes: str) -> int:
        return sum(1 for m in week if m.purpose in purposes and m.delivery in
                   ("failed", "bounced", "blocked", "spam", "invalid", "skipped"))
    return {"status": mail.status(),
            "summary": {
                "sent_7d": sum(1 for m in week if m.status == "sent"),
                "delivered_7d": sum(1 for m in week if m.delivery == "delivered"),
                "awaiting_7d": sum(1 for m in week if m.delivery in ("accepted", "deferred", "queued")),
                "failed_7d": sum(1 for m in week if m.delivery in ("failed", "bounced", "blocked", "spam",
                                                                    "invalid", "skipped")),
                "reset_failures": failures("reset"), "code_failures": failures("sign_in"),
                "verify_failures": failures("verify"), "change_failures": failures("change_old", "change_new"),
            },
            "messages": [{"id": m.id, "at": m.at.isoformat(), "to": mail.mask(m.to), "purpose": m.purpose,
                          "subject": m.subject if m.purpose in ("alert", "test", "reset", "notice")
                          else m.purpose.replace("_", " "),
                          "status": m.status, "delivery": m.delivery or ("accepted" if m.status == "sent" else m.status),
                          "failure": m.failure, "error": m.error, "ms": m.ms, "attempts": m.attempts,
                          "message_id": (m.message_id[:12] + "…") if m.message_id else "",
                          "correlation_id": m.correlation_id, "redirected": m.redirected,
                          "checked_at": m.checked_at.isoformat() if m.checked_at else None} for m in rows]}


@router.post("/it/email/provider-check")
def email_provider_check(db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    """Is the key accepted and the sender set up? Sends nothing."""
    from app.services import email as mail
    result = mail.provider_check()
    record(db, user.name, "it", "Email provider check", result["detail"][:200])
    db.commit()
    return result


@router.post("/it/email/check-delivery")
def email_check_delivery(db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    """Asks Brevo for the outcome of recent messages still waiting for one."""
    from app.services import email as mail
    from app.models.access import EmailMessage
    since = datetime.now(timezone.utc) - timedelta(days=3)
    waiting = db.scalars(select(EmailMessage).where(
        EmailMessage.at >= since, EmailMessage.message_id != "",
        EmailMessage.delivery.in_(("accepted", "deferred", "queued", ""))).order_by(
        EmailMessage.at.desc()).limit(20)).all()
    changed = 0
    for m in waiting:
        before = m.delivery
        mail.check_delivery(db, m)
        changed += int(m.delivery != before)
    db.commit()
    return {"checked": len(waiting), "changed": changed}


_test_sends: dict[str, list[float]] = {}


@router.post("/it/email/test")
def email_test(db: Session = Depends(get_db), user: User = Depends(can_view)) -> dict:
    """A test message to the IT person's own confirmed address, nobody else's.
    It carries no code, link or account detail. At most 3 in 10 minutes."""
    import time as _time
    from app.services import email as mail
    if not user.email_verified_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Confirm your own email address first (Profile, Security).")
    recent = [t for t in _test_sends.get(user.id, []) if _time.monotonic() - t < 600]
    if len(recent) >= mail.TEST_EMAILS_PER_10_MIN:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Three test emails in ten minutes is the limit. "
                                                                 "Wait a few minutes.")
    _test_sends[user.id] = recent + [_time.monotonic()]
    try:
        mail.send(db, user.email, "Green Buffet test email", f"Sent from the IT workspace by {user.name}. "
                  "If you can read this, email from the system works. This message contains no code or link.",
                  "test")
        result = {"ok": True, "detail": f"Brevo accepted a test email to {mail.mask(user.email)}. "
                  "Use Check delivery in a minute to see whether it was delivered."}
    except mail.EmailNotSent as exc:
        result = {"ok": False, "detail": str(exc)}
    record(db, user.name, "it", "Test email", result["detail"])
    db.commit()
    return result


# The proxy headers worth seeing when checking how the server learns a
# visitor's address. Only this request's own headers are shown, to IT.
_ADDRESS_HEADERS = ("cf-connecting-ip", "true-client-ip", "x-forwarded-for", "x-real-ip", "cf-ipcountry",
                    "cf-ipcity", "x-vercel-ip-country", "x-vercel-ip-city", "x-forwarded-proto")


@router.get("/it/connection")
def my_connection(request: Request, _: User = Depends(can_view)) -> dict:
    """How the server sees the person asking: their address as recorded for
    sign-ins and limits, where it thinks that is, and the proxy headers that
    came with this request. For setting CLIENT_IP_HEADER correctly."""
    from app.core.net import approximate_location, client_ip
    return {
        "recorded_address": client_ip(request),
        "connection_address": request.client.host if request.client else "",
        "client_ip_header": settings.CLIENT_IP_HEADER,
        "approximate_location": approximate_location(request),
        "headers": {h: request.headers.get(h) for h in _ADDRESS_HEADERS if request.headers.get(h)},
    }
