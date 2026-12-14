"""Whether the server has finished starting (1.41.0).

On the hosted copy the start-up work (database update, account checks, the
menu) runs in the same process as the server, after the server is already
listening (app/boot.py). Until it has finished, every API call except the
health check is answered at once with a plain 503 "the server is starting",
instead of the connection hanging until the phone gives up. The health
check says "starting" with a 503 too, so Render keeps the old copy serving
during a deploy until the new one is really ready.

On the counter computer and in tests nothing calls `starting()`, so the
server is always ready.
"""
from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_state = {"state": "ready", "since": time.time(), "detail": ""}


def starting() -> None:
    with _lock:
        _state.update(state="starting", since=time.time(), detail="")


def ready() -> None:
    with _lock:
        _state.update(state="ready", since=time.time(), detail="")


def failed(detail: str) -> None:
    with _lock:
        _state.update(state="failed", since=time.time(), detail=detail[:300])


def state() -> dict:
    with _lock:
        return dict(_state)


def is_ready() -> bool:
    return _state["state"] == "ready"


# Where the last start-up's time went (1.48.0): shown to IT under
# Performance & availability. The process start time lets IT see how long
# loading the code took before the start-up work began.
PROCESS_STARTED = time.time()
_timings: dict = {"total_s": None, "steps": [], "ready_at": None, "process_started": PROCESS_STARTED}


def record_timings(total: float, steps: list[tuple[str, float]]) -> None:
    with _lock:
        _timings.update(total_s=round(total, 2), steps=[(n, round(d, 2)) for n, d in steps],
                        ready_at=time.time())


def timings() -> dict:
    with _lock:
        return dict(_timings)
APP_LOADED: float | None = None
