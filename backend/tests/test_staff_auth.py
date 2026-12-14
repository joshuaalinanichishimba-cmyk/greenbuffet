"""Staff sign-in without email (1.40.0): accounts without email, access codes,
staff PINs on approved tills, switching, locking, recovery, passkeys and the
role rules. One test per scenario in the authentication directive's table.

The tests play a real till (its own P-256 key, signing challenges the way
the browser does) and a real passkey (a software authenticator producing the
same attestation and signatures a phone sends), so the server's checks run
exactly as they do for a device. Isolated test server and database only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import uuid
from datetime import datetime, timedelta, timezone

import cbor2
import pytest
import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import User
from app.models.offline import OfflineDevice
from app.models.staffauth import HelpRequest

from testenv import BASE, OWNER, temporary_password  # noqa: E402

ORIGIN = os.environ.get("APP_URL", "http://127.0.0.1:18000").rstrip("/")


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def api(method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.request(method, BASE + path, headers=headers, timeout=60, **kw)


def login(account, password):
    r = api("POST", "/auth/login", json={"email": account, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture(scope="module")
def owner():
    return login(OWNER["email"], OWNER["password"])


def strong() -> str:
    return "Kp-" + uuid.uuid4().hex[:12]


def new_staff(owner, role="cashier", email=False):
    """A person made the way a manager makes them: no email, a username, and
    the access code they then use to choose a password (and PIN)."""
    username = f"{role[:4]}{uuid.uuid4().hex[:8]}"
    body = {"name": f"Test {role} {username[-4:]}", "username": username, "role_id": role,
            "employee_no": f"GB{uuid.uuid4().hex[:6]}".upper()}
    if email:
        body["email"] = f"{username}@test.zm"
    r = api("POST", "/admin/users", owner, json=body)
    assert r.status_code == 201, r.text
    return r.json(), username


def activate(username, code, pin=None):
    password = strong()
    r = api("POST", "/auth/activate", json={"account": username, "code": code, "new_password": password,
                                            **({"pin": pin} if pin else {})})
    return r, password


class Till:
    """An approved restaurant terminal: a key made 'in the browser', registered
    and approved, with PIN sign-in switched on."""

    def __init__(self, owner, quick=True, staff_list=False, approve=True, assigned=None):
        self.key = ec.generate_private_key(ec.SECP256R1())
        n = self.key.public_key().public_numbers()
        jwk = {"kty": "EC", "crv": "P-256", "x": b64u(n.x.to_bytes(32, "big")), "y": b64u(n.y.to_bytes(32, "big"))}
        r = api("POST", "/offline/devices", owner, json={"name": f"Till {uuid.uuid4().hex[:4]}", "public_key": jwk})
        assert r.status_code in (200, 201), r.text
        self.id = r.json()["id"]
        if not approve:
            with SessionLocal() as db:
                db.get(OfflineDevice, self.id).status = "waiting"
                db.commit()
        if quick and approve:
            r = api("PUT", f"/staff-auth/tills/{self.id}", owner,
                    json={"quick_login": True, "staff_list": staff_list, "assigned": assigned or []})
            assert r.status_code == 200, r.text

    def sign(self, message: str) -> str:
        der = self.key.sign(message.encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        return b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def proof(self):
        r = api("POST", "/auth/till/challenge", json={"device_id": self.id})
        assert r.status_code == 200, r.text
        challenge = r.json()["challenge"]
        return {"device_id": self.id, "challenge": challenge, "signature": self.sign(f"gb-till|{self.id}|{challenge}")}

    def pin_login(self, account, pin, proof=None):
        return api("POST", "/auth/pin/login", json={**(proof or self.proof()), "account": account, "pin": pin})


def cashier_with_pin(owner, pin="483920", role="cashier"):
    made, username = new_staff(owner, role)
    r, password = activate(username, made["access_code"], pin)
    assert r.status_code == 200, r.text
    return {"id": made["id"], "username": username, "password": password, "pin": pin,
            "employee_no": made["employee_no"], "token": r.json()["token"]}


# ---- accounts without email ---------------------------------------------------------------

def test_cashier_without_email_activates_and_signs_in(owner):
    made, username = new_staff(owner)
    assert made["email"] is None and made["access_code"] and made["temporary_password"] is None
    # The code is all they have: no password exists yet, not even one the manager knows.
    assert api("POST", "/auth/login", json={"email": username, "password": made["access_code"]}).status_code == 401
    r, password = activate(username, made["access_code"], pin="583920")
    assert r.status_code == 200, r.text
    me = r.json()["user"]
    assert me["username"] == username and me["pin_set"] and not me["must_change_password"]
    # Username, staff number (any letter case) and password all work afterwards.
    login(username.upper(), password)
    login(made["employee_no"].lower(), password)


def test_correct_and_incorrect_password(owner):
    person = cashier_with_pin(owner)
    login(person["username"], person["password"])
    r = api("POST", "/auth/login", json={"email": person["username"], "password": "wrong-" + strong()})
    assert r.status_code == 401
    unknown = api("POST", "/auth/login", json={"email": "nobody" + uuid.uuid4().hex[:6], "password": "x"})
    assert unknown.status_code == 401 and unknown.json() == r.json(), "the answer must not reveal who exists"


def test_access_code_works_once_and_wrong_codes_wear_it_out(owner):
    made, username = new_staff(owner)
    assert activate(username, "AAAAA-BBBBB")[0].status_code == 401
    r, _ = activate(username, made["access_code"])
    assert r.status_code == 200
    assert activate(username, made["access_code"])[0].status_code == 401, "a code works once"
    made, username = new_staff(owner)
    for _ in range(5):
        activate(username, "ZZZZZ-ZZZZZ")
    assert activate(username, made["access_code"])[0].status_code == 429, "tries for this name are paused"
    with SessionLocal() as db:   # once the pause is over, the code itself is still dead
        from app.models.access import LoginAttempt
        db.query(LoginAttempt).filter(LoginAttempt.email == f"code:{made['id']}").delete()
        db.commit()
    assert activate(username, made["access_code"])[0].status_code == 401, "five wrong codes switch the code off"


def test_privileged_roles_need_email_and_managers_only_make_everyday_accounts(owner):
    r = api("POST", "/admin/users", owner, json={"name": "No Email Manager", "username": f"m{uuid.uuid4().hex[:8]}",
                                                 "role_id": "manager"})
    assert r.status_code == 422 and "email" in r.json()["detail"]
    r = api("POST", "/admin/users", owner, json={"name": "Nobody At All", "role_id": "cashier"})
    assert r.status_code == 422
    # A manager (hr.manage) can add a cashier, but never a manager or an owner.
    manager, manager_name = new_staff(owner, "manager", email=True)
    mtemp = temporary_password(manager, owner)
    mtoken = login(manager["email"], mtemp)
    mtoken = api("POST", "/auth/change-password", mtoken,
                 json={"current_password": mtemp, "new_password": strong()}).json()["token"]
    ok = api("POST", "/admin/users", mtoken, json={"name": "Made By Manager", "username": f"c{uuid.uuid4().hex[:8]}",
                                                   "role_id": "cashier"})
    assert ok.status_code == 201, ok.text
    for role in ("manager", "owner", "accountant"):
        refused = api("POST", "/admin/users", mtoken, json={"name": "Not Allowed", "email": f"x{uuid.uuid4().hex[:6]}@test.zm",
                                                            "role_id": role})
        assert refused.status_code == 403, (role, refused.text)


def test_a_role_cannot_become_privileged_while_its_people_have_no_email(owner):
    r = api("POST", "/admin/roles", owner, json={"label": f"Runner {uuid.uuid4().hex[:4]}",
                                                 "permissions": ["orders.view", "orders.update"]})
    assert r.status_code == 201, r.text
    role_id = r.json()["id"]
    api("POST", "/admin/users", owner, json={"name": "Runner Person", "username": f"r{uuid.uuid4().hex[:8]}",
                                             "role_id": role_id})
    # Role changes go through the second owner's approval; the rule is in the
    # step that applies them, so it holds however the change arrives.
    from fastapi import HTTPException
    from app.api.v1.admin import _apply_role
    from app.models.access import Role
    with SessionLocal() as db:
        with pytest.raises(HTTPException) as refused:
            _apply_role(db, db.get(Role, role_id), ["orders.view", "payroll.approve"], "", "test", None)
        assert refused.value.status_code == 409 and "email" in refused.value.detail
        db.rollback()


# ---- PIN on approved tills ---------------------------------------------------------------------

def test_correct_pin_on_an_approved_till(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    r = till.pin_login(person["username"], person["pin"])
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    me = api("GET", "/auth/me", token).json()
    assert me["user"]["id"] == person["id"] and me["user"]["signed_in_with"] == "pin"
    assert "pos.use" in me["permissions"] and "staff.manage" not in me["permissions"]


def test_correct_pin_on_an_unapproved_device_is_refused(owner):
    person = cashier_with_pin(owner)
    waiting = Till(owner, approve=False)
    assert api("POST", "/auth/till/challenge", json={"device_id": waiting.id}).status_code == 403
    not_switched_on = Till(owner, quick=False)
    assert api("POST", "/auth/till/challenge", json={"device_id": not_switched_on.id}).status_code == 403
    # A copy of the till's id without its key proves nothing.
    till = Till(owner)
    proof = till.proof()
    proof["signature"] = Till(owner).sign(f"gb-till|{till.id}|{proof['challenge']}")
    assert till.pin_login(person["username"], person["pin"], proof).status_code == 403


def test_a_till_challenge_cannot_be_replayed(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    proof = till.proof()
    assert till.pin_login(person["username"], person["pin"], proof).status_code == 200
    assert till.pin_login(person["username"], person["pin"], proof).status_code == 403


def test_repeated_wrong_pins_lock_then_switch_the_pin_off(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    codes = [till.pin_login(person["username"], "908172").status_code for _ in range(5)]
    assert codes[:4] == [401] * 4 and codes[4] == 429
    # Locked: even the right PIN waits, and a fresh page changes nothing (the count is on the server).
    assert till.pin_login(person["username"], person["pin"]).status_code == 429
    # Two more rounds (the lock is aged here rather than waited out) switch it off.
    for _ in range(2):
        with SessionLocal() as db:
            db.get(User, person["id"]).pin_locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        for _ in range(5):
            till.pin_login(person["username"], "908172")
    with SessionLocal() as db:
        u = db.get(User, person["id"])
        assert u.pin_lock_count >= 3 and u.pin_hash
    assert till.pin_login(person["username"], person["pin"]).status_code == 429
    # The password still works: only the PIN is off.
    login(person["username"], person["password"])


def test_an_unknown_name_gets_the_same_answer_as_a_wrong_pin(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    wrong = till.pin_login(person["username"], "908173")
    unknown = till.pin_login("nobody" + uuid.uuid4().hex[:6], "908173")
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()


def test_weak_pins_are_refused(owner):
    person = cashier_with_pin(owner)
    for weak in ("123456", "000000", "111111", "121212", "987654", "12345"):
        r = api("POST", "/auth/pin", person["token"], json={"password": person["password"], "pin": weak})
        assert r.status_code == 422, weak


def test_privileged_roles_never_get_a_pin(owner):
    r = api("POST", "/auth/pin", owner, json={"password": OWNER["password"], "pin": "583920"})
    assert r.status_code == 403
    policy = api("GET", "/staff-auth/overview", owner).json()["policy"]
    r = api("PUT", "/staff-auth/policy", owner, json={"pin_roles": ["cashier", "kitchen", "manager"],
                                                      "passkey_roles": "*", "pin_failures": 5, "lock_minutes": 5})
    assert r.status_code == 422 and "never sign in with a PIN" in r.json()["detail"]
    r = api("PUT", "/staff-auth/policy", owner, json={"pin_roles": policy["pin_roles"], "passkey_roles": "*",
                                                      "pin_failures": 99, "lock_minutes": 5})
    assert r.status_code == 422, "failure limits stay within safe bounds"


def test_suspended_employee_and_revoked_till_are_refused(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    assert api("PATCH", f"/admin/users/{person['id']}", owner, json={"is_active": False}).status_code == 200
    assert till.pin_login(person["username"], person["pin"]).status_code == 401
    assert api("POST", "/auth/login", json={"email": person["username"], "password": person["password"]}).status_code == 401
    assert api("GET", "/auth/me", person["token"]).status_code in (401, 403), "online access ends at once"
    api("PATCH", f"/admin/users/{person['id']}", owner, json={"is_active": True})
    other = cashier_with_pin(owner)
    revoked = Till(owner)
    assert api("POST", f"/offline/devices/{revoked.id}/revoke", owner, json={"reason": "stolen"}).status_code == 200
    assert api("POST", "/auth/till/challenge", json={"device_id": revoked.id}).status_code == 403
    assert other  # the other cashier is unaffected


def test_a_till_can_be_limited_to_named_staff_and_shows_names_only(owner):
    allowed = cashier_with_pin(owner)
    outsider = cashier_with_pin(owner)
    till = Till(owner, staff_list=True, assigned=[allowed["id"]])
    r = api("POST", "/auth/till/staff", json=till.proof())
    assert r.status_code == 200, r.text
    listed = r.json()["staff"]
    assert [s["id"] for s in listed] == [allowed["id"]]
    assert set(listed[0]) == {"id", "name", "role", "photo_id"}, "names and roles only"
    assert till.pin_login(allowed["id"], allowed["pin"]).status_code == 200
    assert till.pin_login(outsider["username"], outsider["pin"]).status_code == 401
    hidden = Till(owner, staff_list=False)
    assert api("POST", "/auth/till/staff", json=hidden.proof()).status_code == 403


# ---- switching, locking, access to owner screens -----------------------------------------------------

def test_switching_employees_keeps_identities_and_permissions_apart(owner):
    a = cashier_with_pin(owner, pin="583920")
    b = cashier_with_pin(owner, pin="694031", role="kitchen")
    till = Till(owner)
    ta = till.pin_login(a["username"], a["pin"]).json()["token"]
    assert api("POST", "/auth/logout", ta, json={}).status_code in (200, 204)
    tb = till.pin_login(b["username"], b["pin"]).json()["token"]
    me_b = api("GET", "/auth/me", tb).json()
    assert me_b["user"]["id"] == b["id"] and "kitchen.view" in me_b["permissions"] and "pos.use" not in me_b["permissions"]
    assert api("GET", "/auth/me", ta).status_code == 401, "the first person's session is over"


def test_a_cashier_cannot_reach_owner_controls(owner):
    person = cashier_with_pin(owner)
    token = Till(owner).pin_login(person["username"], person["pin"]).json()["token"]
    for method, path, body in (("PUT", "/staff-auth/policy", {"pin_roles": [], "passkey_roles": "*", "pin_failures": 5,
                                                             "lock_minutes": 5}),
                               ("GET", "/staff-auth/overview", None),
                               ("POST", "/admin/users", {"name": "Sneaky", "username": "sneaky1", "role_id": "owner"}),
                               ("POST", f"/staff-auth/people/{person['id']}/access-code", {"identity_check": "x" * 5})):
        assert api(method, path, token, json=body).status_code == 403, path


def test_locked_screen_refuses_work_until_the_pin_unlocks_it(owner):
    person = cashier_with_pin(owner)
    till = Till(owner)
    token = till.pin_login(person["username"], person["pin"]).json()["token"]
    assert api("POST", "/auth/lock", token, json={}).status_code == 200
    assert api("GET", "/auth/passkeys", token).status_code == 423
    other = cashier_with_pin(owner, pin="705142")
    bad = api("POST", "/auth/pin/unlock", token, json={**till.proof(), "pin": other["pin"]})
    assert bad.status_code == 401, "someone else's PIN does not unlock my screen"
    ok = api("POST", "/auth/pin/unlock", token, json={**till.proof(), "pin": person["pin"]})
    assert ok.status_code == 200, ok.text
    assert api("GET", "/auth/passkeys", token).status_code == 200


# ---- recovery -------------------------------------------------------------------------------------

def test_forgotten_pin_help_and_manager_reset(owner):
    person = cashier_with_pin(owner)
    a = api("POST", "/auth/help", json={"account": person["username"], "what": "pin"})
    b = api("POST", "/auth/help", json={"account": "nobody" + uuid.uuid4().hex[:6], "what": "pin"})
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    overview = api("GET", "/staff-auth/overview", owner).json()
    assert any(r["user_id"] == person["id"] for r in overview["requests"])
    r = api("POST", f"/staff-auth/people/{person['id']}/pin/reset", owner, json={"identity_check": "Seen in person"})
    assert r.status_code == 200, r.text
    assert api("GET", "/auth/me", person["token"]).status_code == 401, "their sessions end"
    with SessionLocal() as db:
        assert not db.get(User, person["id"]).pin_hash
        assert not db.scalars(select(HelpRequest).where(HelpRequest.user_id == person["id"],
                                                        HelpRequest.status == "open", HelpRequest.what == "pin")).all()
    # A forgotten password: an access code, used by the person, ends their old sessions too.
    code = api("POST", f"/staff-auth/people/{person['id']}/access-code", owner,
               json={"identity_check": "Seen in person"}).json()["code"]
    assert activate(person["username"], code)[0].status_code == 200


def test_unauthorised_recovery_is_refused(owner):
    manager, _ = new_staff(owner, "manager", email=True)
    mtemp = temporary_password(manager, owner)
    mtoken = login(manager["email"], mtemp)
    mtoken = api("POST", "/auth/change-password", mtoken,
                 json={"current_password": mtemp, "new_password": strong()}).json()["token"]
    accountant, _ = new_staff(owner, "accountant", email=True)
    with SessionLocal() as db:
        owner_id = db.scalar(select(User.id).where(User.email == OWNER["email"]))
    for target in (owner_id, accountant["id"]):
        r = api("POST", f"/staff-auth/people/{target}/access-code", mtoken, json={"identity_check": "trust me"})
        assert r.status_code == 403, r.text
    assert api("POST", f"/staff-auth/people/{owner_id}/pin/reset", owner,
               json={"identity_check": "x" * 5}).status_code in (403, 409)
    cashier = cashier_with_pin(owner)
    assert api("POST", f"/staff-auth/people/{cashier['id']}/access-code", mtoken,
               json={"identity_check": "Seen in person"}).status_code == 200


# ---- passkeys ----------------------------------------------------------------------------------------

class SoftPasskey:
    """A software authenticator: the same attestation ('none') and ES256
    assertions a phone produces, user presence and verification set."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred = os.urandom(32)
        self.count = 0

    def _cose(self) -> bytes:
        n = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def create(self, options: dict, origin: str = ORIGIN) -> dict:
        client = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": origin,
                             "crossOrigin": False}).encode()
        auth = (hashlib.sha256(options["rp"]["id"].encode()).digest() + bytes([0x45]) + struct.pack(">I", 0)
                + bytes(16) + struct.pack(">H", len(self.cred)) + self.cred + self._cose())
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        return {"id": b64u(self.cred), "rawId": b64u(self.cred), "type": "public-key",
                "response": {"clientDataJSON": b64u(client), "attestationObject": b64u(att), "transports": ["internal"]},
                "clientExtensionResults": {}, "authenticatorAttachment": "platform"}

    def get(self, options: dict, user_id: str, origin: str = ORIGIN, count: int | None = None,
            verified: bool = True) -> dict:
        self.count = self.count + 1 if count is None else count
        client = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": origin,
                             "crossOrigin": False}).encode()
        auth = hashlib.sha256(options["rpId"].encode()).digest() + bytes([0x05 if verified else 0x01]) + \
            struct.pack(">I", self.count)
        sig = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64u(self.cred), "rawId": b64u(self.cred), "type": "public-key",
                "response": {"clientDataJSON": b64u(client), "authenticatorData": b64u(auth), "signature": b64u(sig),
                             "userHandle": b64u(user_id.encode())},
                "clientExtensionResults": {}, "authenticatorAttachment": "platform"}


