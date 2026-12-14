"""Start-up for the hosted copy, in one process (1.41.0).

    python -m app.boot          (what staging-start.sh runs)

Why: Render's free plan puts the server to sleep after 15 quiet minutes and
starts it again on the next request. The old start-up ran eight separate
Python commands one after another before the server listened; on a tenth of
a CPU each paid 10-20 seconds just to load, so the server took about two
minutes to answer after waking (measured 9 Dec: 22:47:48 to 22:49:49 UTC),
and every phone that tried in that time was told the server could not be
reached.

Now the server starts listening straight away and the same work runs once,
in this process, alongside it. Until it has finished, the API answers
"The server is starting" (core/readiness.py), which the app shows as such.
If the database update fails, the server stays in that state and says so,
rather than serving with a database it does not match.

At the end it writes a short sign-in report to the log: how many owners
there are and whether each can sign in (address masked, nothing secret),
so the owners' access can be checked without opening the database.
"""
from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout

from app.core import readiness

log = logging.getLogger("greenbuffet")


def _quiet(fn, *args):
    """Runs an old script's main() and sends what it prints to the log."""
    out = io.StringIO()
    with redirect_stdout(out):
        result = fn(*args)
    for line in out.getvalue().splitlines():
        if line.strip():
            log.info(line.rstrip())
    return result


def _test_sign_in_off() -> None:
    from app.core.database import SessionLocal
    from app.models.access import Setting
    from app.test_sign_in import _set
    with SessionLocal() as db:
        row = db.get(Setting, "signin.fill_passwords")
        if row is not None and str(row.value).strip().lower() == "true":
            _set(db, "false")
            db.commit()
            log.warning("Test sign-in was on; switched off.")


def _seed_menu() -> None:
    from app import seed_menu
    replace = not seed_menu._marked()
    result = seed_menu.load_menu(replace=replace)
    if result is not None:
        seed_menu._mark()
        log.info("The printed menu is loaded.")


