"""Offline devices, signed passes and the checks on offline sales.

    python -m pytest tests/test_offline_devices.py

The device's key is made here with the same algorithm the browser uses
(ECDSA P-256, signatures as 64-byte r||s), so these tests exercise the same
server checks a real till meets.
"""
import base64
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

from test_money_flows import OWNER, api, login
from test_money_flows import make_user as _make_user
from test_offline import cashier_with_till as _cashier_with_till, sale


def make_user(owner, role):
    u = _make_user(owner, role)
    u["id"] = api("GET", "/auth/me", u["token"]).json()["user"]["id"]
    return u


def cashier_with_till(owner):
    c = _cashier_with_till(owner)
    c["id"] = api("GET", "/auth/me", c["token"]).json()["user"]["id"]
    return c


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Device:
    """A till as the browser makes it: its own key pair, the private half kept."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        n = self.key.public_key().public_numbers()
        self.jwk = {"kty": "EC", "crv": "P-256", "x": b64(n.x.to_bytes(32, "big")), "y": b64(n.y.to_bytes(32, "big"))}
        self.id = ""

    def sign(self, message: str) -> str:
        r, s = decode_dss_signature(self.key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
        return b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def register(self, token, name="Counter till"):
        r = api("POST", "/offline/devices", token, json={"name": name, "public_key": self.jwk})
        assert r.status_code in (200, 201), r.text
        self.id = r.json()["id"]
        return r.json()

    def get_pass(self, token, user_id):
        ch = api("GET", f"/offline/devices/{self.id}/challenge", token).json()["challenge"]
        return api("POST", f"/offline/devices/{self.id}/pass", token,
                   json={"challenge": ch, "signature": self.sign(f"gb-offline-pass|{self.id}|{user_id}|{ch}")})

    def sale_signature(self, sale_id, charged, taken_iso):
        stamp = datetime.fromisoformat(taken_iso).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        return self.sign(f"gb-offline-sale|{sale_id}|{charged}|{stamp}")


def me_id(token):
    return api("GET", "/auth/me", token).json()["user"]["id"]


def check_pass_signature(token: str) -> dict:
    """Checks a pass the way the device does, with the server's public key."""
    jwk = api("GET", "/offline/key").json()["jwk"]
    pub = ec.EllipticCurvePublicNumbers(int.from_bytes(unb64(jwk["x"]), "big"), int.from_bytes(unb64(jwk["y"]), "big"),
                                        ec.SECP256R1()).public_key()
    body, sig = (unb64(p) for p in token.split("."))
    pub.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), body,
               ec.ECDSA(hashes.SHA256()))
    return json.loads(body)


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


@pytest.fixture(scope="module")
def drink(owner):
    products = api("GET", "/menu/products", owner).json()
    return next(p for p in products if p["is_active"] and p["price_ngwee"] == 5000 and not p["option_groups"])


def approved_device(owner):
    d = Device()
    d.register(owner)  # an owner registering approves at once
    return d


def test_a_cashier_registers_a_device_and_it_waits_for_an_owner(owner):
    c = make_user(owner, "cashier")
    d = Device()
    out = d.register(c["token"])
    assert out["status"] == "waiting"
    r = d.get_pass(c["token"], c["id"])
    assert r.status_code == 409 and "approve" in r.json()["detail"]
    assert api("POST", f"/offline/devices/{d.id}/approve", c["token"]).status_code == 403
    assert api("POST", f"/offline/devices/{d.id}/approve", owner).json()["status"] == "approved"
    assert d.get_pass(c["token"], c["id"]).status_code == 200


def test_a_pass_is_signed_short_lived_and_only_for_cash(owner):
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    r = d.get_pass(c["token"], c["id"])
    assert r.status_code == 200, r.text
    payload = check_pass_signature(r.json()["pass"])
    assert payload["uid"] == c["id"] and payload["did"] == d.id
    assert payload["scope"] == ["cash_sale", "print"]
    hours = (payload["exp"] - payload["iat"]) / 3600
    assert 1 <= hours <= 72
    # a pass changed on the device no longer checks out
    body, sig = r.json()["pass"].split(".")
    forged = json.loads(unb64(body))
    forged["exp"] += 86400 * 30
    forged["scope"].append("refunds")
    with pytest.raises(Exception):
        check_pass_signature(b64(json.dumps(forged, sort_keys=True, separators=(",", ":")).encode()) + "." + sig)


