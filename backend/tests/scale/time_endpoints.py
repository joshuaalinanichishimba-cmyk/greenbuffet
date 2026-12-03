"""Times every read-only screen of the API against the scale database.

    source /tmp/gbscale/env.sh
    python tests/scale/time_endpoints.py [label]

Signs in as the owner (who can open every screen), calls each GET route
that needs no id, three times, and prints the slowest. With pg_stat_statements
on, it also lists the database statements that took the most time, which is
where indexes and query changes are aimed. Results go to
/tmp/gbscale/timings-<label>.json for before-and-after comparison.
"""
import json
import os
import statistics
import sys
import time

import requests
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from app.main import app  # noqa: E402

BASE = os.environ.get("SCALE_BASE", "http://127.0.0.1:18100")
label = sys.argv[1] if len(sys.argv) > 1 else "run"
SKIP = ("/stream", "/ws", "/export", "/download", "/files/", "/photo", "/backups", "/logs/", "/screenshots")

tok = requests.post(f"{BASE}/api/v1/auth/login", json={"email": "owner@greenbuffet.zm",
                                                       "password": os.environ["GB_PASSWORD"]}).json()["token"]
H = {"Authorization": f"Bearer {tok}"}
def walk(routes, prefix=""):
    """Every route, following routers included in routers (this FastAPI
    version nests them instead of flattening)."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from walk(inner.routes, prefix + (r.include_context.prefix or ""))
        elif getattr(r, "methods", None):
            yield prefix + r.path, r.methods


paths = sorted({p_ for p_, m in walk(app.routes) if "GET" in m and p_.startswith("/api/v1")
                and "{" not in p_ and not any(s in p_ for s in SKIP)})
extra = ["/api/v1/analytics/overview?period=last_365", "/api/v1/reports/sales?start=2025-12-01&end=2026-12-02",
         "/api/v1/books/trial-balance", "/api/v1/sales/orders?limit=50"]
engine = create_engine(os.environ.get("STATS_URL", os.environ["DATABASE_URL"]))
with engine.begin() as c:
    c.execute(text("SELECT pg_stat_statements_reset()"))
out = {}
for path in paths + extra:
    times, status = [], None
    for _ in range(3):
        t = time.perf_counter()
        try:
            r = requests.get(BASE + path, headers=H, timeout=120)
            status = r.status_code
            size = len(r.content)
        except requests.RequestException as e:
            status, size = str(e)[:40], 0
        times.append((time.perf_counter() - t) * 1000)
    out[path] = {"ms_median": round(statistics.median(times)), "ms_max": round(max(times)), "status": status, "bytes": size}
json.dump(out, open(f"/tmp/gbscale/timings-{label}.json", "w"), indent=1)
slow = sorted(out.items(), key=lambda kv: -kv[1]["ms_median"])
print(f"{len(out)} screens timed. Slowest:")
for p_, v in slow[:25]:
    print(f"  {v['ms_median']:>6} ms  {v['status']}  {v['bytes']:>8} B  {p_}")
errs = [(p_, v["status"]) for p_, v in out.items() if v["status"] not in (200,)]
print("not 200:", errs)
with engine.connect() as c:
    rows = c.execute(text("SELECT round(total_exec_time) tot, calls, round(mean_exec_time::numeric,1) avg, "
                          "left(regexp_replace(query, '\\s+', ' ', 'g'), 230) q FROM pg_stat_statements "
                          "WHERE query NOT ILIKE '%pg_stat_statements%' ORDER BY total_exec_time DESC LIMIT 20")).all()
print("\nDatabase statements by total time (ms total, calls, ms mean):")
for r in rows:
    print(f"  {r.tot:>7} {r.calls:>5} {r.avg:>8}  {r.q}")