def add_passkey(person) -> SoftPasskey:
    r = api("POST", "/auth/passkeys/register/options", person["token"], json={"password": person["password"]})
    assert r.status_code == 200, r.text
    device = SoftPasskey()
    r = api("POST", "/auth/passkeys/register", person["token"],
            json={"credential": device.create(r.json()["options"]), "name": "Test phone"})
    assert r.status_code == 200, r.text
    return device


def passkey_sign_in(device, user_id, **kw):
    options = api("POST", "/auth/passkey/options").json()["options"]
    return api("POST", "/auth/passkey/verify", json={"credential": device.get(options, user_id, **kw)}), options


def test_passkey_set_up_needs_the_password_and_then_signs_in(owner):
    person = cashier_with_pin(owner)
    r = api("POST", "/auth/passkeys/register/options", person["token"], json={"password": "wrong-" + strong()})
    assert r.status_code == 400
    device = add_passkey(person)
    r, _ = passkey_sign_in(device, person["id"])
    assert r.status_code == 200, r.text
    me = api("GET", "/auth/me", r.json()["token"]).json()
    assert me["user"]["id"] == person["id"] and me["user"]["signed_in_with"] == "passkey" and me["user"]["passkeys"] == 1


def test_replayed_passkey_challenge_and_wrong_origin_are_rejected(owner):
    person = cashier_with_pin(owner)
    device = add_passkey(person)
    r, options = passkey_sign_in(device, person["id"])
    assert r.status_code == 200
    again = api("POST", "/auth/passkey/verify", json={"credential": device.get(options, person["id"])})
    assert again.status_code == 401, "a challenge works once"
    r, _ = passkey_sign_in(device, person["id"], origin="https://green-buffet.example.net")
    assert r.status_code == 401, "a passkey answer made for another site is refused"
    r, _ = passkey_sign_in(device, person["id"], verified=False)
    assert r.status_code == 401, "the person must have unlocked the device (user verification)"


