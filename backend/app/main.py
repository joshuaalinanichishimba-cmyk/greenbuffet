"""The Green Buffet management system: FastAPI application entry point.

Run from the backend/ folder:
    uvicorn app.main:app --reload
"""
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy.exc import OperationalError
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("greenbuffet")


class _HideSecretsInUrls(logging.Filter):
    """The access log writes every address requested. A password reset link
    sent before 1.28.2 carried its token in the address (?token=...), and a
    token in a log file is a key lying on the counter. This blanks any token,
    code or password value before the line is written. Links sent now keep
    the token after a # and never reach the server at all."""

    PATTERN = re.compile(r"((?:token|code|password|secret)=)[^&\s\"]+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(self.PATTERN.sub(r"\1[hidden]", a) if isinstance(a, str) else a
                                for a in record.args)
        if isinstance(record.msg, str):
            record.msg = self.PATTERN.sub(r"\1[hidden]", record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(_HideSecretsInUrls())

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    from app.core.database import limit_statement_time
    limit_statement_time(settings.DB_STATEMENT_TIMEOUT_MS)
    # Background jobs (receipt emails, 1.48.0): one worker per server
    # process; it waits until start-up has finished, then works through
    # whatever is due, including anything left from before a restart.
    from app.services import jobs
    jobs.handlers_loaded()
    if settings.ENVIRONMENT != "test" or settings.GB_JOB_WORKER:
        jobs.start_worker()
    async for _ in _start_checks(_app):
        yield
    jobs.stop_worker()


async def _start_checks(_app: FastAPI):
    """Start-up check for staging and production. The switch that fills test
    passwords on the sign-in screen belongs to development and the demo. The
    sign-in code already ignores it here, but a database copied from a demo
    with the switch still on is a sign that test data reached a real
    deployment, so the server refuses to start until someone turns it off.
    If the database is not answering yet, the server starts and the normal
    sign-in rules still apply; the check runs again at the next start."""
    if settings.two_step_paused:
        log.warning("TWO_STEP_PAUSED is on: the password alone signs in, for every account. "
                    "Remove it once emailed codes are delivered.")
    if settings.secure_deployment:
        from app.core import database
        from app.models.access import Setting
        try:
            with database.SessionLocal() as db:
                row = db.get(Setting, "signin.fill_passwords")
        except OperationalError:
            log.warning("Start-up check skipped: the database is not answering yet.")
            row = None
        if row is not None and str(row.value).strip().lower() == "true":
            raise RuntimeError("The setting signin.fill_passwords is on in this database. It is for development "
                               "and the demo only. Turn it off (set it to false) before starting "
                               f"{settings.ENVIRONMENT}.")
    yield


app = FastAPI(
    lifespan=_lifespan,
    title="The Green Buffet management system",
    version="1.0.0",
    description="Ordering, kitchen, inventory, accounting, HR and payroll for The Green Buffet.",
    # The interactive API documentation is a development convenience. In
    # service it is one more thing to attack, and nobody at the restaurant
    # needs it.
    docs_url="/docs" if settings.ENVIRONMENT == "development" else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.ENVIRONMENT == "development" else None,
)

# Answers larger than about a kilobyte are compressed for browsers that ask
# (every one does): menus, reports and lists reach a phone on a weak signal
# several times faster. Small answers are left as they are.
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=True,
    allow_methods=["*"],
    # The browser cannot read the filename on a download unless it is exposed.
    expose_headers=["Content-Disposition"],
    allow_headers=["*"],
)


@app.exception_handler(OperationalError)
async def database_down(request: Request, exc: OperationalError) -> JSONResponse:
    """The database is not answering: say so, instead of a vague error."""
    if "statement timeout" in str(exc):
        # The database is fine; this one request asked for too much at once.
        log.warning("Statement time limit reached on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "That took too long and was stopped so the tills stay quick. "
                               "Try a shorter period, or ask IT if it keeps happening."},
        )
    log.error("Database not reachable on %s %s: %s", request.method, request.url.path,
              str(exc).splitlines()[0] if str(exc) else exc)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "The system cannot reach its database. On the server computer, "
                           "run scripts\\status.ps1 to see why."},
    )


def _record_error(exc: Exception, path: str, method: str, ref: str) -> None:
    try:
        from app.core.database import SessionLocal
        from app.services.ops import record_error
        with SessionLocal() as db:
            record_error(db, exc, path, method, ref)
            db.commit()
    except Exception:
        log.exception("Could not write the error to the error log")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    """Never leak a stack trace to the browser; log it instead."""
    # A short reference ties a screenshot of the message to its full entry in
    # logs\\server.log, so nobody has to guess which of the day's errors it was.
    ref = getattr(request.state, "request_id", "") or uuid.uuid4().hex[:12]
    log.exception("Unhandled error [ref %s] on %s %s", ref, request.method, request.url.path)
    # Also into the IT workspace's error log, grouped with earlier repeats.
    # On a worker thread: when the error is a full connection pool, waiting
    # for a connection here on the event loop would stall every request.
    await _off_the_loop(_record_error, exc, request.url.path, request.method, ref)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": f"Something went wrong (reference {ref}, {type(exc).__name__}). "
                           "The details are in logs\\server.log on the server computer."},
    )


