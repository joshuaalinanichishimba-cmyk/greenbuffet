"""Lenco mobile money, without ever reaching Lenco.

    python -m pytest tests/test_lenco.py

The running test server has Lenco switched off, and the first test checks
that it says so. The rest run the API in this process (FastAPI's TestClient)
with Lenco switched to sandbox mode for the length of each test, and every
call to "Lenco" answered by a fake inside this file (httpx.MockTransport).
Nothing here can initiate a real payment: there is no real token, the base
address is a reserved example domain, and the transport never opens a
network connection. Orders and cashiers come from the isolated test server.
"""
import hashlib
import hmac
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import Settings, settings
from app.core.database import SessionLocal
from app.main import app
from app.models.lenco import LencoCollection
from app.models.sales import Payment
from app.services import lenco
from test_money_flows import api, cashier, drink, order, owner  # noqa: F401  (fixtures)

FAKE_TOKEN = "sandbox-test-token-" + "x" * 24
FAKE_BASE = "https://lenco-sandbox.example/access/v2"


class FakeLenco:
    """Plays Lenco: remembers each reference, answers the two documented
    endpoints, and counts the requests it was sent."""

    def __init__(self):
        self.collections: dict[str, dict] = {}
        self.initiated = 0
        self.next_status = "pending"

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "lenco-sandbox.example", "a test tried to reach somewhere other than the fake"
        assert request.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
        if request.method == "POST" and request.url.path.endswith("/collections/mobile-money"):
            body = json.loads(request.content)
            assert set(body) <= {"amount", "reference", "phone", "operator", "country", "bearer"}
            self.initiated += 1
            self.collections[body["reference"]] = {
                "id": uuid.uuid4().hex, "amount": f"{body['amount']:.2f}", "currency": "ZMW",
                "reference": body["reference"], "lencoReference": "LN" + uuid.uuid4().hex[:10],
                "type": "mobile-money", "status": self.next_status, "reasonForFailure": None,
                "mobileMoneyDetails": {"country": "zm", "phone": body["phone"], "operator": body["operator"],
                                       "operatorTransactionId": None},
            }
            return httpx.Response(200, json={"status": True, "message": "", "data": self.collections[body["reference"]]})
        if request.method == "GET" and "/collections/status/" in request.url.path:
            ref = request.url.path.rsplit("/", 1)[-1]
            if ref not in self.collections:
                return httpx.Response(404, json={"status": False, "message": "Not found"})
            return httpx.Response(200, json={"status": True, "message": "", "data": self.collections[ref]})
        return httpx.Response(404, json={"status": False, "message": "No such route"})

    def settle(self, reference, status="successful", amount=None, txn=None):
        # A fresh operator transaction number each time: a number already
        # used on another order is refused, as it must be.
        txn = txn or "MP" + uuid.uuid4().hex[:12].upper()
        self.last_txn = txn
        c = self.collections[reference]
        c["status"] = status
        c["mobileMoneyDetails"]["operatorTransactionId"] = txn if status == "successful" else None
        if amount is not None:
            c["amount"] = amount
        if status == "failed":
            c["reasonForFailure"] = "Customer declined"