def sign_in_report() -> None:
    """Who can sign in, for the log. No password, PIN, code or full address."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func, select

    from app.core.database import SessionLocal
    from app.models.access import LoginAttempt, User
    from app.models.staffauth import PasskeyCredential
    from app.services.email import mask
    from app.services.staffcreds import sign_in_key

    with SessionLocal() as db:
        owners = db.scalars(select(User).where(User.role_id == "owner").order_by(User.created_at)).all()
        since = datetime.now(timezone.utc) - timedelta(minutes=15)
        log.warning("Sign-in report: %d owner account(s), %d active.", len(owners),
                    sum(1 for o in owners if o.is_active))
        off = [o for o in owners if not o.is_active]
        if off:
            log.warning("  %d switched-off owner account(s) not listed.", len(off))
        for o in [o for o in owners if o.is_active][:10]:
            failures = db.scalar(select(func.count(LoginAttempt.id)).where(
                LoginAttempt.email == sign_in_key(o), LoginAttempt.succeeded.is_(False),
                LoginAttempt.at >= since)) or 0
            keys = db.scalar(select(func.count(PasskeyCredential.id)).where(
                PasskeyCredential.user_id == o.id, PasskeyCredential.revoked_at.is_(None))) or 0
            log.warning(
                "  owner %s (%s): %s; email %s; %s; last sign-in %s; made by %s; passkeys %d%s",
                o.name, mask(o.email), "active" if o.is_active else "SWITCHED OFF",
                "confirmed" if o.email_verified_at else "NOT confirmed",
                "must choose a new password at next sign-in" if o.must_change_password else "own password set",
                o.last_login_at.strftime("%Y-%m-%d %H:%M UTC") if o.last_login_at else "never",
                o.created_by or "?", keys, f"; {failures} wrong tries in the last 15 min (locked at 5)" if failures else "")
        by_role = db.execute(select(User.role_id, func.count(User.id)).where(User.is_active.is_(True))
                             .group_by(User.role_id)).all()
        no_email = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True), User.email.is_(None))) or 0
        log.warning("Sign-in report: active accounts by role %s; %d without email.",
                    ", ".join(f"{r} {n}" for r, n in sorted(by_role)), no_email)


def _archive_sample_accounts() -> None:
    """Archive only accounts with explicit demo provenance and a known sample
    identity. Keep owners, real staff, and all linked financial/audit history."""
    from datetime import datetime, timezone
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.models.access import User
    from app.services.accounts import end_sessions
    from app.services.audit import record
    sample_emails = {
        "manager@greenbuffet.zm", "accountant@greenbuffet.zm",
        "cashier@greenbuffet.zm", "bupe@greenbuffet.zm",
        "kitchen@greenbuffet.zm", "ruth@greenbuffet.zm",
        "it@greenbuffet.zm", "analyst@greenbuffet.zm",
    }
    with SessionLocal() as db:
        rows = db.scalars(select(User).where(
            User.created_by == "demo", User.role_id != "owner",
            User.email.in_(sample_emails), User.archived_at.is_(None))).all()
        count = 0
        for u in rows:
            if u.name.strip().lower() in ("maria mwanza", "elizabeth banda"):
                continue
            u.is_active = False
            u.archived_at = datetime.now(timezone.utc)
            u.token_version = (u.token_version or 0) + 1
            end_sessions(db, u, "Sample account archived", "System")
            record(db, "System", "security", "Sample account archived", u.name, u.id)
            count += 1
        db.commit()
        log.info("Sample account cleanup: %d explicitly identified demo accounts archived.", count)


def run_tasks() -> None:
    started = time.monotonic()
    timings: list[tuple[str, float]] = []
    from app import (bootstrap_owner, demo_public, migrate, recover_owner, retire_authenticator,
                     rotate_shared_password)
    try:
        t = time.monotonic()
        _quiet(migrate.main)
        timings.append(("database update", time.monotonic() - t))
    except Exception as exc:
        log.exception("Start-up stopped: the database could not be brought up to date.")
        readiness.failed(f"database update failed: {type(exc).__name__}")
        return
    # The one-time production data cleanup: only when DATA_CLEANUP asks for
    # it, before any other step, while the API still answers "starting".
    try:
        from app import data_cleanup
        data_cleanup.main()
    except Exception:
        log.exception("Data cleanup could not run (nothing was changed).")
    from app.core.config import settings
    live = settings.SYSTEM_LIVE or settings.ENVIRONMENT == "production"
    steps = [
        ("owner recovery", recover_owner.main),
        ("test sign-in off", _test_sign_in_off),
        ("shared test password", rotate_shared_password.main),
        ("authenticator app", retire_authenticator.main),
        ("first owner", bootstrap_owner.main),
        ("menu", _seed_menu),
    ]
    if live:
        steps.append(("archive sample accounts", _archive_sample_accounts))
    if not live and settings.ENVIRONMENT in ("demo", "staging"):
        steps.append(("demo accounts", demo_public.main))
    # Last, after sample accounts are archived: every active account has its
    # staff record, so nobody is told they are "not on the staff list".
    from app.services import staffrecord
    steps.append(("staff records", staffrecord.main))
    from app.api.v1 import backups as backup_api
    steps.append(("backup reminder", backup_api.overdue_notice))
    for name, fn in steps:
        t = time.monotonic()
        try:
            _quiet(fn)
        except Exception:
            log.exception("Start-up step failed (the server carries on): %s", name)
        timings.append((name, time.monotonic() - t))
    readiness.ready()
    total = time.monotonic() - started
    # Where the wait went, for IT (Performance & availability) and the log.
    readiness.record_timings(total, timings)
    log.warning("Ready: start-up work took %.1f s (%s).", total,
                ", ".join(f"{n} {d:.1f}s" for n, d in timings if d >= 0.05) or "every step under 0.1 s")
    try:
        sign_in_report()
    except Exception:
        log.exception("Sign-in report could not be written.")
    # The made-up trade on staging, topped up a minute later in its own
    # process so it never slows the first requests.
    if not live and settings.ENVIRONMENT == "staging":
        time.sleep(60)
        subprocess.Popen([sys.executable, "-m", "app.demo_data"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    readiness.starting()
    threading.Thread(target=run_tasks, name="start-up", daemon=True).start()
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "10000")), workers=1,
                proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
