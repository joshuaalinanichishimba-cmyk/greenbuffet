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


def _backdate(collection_id, seconds=200):
    """Makes a waiting request look old, as if the customer had been given
    time to answer."""
    from datetime import datetime, timedelta, timezone
    with SessionLocal() as db:
        c = db.get(LencoCollection, collection_id)
        c.created_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        db.commit()


def test_no_other_money_while_the_phone_is_being_asked(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    cash = {"method": "cash", "amount_ngwee": o["total_ngwee"], "tendered_ngwee": o["total_ngwee"]}
    refused = api("POST", f"/sales/orders/{o['id']}/payments", cashier["token"], key=True, json=cash)
    assert refused.status_code == 409 and "waiting on the customer's phone" in refused.json()["detail"]
    # Nor can the order be cancelled from under it.
    gone = api("POST", f"/sales/orders/{o['id']}/cancel", cashier["token"], json={"reason": "customer left"})
    assert gone.status_code in (403, 409)
    if gone.status_code == 409:
        assert "waiting" in gone.json()["detail"]
    assert payments_for(o["id"]) == 0


def test_stopping_too_soon_is_refused_then_frees_the_till(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    early = client.post(f"/api/v1/lenco/collections/{r['id']}/stop", headers=h(cashier["token"]))
    assert early.status_code == 409 and "a little longer" in early.json()["detail"]
    _backdate(r["id"])
    stopped = client.post(f"/api/v1/lenco/collections/{r['id']}/stop", headers=h(cashier["token"]))
    assert stopped.status_code == 200 and stopped.json()["status"] == "abandoned"
    # Lenco still says pending on the next check: it stays stopped and does
    # not block the till again.
    assert client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()["status"] == "abandoned"
    # A new request can now be sent, for example to the right number.
    again = start(client, cashier, o)
    assert again.status_code == 201 and again.json()["id"] != r["id"]


def test_money_that_arrives_after_the_order_was_paid_another_way_is_reported(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    _backdate(r["id"])
    assert client.post(f"/api/v1/lenco/collections/{r['id']}/stop", headers=h(cashier["token"])).json()["status"] == "abandoned"
    paid = api("POST", f"/sales/orders/{o['id']}/payments", cashier["token"], key=True,
               json={"method": "cash", "amount_ngwee": o["total_ngwee"], "tendered_ngwee": o["total_ngwee"]})
    assert paid.status_code == 200, paid.text
    # The customer approves on their phone after all: never a second payment
    # on the order, and a person is told so the money can go back.
    fake.settle(r["reference"])
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "needs_attention" and "could not be put on the order" in checked["reason"]
    assert payments_for(o["id"]) == 1


def test_a_late_approval_after_stopping_still_pays_an_owing_order(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    _backdate(r["id"])
    client.post(f"/api/v1/lenco/collections/{r['id']}/stop", headers=h(cashier["token"]))
    fake.settle(r["reference"])
    checked = client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()
    assert checked["status"] == "successful" and payments_for(o["id"]) == 1


def test_the_number_decides_the_network(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    wrong = start(client, cashier, o, phone="0961234567", operator="airtel")
    assert wrong.status_code == 422 and "MTN" in wrong.json()["detail"]
    landline = start(client, cashier, o, phone="0211234567", operator="airtel")
    assert landline.status_code == 422 and "not a Zambian mobile money number" in landline.json()["detail"]
    short = start(client, cashier, o, phone="097123", operator="airtel")
    assert short.status_code == 422
    assert fake.initiated == 0
    for number, network in (("0971234567", "airtel"), ("0771234567", "airtel"), ("260961234567", "mtn"),
                            ("076 123 4567", "mtn"), ("0951234567", "zamtel"), ("+260751234567", "zamtel")):
        got = client.get("/api/v1/lenco/network", params={"phone": number}, headers=h(cashier["token"])).json()
        assert got["network"] == network, number
    ok = start(client, cashier, o, phone="0961234567", operator="mtn")
    assert ok.status_code == 201 and fake.initiated == 1


def test_more_than_owed_and_an_already_paid_order_are_refused(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    assert start(client, cashier, o, amount_ngwee=o["total_ngwee"] + 1).status_code == 422
    assert start(client, cashier, o, amount_ngwee=0).status_code == 422
    r = start(client, cashier, o).json()
    fake.settle(r["reference"])
    assert client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()["status"] == "successful"
    again = start(client, cashier, o)
    assert again.status_code == 422 and fake.initiated == 1
    assert payments_for(o["id"]) == 1


def test_a_declined_prompt_lets_the_cashier_try_again(fake, client, cashier, drink):  # noqa: F811
    o = order(cashier["token"], drink).json()
    r = start(client, cashier, o).json()
    fake.settle(r["reference"], status="failed")
    assert client.get(f"/api/v1/lenco/collections/{r['id']}", headers=h(cashier["token"])).json()["status"] == "failed"
    second = start(client, cashier, o).json()
    fake.settle(second["reference"])
    assert client.get(f"/api/v1/lenco/collections/{second['id']}", headers=h(cashier["token"])).json()["status"] == "successful"
    assert payments_for(o["id"]) == 1


def test_lenco_out_of_reach_keeps_the_request_and_a_check_finishes_it(fake, client, cashier, drink, monkeypatch):  # noqa: F811
    o = order(cashier["token"], drink).json()
    real = fake.handler

    def down(request):
        raise httpx.ConnectError("no route", request=request)
    monkeypatch.setattr(lenco, "TRANSPORT", httpx.MockTransport(down))
    key = uuid.uuid4().hex
    r = start(client, cashier, o, key=key)
    assert r.status_code == 502 and "request is kept" in r.json()["detail"]
    assert payments_for(o["id"]) == 0
    # Lenco is back. Lenco never got it, so the till sends the same request
    # again with the same key, which finds the kept one instead of a second.
    monkeypatch.setattr(lenco, "TRANSPORT", httpx.MockTransport(real))
    with SessionLocal() as db:
        kept = db.scalar(select(LencoCollection).where(LencoCollection.order_id == o["id"]))
        assert kept.status == "requested"
    same = start(client, cashier, o, key=key)
    assert same.status_code == 201 and same.json()["id"] == kept.id
    assert same.json()["status"] == "pending" and fake.initiated == 1
    fake.settle(same.json()["reference"])
    assert client.get(f"/api/v1/lenco/collections/{kept.id}", headers=h(cashier["token"])).json()["status"] == "successful"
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
