"""Fills an isolated scale-test database with years of made-up trade.

    source /tmp/gbscale/env.sh
    python tests/scale/make_dataset.py --orders 100000 --days 365

Never run against a real database: it refuses unless the database name
starts with greenbuffet_test_ and the server is on loopback.

How it works, simply: one real sale is taken through the API first (so every
row a sale writes is the system's own), then that sale is copied in bulk by
PostgreSQL itself (INSERT ... SELECT over generate_series), with new ids,
order numbers, dates spread over the chosen days between 07:00 and 21:00
Lusaka time, a spread of products and ways to pay, and every link between
the copies (order, lines, options, kitchen tickets, payments, stock moves,
journal entries and lines, audit lines) pointing at the right copy. Copying
in the database is thousands of times faster than calling the API a million
times, and it writes exactly the shape of data the real code writes.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from urllib.parse import urlparse

from sqlalchemy import create_engine, inspect, text

URL = os.environ.get("DATABASE_URL", "")
p = urlparse(URL.replace("postgresql+psycopg", "postgresql"))
if not (p.path.lstrip("/").startswith("greenbuffet_test_") and p.hostname in ("127.0.0.1", "localhost")):
    sys.exit("Refused: scale data only goes into a loopback greenbuffet_test_ database.")

engine = create_engine(URL)
insp = inspect(engine)
COLS = {t: [c["name"] for c in insp.get_columns(t)] for t in insp.get_table_names()}

# Expression for when copy g happened: day (g-1)/per_day, spread 07:00 to 21:00 Lusaka (05:00-19:00 UTC).
TS = "(CAST(:start AS timestamptz) + ((g-1)/CAST(:pd AS bigint)) * interval '1 day' + interval '5 hours' + ((g-1) % CAST(:pd AS bigint)) * (interval '14 hours' / CAST(:pd AS int)))"


def clone(conn, table, template_id, overrides, a, b, params, skip_existing=False):
    cols = COLS[table]
    exprs = [overrides.get(c, f't."{c}"') for c in cols]
    sql = (f'INSERT INTO "{table}" ({", ".join(chr(34)+c+chr(34) for c in cols)}) '
           f'SELECT {", ".join(exprs)} FROM generate_series(CAST(:a AS bigint), CAST(:b AS bigint)) g '
           f'CROSS JOIN (SELECT * FROM "{table}" WHERE id = :tid) t'
           + (' ON CONFLICT DO NOTHING' if skip_existing else ''))
    conn.execute(text(sql), {"a": a, "b": b, "tid": template_id, **params})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", type=int, default=100000)
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--batch", type=int, default=50000)
    ap.add_argument("--offset", type=int, default=0, help="first copy number, to add more later")
    ap.add_argument("--resume", type=int, default=1, help="start at this copy (after an interrupted run)")
    args = ap.parse_args()
    pd = max(1, args.orders // args.days)
    with engine.begin() as c:
        tpl = c.execute(text("SELECT id, number, shift_id FROM orders WHERE number NOT LIKE 'X%' AND status='paid' "
                             "ORDER BY created_at LIMIT 1")).one()
        oid, onum, sid = tpl
        lines = [r[0] for r in c.execute(text("SELECT id FROM order_lines WHERE order_id=:o ORDER BY position"), {"o": oid})]
        opts = c.execute(text("SELECT id, line_id FROM order_line_options WHERE line_id = ANY(:l)"), {"l": lines}).all()
        kitchen = c.execute(text("SELECT id, order_line_id FROM kitchen_items WHERE order_id=:o"), {"o": oid}).all()
        pay = c.execute(text("SELECT id FROM payments WHERE order_id=:o"), {"o": oid}).scalar()
        moves = [r[0] for r in c.execute(text("SELECT id FROM stock_moves WHERE reference=:n ORDER BY id"), {"n": onum})]
        entries = [r[0] for r in c.execute(text("SELECT id FROM journal_entries WHERE reference=:n ORDER BY id"), {"n": onum})]
        jlines = c.execute(text("SELECT id, entry_id FROM journal_lines WHERE entry_id = ANY(:e)"), {"e": entries}).all()
        audits = [r[0] for r in c.execute(text("SELECT id FROM audit_log ORDER BY at DESC LIMIT 2"))]
        products = c.execute(text("SELECT p.id, p.name, p.code, p.price_ngwee FROM products p "
                                  "WHERE p.is_active AND NOT EXISTS (SELECT 1 FROM product_option_groups g WHERE g.product_id=p.id) "
                                  "ORDER BY p.code")).all() if "product_option_groups" in COLS else []
    if not (lines and pay and moves and entries):
        sys.exit("Make one paid sale through the API first: it is the template.")
    print(f"template {onum}: {len(lines)} lines, {len(opts)} options, {len(kitchen)} kitchen, "
          f"{len(moves)} stock moves, {len(entries)} journal entries, {len(jlines)} journal lines")
    line_k = {lid: k for k, lid in enumerate(lines)}
    entry_k = {eid: k for k, eid in enumerate(entries)}
    start = "2026-12-03T00:00:00+00:00"
    from datetime import datetime, timedelta, timezone
    start = (datetime(2026, 12, 3, tzinfo=timezone.utc) - timedelta(days=args.days)).isoformat()
    params = {"start": start, "pd": pd}
    G = "(g + CAST(:off AS bigint))"
    params["off"] = args.offset
    o = f"md5('o'||{G})"
    t0 = time.time()
    with engine.begin() as c:
        # One shift per day, closed.
        days = (args.orders + pd - 1) // pd
        clone(c, "shifts", sid, {
            "id": "md5('s'||g)", "opened_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '4 hours')",
            "closed_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '20 hours')",
            "created_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '4 hours')",
            "updated_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '20 hours')",
        } if "updated_at" in COLS["shifts"] else {
            "id": "md5('s'||g)", "opened_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '4 hours')",
            "closed_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '20 hours')",
            "created_at": "(CAST(:start AS timestamptz) + (g-1)*interval '1 day' + interval '4 hours')",
        }, args.offset // pd + 1, args.offset // pd + days + 1, {"start": start}, skip_existing=True)
    print(f"shifts: {days} days, {pd} orders a day")
    nproducts = len(products)
    for a in range(args.resume, args.orders + 1, args.batch):
        b = min(args.orders, a + args.batch - 1)
        with engine.begin() as c:
            ts = TS.replace("g-1", f"{G}-1")
            shift = f"md5('s'||(({G}-1)/:pd + 1))"
            status = f"(CASE WHEN {G} % 50 = 0 THEN 'cancelled' ELSE t.status END)"
            ov = {"id": o, "number": f"'S'||{G}", "shift_id": shift, "created_at": ts, "updated_at": ts,
                  "paid_at": f"(CASE WHEN {G} % 50 = 0 THEN NULL ELSE {ts} END)", "status": status,
                  "cancelled_at": f"(CASE WHEN {G} % 50 = 0 THEN {ts} ELSE NULL END)"}
            clone(c, "orders", oid, {k: v for k, v in ov.items() if k in COLS["orders"]}, a, b, params)
            for lid, k in line_k.items():
                lov = {"id": f"md5('l{k}-'||{G})", "order_id": o}
                if nproducts and k == 0:
                    # A spread of products on the first line.
                    lov.update({
                        "product_id": f"(ARRAY[{','.join(repr(x[0]) for x in products)}])[{G} % {nproducts} + 1]",
                        "product_name": f"(ARRAY[{','.join(repr(x[1]) for x in products)}])[{G} % {nproducts} + 1]",
                        "product_code": f"(ARRAY[{','.join(repr(x[2]) for x in products)}])[{G} % {nproducts} + 1]",
                    })
                clone(c, "order_lines", lid, lov, a, b, params)
            for opid, lid in opts:
                clone(c, "order_line_options", opid, {"id": f"md5('p{opid}'||{G})",
                                                      "line_id": f"md5('l{line_k[lid]}-'||{G})"}, a, b, params)
            for kid, lid in kitchen:
                kov = {"id": f"md5('k{kid}'||{G})", "order_id": o, "order_number": f"'S'||{G}",
                       "order_line_id": f"md5('l{line_k.get(lid, 0)}-'||{G})", "created_at": ts,
                       "started_at": ts, "ready_at": f"({ts} + interval '9 minutes')",
                       "served_at": f"({ts} + interval '11 minutes')", "updated_at": ts,
                       # Past days' tickets were served; only today's would still be on the wall.
                       "status": f"(CASE WHEN {ts} < date_trunc('day', now()) THEN 'served' ELSE t.status END)"}
                clone(c, "kitchen_items", kid, {k: v for k, v in kov.items() if k in COLS["kitchen_items"]}, a, b, params)
            method = f"(CASE WHEN {G} % 10 < 6 THEN 'cash' WHEN {G} % 10 < 8 THEN 'airtel' WHEN {G} % 10 < 9 THEN 'mtn' ELSE 'card' END)"
            pov = {"id": f"md5('y'||{G})", "order_id": o, "shift_id": shift, "created_at": ts, "updated_at": ts,
                   "confirmed_at": ts, "method": method,
                   "reference": f"(CASE WHEN {G} % 10 < 6 THEN '' ELSE 'R'||{G} END)"}
            c.execute(text("SELECT 1"))
            clone(c, "payments", pay, {k: v for k, v in pov.items() if k in COLS["payments"]}, a, b, params)
            c.execute(text(f"DELETE FROM payments WHERE id IN (SELECT md5('y'||{G}) FROM generate_series(CAST(:a AS bigint), CAST(:b AS bigint)) g "
                           f"WHERE {G} % 50 = 0)"), {"a": a, "b": b, "off": args.offset})
            for k, mid in enumerate(moves):
                mov = {"id": f"md5('m{k}-'||{G})", "reference": f"'S'||{G}", "created_at": ts, "updated_at": ts}
                clone(c, "stock_moves", mid, {x: v for x, v in mov.items() if x in COLS["stock_moves"]}, a, b, params)
            for eid, k in entry_k.items():
                eov = {"id": f"md5('j{k}-'||{G})", "number": f"'J{k}-'||{G}", "reference": f"'S'||{G}",
                       "entry_date": f"CAST(({ts} AT TIME ZONE 'Africa/Lusaka') AS date)", "posted_at": ts,
                       "created_at": ts, "updated_at": ts, "approved_at": ts}
                clone(c, "journal_entries", eid, {x: v for x, v in eov.items() if x in COLS["journal_entries"]}, a, b, params)
            for jid, eid in jlines:
                clone(c, "journal_lines", jid, {"id": f"md5('q{jid}'||{G})",
                                                "entry_id": f"md5('j{entry_k[eid]}-'||{G})"}, a, b, params)
            for k, aid in enumerate(audits):
                clone(c, "audit_log", aid, {"id": f"md5('a{k}-'||{G})", "at": ts}, a, b, params)
        print(f"  orders {a + args.offset:,}..{b + args.offset:,} done ({time.time() - t0:.0f} s)", flush=True)
    with engine.begin() as c:
        c.execute(text("ANALYZE"))
    print(f"done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
