"""Samples the server's CPU and memory and the database's connections every
two seconds during a load test, and writes them to a CSV file.

    python tests/scale/monitor.py /tmp/gbscale/res-50.csv 180

Watches every uvicorn process listening on the scale stack's port and every
postgres backend connected to the scale database.
"""
import csv
import os
import sys
import time

import psutil
from sqlalchemy import create_engine, text

out, seconds = sys.argv[1], int(sys.argv[2])
port = os.environ.get("SCALE_PORT", "18100")
stats = create_engine(os.environ["STATS_URL"])


def servers():
    found = []
    for p in psutil.process_iter(["cmdline"]):
        cmd = " ".join(p.info["cmdline"] or [])
        if "uvicorn" in cmd and f"--port {port}" in cmd:
            found.append(p)
            found.extend(p.children(recursive=True))
    return found


procs = servers()
for p in procs:
    p.cpu_percent(None)
psutil.cpu_percent(None)
end = time.time() + seconds
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["t", "server_cpu_pct", "server_rss_mb", "box_cpu_pct", "box_mem_used_mb", "db_conns", "db_active"])
    while time.time() < end:
        time.sleep(2)
        cpu = rss = 0.0
        for p in procs:
            try:
                cpu += p.cpu_percent(None)
                rss += p.memory_info().rss / 1e6
            except psutil.NoSuchProcess:
                pass
        with stats.connect() as c:
            n, a = c.execute(text("select count(*), count(*) filter (where state='active') from pg_stat_activity "
                                  "where datname='greenbuffet_test_scale'")).one()
        w.writerow([round(time.time(), 1), round(cpu, 1), round(rss), psutil.cpu_percent(None),
                     round(psutil.virtual_memory().used / 1e6), n, a])
        f.flush()
