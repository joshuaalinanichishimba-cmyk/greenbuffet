"""Business analytics: offline selling and internet outages.

Read only. Everything here comes from what the server has. A till that is
offline right now has not reported its outage or its sales yet, and the page
says so: those figures arrive when it reconnects.

- Outages are the "outage" events tills send when they reach the server
  again: when the server stopped answering and for how long. One outage can
  be reported by two tills at once; they are counted per till.
- Offline sales are ordinary paid orders with an offline id, so they are
  already inside every sales figure. They are shown here as a part of sales,
  never added to it.
"""
from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select

from app.models.offline import OfflineDevice, OfflineEvent
from app.models.sales import Order
from app.services.analytics import figures as F
from app.services.analytics.context import Ctx, series_chart, table
from app.services.analytics.metrics import kpi, pct
from app.services.analytics.periods import LUSAKA, each_day


def _outages(db, start, end):
    return db.scalars(select(OfflineEvent).where(OfflineEvent.kind == "outage", OfflineEvent.at >= start,
                                                 OfflineEvent.at < end)).all()


def _offline_orders(db, p):
    return [o for o in db.scalars(select(Order).where(F.paid_orders(p), Order.offline_id.is_not(None))).all()]


def offline(ctx: Ctx) -> dict:
    db, p, q = ctx.db, ctx.period, ctx.prev
    start, end = p.bounds()
    outs = _outages(db, start, end)
    outs_prev = _outages(db, *q.bounds()) if q else None
    minutes = round(sum(o.seconds for o in outs) / 60, 1)
    minutes_prev = round(sum(o.seconds for o in outs_prev) / 60, 1) if outs_prev is not None else None

    orders = _offline_orders(db, p)
    orders_prev = _offline_orders(db, q) if q else None
    value = sum(o.total_ngwee for o in orders)
    value_prev = sum(o.total_ngwee for o in orders_prev) if orders_prev is not None else None
    delays = [(o.offline_synced_at - o.offline_taken_at).total_seconds() / 60 for o in orders
              if o.offline_synced_at and o.offline_taken_at]
    review = [o for o in orders if o.offline_review]
    t = F.till(db, p)

    devices = db.scalars(select(OfflineDevice).where(OfflineDevice.status != "revoked")).all()
    waiting = sum(d.reported_waiting_ngwee for d in devices)
    if waiting:
        oldest = min((d.reported_at for d in devices if d.reported_waiting and d.reported_at), default=None)
        ctx.warn(f"Tills last reported K{waiting / 100:,.2f} in sales still waiting to send"
                 + (f" (oldest report {oldest.astimezone(LUSAKA):%d %b %H:%M})" if oldest else "")
                 + ". Those sales are not in any figure until they arrive.", "info", "/devices")
    if review:
        ctx.warn(f"{len(review)} offline sale(s) in this period are marked for a look.", "warning", "/devices")
    if not devices:
        ctx.warn("No till is registered for offline use, so outages are not being recorded.", "info", "/device")

    cards = [
        kpi("outages", len(outs), len(outs_prev) if outs_prev is not None else None),
        kpi("outage_minutes", minutes, minutes_prev),
        kpi("offline_sales", value, value_prev, "orders?offline=1"),
        {**kpi("offline_sales", pct(value, t["net_sales"]), None, label="Offline share of sales"), "unit": "percent",
         "how": "Offline sales as a share of net sales in the period."},
        kpi("sync_delay", round(sum(delays) / len(delays), 1) if delays else None, None),
        kpi("offline_review", len(review), None),
    ]

    # Each day: minutes without the server, and sales taken offline.
    per_day_min = defaultdict(float)
    per_day_sales = defaultdict(int)
    for o in outs:
        per_day_min[o.at.astimezone(LUSAKA).date()] += o.seconds / 60
    for o in orders:
        per_day_sales[(o.offline_taken_at or o.created_at).astimezone(LUSAKA).date()] += o.total_ngwee
    days = list(each_day(p))
    charts = [
        series_chart("bar", "Minutes without the server, each day", [d.isoformat() for d in days],
                     [{"name": "Minutes", "values": [round(per_day_min[d], 1) for d in days]}], unit="minutes"),
        series_chart("bar", "Sales taken offline, each day", [d.isoformat() for d in days],
                     [{"name": "Offline sales", "values": [per_day_sales[d] for d in days]}]),
    ]

    by_device = defaultdict(lambda: {"outages": 0, "minutes": 0.0, "longest": 0.0})
    names = {d.id: d.name for d in db.scalars(select(OfflineDevice)).all()}
    for o in outs:
        e = by_device[names.get(o.device_id, "Unknown device")]
        e["outages"] += 1
        e["minutes"] += o.seconds / 60
        e["longest"] = max(e["longest"], o.seconds / 60)
    tables = {
        "outages": table("Outages", [("when", "Started", "date"), ("device", "Till", "text"),
                                     ("minutes", "Minutes", "minutes"), ("by", "Reported by", "text")],
                         [{"when": o.at.isoformat(), "device": names.get(o.device_id, "Unknown device"),
                           "minutes": round(o.seconds / 60, 1), "by": o.sent_by} for o in
                          sorted(outs, key=lambda x: x.at, reverse=True)[:100]]),
        "tills": table("By till", [("device", "Till", "text"), ("outages", "Outages", "count"),
                                   ("minutes", "Minutes", "minutes"), ("longest", "Longest", "minutes")],
                       [{"device": k, "outages": v["outages"], "minutes": round(v["minutes"], 1),
                         "longest": round(v["longest"], 1)} for k, v in by_device.items()]),
        "devices": table("Tills now (as last reported)", [
            ("device", "Till", "text"), ("status", "Status", "text"), ("waiting", "Sales waiting", "count"),
            ("waiting_value", "Waiting value", "ngwee"), ("reported", "Reported", "date")],
            [{"device": d.name, "status": d.status, "waiting": d.reported_waiting,
              "waiting_value": d.reported_waiting_ngwee,
              "reported": d.reported_at.isoformat() if d.reported_at else ""} for d in devices],
            note="Only as fresh as each till's last contact."),
        "review": table("Marked for a look", [("number", "Order", "text"), ("value", "Value", "ngwee"),
                                              ("by", "Taken by", "text"), ("why", "Why", "text")],
                        [{"number": o.number, "value": o.total_ngwee, "by": o.created_by, "why": o.offline_review}
                         for o in review]),
    }
    return ctx.out("offline", kpis=cards, charts=charts, tables=tables)

