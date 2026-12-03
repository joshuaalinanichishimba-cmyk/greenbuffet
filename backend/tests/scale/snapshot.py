"""Saves (or compares) the answers of the screens being made faster, so a
speed-up can be shown to change nothing but the time taken.

    python tests/scale/snapshot.py save   # before the change
    python tests/scale/snapshot.py check  # after: every answer must be identical
"""
import json
import os
import sys

import requests

BASE = os.environ.get("SCALE_BASE", "http://127.0.0.1:18100") + "/api/v1"
PATHS = ["/dashboard/analytics", "/dashboard/analytics?days=90", "/dashboard/overview", "/dashboard/payments",
         "/home/money", "/home/month", "/reports/dashboard", "/books/periods", "/books/trial-balance",
         "/books/balance-sheet", "/books/cash-flow", "/books/profit-and-loss", "/it/integrity",
         "/dashboard/end-of-day", "/home/cashier", "/sales/today"]
VOLATILE = ("checked_at", "generated_at", "server_time", "now", "took_ms", "as_of", "updated")


def clean(x):
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items() if not any(s in k for s in VOLATILE)}
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x


tok = requests.post(BASE + "/auth/login", json={"email": "owner@greenbuffet.zm",
                                                "password": os.environ["GB_PASSWORD"]}).json()["token"]
H = {"Authorization": f"Bearer {tok}"}
import time
got, took = {}, {}
for p in PATHS:
    t = time.perf_counter()
    try:
        got[p] = clean(requests.get(BASE + p, headers=H, timeout=float(os.environ.get("SNAP_TIMEOUT", "300"))).json())
    except requests.Timeout:
        got[p] = {"__timed_out__": True}
    took[p] = round((time.perf_counter() - t) * 1000)
    print(f"  {took[p]:>7} ms  {p}", flush=True)
f = "/tmp/gbscale/snapshot.json"
if sys.argv[1] == "save":
    json.dump(got, open(f, "w"), indent=1, sort_keys=True)
    print("saved", len(got))
else:
    old = json.load(open(f))
    bad = [p for p in PATHS if json.dumps(old[p], sort_keys=True) != json.dumps(got[p], sort_keys=True)]
    for p in bad:
        a, b = json.dumps(old[p], sort_keys=True), json.dumps(got[p], sort_keys=True)
        i = next((n for n in range(min(len(a), len(b))) if a[n] != b[n]), min(len(a), len(b)))
        print("DIFFERS", p, "\n   before:", a[max(0, i - 120):i + 120], "\n   after: ", b[max(0, i - 120):i + 120])
    print("identical" if not bad else f"{len(bad)} differ", f"({len(PATHS) - len(bad)}/{len(PATHS)} same)")
