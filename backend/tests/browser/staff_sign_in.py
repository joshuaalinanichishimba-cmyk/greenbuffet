"""Staff sign-in without email, in a real browser (1.40.0).

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/staff_sign_in.py

Starts a second isolated test server on http://localhost:18003 (same test
database) so the page, the API and passkeys share one site name. Proves, as a
person would see it:
- a cashier without email sets up their account with an access code;
- an owner registers this browser as a till and switches PIN sign-in on;
- the sign-in page then offers Staff PIN, lists the staff (names only), and a
  PIN typed on the keypad signs in; a wrong PIN is refused with a plain message;
- the lock screen unlocks with the staff PIN, and Switch employee goes back
  to the sign-in page;
- a passkey (Chrome's virtual authenticator standing in for a fingerprint)
  is set up under Profile → Security and then signs in;
- a browser that is not an approved till never sees the PIN option.
"""
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

BASE = "http://localhost:18003"
API = BASE + "/api/v1"
OWNER = {"email": os.environ.get("GB_EMAIL", "owner@greenbuffet.zm"), "password": os.environ["GB_PASSWORD"]}
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def api(method, path, token=None, **kw):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, API + path, headers=h, timeout=60, **kw)


def sign_out(page):
    page.evaluate("""() => fetch('/api/v1/auth/logout', {method: 'POST', credentials: 'include',
        headers: {'content-type': 'application/json', 'x-gb-cookie': '1'}, body: '{}'})""")
    page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear() } catch (e) {} }")


