"""Offline readiness on the till, in a real browser (1.42.0).

    PYTHONPATH=backend python3 backend/tests/browser/offline_readiness.py

Against the isolated test server (127.0.0.1:18000) with the built screens:
- with the till open, an unprepared till says so and offers "Set up this till";
- a cashier's set-up waits for an owner; after approval "Check again" asks
  once for an offline PIN (a mismatched PIN is refused);
- with the PIN saved it shows "Ready for offline cash sales";
- reloaded, it stays ready without asking for the PIN;
- when the pass is close to running out, it renews by itself, still without
  the PIN, and the renewed pass is a new one signed by the server;
- with the server down but the internet up (relay 502), the till offers
  the offline sign-in, and a wrong PIN is refused;
- the PIN chosen there opens the till offline.
"""
import os
import sys

import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_money_flows import OWNER, api, login, make_user  # noqa: E402

BASE = "http://127.0.0.1:18000"
PIN = "482917"
ok_count = 0


def check(cond, what):
    global ok_count
    if not cond:
        raise AssertionError(what)
    ok_count += 1
    print(f"  ok  {what}")


PASS_OF = """async (uid) => await new Promise((res, rej) => {
  const r = indexedDB.open('gb-offline'); r.onerror = rej
  r.onsuccess = () => { const t = r.result.transaction('passes').objectStore('passes').get(uid)
    t.onsuccess = () => res(t.result ? { exp: t.result.payload.exp, pass: t.result.pass, at: t.result.prepared_at } : null) } })"""

AGE_PASS = """async (uid) => await new Promise((res, rej) => {
  const r = indexedDB.open('gb-offline'); r.onerror = rej
  r.onsuccess = () => { const s = r.result.transaction('passes', 'readwrite').objectStore('passes')
    const g = s.get(uid); g.onsuccess = () => { const p = g.result; p.payload.exp = Math.floor(Date.now() / 1000) + 3600
      s.put(p).onsuccess = () => res(true) } } })"""


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    cid = api("GET", "/auth/me", cashier["token"]).json()["user"]["id"]
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 10000}).status_code == 201
    signed = requests.post(f"{BASE}/api/v1/auth/login",
                           json={"email": cashier["email"], "password": cashier["password"]}).json()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(f"{BASE}/login")
        page.evaluate("""(r) => {
          localStorage.setItem('gb-token', r.token)
          localStorage.setItem('gb-token-expires', String(new Date(r.expires_at).getTime()))
          localStorage.setItem('gb-me', JSON.stringify({ user: r.user, permissions: r.permissions }))
        }""", signed)
        page.goto(f"{BASE}/till")
        card = page.locator(".ready-card")
        card.wait_for(timeout=20000)
        check(card.get_attribute("data-state") == "no_device", "an unprepared till says it is not set up")
        page.click("button:has-text('Set up this till')")
        page.wait_for_selector(".ready-card[data-state='waiting']", timeout=15000)
        check(True, "a cashier's till waits for an owner's approval")
        devices = api("GET", "/offline/devices", owner).json()["devices"]
        dev = next(d for d in devices if d["status"] == "waiting" and d["name"].startswith("Counter till"))
        check(api("POST", f"/offline/devices/{dev['id']}/approve", owner).status_code == 200, "an owner approved it")
        page.click("button:has-text('Check again')")
        page.wait_for_selector(".ready-card[data-state='needs_pin']", timeout=15000)
        check(True, "the first time, it asks once for an offline PIN")
        page.fill("input[aria-label='Offline PIN']", PIN)
        page.fill("input[aria-label='Type it again']", "482918")
        page.click("button:has-text('Save PIN')")
        page.wait_for_selector("text=The two PINs are not the same", timeout=5000)
        check(True, "two different PINs are refused")
        page.fill("input[aria-label='Type it again']", PIN)
        page.click("button:has-text('Save PIN')")
        page.wait_for_selector(".ready-card[data-state='ready']", timeout=20000)
        check("Ready for offline cash sales" in card.inner_text(), "ready for offline cash sales, with the time it lasts")
        first = page.evaluate(PASS_OF, cid)
        check(first is not None, "a pass signed by the server is stored on the till")

        page.reload()
        page.wait_for_selector(".ready-card[data-state='ready']", timeout=20000)
        check(page.locator("input[aria-label='Offline PIN']").count() == 0, "reloaded: still ready, no PIN asked")

        page.evaluate(AGE_PASS, cid)
        page.reload()
        page.wait_for_selector(".ready-card[data-state='ready']", timeout=20000)
        after = page.evaluate(PASS_OF, cid)
        check(after["pass"] != first["pass"] and after["at"] != first["at"],
              "a pass close to running out is renewed by itself, with no PIN")
        check(page.locator("input[aria-label='Offline PIN']").count() == 0, "the renewal did not ask for the PIN")

        # The internet works but the server does not (Render down or asleep):
        # the relay answers 502. The till offers the offline sign-in, as for
        # no network; a wrong PIN is refused.
        page.wait_for_timeout(2500)  # let the service worker keep the screens
        page.route("**/api/v1/**", lambda r: r.fulfill(status=502, body="Bad gateway"))
        page.goto(f"{BASE}/till")
        page.wait_for_selector("text=Unlock Offline POS", timeout=20000)
        check(True, "server down while the internet works: the offline sign-in is offered")
        page.fill("#pin", "999999")
        page.click("button:has-text('Unlock Offline POS')")
        page.wait_for_selector("text=Wrong PIN", timeout=15000)
        check(True, "a wrong offline PIN is refused")
        page.unroute("**/api/v1/**")

        # The PIN works offline.
        ctx.set_offline(True)
        page.goto(f"{BASE}/till")
        page.wait_for_selector("text=Unlock Offline POS", timeout=20000)
        page.fill("#pin", PIN)
        page.click("button:has-text('Unlock Offline POS')")
        page.wait_for_selector("text=Cash sales only", timeout=20000)
        check(True, "the PIN chosen on the till opens it offline")
        browser.close()
    print(f"{ok_count} checks passed")


if __name__ == "__main__":
    main()