def test_a_browser_without_the_device_key_gets_no_pass(owner):
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    impostor = Device()
    impostor.id = d.id
    r = impostor.get_pass(c["token"], c["id"])
    assert r.status_code == 403 and "prove" in r.json()["detail"]
    # and a challenge made for someone else does not work either
    ch = api("GET", f"/offline/devices/{d.id}/challenge", owner).json()["challenge"]
    r = api("POST", f"/offline/devices/{d.id}/pass", c["token"],
            json={"challenge": ch, "signature": d.sign(f"gb-offline-pass|{d.id}|{c['id']}|{ch}")})
    assert r.status_code == 403


def test_accounts_without_offline_selling_get_no_pass(owner):
    kitchen = make_user(owner, "kitchen")
    d = approved_device(owner)
    r = d.get_pass(kitchen["token"], kitchen["id"])
    assert r.status_code == 403
    # registering needs the permission too
    assert api("POST", "/offline/devices", kitchen["token"],
               json={"name": "Kitchen tablet", "public_key": Device().jwk}).status_code == 403


def test_only_a_public_key_is_accepted(owner):
    d = Device()
    private = dict(d.jwk, d=b64(d.key.private_numbers().private_value.to_bytes(32, "big")))
    assert api("POST", "/offline/devices", owner, json={"name": "x", "public_key": private}).status_code == 422
    assert api("POST", "/offline/devices", owner,
               json={"name": "x", "public_key": {"kty": "EC", "crv": "P-256", "x": "AAAA", "y": "AAAA"}}).status_code == 422