def main():
    backend = Path(__file__).resolve().parents[2]
    env = dict(os.environ, APP_URL=BASE, CORS_ORIGINS=BASE)
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18003"],
                            cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(API + "/health", timeout=2).ok:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        owner = api("POST", "/auth/login", json=OWNER).json()["token"]
        username = f"mary{uuid.uuid4().hex[:6]}"
        made = api("POST", "/admin/users", owner, json={"name": f"Mary Banda {username[-4:]}", "username": username,
                                                        "role_id": "cashier"}).json()
        password, pin = "Kp-" + uuid.uuid4().hex[:12], "583920"

        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(viewport={"width": 1100, "height": 900})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # ---- first sign-in with an access code -----------------------------------
            page.goto(f"{BASE}/login")
            page.wait_for_selector("#email", timeout=30000)
            check(page.get_by_text("Staff PIN").count() == 0, "a browser that is not an approved till shows no PIN option")
            page.click("text=First time? Use your access code")
            page.wait_for_url("**/activate")
            page.fill("#account", username)
            page.fill("#code", made["access_code"])
            page.fill("#new", password)
            page.fill("#con", password)
            pins = page.locator(".pins input")
            pins.nth(0).fill(pin)
            pins.nth(1).fill(pin)
            page.click("button:has-text('Save and sign in')")
            page.wait_for_url(lambda u: "/activate" not in u and "/login" not in u, timeout=30000)
            check(True, "a cashier without email set up their own password and PIN with the access code")
            sign_out(page)

            # ---- the owner makes this browser an approved till --------------------------------
            page.goto(f"{BASE}/login")
            page.fill("#email", OWNER["email"])
            page.fill("#password", OWNER["password"])
            page.click("button.primary:has-text('Sign in')")
            page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
            page.goto(f"{BASE}/device")
            page.fill("input[aria-label='Device name']", "Counter till")
            page.click("button:has-text('Register')")
            page.wait_for_selector("text=Approved", timeout=20000)
            device_id = next(d["id"] for d in api("GET", "/offline/devices", owner).json()["devices"]
                             if d["name"] == "Counter till" and d["status"] == "approved")
            page.goto(f"{BASE}/team/sign-in")
            page.wait_for_selector("text=Tills for staff PIN sign-in", timeout=20000)
            r = api("PUT", f"/staff-auth/tills/{device_id}", owner, json={"quick_login": True, "staff_list": True,
                                                                          "assigned": [made["id"]]})
            check(r.status_code == 200, "PIN sign-in switched on for this till, limited to the new cashier")
            sign_out(page)

            # ---- PIN sign-in on the till ------------------------------------------------------
            page.goto(f"{BASE}/login")
            page.wait_for_selector(".pin-mode", timeout=20000)
            check(page.locator(".modes button.on").inner_text() == "Staff PIN", "the till opens on Staff PIN")
            page.wait_for_selector(".person", timeout=20000)
            names = page.locator(".person b").all_inner_texts()
            check(names == [made["name"]], "the staff list shows only the assigned cashier, by name")
            check("@" not in page.inner_text(".people"), "no email addresses on the list")
            page.click(".person")
            page.keyboard.type("908172")
            page.wait_for_selector(".pin-mode .alert.error", timeout=20000)
            shown = page.inner_text(".pin-mode .alert.error")
            check("not right" in shown, f"a wrong PIN is refused in plain words ({shown})")
            page.keyboard.type(pin)
            page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
            me = page.evaluate("""() => fetch('/api/v1/auth/me', {credentials: 'include', headers: {'x-gb-cookie': '1'}})
                .then(r => r.json())""")
            check(me["user"]["id"] == made["id"] and me["user"]["signed_in_with"] == "pin",
                  "the PIN signed in the right person, recorded as a PIN sign-in")

            # ---- lock and unlock with the PIN, then switch employee ---------------------------
            page.evaluate("""() => fetch('/api/v1/auth/lock', {method: 'POST', credentials: 'include',
                headers: {'content-type': 'application/json', 'x-gb-cookie': '1'}, body: '{}'})""")
            page.reload()
            page.wait_for_selector(".lock", timeout=45000)
            page.wait_for_selector(".lock .pinpad", timeout=20000)
            page.keyboard.type(pin)
            page.wait_for_selector(".lock", state="detached", timeout=20000)
            check(True, "the locked screen opened with the staff PIN")
            page.evaluate("""() => fetch('/api/v1/auth/lock', {method: 'POST', credentials: 'include',
                headers: {'content-type': 'application/json', 'x-gb-cookie': '1'}, body: '{}'})""")
            page.reload()
            page.wait_for_selector(".lock", timeout=45000)
            page.click("button:has-text('Switch employee')")
            page.wait_for_url("**/login", timeout=20000)
            page.wait_for_selector(".pin-mode", timeout=20000)
            check(True, "Switch employee goes back to the PIN sign-in")

            # ---- a passkey, with Chrome's virtual authenticator ------------------------------
            cdp = context.new_cdp_session(page)
            cdp.send("WebAuthn.enable")
            cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
                "protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
                "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})
            page.click(".modes button:has-text('Password')")
            page.fill("#email", username)
            page.fill("#password", password)
            page.click("button.primary:has-text('Sign in')")
            page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
            page.goto(f"{BASE}/profile/security")
            page.wait_for_selector("text=Quick sign-in", timeout=20000)
            page.click("button:has-text('Set up device sign-in')")
            page.locator(".stack-form input[type='password']").last.fill(password)
            page.click("button:has-text('Continue')")
            page.wait_for_selector("text=Passkey added", timeout=30000)
            check(True, "a passkey was set up under Profile → Security")
            sign_out(page)
            page.goto(f"{BASE}/login")
            page.click(".modes button:has-text('Password')")
            page.click("button:has-text('Use your device to sign in securely')")
            page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
            me = page.evaluate("""() => fetch('/api/v1/auth/me', {credentials: 'include', headers: {'x-gb-cookie': '1'}})
                .then(r => r.json())""")
            check(me["user"]["id"] == made["id"] and me["user"]["signed_in_with"] == "passkey",
                  "the passkey signed the right person in")
            check(not errors, f"no script errors {errors}")
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=20)
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