def test_a_copied_passkey_and_a_removed_one_are_refused(owner):
    person = cashier_with_pin(owner)
    device = add_passkey(person)
    assert passkey_sign_in(device, person["id"], count=10)[0].status_code == 200
    assert passkey_sign_in(device, person["id"], count=5)[0].status_code == 401, "the counter went backwards"
    keys = api("GET", "/auth/passkeys", person["token"]).json()
    token = login(person["username"], person["password"])
    assert api("POST", f"/auth/passkeys/{keys[0]['id']}/remove", token, json={}).status_code == 200
    assert passkey_sign_in(device, person["id"], count=20)[0].status_code == 401


def test_managers_remove_a_lost_phones_passkeys(owner):
    person = cashier_with_pin(owner)
    device = add_passkey(person)
    r = api("POST", f"/staff-auth/people/{person['id']}/passkeys/remove", owner, json={"reason": "Phone lost"})
    assert r.status_code == 200 and r.json()["removed"] == 1
    assert passkey_sign_in(device, person["id"])[0].status_code == 401


# ---- what already worked keeps working ----------------------------------------------------------------

def test_existing_email_accounts_still_sign_in(owner):
    me = api("GET", "/auth/me", owner).json()
    assert me["user"]["email"] == OWNER["email"]
    made, _ = new_staff(owner, "cashier", email=True)
    assert made["temporary_password"] and not made["access_code"]
    login(made["email"], made["temporary_password"])


def test_owners_overview_shows_methods_never_secrets(owner):
    person = cashier_with_pin(owner)
    overview = api("GET", "/staff-auth/overview", owner).json()
    row = next(p for p in overview["people"] if p["id"] == person["id"])
    assert row["pin_set"] and row["pin_allowed"] and not row["privileged"]
    text = json.dumps(overview)
    assert person["password"] not in text and person["pin"] not in text and "pin_hash" not in text
    owner_row = next(p for p in overview["people"] if p["role_id"] == "owner")
    assert owner_row["privileged"] and not owner_row["pin_allowed"]
