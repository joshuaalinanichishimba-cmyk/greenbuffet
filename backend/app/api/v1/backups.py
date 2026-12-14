"""Backups and recovery for the IT Operations Centre (1.46.0).

Layers, as they really are on this system (checked 12 Dec 2026):

1. Render's own recovery for the paid database: continuous point-in-time
   recovery (3 days on a Hobby workspace, 7 on Pro) and on-demand exports kept
   7 days, both in Render's dashboard and the same region as the database.
   This server cannot see or start them (no Render API key is held here), so
   the screen describes them and says "check in Render", never "ok".
2. Backups made here: the whole database, encrypted with the owner's
   passphrase, sent to the owner's device. Nothing is kept on the server.
3. Uploaded files: kept in the database since 1.46.0, so they are in layer 2.
4. Source code: GitHub (not a data backup).

Taking or checking a backup is for owners: a backup holds pay, customers and
every record, and IT has no access to those. IT sees the status and history.
Restoring is never done from here: tools/restore (app.restore_backup) loads a
backup into a separate empty database and checks it; it refuses the live one.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Request, APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import engine, get_db
from app.core.permissions import current_user
from app.core.security import verify_password
from app.models.access import Setting, User
from app.models.ops import BackupRecord
from app.services import backup as B
from app.services.accounts import notify_owners
from app.services.audit import record
from app.services.numbering import next_in_series
from app.services.ops import APP_VERSION

router = APIRouter(prefix="/it/backups", tags=["it"])
LUSAKA = timezone(timedelta(hours=2))
OVERDUE_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _viewer(user: User = Depends(current_user)) -> User:
    if user.role_id != "owner" and "it.view" not in set(user.permission_codes):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners and IT can see backups.")
    return user


def _owner(user: User = Depends(current_user)) -> User:
    if user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only an owner can take or check a backup: it holds every record, pay included.")
    return user


def _out(b: BackupRecord) -> dict:
    return {"id": b.id, "reference": b.reference, "kind": b.kind, "status": b.status, "by": b.started_by,
            "started_at": b.started_at.isoformat(), "finished_at": b.finished_at.isoformat() if b.finished_at else None,
            "app_version": b.app_version, "schema_head": b.schema_head, "size_bytes": b.size_bytes,
            "sha256": b.sha256, "tables": b.tables, "rows": b.rows, "destination": b.destination, "note": b.note,
            "failure": b.failure, "verified_at": b.verified_at.isoformat() if b.verified_at else None,
            "verified_by": b.verified_by,
            "restore_tested_at": b.restore_tested_at.isoformat() if b.restore_tested_at else None}


def summary(db: Session) -> dict:
    rows = db.scalars(select(BackupRecord).order_by(BackupRecord.started_at.desc()).limit(60)).all()
    good = [b for b in rows if b.status in ("created", "verified", "restore_tested")]
    last = good[0] if good else None
    verified = next((b for b in good if b.status in ("verified", "restore_tested")), None)
    age_days = (_now() - last.finished_at).total_seconds() / 86400 if last and last.finished_at else None
    if last is None:
        state, words = "action_required", "No backup has been taken from this system yet."
    elif age_days is not None and age_days > OVERDUE_DAYS:
        state, words = "backup_overdue", f"The last backup is {age_days:.0f} days old."
    elif last.status == "created":
        state, words = "verification_required", "The last backup has not been checked yet. Check it with the file you kept."
    else:
        state, words = "operational", "The last backup was checked and is readable."
    failed = sum(1 for b in rows if b.status == "failed")
    return {
        "state": state, "words": words,
        "last": _out(last) if last else None,
        "last_attempt": _out(rows[0]) if rows else None,
        "last_verified": _out(verified) if verified else None,
        "last_restore_test": None,
        "failed_recent": failed,
        "history": [_out(b) for b in rows],
        "schedule": {"automatic": False,
                     "why": "No scheduler runs on the current free web service when nobody is using it, and backups "
                            "need somewhere to go other than this server. Take one from here at least weekly, and "
                            "before any big change. Render's own point-in-time recovery runs continuously."},
        "layers": [
            {"name": "Render point-in-time recovery", "state": "unknown",
             "detail": "Included with the paid database: Render can restore it to any moment in the last 3 days "
                       "(Hobby workspace; 7 on Pro). Restoring makes a new database, which Render bills. This server "
                       "holds no Render key, so it cannot check or start it: look under the database's Recovery page."},
            {"name": "Render on-demand export", "state": "unknown",
             "detail": "\"Create export\" on the database's Recovery page; kept 7 days by Render. Download it to keep longer."},
            {"name": "Encrypted backup from this system", "state": state,
             "detail": "The whole database, encrypted with your passphrase, saved on your own device. Not kept on the server."},
            {"name": "Uploaded files", "state": "operational" if last else "action_required",
             "detail": "Kept inside the database since 1.46.0, so every backup includes them. Files uploaded before "
                       "that were on the server's temporary disk, which is cleared at each deploy."},
            {"name": "Source code", "state": "operational",
             "detail": "GitHub, branch analytics. Not a data backup."},
        ],
        "coverage": ["Every table in the database: accounts, staff, clocking, pay, sales, payments, stock, books, "
                     "customers, approvals, food safety, settings and the audit log",
                     "Uploaded files and profile photos kept in the database",
                     "Not covered: sales still waiting on a till that has not reached the server, and the hosting "
                     "settings and secrets (kept in Render and Vercel; never put in a backup file)"],
        "objectives": {
            "rpo": "With Render's point-in-time recovery: minutes, within its 3-day window. From the backups taken "
                   "here only: everything since the last one (at least weekly means up to 7 days).",
            "rto": "Not measured on the live system yet. Restoring the 716,000-row test database took about "
                   "15 seconds plus setting up a database; a real recovery also needs a new database and the "
                   "server pointed at it, likely 1-3 hours with the guide.",
        },
        "risks": [r for r in [
            None if last else "No backup has been taken from this system.",
            "No automatic schedule (see above).",
            "Restore testing of a live backup has not been done: it needs a separate database.",
            "Backup files live only where the owner saves them: keep two copies in different places.",
        ] if r],
    }


@router.get("")
def overview(db: Session = Depends(get_db), user: User = Depends(_viewer)) -> dict:
    out = summary(db)
    out["may_take"] = user.role_id == "owner"
    return out


@router.post("")
def take_backup(background: BackgroundTasks, password: str = Form(..., max_length=200),
                passphrase: str = Form(..., max_length=200), passphrase_again: str = Form(..., max_length=200),
                note: str = Form("", max_length=300), kind: str = Form("manual", pattern=r"^(manual|before_maintenance)$"),
                request: Request = None, db: Session = Depends(get_db), user: User = Depends(_owner)):
    """Makes the backup and sends it straight to the owner's device."""
    from app.core.permissions import check_fresh
    check_fresh(db, request, "backups")      # confirm it's you (1.49.0)
    if not verify_password(password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Type your own password to confirm.")
    if passphrase != passphrase_again:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The two passphrases are different.")
    problem = B.passphrase_problem(passphrase)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problem)
    if db.scalar(select(BackupRecord.id).where(BackupRecord.status == "running",
                                               BackupRecord.started_at > _now() - timedelta(minutes=15))):
        raise HTTPException(status.HTTP_409_CONFLICT, "A backup is already being made. Wait for it to finish.")
    from app.migrate import HEAD
    today = datetime.now(LUSAKA)
    ref = f"GB-BKP-{today:%Y%m%d}-{next_in_series(db, f'BKP{today:%Y%m%d}'):04d}"
    rec = BackupRecord(reference=ref, kind=kind, status="running", started_by=user.name, started_at=_now(),
                       app_version=APP_VERSION, schema_head=HEAD, note=note.strip())
    db.add(rec)
    db.commit()
    try:
        path, manifest, sha = B.create(engine, passphrase, APP_VERSION, HEAD)
    except Exception as exc:
        rec.status, rec.finished_at = "failed", _now()
        rec.failure = (str(exc) if isinstance(exc, B.BackupError) else f"{type(exc).__name__}")[:300]
        record(db, user.name, "it", "Backup failed", f"{ref}: {rec.failure}", rec.id)
        notify_owners(db, "backup", f"Backup {ref} failed", rec.failure, "/it?tab=backups", level="warn")
        db.commit()
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"The backup failed: {rec.failure}")
    rec.status, rec.finished_at = "created", _now()
    rec.size_bytes, rec.sha256 = path.stat().st_size, sha
    rec.tables, rec.rows = len(manifest["tables"]), sum(t["rows"] for t in manifest["tables"].values())
    rec.destination = f"Downloaded to {user.name}'s device"
    record(db, user.name, "it", "Backup taken",
           f"{ref}: {rec.tables} tables, {rec.rows} rows, {rec.size_bytes} bytes, sha256 {sha[:16]}…", rec.id)
    db.commit()

    def _clean() -> None:
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            pass
    background.add_task(_clean)
    return FileResponse(path, media_type="application/octet-stream", filename=f"{ref}.gbbak",
                        headers={"X-Backup-Reference": ref, "X-Backup-Sha256": sha,
                                 "Cache-Control": "no-store", "Access-Control-Expose-Headers": "X-Backup-Reference, X-Backup-Sha256"})