@pytest.fixture
def fake(monkeypatch):
    f = FakeLenco()
    monkeypatch.setattr(settings, "LENCO_MODE", "sandbox")
    monkeypatch.setattr(settings, "LENCO_API_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(settings, "LENCO_BASE_URL", FAKE_BASE)
    monkeypatch.setattr(lenco, "TRANSPORT", httpx.MockTransport(f.handler))
    return f


@pytest.fixture
def client():
    return TestClient(app)


def h(token, key=None):
    out = {"Authorization": f"Bearer {token}"}
    if key:
        out["Idempotency-Key"] = key
    return out


def signed(body: dict, token=FAKE_TOKEN):
    raw = json.dumps(body).encode()
    key = hashlib.sha256(token.encode()).hexdigest()
    return raw, hmac.new(key.encode(), raw, hashlib.sha512).hexdigest()


def payments_for(order_id):
    with SessionLocal() as db:
        return db.scalar(select(func.count(Payment.id)).where(Payment.order_id == order_id,
                                                              Payment.is_refund.is_(False)))


def start(client, cashier, o, key=None, **extra):
    body = {"order_id": o["id"], "phone": "0971234567", "operator": "airtel", "amount_ngwee": o["total_ngwee"], **extra}
    return client.post("/api/v1/lenco/collections", headers=h(cashier["token"], key or uuid.uuid4().hex), json=body)


def test_off_on_the_test_server_and_refused_when_off(cashier, drink):  # noqa: F811
    assert api("GET", "/lenco/status", cashier["token"]).json()["enabled"] is False
    o = order(cashier["token"], drink).json()
    r = api("POST", "/lenco/collections", cashier["token"], key=True,
            json={"order_id": o["id"], "phone": "0971234567", "operator": "airtel", "amount_ngwee": 5000})
    assert r.status_code == 409
    assert api("POST", "/lenco/webhook", None, data=b"{}").status_code == 404


def test_live_mode_and_unsafe_addresses_are_refused_at_start_up():
    # pydantic wraps UnsafeSettings (a ValueError) in its ValidationError.
    with pytest.raises(ValueError, match="only allowed in production"):
        Settings(ENVIRONMENT="test", LENCO_MODE="live", LENCO_API_TOKEN=FAKE_TOKEN)
    with pytest.raises(ValueError, match="points at live Lenco"):
        Settings(ENVIRONMENT="test", LENCO_MODE="sandbox", LENCO_API_TOKEN=FAKE_TOKEN,
                 LENCO_BASE_URL="https://api.lenco.co/access/v2")
    with pytest.raises(ValueError, match="LENCO_API_TOKEN"):
        Settings(ENVIRONMENT="test", LENCO_MODE="sandbox", LENCO_API_TOKEN="", LENCO_BASE_URL=FAKE_BASE)


def test_amounts_are_converted_exactly():
    assert lenco.to_ngwee("25.50") == 2550 and lenco.to_ngwee("0.10") == 10
    assert lenco.to_ngwee("25.505") is None and lenco.to_ngwee("abc") is None
    assert lenco.kwacha_text(2550) == "25.50" and lenco.kwacha_text(5) == "0.05"


def test_a_pin_or_any_unknown_field_is_refused(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    assert start(client, cashier, o, pin="1234").status_code == 422
    assert fake.initiated == 0


def test_waiting_is_not_paid_and_the_webhook_alone_is_not_believed(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o)
    assert r.status_code == 201 and r.json()["status"] == "pending", r.text
    ref = r.json()["reference"]
    assert payments_for(o["id"]) == 0
    # Unsigned and wrongly signed notices are refused.
    raw, _ = signed({"event": "collection.successful", "data": {"reference": ref}})
    assert client.post("/api/v1/lenco/webhook", content=raw).status_code == 401
    assert client.post("/api/v1/lenco/webhook", content=raw, headers={"X-Lenco-Signature": "0" * 128}).status_code == 401
    _, wrong = signed({"event": "collection.successful", "data": {"reference": ref}}, token="another-token-" + "y" * 20)
    assert client.post("/api/v1/lenco/webhook", content=raw, headers={"X-Lenco-Signature": wrong}).status_code == 401
    # A correctly signed notice claiming success, while Lenco's status API
    # still says pending: nothing is paid.
    raw, sig = signed({"event": "collection.successful", "data": {"reference": ref, "status": "successful"}})
    assert client.post("/api/v1/lenco/webhook", content=raw, headers={"X-Lenco-Signature": sig}).status_code == 200
    assert payments_for(o["id"]) == 0
    assert client.get(f"/api/v1/lenco/collections/{r.json()['id']}", headers=h(cashier["token"])).json()["status"] == "pending"


def test_success_from_lenco_pays_the_order_once(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    fake.settle(r["reference"])
    raw, sig = signed({"event": "collection.successful", "data": {"reference": r["reference"]}})
    for _ in range(3):  # Lenco may send the notice more than once
        assert client.post("/api/v1/lenco/webhook", content=raw, headers={"X-Lenco-Signature": sig}).status_code == 200
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "successful" and checked["payment_id"]
    assert payments_for(o["id"]) == 1
    after = api("GET", f"/sales/orders/{o['id']}", cashier["token"]).json()
    assert after["status"] == "paid" and after["outstanding_ngwee"] == 0
    with SessionLocal() as db:
        p = db.get(Payment, checked["payment_id"])
        assert p.status == "confirmed" and p.reference == fake.last_txn and p.method == "airtel"
        stored = db.get(LencoCollection, r["id"])
        assert "0971234567" not in stored.last_answer and stored.phone_last4 == "4567"


def test_the_same_request_twice_asks_the_customer_once(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    key = uuid.uuid4().hex
    first, second = start(client, cashier, o, key=key), start(client, cashier, o, key=key)
    assert first.json()["id"] == second.json()["id"] and fake.initiated == 1
    # A second request with a new key, while the first still waits, is refused.
    assert start(client, cashier, o).status_code == 409


def test_a_wrong_amount_is_held_for_a_person(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    fake.settle(r["reference"], amount="5.00")
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "needs_attention"
    assert payments_for(o["id"]) == 0


def test_a_failed_collection_leaves_the_order_owing(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    fake.settle(r["reference"], status="failed")
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "failed" and "declined" in checked["reason"]
    assert payments_for(o["id"]) == 0
    assert api("GET", f"/sales/orders/{o['id']}", cashier["token"]).json()["outstanding_ngwee"] == o["total_ngwee"]


def test_money_that_arrives_after_the_order_was_paid_another_way_is_reported(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    paid = api("POST", f"/sales/orders/{o['id']}/payments", cashier["token"], key=True,
               json={"method": "cash", "amount_ngwee": o["total_ngwee"], "tendered_ngwee": o["total_ngwee"]})
    assert paid.status_code == 200
    fake.settle(r["reference"])
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "needs_attention" and "could not be put on the order" in checked["reason"]
    assert payments_for(o["id"]) == 1


def test_two_checks_at_the_same_moment_write_one_payment(fake, client, cashier, drink):  # noqa: F811
    """The webhook and the till's Check can arrive together. The row lock
    and the idempotency key mean only one payment is written."""
    import threading

    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    fake.settle(r["reference"])
    answer = fake.collections[r["reference"]]
    errors = []

    def check():
        try:
            with SessionLocal() as db:
                lenco.apply(db, r["id"], dict(answer))
        except Exception as problem:  # noqa: BLE001  (reported below, not hidden)
            errors.append(problem)

    threads = [threading.Thread(target=check) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    assert payments_for(o["id"]) == 1
    with SessionLocal() as db:
        assert db.get(LencoCollection, r["id"]).status == "successful"
