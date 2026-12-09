"""The private demo link (1.38.0).

A second copy of the isolated test server is started on 127.0.0.1:18001 with
a demo key; the usual one on 18000 has none. Same test database.

What these prove:
- without the right key nothing is listed, wrong keys are slowed down, and a
  server with no key has no demo link at all;
- only accounts made by the scripts and on a made-up domain are listed or
  can be opened; an account a person added, or one on a real domain, never;
- a demo account signs in with one tap, its screens work, and the server
  refuses it every change to accounts, passwords, email, settings, owner
  approvals and IT controls;
- nothing changes for anyone on a server without a demo key.
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import User

from testenv import BASE, OWNER  # noqa: E402

DEMO_BASE = "http://127.0.0.1:18001/api/v1"
KEY = secrets.token_urlsafe(24)


@pytest.fixture(scope="module")
def demo_server():
    env = dict(os.environ, DEMO_LINK_KEY=KEY)
    backend = Path(__file__).resolve().parents[1]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18001"],
                            cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(DEMO_BASE + "/health", timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        else:
            pytest.fail("the demo test server did not start")
        yield DEMO_BASE
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def _owner_token():
    r = requests.post(BASE + "/auth/login", json=OWNER, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _demo_user(email_domain="greenbuffet.zm", created_by="demo", confirmed=False, role="cashier",
               must_change=False) -> str:
    with SessionLocal() as db:
        from app.core.security import hash_password
        u = User(name=f"Demo {role} {uuid.uuid4().hex[:4]}", email=f"demo-{uuid.uuid4().hex[:8]}@{email_domain}",
                 password_hash=hash_password(secrets.token_urlsafe(16)), role_id=role, is_active=True,
                 must_change_password=must_change, created_by=created_by,
                 email_verified_at=datetime.now(timezone.utc) if confirmed else None)
        db.add(u)
        db.commit()
        return u.id


def test_no_key_no_link(demo_server):
    assert requests.post(BASE + "/auth/demo/accounts", json={"key": KEY}, timeout=10).status_code == 404
    assert requests.post(demo_server + "/auth/demo/accounts", json={"key": KEY + "x"}, timeout=10).status_code == 403


def test_only_made_up_accounts_are_listed(demo_server):
    made_up = _demo_user()
    real_domain = _demo_user(email_domain="gmail.com")
    real_confirmed = _demo_user(email_domain="gmail.com", confirmed=True)
    made_up_confirmed = _demo_user(confirmed=True)     # the demo script does this for the emailed-code demo
    by_a_person = _demo_user(created_by="Owner")
    owner_role = _demo_user(role="owner")
    stuck = _demo_user(must_change=True)
    r = requests.post(demo_server + "/auth/demo/accounts", json={"key": KEY}, timeout=20)
    assert r.status_code == 200, r.text
    ids = {a["id"] for a in r.json()["accounts"]}
    assert made_up in ids and owner_role in ids and made_up_confirmed in ids
    assert not ids & {real_domain, real_confirmed, by_a_person, stuck}
    assert all(set(a) == {"id", "name", "role_id", "role_label"} for a in r.json()["accounts"]), "more than a name shown"
    # A real account cannot be opened from the link even by its id.
    for other in (real_domain, real_confirmed, by_a_person):
        s = requests.post(demo_server + "/auth/demo/sign-in", json={"key": KEY, "user_id": other}, timeout=20)
        assert s.status_code == 403


def test_a_demo_account_can_look_and_work_but_not_change_accounts_or_security(demo_server):
    uid = _demo_user(role="owner")
    s = requests.post(demo_server + "/auth/demo/sign-in", json={"key": KEY, "user_id": uid}, timeout=30)
    assert s.status_code == 200, s.text
    h = {"Authorization": f"Bearer {s.json()['token']}"}
    me = requests.get(demo_server + "/auth/me", headers=h, timeout=20).json()
    assert me["user"]["demo"] is True and me["user"]["two_step_required"] is False
    assert requests.get(demo_server + "/dashboard/overview", headers=h, timeout=30).status_code == 200
    refused = [
        ("POST", "/admin/users", {"name": "X", "email": "someone@gmail.com", "role_id": "cashier"}),
        ("POST", "/auth/change-password", {"current_password": "x", "new_password": "Kp-" + uuid.uuid4().hex}),
        ("POST", "/auth/email/change/start", {"new_email": "someone@gmail.com"}),
        ("POST", "/it/email/test", {}),
        ("PUT", "/profile/me", {"name": "Changed"}),
        ("POST", f"/team/{uid}/suspend", {"reason": "x"}),
        ("PUT", "/settings", {}),
    ]
    for method, path, body in refused:
        r = requests.request(method, demo_server + path, headers=h, json=body, timeout=20)
        assert r.status_code == 403 and "demo account" in r.json()["detail"], (path, r.status_code, r.text)
    assert requests.post(demo_server + "/auth/logout", headers=h, json={}, timeout=20).status_code in (200, 204)


def test_the_same_account_is_not_restricted_on_a_server_without_a_demo_key():
    uid = _demo_user(role="cashier")
    with SessionLocal() as db:
        u = db.get(User, uid)
        from app.core.security import hash_password
        password = "Kp-" + uuid.uuid4().hex[:12]
        u.password_hash = hash_password(password)
        email = u.email
        db.commit()
    r = requests.post(BASE + "/auth/login", json={"email": email, "password": password}, timeout=30)
    assert r.status_code == 200, r.text
    me = requests.get(BASE + "/auth/me", headers={"Authorization": f"Bearer {r.json()['token']}"}, timeout=20).json()
    assert me["user"]["demo"] is False


def test_wrong_keys_are_slowed_down(demo_server):
    codes = [requests.post(demo_server + "/auth/demo/accounts", json={"key": f"wrong-{i}"}, timeout=10).status_code
             for i in range(12)]
    assert codes[-1] == 429
    # Even the right key waits once the limit is reached from that address.
    assert requests.post(demo_server + "/auth/demo/accounts", json={"key": KEY}, timeout=10).status_code == 429


# ---- accounts and password shown on the sign-in page (DEMO_PUBLIC_PASSWORD) -----------

PUBLIC_BASE = "http://127.0.0.1:18002/api/v1"
SHOWN = "Demo-" + secrets.token_hex(6)


@pytest.fixture(scope="module")
def public_server():
    env = dict(os.environ, DEMO_PUBLIC_PASSWORD=SHOWN)
    backend = Path(__file__).resolve().parents[1]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18002"],
                            cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(PUBLIC_BASE + "/health", timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        else:
            pytest.fail("the shown-accounts test server did not start")
        yield PUBLIC_BASE, env, backend
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def test_the_sign_in_page_shows_made_up_accounts_with_a_password_that_works(public_server, request):
    base, env, backend = public_server
    made_up = _demo_user(role="manager", must_change=True)     # a starter account, still to change its password
    real = _demo_user(email_domain="gmail.com", role="manager")
    by_a_person = _demo_user(created_by="Owner")
    # The test database's own owners are script-made on greenbuffet.zm too:
    # keep their passwords and put them back afterwards, so other tests can
    # still sign in as them.
    with SessionLocal() as db:
        kept = {u.id: (u.password_hash, u.must_change_password) for u in db.scalars(
            select(User).where(User.created_by.in_(("demo", "seed", "starter accounts")))).all()}

    def put_back():
        with SessionLocal() as db:
            for uid, (password_hash, must_change) in kept.items():
                u = db.get(User, uid)
                if u:
                    u.password_hash, u.must_change_password = password_hash, must_change
            db.commit()
    request.addfinalizer(put_back)
    done = subprocess.run([sys.executable, "-m", "app.demo_public"], cwd=backend, env=env, capture_output=True,
                          text=True, timeout=600)
    assert done.returncode == 0, done.stderr
    assert requests.get(BASE + "/auth/demo/public", timeout=10).status_code == 404   # not shown without the setting
    body = requests.get(base + "/auth/demo/public", timeout=20).json()
    assert body["password"] == SHOWN
    by_id = {a["email"] for a in body["accounts"]}
    with SessionLocal() as db:
        emails = {i: db.get(User, i).email for i in (made_up, real, by_a_person)}
    assert emails[made_up] in by_id and emails[real] not in by_id and emails[by_a_person] not in by_id
    r = requests.post(base + "/auth/login", json={"email": emails[made_up], "password": SHOWN}, timeout=30)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["must_change_password"] is False and r.json()["user"]["demo"] is True
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    cp = requests.post(base + "/auth/change-password", headers=h,
                       json={"current_password": SHOWN, "new_password": "Kp-" + uuid.uuid4().hex}, timeout=20)
    assert cp.status_code == 403, "a visitor could lock the others out"
    # The real account was not given the shown password.
    assert requests.post(base + "/auth/login", json={"email": emails[real], "password": SHOWN},
                         timeout=30).status_code == 401