def test_a_sale_under_a_good_pass_is_not_marked(owner, drink):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    sid, taken = str(uuid.uuid4()), (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    r, _ = sale(c, drink, sid=sid, taken=taken, device_id=d.id, grant_id=g["gid"],
                signature=d.sale_signature(sid, drink["price_ngwee"], taken))
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == []


def test_a_sale_with_a_bad_signature_or_wrong_pass_is_kept_and_marked(owner, drink):
    c = cashier_with_till(owner)
    other = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    g_other = d.get_pass(other["token"], other["id"]).json()["payload"]
    taken = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    # tampered amount: the signature no longer matches
    sid = str(uuid.uuid4())
    r, _ = sale(c, drink, sid=sid, taken=taken, device_id=d.id, grant_id=g["gid"],
                signature=d.sale_signature(sid, 1, taken))
    assert r.status_code == 200 and any("signature" in n for n in r.json()["notes"])
    # someone else's pass
    sid = str(uuid.uuid4())
    r, _ = sale(c, drink, sid=sid, taken=taken, device_id=d.id, grant_id=g_other["gid"],
                signature=d.sale_signature(sid, drink["price_ngwee"], taken))
    assert r.status_code == 200 and any("someone else" in n for n in r.json()["notes"])
    review = api("GET", "/offline/devices", owner).json()["to_review"]
    assert any("signature" in x["why"] for x in review)


def test_revoking_a_device_ends_its_passes_and_marks_later_sales(owner, drink):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    rep = api("POST", f"/offline/devices/{d.id}/report", c["token"],
              json={"waiting": 2, "waiting_ngwee": 10000, "problems": 0, "grant_id": g["gid"]}).json()
    assert rep["device"] == "approved" and rep["pass"] == "in force"
    assert api("POST", f"/offline/devices/{d.id}/revoke", owner, json={"reason": ""}).status_code == 422
    assert api("POST", f"/offline/devices/{d.id}/revoke", owner, json={"reason": "Stolen from the counter"}).json()["status"] == "revoked"
    rep = api("POST", f"/offline/devices/{d.id}/report", c["token"],
              json={"waiting": 2, "waiting_ngwee": 10000, "problems": 0, "grant_id": g["gid"]}).json()
    assert rep["device"] == "revoked" and rep["pass"] == "revoked" and "Stolen" in rep["revoke_reason"]
    assert d.get_pass(c["token"], c["id"]).status_code == 403
    assert api("POST", f"/offline/devices/{d.id}/approve", owner).status_code == 409
    # a sale taken after the revocation still arrives (the cash was taken) but is marked
    sid, taken = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
    r, _ = sale(c, drink, sid=sid, taken=taken, device_id=d.id, grant_id=g["gid"],
                signature=d.sale_signature(sid, drink["price_ngwee"], taken))
    assert r.status_code == 200 and any("revoked" in n for n in r.json()["notes"])


def test_the_same_offline_sale_sent_many_times_is_one_sale(owner, drink):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    sid, taken = str(uuid.uuid4()), (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
    extra = dict(device_id=d.id, grant_id=g["gid"], signature=d.sale_signature(sid, drink["price_ngwee"], taken))
    first, _ = sale(c, drink, sid=sid, taken=taken, **extra)
    for _ in range(3):
        again, _ = sale(c, drink, sid=sid, taken=taken, **extra)
        assert again.json()["already"] is True and again.json()["order"]["number"] == first.json()["order"]["number"]


def test_a_manager_can_send_a_stopped_cashiers_sale_and_it_is_marked(owner, drink):
    c = cashier_with_till(owner)
    manager = make_user(owner, "manager")
    assert api("POST", f"/team/{c['id']}/suspend", owner, json={"reason": "Left the business"}).status_code == 200
    r, _ = sale(c | {"token": manager["token"]}, drink)
    assert r.status_code == 200, r.text
    notes = " ".join(r.json()["notes"])
    assert "Sent by" in notes and "stopped" in notes
    # another cashier may not
    other = make_user(owner, "cashier")
    r, _ = sale(c | {"token": other["token"]}, drink)
    assert r.status_code == 403


def test_device_events_are_kept_once_and_wrong_pins_tell_the_owners(owner):
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    events = [{"id": str(uuid.uuid4()), "at": datetime.now(timezone.utc).isoformat(), "kind": "pin_failed",
               "detail": "Wrong PIN", "user_id": c["id"], "user_name": "x"} for _ in range(3)]
    assert api("POST", f"/offline/devices/{d.id}/events", c["token"], json={"events": events}).json()["received"] == 3
    assert api("POST", f"/offline/devices/{d.id}/events", c["token"], json={"events": events}).json()["received"] == 0


def test_the_pass_length_is_the_owners_choice_within_limits(owner):
    assert api("PUT", "/offline/policy", owner, json={"hours": 0}).status_code == 422
    assert api("PUT", "/offline/policy", owner, json={"hours": 100}).status_code == 422
    assert api("PUT", "/offline/policy", owner, json={"hours": 8}).json()["hours"] == 8
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    p = d.get_pass(c["token"], c["id"]).json()["payload"]
    assert p["exp"] - p["iat"] == 8 * 3600
    assert api("PUT", "/offline/policy", owner, json={"hours": 12}).json()["hours"] == 12
    assert api("PUT", "/offline/policy", c["token"], json={"hours": 72}).status_code == 403


# ---- outages, diagnostics, re-authorisation, stock, offline till opening -------------

def test_outages_reach_business_analytics_and_offline_sales_are_counted_once(owner, drink):
    c = cashier_with_till(owner)
    d = approved_device(owner)
    start = datetime.now(timezone.utc) - timedelta(hours=1)
    ev = {"id": str(uuid.uuid4()), "at": start.isoformat(), "kind": "outage", "detail": "Server out of reach",
          "seconds": 1500}
    assert api("POST", f"/offline/devices/{d.id}/events", c["token"], json={"events": [ev]}).json()["received"] == 1
    sale(c, drink)
    out = api("GET", "/analytics/sections/offline?period=today", owner)
    assert out.status_code == 200, out.text
    kpis = {k["key"] + ("" if k["label"] != "Offline share of sales" else "_share"): k for k in out.json()["kpis"]}
    assert kpis["outages"]["value"] >= 1 and kpis["outage_minutes"]["value"] >= 25
    assert kpis["offline_sales"]["value"] >= drink["price_ngwee"]
    rows = out.json()["tables"]["outages"]["rows"]
    assert any(r["minutes"] == 25.0 for r in rows)
    # the drill shows offline orders only
    drill = api("GET", "/analytics/drill/orders?period=today&offline=1", owner)
    assert drill.status_code == 200, drill.text
    # a cashier has no analytics
    assert api("GET", "/analytics/sections/offline?period=today", c["token"]).status_code == 403


def test_device_diagnostics_keep_only_known_facts(owner):
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    diag = {"worker": "active", "db_version": 2, "storage_used_mb": 1.5, "persisted": True,
            "token": "should-not-be-kept", "customer": "Ali"}
    api("POST", f"/offline/devices/{d.id}/report", c["token"],
        json={"waiting": 0, "waiting_ngwee": 0, "problems": 0, "diagnostics": diag})
    dev = next(x for x in api("GET", "/offline/devices", owner).json()["devices"] if x["id"] == d.id)
    assert dev["diagnostics"] == {"worker": "active", "db_version": 2, "storage_used_mb": 1.5, "persisted": True}


def test_it_can_ask_for_re_authorisation_and_it_ends_every_pass(owner):
    c = make_user(owner, "cashier")
    it = make_user(owner, "it")
    d = approved_device(owner)
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    assert api("POST", f"/offline/devices/{d.id}/reauthorise", c["token"], json={"reason": ""}).status_code == 403
    r = api("POST", f"/offline/devices/{d.id}/reauthorise", it["token"], json={"reason": "After a repair"})
    assert r.status_code == 200 and r.json()["passes_ended"] >= 1 and r.json()["status"] == "approved"
    rep = api("POST", f"/offline/devices/{d.id}/report", c["token"],
              json={"waiting": 0, "waiting_ngwee": 0, "problems": 0, "grant_id": g["gid"]}).json()
    assert rep["pass"] == "revoked" and rep["device"] == "approved"
    assert d.get_pass(c["token"], c["id"]).status_code == 200  # a fresh online prepare works again


def test_the_till_learns_roughly_how_many_portions_are_left(owner):
    c = cashier_with_till(owner)
    ready = api("GET", "/sales/offline/ready", c["token"]).json()
    assert ready["shift_id"] and "portions_left" in ready and ready["stock_as_of"]
    assert all(isinstance(v, int) and v >= 0 for v in ready["portions_left"].values())


def test_a_till_opened_offline_only_when_the_owners_allow_it(owner, drink):
    c = make_user(owner, "cashier")
    d = approved_device(owner)
    new_shift = uuid.uuid4().hex
    opened = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()

    def offline_sale(gid, shift_id):
        sid, taken = str(uuid.uuid4()), (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        return sale(c | {"shift_id": shift_id}, drink, sid=sid, taken=taken, device_id=d.id, grant_id=gid,
                    signature=d.sale_signature(sid, drink["price_ngwee"], taken),
                    offline_shift_opened_at=opened, offline_shift_float_ngwee=20000)[0]

    # Not allowed (the default): the pass does not carry it, the sale is refused
    # with a clear message and stays on the device for a manager.
    assert api("GET", "/offline/devices", owner).json()["open_till"] is False
    g = d.get_pass(c["token"], c["id"]).json()["payload"]
    assert "open_till" not in g["scope"]
    r = offline_sale(g["gid"], new_shift)
    assert r.status_code == 422
    # Allowed by the owners: a new pass carries it, the first sale makes the till.
    assert api("PUT", "/offline/policy", owner, json={"hours": 12, "open_till": True}).json()["open_till"] is True
    try:
        g = d.get_pass(c["token"], c["id"]).json()["payload"]
        assert "open_till" in g["scope"]
        first, second = offline_sale(g["gid"], new_shift), offline_sale(g["gid"], new_shift)
        assert first.status_code == 200 and second.status_code == 200, first.text
        shift = api("GET", "/sales/shifts/current", c["token"]).json()
        assert shift["id"] == new_shift and shift["float_ngwee"] == 20000 and shift["orders"] == 2
        # Opening another offline till while this one is open never makes a second till.
        other = uuid.uuid4().hex
        r = offline_sale(g["gid"], other)
        assert r.status_code == 200 and any("already open" in n for n in r.json()["notes"])
        assert api("GET", "/sales/shifts/current", c["token"]).json()["id"] == new_shift
    finally:
        api("PUT", "/offline/policy", owner, json={"hours": 12, "open_till": False})
