"""Summarises staged load results: one row per level, plus per-endpoint p95 at each level."""
import csv
import sys
from pathlib import Path

tag = sys.argv[1]
levels = [int(x) for x in sys.argv[2].split()]
D = Path("/tmp/gbscale")


def stats(u):
    rows = list(csv.DictReader(open(D / f"load-{tag}-{u}_stats.csv")))
    return {r["Name"]: r for r in rows}


def res(u):
    p = D / f"res-{tag}-{u}.csv"
    if not p.exists():
        return {}
    rows = list(csv.DictReader(open(p)))
    if not rows:
        return {}
    f = lambda k: [float(r[k]) for r in rows]
    return {"cpu_avg": sum(f("server_cpu_pct")) / len(rows), "cpu_max": max(f("server_cpu_pct")),
            "rss_max": max(f("server_rss_mb")), "box_cpu": sum(f("box_cpu_pct")) / len(rows),
            "conns_max": max(f("db_conns")), "active_max": max(f("db_active"))}


print("| Users | Requests | Req/s | Failures | p50 ms | p95 ms | p99 ms | Max ms | Server CPU avg / max % | Server RSS max MB | Box CPU avg % | DB connections max (active) |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|")
for u in levels:
    try:
        a = stats(u)["Aggregated"]
    except FileNotFoundError:
        continue
    r = res(u)
    fails = int(a["Failure Count"])
    n = int(a["Request Count"])
    print(f"| {u} | {n} | {float(a['Requests/s']):.1f} | {fails} ({100*fails/max(n,1):.1f} %) | {a['50%']} | {a['95%']} | {a['99%']} | "
          f"{float(a['Max Response Time']):.0f} | {r.get('cpu_avg',0):.0f} / {r.get('cpu_max',0):.0f} | {r.get('rss_max',0):.0f} | "
          f"{r.get('box_cpu',0):.0f} | {r.get('conns_max',0):.0f} ({r.get('active_max',0):.0f}) |")

names = sorted({k for u in levels if (D / f'load-{tag}-{u}_stats.csv').exists() for k in stats(u) if k != "Aggregated"})
print()
print("| Action | " + " | ".join(f"{u} users p50 / p95" for u in levels) + " |")
print("|---|" + "---|" * len(levels))
for name in names:
    cells = []
    for u in levels:
        try:
            s = stats(u).get(name)
        except FileNotFoundError:
            s = None
        cells.append(f"{s['50%']} / {s['95%']}" if s else "")
    print(f"| {name} | " + " | ".join(cells) + " |")