@router.post("/{backup_id}/verify")
def verify_backup(backup_id: str, file: UploadFile = File(...), passphrase: str = Form(..., max_length=200),
                  db: Session = Depends(get_db), user: User = Depends(_owner)) -> dict:
    """The owner sends the file they kept: it must be the same file (checksum)
    and open with the passphrase, with every table matching its manifest."""
    rec = db.get(BackupRecord, backup_id)
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such backup.")
    work = Path(tempfile.mkdtemp(prefix="gb-check-"))
    path = work / "check.gbbak"
    try:
        with open(path, "wb") as out:
            for block in iter(lambda: file.file.read(1024 * 1024), b""):
                out.write(block)
        sha = B.file_sha256(path)
        if sha != rec.sha256:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"This is not the file of {rec.reference}: its checksum is different.")
        try:
            report = B.verify(path, passphrase)
        except B.BackupError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    finally:
        path.unlink(missing_ok=True)
        work.rmdir()
    if not report["ok"]:
        rec.failure = "; ".join(report["problems"])[:300]
        record(db, user.name, "it", "Backup check failed", f"{rec.reference}: {rec.failure}", rec.id)
        notify_owners(db, "backup", f"Backup {rec.reference} failed its check", rec.failure, "/it?tab=backups", level="warn")
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"The backup failed its check: {rec.failure}")
    if rec.status == "created":
        rec.status = "verified"
    rec.verified_at, rec.verified_by = _now(), user.name
    record(db, user.name, "it", "Backup checked", f"{rec.reference}: {report['tables']} tables, {report['rows']} rows match",
           rec.id)
    db.commit()
    return {"ok": True, "tables": report["tables"], "rows": report["rows"], "backup": _out(rec)}


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=300)


