"""The customer's receipt page, with no sign-in (1.48.0).

Mounted on its own: the rest of public.py (online ordering) is not switched
on, and mounting it here would switch it on.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.sales import Order

router = APIRouter(prefix="/public", tags=["public receipts"])


# ---- customer receipts (1.48.0) ------------------------------------------------
#
# Opened from the QR code on the till or the link in the receipt email. The
# token is the only key: it opens that one receipt, read-only, and nothing
# else. Amounts, items and status always come from the saved sale, never from
# the address. Answers are never cached and never indexed. A caller who tries
# many tokens is slowed down: 60 receipts a minute per address at most, and
# after 20 unknown tokens in ten minutes, nothing for a while.

import threading as _threading
import time as _time
from collections import defaultdict as _defaultdict, deque as _deque

from fastapi import Request
from fastapi.responses import JSONResponse, Response

_RECEIPT_HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow, noarchive",
                    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
_hits: dict[str, _deque] = _defaultdict(_deque)
_misses: dict[str, _deque] = _defaultdict(_deque)
_rate_lock = _threading.Lock()


def _too_many(ip: str) -> bool:
    moment = _time.time()
    with _rate_lock:
        hits, misses = _hits[ip], _misses[ip]
        while hits and hits[0] < moment - 60:
            hits.popleft()
        while misses and misses[0] < moment - 600:
            misses.popleft()
        if len(hits) >= 60 or len(misses) >= 20:
            return True
        hits.append(moment)
        if len(_hits) > 5000:      # keep memory bounded
            for key in list(_hits)[:1000]:
                _hits.pop(key, None)
        return False


def _missed(ip: str) -> None:
    with _rate_lock:
        _misses[ip].append(_time.time())


def _receipt_for(db: Session, token: str, request: Request | None):
    from app.core.net import client_ip
    from app.services import receipts
    ip = client_ip(request) if request is not None else "local"
    if _too_many(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests. Please wait a few minutes.",
                            headers=_RECEIPT_HEADERS)
    share = receipts.find_share(db, token)
    order = db.get(Order, share.order_id) if share else None
    if order is None or not receipts.eligible(order)[0]:
        _missed(ip)
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "This receipt link is not valid or has expired. Ask the restaurant for a new one.",
                            headers=_RECEIPT_HEADERS)
    return order, receipts.customer_view(db, order)


@router.get("/receipt/{token}")
def public_receipt_view(token: str, request: Request, db: Session = Depends(get_db)):
    from app.services import receipts
    _order, view = _receipt_for(db, token, request)
    db.commit()       # a receipt viewed for the first time saves its snapshot
    view["pdf_url"] = f"/api/v1/public/receipt/{token}/pdf"
    view["link"] = receipts.public_url(token)
    return JSONResponse(view, headers=_RECEIPT_HEADERS)


def receipt_pdf_response(db: Session, token: str, request: Request | None = None) -> Response:
    from app.services import receipts
    _order, view = _receipt_for(db, token, request)
    db.commit()
    body = receipts.pdf(view, receipts.public_url(token))
    return Response(body, media_type="application/pdf", headers=dict(
        _RECEIPT_HEADERS, **{"Content-Disposition": f'inline; filename="{receipts.filename(view)}"'}))


@router.get("/receipt/{token}/pdf")
def public_receipt_pdf(token: str, request: Request, download: bool = False, db: Session = Depends(get_db)):
    response = receipt_pdf_response(db, token, request)
    if download:
        response.headers["Content-Disposition"] = response.headers["Content-Disposition"].replace("inline;", "attachment;")
    return response
