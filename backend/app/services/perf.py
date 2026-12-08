"""Request timing, kept in memory for the IT workspace's Performance page.

A fixed-size ring of the last requests (path pattern, status, milliseconds),
so it costs a few kilobytes and nothing on the database. Paths are reduced
to their pattern (ids become {id}) so the page shows endpoints, never ids or
anything typed. Reset when the server restarts, which is also when a cold
start is measured: from the process starting to its first answer.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

STARTED = time.time()
_lock = threading.Lock()
_ring: deque[tuple[float, str, str, int, int]] = deque(maxlen=3000)   # (at, method, pattern, status, ms)
_first_answer_at: float | None = None

_ID = re.compile(r"/(?:[0-9a-f]{8,}|[0-9a-f-]{32,36}|\d+)(?=/|$)", re.I)


def pattern(path: str) -> str:
    return _ID.sub("/{id}", path)[:120]


def record(method: str, path: str, status: int, ms: int) -> None:
    global _first_answer_at
    if not path.startswith("/api/"):
        return
    with _lock:
        if _first_answer_at is None:
            _first_answer_at = time.time()
        _ring.append((time.time(), method, pattern(path), status, ms))


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    k = min(len(ordered) - 1, max(0, int(round(p / 100 * (len(ordered) - 1)))))
    return ordered[k]


def summary(minutes: int = 60) -> dict:
    since = time.time() - minutes * 60
    with _lock:
        rows = [r for r in _ring if r[0] >= since]
        first = _first_answer_at
    times = [r[4] for r in rows]
    by_path: dict[str, list[tuple[int, int]]] = {}
    for _, method, path, status, ms in rows:
        by_path.setdefault(f"{method} {path}", []).append((status, ms))
    endpoints = []
    for key, items in by_path.items():
        ms_list = [m for _, m in items]
        endpoints.append({"endpoint": key, "count": len(items), "avg_ms": round(sum(ms_list) / len(ms_list)),
                          "p95_ms": _pct(ms_list, 95), "max_ms": max(ms_list),
                          "errors": sum(1 for s, _ in items if s >= 500),
                          "refused": sum(1 for s, _ in items if s in (401, 403))})
    endpoints.sort(key=lambda e: e["p95_ms"] or 0, reverse=True)
    return {
        "window_minutes": minutes, "requests": len(rows),
        "avg_ms": round(sum(times) / len(times)) if times else None,
        "p50_ms": _pct(times, 50), "p95_ms": _pct(times, 95), "p99_ms": _pct(times, 99),
        "server_errors": sum(1 for r in rows if r[3] >= 500),
        "refused": sum(1 for r in rows if r[3] in (401, 403)),
        "slowest": endpoints[:12],
        "uptime_minutes": round((time.time() - STARTED) / 60),
        "cold_start_seconds": round(first - STARTED, 1) if first else None,
    }
