"""The sign-in kept in an HttpOnly cookie, when the app and the API share one
address (the counter computer). Against the isolated test server.

    python -m pytest tests/test_session_cookie.py
"""
import uuid

import requests

from test_email import api, login
from testenv import BASE, OWNER

SITE = BASE.split("/api/")[0]           # http://127.0.0.1:18000
HOST = SITE.split("://", 1)[1]
APP = {"X-GB-Cookie": "1", "Origin": SITE}


def _person():
    owner = login(OWNER["email"], OWNER["password"])["token"]
    email = f"cookie-{uuid.uuid4().hex[:6]}@test.zm"
    r = api("POST", "/admin/users", owner, json={"name": "Cookie Test", "email": email, "role_id": "cashier"})
    temp = r.json()["temporary_password"]
    token = login(email, temp)["token"]
    password = "Kp-" + uuid.uuid4().hex[:12]
    assert api("POST", "/auth/change-password", token,
               json={"current_password": temp, "new_password": password}).status_code == 200
    return email, password


def test_the_app_gets_an_httponly_cookie_and_no_token():
    email, password = _person()
    browser = requests.Session()
    r = browser.post(BASE + "/auth/login", json={"email": email, "password": password}, headers=APP)
    assert r.status_code == 200, r.text
    assert r.json()["token"] == "" and r.json()["cookie_session"]
    raw = r.headers["set-cookie"].lower()
    assert "gb_session=" in raw and "httponly" in raw and "samesite=strict" in raw and "path=/api/" in raw
    # The cookie works with the app's header ...
    assert browser.get(BASE + "/auth/me", headers=APP).status_code == 200
    # ... and not without it: another site's form or link cannot use it.
    assert browser.get(BASE + "/auth/me").status_code == 401
    assert browser.post(BASE + "/auth/lock").status_code == 401
    # Signing out ends it and clears the cookie.
    out = browser.post(BASE + "/auth/logout", json={}, headers=APP)
    assert out.status_code == 200 and "gb_session=" in out.headers.get("set-cookie", "")
    assert browser.get(BASE + "/auth/me", headers=APP).status_code == 401


def test_another_site_and_scripts_still_get_a_bearer_token():
    email, password = _person()
    other = requests.post(BASE + "/auth/login", json={"email": email, "password": password},
                          headers={"X-GB-Cookie": "1", "Origin": "https://elsewhere.example"})
    assert other.json()["token"] and "set-cookie" not in other.headers
    plain = requests.post(BASE + "/auth/login", json={"email": email, "password": password})
    assert plain.json()["token"] and not plain.json()["cookie_session"]


def test_a_password_change_renews_the_cookie_and_ends_the_old_one():
    email, password = _person()
    browser = requests.Session()
    browser.post(BASE + "/auth/login", json={"email": email, "password": password}, headers=APP)
    old = browser.cookies.get("gb_session")
    new_password = "Kp-" + uuid.uuid4().hex[:12]
    r = browser.post(BASE + "/auth/change-password", headers=APP,
                     json={"current_password": password, "new_password": new_password})
    assert r.status_code == 200 and r.json()["token"] == "" and r.json()["cookie_session"]
    assert browser.cookies.get("gb_session") != old
    assert browser.get(BASE + "/auth/me", headers=APP).status_code == 200
    stale = requests.get(BASE + "/auth/me", headers={**APP, "Cookie": f"gb_session={old}"})
    assert stale.status_code == 401
