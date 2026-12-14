"""The background job queue, kept in PostgreSQL (1.48.0).

Why: a customer's emailed receipt (and similar work) must not keep the
cashier waiting, and must not be lost if the server restarts, is deployed,
or is put to sleep by the free hosting plan. A job is a row written in the
same transaction as the sale or request it belongs to; nothing is done
until that transaction commits.

How it runs:
- A worker thread in the server process wakes when a job is added (after
  the commit) and otherwise every few seconds.
- It claims one due job at a time with ``FOR UPDATE SKIP LOCKED`` and a
  lease, so two workers (or two processes) never run the same job, and a
  job whose worker died (the server stopped half-way) is taken again once
  its lease runs out.
- A handler raises ``Retry`` for a passing problem (network, provider busy):
  the job waits longer each time (30 s, 2 min, 8 min, ...) up to its
  ``max_attempts``. ``Permanent`` (an address that cannot receive mail, a
  sale that no longer qualifies) stops at once. Anything unexpected counts
  as a retry, so a bug never loops forever.
- While the hosted server is asleep nothing runs; queued jobs wait in the
  database and run when it wakes. Nothing here pretends otherwise.

What is never stored: passwords, codes, tokens, card or payment details.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.jobs import BackgroundJob

log = logging.getLogger("greenbuffet.jobs")

LEASE = timedelta(minutes=3)
POLL_SECONDS = 5
OPEN = ("queued", "processing", "retrying")
# Plain words for screens; the stored status stays short.
LABELS = {"queued": "Queued", "processing": "Processing", "retrying": "Retrying", "done": "Done",
          "failed": "Failed", "cancelled": "Cancelled"}


class Retry(Exception):
    """A passing problem: try again later. The message is a short category
    for IT (no addresses, no provider bodies)."""


class Permanent(Exception):
    """Will never work as it stands: stop."""


HANDLERS: dict[str, Callable[[Session, BackgroundJob, dict], str | None]] = {}


def handler(kind: str):
    def register(fn):
        HANDLERS[kind] = fn
        return fn
    return register


def now() -> datetime:
    return datetime.now(timezone.utc)


def enqueue(db: Session, kind: str, payload: dict, *, ref: str = "", priority: int = 50,
            key: str | None = None, max_attempts: int = 5, requested_by: str = "") -> BackgroundJob:
    """Adds a job to the caller's transaction. With ``key``, an existing job
    with the same key is returned instead of a second one."""
    if key:
        found = db.scalar(select(BackgroundJob).where(BackgroundJob.idempotency_key == key))
        if found:
            return found
    job = BackgroundJob(kind=kind, ref=ref[:64], priority=priority, payload=json.dumps(payload),
                        idempotency_key=key, max_attempts=max_attempts, requested_by=requested_by[:80],
                        status="queued", run_after=now())
    db.add(job)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:     # the same key was added at the same moment elsewhere
        found = db.scalar(select(BackgroundJob).where(BackgroundJob.idempotency_key == key))
        if found:
            return found
        raise
    _wake_after_commit(db)
    return job


def _wake_after_commit(db: Session) -> None:
    from sqlalchemy import event
    if not db.info.get("gb_jobs_hooked"):
        db.info["gb_jobs_hooked"] = True
        event.listen(db, "after_commit", lambda _s: wake())


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(30 * (4 ** max(attempts - 1, 0)), 3600))


def claim(db: Session) -> BackgroundJob | None:
    """Takes the next due job, or None. Commits the claim."""
    moment = now()
    job = db.scalar(
        select(BackgroundJob)
        .where(or_(
            (BackgroundJob.status.in_(("queued", "retrying"))) & (BackgroundJob.run_after <= moment),
            (BackgroundJob.status == "processing") & (BackgroundJob.lease_until < moment),
        ))
        .order_by(BackgroundJob.priority, BackgroundJob.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        db.rollback()
        return None
    if job.status == "processing":
        log.warning("Job %s (%s) was interrupted; taking it again.", job.id, job.kind)
    job.status = "processing"
    job.attempts += 1
    job.lease_until = moment + LEASE
    job.started_at = job.started_at or moment
    db.commit()
    return job


def run_one(db: Session) -> BackgroundJob | None:
    """Claims and runs one due job. Returns it, or None if nothing was due."""
    job = claim(db)
    if job is None:
        return None
    fn = HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise Permanent("unknown_kind")
        result = fn(db, job, json.loads(job.payload or "{}"))
        job.status, job.finished_at, job.lease_until, job.last_error = "done", now(), None, ""
        if result:
            job.result_ref = str(result)[:64]
        db.commit()
    except Permanent as exc:
        db.rollback()
        _finish(db, job.id, "failed", str(exc) or "permanent")
    except Exception as exc:
        db.rollback()
        reason = str(exc) if isinstance(exc, Retry) else f"error:{type(exc).__name__}"
        if not isinstance(exc, Retry):
            log.exception("Job %s (%s) raised", job.id, job.kind)
        fresh = db.get(BackgroundJob, job.id)
        if fresh is None:
            return job
        if fresh.attempts >= fresh.max_attempts:
            _finish(db, job.id, "failed", reason)
        else:
            fresh.status, fresh.lease_until = "retrying", None
            fresh.run_after = now() + _backoff(fresh.attempts)
            fresh.last_error = reason[:300]
            db.commit()
    return db.get(BackgroundJob, job.id)


def _finish(db: Session, job_id: str, status: str, reason: str) -> None:
    fresh = db.get(BackgroundJob, job_id)
    if fresh is None:
        return
    fresh.status, fresh.finished_at, fresh.lease_until = status, now(), None
    fresh.last_error = reason[:300]
    db.commit()


def run_due(db: Session, limit: int = 50) -> int:
    """Runs due jobs one after another (the worker, and tests)."""
    done = 0
    while done < limit and run_one(db) is not None:
        done += 1
    return done


def retry_now(db: Session, job: BackgroundJob, who: str) -> None:
    """IT or a manager asks for a failed or waiting job to run again now."""
    if job.status not in ("failed", "retrying", "queued"):
        raise ValueError("Only a failed or waiting job can be retried.")
    job.status, job.run_after, job.lease_until, job.finished_at = "queued", now(), None, None
    if job.attempts >= job.max_attempts:
        job.max_attempts = job.attempts + 1
    job.last_error = (f"retried by {who}; " + job.last_error)[:300]
    _wake_after_commit(db)


def summary(db: Session) -> dict:
    """Counts for IT: what is waiting, failing and how old the oldest is."""
    rows = db.execute(select(BackgroundJob.status, func.count()).group_by(BackgroundJob.status)).all()
    counts = {s: n for s, n in rows}
    oldest = db.scalar(select(func.min(BackgroundJob.created_at)).where(BackgroundJob.status.in_(("queued", "retrying"))))
    interrupted = db.scalar(select(func.count()).select_from(BackgroundJob).where(
        BackgroundJob.status == "processing", BackgroundJob.lease_until < now())) or 0
    day_ago = now() - timedelta(days=1)
    failed_day = db.scalar(select(func.count()).select_from(BackgroundJob).where(
        BackgroundJob.status == "failed", BackgroundJob.finished_at >= day_ago)) or 0
    return {"counts": counts, "oldest_waiting_seconds": round((now() - oldest).total_seconds()) if oldest else None,
            "interrupted": interrupted, "failed_last_day": failed_day, "worker_running": worker_running()}


def describe(job: BackgroundJob) -> dict:
    waited = ((job.started_at or now()) - job.created_at).total_seconds() if job.created_at else None
    took = ((job.finished_at - job.started_at).total_seconds()
            if job.finished_at and job.started_at else None)
    return {"id": job.id, "kind": job.kind, "ref": job.ref, "priority": job.priority, "status": job.status,
            "status_label": LABELS.get(job.status, job.status), "attempts": job.attempts,
            "max_attempts": job.max_attempts, "created_at": job.created_at, "run_after": job.run_after,
            "finished_at": job.finished_at, "last_error": job.last_error, "requested_by": job.requested_by,
            "waited_seconds": round(waited) if waited is not None else None,
            "took_seconds": round(took, 1) if took is not None else None}


# ---- the worker thread -------------------------------------------------------

_wake = threading.Event()
_thread: threading.Thread | None = None
_stop = threading.Event()
_last_loop: float | None = None


def wake() -> None:
    _wake.set()


def worker_running() -> bool:
    return bool(_thread and _thread.is_alive())


def _loop() -> None:
    global _last_loop
    from app.core.database import SessionLocal
    from app.core import readiness
    while not _stop.is_set():
        _last_loop = time.time()
        if readiness.is_ready():
            try:
                with SessionLocal() as db:
                    run_due(db, limit=20)
            except Exception:
                log.exception("Job worker pass failed; trying again shortly.")
        _wake.wait(POLL_SECONDS)
        _wake.clear()


def start_worker() -> None:
    """One worker per server process; does nothing if already running."""
    global _thread
    if worker_running():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="job-worker", daemon=True)
    _thread.start()


def stop_worker() -> None:
    _stop.set()
    _wake.set()


def handlers_loaded() -> None:
    """Imports the modules that register handlers."""
    from app.services import receipts  # noqa: F401