# On the online demo anyone can sign in as anyone, so the few things that
# would lock other visitors out, or leave the demo broken for the next one,
# are switched off there. Everything else works, sales included.
DEMO_BLOCKED = (
    ("POST", "/api/v1/auth/change-password"), ("POST", "/api/v1/auth/two-step/"),
    ("POST", "/api/v1/admin/users"), ("PATCH", "/api/v1/admin/users/"), ("PUT", "/api/v1/admin/roles/"),
    ("POST", "/api/v1/team/"), ("DELETE", "/api/v1/profile/"), ("DELETE", "/api/v1/settings/backups"),
    ("PUT", "/api/v1/settings"), ("POST", "/api/v1/settings/backups"), ("POST", "/api/v1/profile/me/photo"),
)


# Paths that keep working in read-only mode and while orders are stopped:
# signing in and out, the heartbeat, notices, problem reports and the IT
# workspace itself, so the people fixing a fault can still work.
ALWAYS_OPEN = ("/api/v1/auth/", "/api/v1/presence/", "/api/v1/notifications", "/api/v1/it/",
               "/api/v1/tickets", "/api/v1/profile/me")


def _client_ip(request) -> str:
    from app.core.net import client_ip
    return client_ip(request)


async def _off_the_loop(fn, *args):
    """Runs a blocking function (a database call) on a worker thread.

    Middleware and exception handlers here are async: they run on the
    server's single event loop, which every request shares. A database call
    made directly on it blocks all of them until it returns. In the load test
    of 3 Dec 2026 a burst of 50 people signing in at once filled the
    connection pool; this middleware then waited on the loop for a free
    connection, and the requests holding connections could not finish
    because finishing needs the loop. The server stopped answering
    altogether, health check included, and did not recover by itself.
    On a worker thread the wait blocks only the request that is waiting."""
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(fn, *args)


def _note_rate_limited(count: int, seconds: int, ip: str, path: str) -> None:
    try:
        from app.core.database import SessionLocal
        from app.services.ops import security_event
        with SessionLocal() as db:
            security_event(db, "rate_limited", "medium", f"Over {count} requests in {seconds}s", ip=ip, path=path)
            db.commit()
    except Exception:
        pass


@app.middleware("http")
async def controls_and_limits(request, call_next):
    """Rate limits and the emergency controls, before any route runs."""
    from fastapi.responses import JSONResponse
    from app.services.ops import LIMITS, limiter, shared_allow

    path, method = request.url.path, request.method
    for prefix, only, count, seconds in LIMITS:
        if path.startswith(prefix) and (only is None or only == method):
            # Per address, plus the signed-in token when there is one, so a
            # whole restaurant behind one mobile router is not one bucket.
            who = _client_ip(request) + "|" + (request.headers.get("authorization", "")
                                               or request.cookies.get("gb_session", ""))[-16:]
            # The shared count and the security event talk to the database.
            # They run on a worker thread: a database call made here, on the
            # server's one event loop, would stall every other request while
            # it waited, and under a burst that wait never ended (see
            # _off_the_loop).
            allowed = (await _off_the_loop(shared_allow, f"{prefix}|{who}", count, seconds)
                       if prefix.startswith("/api/v1/auth/")
                       else limiter.allow(f"{prefix}|{who}", count, seconds))
            if not allowed:
                await _off_the_loop(_note_rate_limited, count, seconds, _client_ip(request), path)
                return JSONResponse(status_code=429, content={
                    "detail": "Too many requests in a short time. Wait a minute and try again."})
            break

    if method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/v1/") and not path.startswith(ALWAYS_OPEN):
        from app.services.ops import current_controls
        try:
            read_only, taking = await _off_the_loop(current_controls)
        except Exception:
            read_only, taking = False, True
        if read_only or (not taking and path == "/api/v1/sales/orders" and method == "POST"):
            role = ""
            from app.core.security import decode_token
            header = request.headers.get("authorization", "")
            claims = decode_token(header[7:]) if header.lower().startswith("bearer ") else None
            role = (claims or {}).get("role", "")
            if read_only and role not in ("owner", "it"):
                return JSONResponse(status_code=503, content={
                    "detail": "The system is in read-only mode while a problem is fixed. You can look, "
                              "but nothing can be changed yet. Ask the owner or IT how long it will be."})
            if not taking and path == "/api/v1/sales/orders":
                return JSONResponse(status_code=503, content={
                    "detail": "New orders are stopped for now. The kitchen is finishing the orders it has."})
    return await call_next(request)


