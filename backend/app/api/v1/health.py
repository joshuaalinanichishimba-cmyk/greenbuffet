"""Health and version endpoints, used by the setup script and by monitoring.

The health check has to answer even when the database is down, because that
is exactly when someone is asking it. It used to fail with a server error and
a traceback; now it says in plain words what is wrong, with a 503 so scripts
can still tell it apart from a working system.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal

from app.services.ops import APP_VERSION  # noqa: E402

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live():
    """Is the process running? No database, no work: answers in well under a
    millisecond even while the server is still starting (1.48.0)."""
    return JSONResponse({"status": "live"}, headers={"Cache-Control": "no-store"})


@router.get("/health/ready")
def ready():
    """Can the server take business requests now? 200 when start-up has
    finished and the database answers; 503 with a plain reason otherwise.
    Only the state and timings, nothing about the configuration (1.48.0)."""
    import time as _t
    from app.core import readiness
    state = readiness.state()
    if state["state"] != "ready":
        return JSONResponse({"status": state["state"], "seconds": round(_t.time() - state["since"])},
                            status_code=503, headers={"Cache-Control": "no-store"})
    started = _t.perf_counter()
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "database_unavailable"}, status_code=503,
                            headers={"Cache-Control": "no-store"})
    return JSONResponse({"status": "ready", "database_ms": round((_t.perf_counter() - started) * 1000, 1)},
                        headers={"Cache-Control": "no-store"})


@router.get("/health")
def health():
    body = {
        "status": "ok",
        "database": "connected",
        "environment": settings.ENVIRONMENT,
        "business": settings.BUSINESS_NAME,
        # Which release is answering, so the status script can tell an old
        # copy still running from the one just installed.
        "version": APP_VERSION,
    }
    from app.core import readiness
    state = readiness.state()
    if state["state"] != "ready":
        # Listening, but still bringing the database up to date and checking
        # accounts (app/boot.py). A 503 keeps Render from switching to this
        # copy before it is ready, and lets the app say "starting".
        body["status"] = state["state"]
        body["database"] = "checking" if state["state"] == "starting" else "unknown"
        body["detail"] = ("The server is starting. This may take a moment." if state["state"] == "starting"
                          else "The server could not finish starting. The team has been told by the log.")
        body["seconds"] = round(__import__("time").time() - state["since"])
        return JSONResponse(body, status_code=503)
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception as exc:
        body["status"] = "degraded"
        body["database"] = "unreachable"
        if "password authentication failed" in str(exc):
            # PostgreSQL is up; it just refuses the password in backend\.env.
            body["reason"] = "password"
            body["detail"] = (
                "PostgreSQL is running but refused the database password in backend\\.env. "
                "Run scripts\\fix-database.ps1 on the server computer."
            )
        else:
            body["reason"] = "not_running"
            body["detail"] = (
                "The server is running but cannot reach PostgreSQL. On Windows, check that the "
                "postgresql service is running (services.msc), then try again."
            )
        return JSONResponse(body, status_code=503)
    return body


def _lan_addresses() -> list[str]:
    """This computer's addresses on the local network (Wi-Fi or cable)."""
    import socket

    found: list[str] = []
    try:
        # Opening a UDP socket sends nothing; it only asks the system which
        # address it would use to go out, which is the one phones can reach.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    keep = []
    for ip in found:
        if ip.startswith("127.") or ip.startswith("169.254.") or ip in keep:
            continue
        keep.append(ip)
    return keep


@router.get("/install/addresses")
def install_addresses(request: Request) -> dict:
    """The addresses a phone on the same network can open, for the code on
    the install page. Only answered to the server computer itself (someone
    sitting at it and opening localhost); anyone else gets nothing, so the
    network layout is never handed to the outside."""
    from app.core.net import is_loopback
    if not is_loopback(request):
        return {"addresses": []}
    port = request.url.port
    suffix = f":{port}" if port and port not in (80, 443) else ""
    return {"addresses": [f"{request.url.scheme}://{ip}{suffix}" for ip in _lan_addresses()]}


@router.get("/business")
def business_details():
    """The name, location and phones the owner set under Settings. Public: the
    same as on a printed receipt, and nothing more. Every screen reads these,
    so changing the location in Settings changes it everywhere."""
    from app.api.v1.settings_api import business_settings
    db = SessionLocal()
    try:
        b = business_settings(db)
    except Exception:
        return JSONResponse(status_code=503, content={"detail": "Not available right now."})
    finally:
        db.close()
    phones = [p.strip() for p in (b.get("business_phone") or "").replace("/", ",").split(",") if p.strip()]
    return {"name": b.get("business_name") or settings.BUSINESS_NAME,
            "location": b.get("business_address") or "", "phones": phones}
