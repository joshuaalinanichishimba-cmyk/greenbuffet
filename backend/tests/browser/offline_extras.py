"""The offline additions of 1.31.0, in a real browser.

    PYTHONPATH=backend python3 backend/tests/browser/offline_extras.py

Isolated test server only. Uses Chrome's virtual authenticator to stand in
for a fingerprint reader, so the fingerprint path is exercised without
hardware.

Checks: fingerprint unlock is set up online and opens the till offline;
waiting sales are stored encrypted (no item names readable in the browser's
database); the till shows the stock guide offline; an outage of over a
minute is recorded and reaches the Offline selling and outages page; the
device reports its health to the IT view.
"""
import os
import shutil
import sys
import tempfile

import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_money_flows import OWNER, api, login, make_user  # noqa: E402

# localhost, not 127.0.0.1: WebAuthn refuses a bare IP address as the site.
BASE = "http://localhost:18000"
PIN = "482915"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 10000}).status_code == 201
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"]
                 and p["price_ngwee"] == 5000)
    outages_before = api("GET", "/analytics/sections/offline?period=today", owner).json()["kpis"][0]["value"] or 0

    profile = tempfile.mkdtemp(prefix="gb-till-")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, viewport={"width": 1280, "height": 900})
        ctx.add_init_script("window.print = () => { window.__prints = (window.__prints || 0) + 1 }")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        cdp = ctx.new_cdp_session(page)
        cdp.send("WebAuthn.enable")
        cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
            "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})

        signed = requests.post(f"{BASE}/api/v1/auth/login",
                               json={"email": cashier["email"], "password": cashier["password"]}).json()
        page.goto(f"{BASE}/login")
        page.evaluate("""(r) => {
          localStorage.setItem('gb-token', r.token)
          localStorage.setItem('gb-token-expires', String(new Date(r.expires_at).getTime()))
          localStorage.setItem('gb-me', JSON.stringify({ user: r.user, permissions: r.permissions }))
        }""", signed)
        page.goto(f"{BASE}/till")
        page.wait_for_selector(f"text={drink['name']}", timeout=15000)
        page.goto(f"{BASE}/device")
        page.fill("input[placeholder^='Name']", "Extras till")
        page.click("button:has-text('Register')")
        page.wait_for_selector("text=Waiting for an owner", timeout=10000)
        dev = next(d for d in api("GET", "/offline/devices", owner).json()["devices"] if d["name"] == "Extras till"
                   and d["status"] == "waiting")
        api("POST", f"/offline/devices/{dev['id']}/approve", owner)
        page.reload()
        page.fill("input[aria-label='New offline PIN']", PIN)
        page.fill("input[aria-label='Offline PIN again']", PIN)
        page.click("button:has-text('Prepare for offline')")
        page.wait_for_selector("text=Ready. If the internet drops", timeout=20000)
        page.click("button:has-text('Also unlock with fingerprint or face')")
        page.wait_for_selector("text=Fingerprint or face is set up", timeout=15000)
        check(True, "fingerprint unlock set up (virtual authenticator)")
        page.click("button:has-text('Check the connection and send now')")
        page.wait_for_timeout(2500)
        diag = next(d for d in api("GET", "/offline/devices", owner).json()["devices"] if d["id"] == dev["id"])["diagnostics"]
        check(diag.get("db_version") == 2 and "worker" in diag, "the device reported its health for the IT view")
        page.wait_for_timeout(1500)

        # ---- the internet goes ----
        ctx.set_offline(True)
        page.goto(f"{BASE}/till")
        page.wait_for_selector("text=Offline Mode", timeout=15000)
        page.click("button:has-text('Use fingerprint or face instead')")
        page.wait_for_selector("text=Cash sales only", timeout=20000)
        check(True, "fingerprint unlock opened the till offline")
        check(page.locator("text=Stock figures are from").count() > 0, "the till shows the stock guide offline")
        page.click(f".tile:has-text('{drink['name']}')")
        page.click("button:has-text('Take cash (offline)')")
        page.fill(".paying input", "50")
        page.click(".paying button:has-text('Take cash')")
        page.wait_for_selector("text=saved on this device", timeout=10000)
        page.click("button:has-text('Next order')")
        raw = page.evaluate("""() => new Promise((ok) => {
          const req = indexedDB.open('gb-offline')
          req.onsuccess = () => { const t = req.result.transaction('sales').objectStore('sales').getAll();
            t.onsuccess = () => ok(JSON.stringify(t.result)) }
        })""")
        check(drink["name"] not in raw and '"data"' in raw and '"lines"' not in raw,
              "the waiting sale is stored encrypted (no item names readable)")
        check(page.locator(".waiting-list li").count() == 1, "and the till still reads it")
        page.wait_for_timeout(65000)  # an outage of over a minute

        # ---- back ----
        ctx.set_offline(False)
        page.locator(".waiting-list li").first.wait_for(state="detached", timeout=90000)
        check(True, "back online: the sale was sent")
        page.goto(f"{BASE}/device")
        page.click("button:has-text('Check the connection and send now')")
        page.wait_for_timeout(3000)
        ctx.close()
    shutil.rmtree(profile, ignore_errors=True)
    out = api("GET", "/analytics/sections/offline?period=today", owner).json()
    check((out["kpis"][0]["value"] or 0) > outages_before, "the outage reached Business analytics")
    print(f"\n{passed} checks passed")


if __name__ == "__main__":
    main()