@app.middleware("http")
async def still_starting(request, call_next):
    """While the hosted copy finishes starting (app/boot.py), answer at once
    and plainly instead of leaving the phone waiting until it gives up. The
    health check answers for itself (it reports "starting")."""
    from app.core import readiness
    path = request.url.path
    if not readiness.is_ready() and path.startswith("/api/") and not (path.endswith("/health") or path.endswith("/health/live") or path.endswith("/health/ready")):
        from fastapi.responses import JSONResponse
        state = readiness.state()
        if state["state"] == "failed":
            return JSONResponse(status_code=503, headers={"Retry-After": "30"}, content={
                "detail": "The system is temporarily unavailable. Please try again shortly.",
                "server_state": "failed"})
        return JSONResponse(status_code=503, headers={"Retry-After": "5"}, content={
            "detail": "The server is starting. This may take a moment.", "server_state": "starting"})
    return await call_next(request)


@app.middleware("http")
async def demo_guard(request, call_next):
    if settings.ENVIRONMENT == "demo" and not settings.SYSTEM_LIVE:
        path, method = request.url.path, request.method
        if any(method == m and path.startswith(p) for m, p in DEMO_BLOCKED):
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=403, content={
                "detail": "Switched off on this test system, so the next person finds it as you did. "
                          "It works in the restaurant's own system."})
    return await call_next(request)


_REQUEST_ID = re.compile(r"^[A-Za-z0-9_.-]{8,64}$")
SLOW_REQUEST_MS = 1000


@app.middleware("http")
async def security_headers(request, call_next):
    """Headers that cost nothing and close off whole classes of attack, and a
    request id on every answer (X-Request-ID) so one request can be followed
    from a screenshot to the server log. A request slower than a second is
    written to the log with its id, so slow screens are found from evidence."""
    rid = request.headers.get("x-request-id", "")
    request.state.request_id = rid if _REQUEST_ID.match(rid) else uuid.uuid4().hex[:12]
    started = time.perf_counter()
    response = await call_next(request)
    took = round((time.perf_counter() - started) * 1000)
    from app.services import perf
    perf.record(request.method, request.url.path, response.status_code, took)
    response.headers["X-Request-ID"] = request.state.request_id
    if took >= SLOW_REQUEST_MS and request.url.path.startswith("/api/"):
        log.warning("slow request id=%s method=%s path=%s status=%s ms=%s", request.state.request_id,
                    request.method, request.url.path, response.status_code, took)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    # A private staff system: search engines are asked not to list it.
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Referrer-Policy"] = "no-referrer"
    # An internal staff system: never in search results (this is not access
    # control; every screen and endpoint still needs sign-in).
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    # Only this site's own scripts run. Styles may be inline (the screens set
    # widths and colours on elements); images may be data: or blob: (photos
    # are fetched with the sign-in token and shown from memory).
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob:; "
        "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
        "object-src 'none'; manifest-src 'self'; worker-src 'self'"
    )
    if settings.ENVIRONMENT != "development":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


app.include_router(api_router)

# In service, the built front end is served by this same process at the same
# address, so a phone or a kitchen tablet needs one URL and no CORS at all.
# In development the Vite server runs separately and this folder is absent.
BUILT = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if BUILT.is_dir():
    app.mount("/assets", StaticFiles(directory=BUILT / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def serve_the_app(path: str):
        """Anything that is not the API is a page of the front end.

        The app routes in the browser, so /till and /books must each return
        index.html rather than 404 — otherwise a refresh on any page breaks.
        """
        # An API path that reached here is one that does not exist. Handing
        # back the front end with a 200 hides the mistake: a script asking for
        # a route that was renamed gets a page of HTML and reports success.
        # It has to be an honest 404, in the shape the rest of the API uses.
        if path.startswith("api/"):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such endpoint.")
        candidate = (BUILT / path).resolve()
        # The page and the service worker must always be checked with the
        # server, or a computer could keep running last week's version.
        fresh = {"Cache-Control": "no-cache"}
        if path and candidate.is_file() and candidate.is_relative_to(BUILT.resolve()):
            if path == "sw.js":
                return FileResponse(candidate, media_type="text/javascript", headers=fresh)
            if path.endswith(".webmanifest"):
                return FileResponse(candidate, media_type="application/manifest+json", headers=fresh)
            return FileResponse(candidate)
        return FileResponse(BUILT / "index.html", headers=fresh)


@app.get("/")
def root() -> dict:
    return {
        "name": "The Green Buffet management system",
        "stage": 1,
        "docs": "/docs",
        "health": "/api/v1/health",
    }


# When the code finished loading: with readiness.PROCESS_STARTED this shows
# IT how long loading took on the hosted server's small CPU (1.48.0).
from app.core import readiness as _readiness  # noqa: E402
_readiness.APP_LOADED = __import__("time").time()