@router.patch("/{backup_id}")
def describe(backup_id: str, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(_owner)) -> dict:
    rec = db.get(BackupRecord, backup_id)
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such backup.")
    rec.note = body.note.strip()
    record(db, user.name, "it", "Backup description changed", rec.reference, rec.id)
    db.commit()
    return _out(rec)


def recent_backup(db: Session, hours: int = 24) -> BackupRecord | None:
    """A backup taken (and finished) in the last `hours`, for high-risk work."""
    return db.scalar(select(BackupRecord).where(BackupRecord.status.in_(("created", "verified", "restore_tested")),
                                                BackupRecord.finished_at > _now() - timedelta(hours=hours))
                     .order_by(BackupRecord.finished_at.desc()))


def overdue_notice() -> None:
    """At start-up: tell the owners, at most once a day, when backups are overdue."""
    import logging
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        s = summary(db)
        if s["state"] not in ("backup_overdue", "action_required"):
            return
        today = datetime.now(LUSAKA).date().isoformat()
        row = db.get(Setting, "backup.overdue_told")
        if row and row.value == today:
            return
        notify_owners(db, "backup", "Backup needed", s["words"] + " Take one under IT, Backups.", "/it?tab=backups",
                      level="warn")
        if row:
            row.value = today
        else:
            db.add(Setting(key="backup.overdue_told", value=today))
        db.commit()
        logging.getLogger("greenbuffet").warning("Backups: %s", s["words"])


def as_json(report: dict) -> str:
    return json.dumps(report, default=str)[:20000]
