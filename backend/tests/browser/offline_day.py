"""The offline business day, end to end in a real browser.

    PYTHONPATH=backend python3 backend/tests/browser/offline_day.py

Runs against the isolated test server (127.0.0.1:18000, test database) with
the built screens. Uses a persistent browser profile so IndexedDB, the
service worker and the saved sign-in survive a "restart", like a till
computer being switched off and on.

08:00  the cashier signs in online, opens the till, registers the device,
       an owner approves it, the cashier prepares offline access (PIN).
10:00  the internet goes. The app is reopened: offline sign-in, a wrong PIN
       is refused, the right one opens the till. Cash sales are taken,
       receipts and kitchen tickets printed (the print calls are counted).
       The browser is closed and the computer "restarts": reopened offline,
       PIN again, more sales. Card payment is not offered.
13:00  the internet is back. The till resumes online with the saved
       sign-in and sends everything. The server has each sale once, signed
       by the device under the pass, in the till's takings.
Then the same again, with the connection cut while sending.
"""
import os
import shutil
import sys
import tempfile
import uuid

import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_money_flows import OWNER, api, login, make_user  # noqa: E402

BASE = "http://127.0.0.1:18000"
PIN = "482915"
ok_count = 0


def check(cond, what):
    global ok_count
    if not cond:
        raise AssertionError(what)
    ok_count += 1
    print(f"  ok  {what}")


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    cid = api("GET", "/auth/me", cashier["token"]).json()["user"]["id"]
    r = api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 20000})
    check(r.status_code == 201, "the cashier's till is opened online")
    shift_id = r.json()["id"]
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"]
                 and p["price_ngwee"] == 5000)
    before = requests.get(f"{BASE}/api/v1/sales/shifts/current", headers={"Authorization": f"Bearer {cashier['token']}"}).json()
    review_before = len(api("GET", "/offline/devices", owner).json()["to_review"])

    profile = tempfile.mkdtemp(prefix="gb-till-")
    prints = []
    with sync_playwright() as p:
        def open_browser(offline=False):
            ctx = p.chromium.launch_persistent_context(profile, viewport={"width": 1280, "height": 900})
            ctx.add_init_script("window.print = () => { window.__prints = (window.__prints || 0) + 1 }")
            ctx.set_offline(offline)
            return ctx

        # ---- 08:00 online ----
        ctx = open_browser()
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # Signed in online exactly as the sign-in screen does it: the server's
        # answer kept in this browser's storage.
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
        check(True, "the till loaded online (menu and open till kept on the device)")
        page.goto(f"{BASE}/device")
        page.fill("input[placeholder^='Name']", "Counter till")
        page.click("button:has-text('Register')")
        page.wait_for_selector("text=Waiting for an owner", timeout=10000)
        check(True, "the device registered and waits for an owner")
        devices = api("GET", "/offline/devices", owner).json()["devices"]
        dev = next(d for d in devices if d["name"] == "Counter till" and d["status"] == "waiting")
        check(api("POST", f"/offline/devices/{dev['id']}/approve", owner).status_code == 200, "an owner approved it")
        page.reload()
        page.wait_for_selector("input[aria-label='New offline PIN']")
        page.fill("input[aria-label='New offline PIN']", "123456")
        page.fill("input[aria-label='Offline PIN again']", "123456")
        page.click("button:has-text('Prepare for offline')")
        page.wait_for_selector("text=Not a run like 123456", timeout=5000)
        check(True, "a weak PIN is refused")
        page.fill("input[aria-label='New offline PIN']", PIN)
        page.fill("input[aria-label='Offline PIN again']", PIN)
        page.click("button:has-text('Prepare for offline')")
        page.wait_for_selector("text=Ready. If the internet drops", timeout=20000)
        check(True, "offline access prepared with a PIN (pass signed by the server)")
        # let the service worker finish keeping the screens
        page.wait_for_timeout(2500)
        ctx.close()

        def unlock(ctx, wrong_first=False):
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f"{BASE}/till")
            page.wait_for_selector("text=Offline Mode", timeout=15000)
            page.wait_for_selector("text=Unlock Offline POS")
            if wrong_first:
                page.fill("#pin", "999999")
                page.click("button:has-text('Unlock Offline POS')")
                page.wait_for_selector("text=Wrong PIN", timeout=15000)
                check(True, "a wrong offline PIN is refused")
            page.fill("#pin", PIN)
            page.click("button:has-text('Unlock Offline POS')")
            page.wait_for_selector("text=Cash sales only", timeout=20000)
            return page

        def sell(page, tendered="100"):
            page.click(f".tile:has-text('{drink['name']}')")
            page.click("button:has-text('Take cash (offline)')")
            page.fill(".paying input", tendered)
            page.click(".paying button:has-text('Take cash')")
            page.wait_for_selector("text=saved on this device", timeout=10000)
            page.click("button:has-text('Print the receipt')")
            page.click("button:has-text('Print the kitchen ticket')")
            page.wait_for_timeout(300)
            prints.append(page.evaluate("window.__prints || 0"))
            page.click("button:has-text('Next order')")

        # ---- 10:00 the internet goes ----
        ctx = open_browser(offline=True)
        page = unlock(ctx, wrong_first=True)
        # The till redraws once the kept stock figures are read, so wait for
        # the note rather than counting it at the first paint.
        page.wait_for_selector(".offline-note:has-text('Card, mobile money and Lenco payments')", timeout=10000)
        check(True, "electronic payments are off offline")
        page.goto(f"{BASE}/books")
        page.wait_for_timeout(1500)
        check("/books" not in page.url, "an offline sign-in cannot open other screens (asks for the PIN again)")
        if "/offline-unlock" in page.url:
            page.fill("#pin", PIN)
            page.click("button:has-text('Unlock Offline POS')")
            page.wait_for_selector("text=Cash sales only", timeout=20000)
        for _ in range(2):
            sell(page)
        check(prints[-1] >= 2, "receipt and kitchen ticket printed for offline sales")
        check(page.locator(".waiting-list li").count() == 2, "two sales waiting on the device")
        page.click(".waiting-list li >> nth=0 >> text=Reprint receipt")
        ctx.close()

        # ---- the computer restarts, still offline ----
        ctx = open_browser(offline=True)
        page = unlock(ctx)
        check(page.locator(".waiting-list li").count() == 2, "the waiting sales survived the restart")
        sell(page, tendered="")

        # ---- 13:00 the internet is back ----
        ctx.set_offline(False)
        page.wait_for_selector("text=Online", timeout=60000)
        page.locator(".waiting-list li").first.wait_for(state="detached", timeout=60000)
        check(True, "back online with the saved sign-in; every waiting sale was sent")
        ctx.close()

        # ---- again, with the reply lost while sending ----
        ctx = open_browser(offline=True)
        page = unlock(ctx)
        sell(page)
        sell(page)
        lost = {"n": 0}

        def lose_first_reply(route):
            # The server gets the sale and saves it; the till never hears back.
            if lost["n"] == 0:
                lost["n"] += 1
                route.fetch()
                route.abort()
            else:
                route.continue_()
        ctx.route("**/api/v1/sales/offline/sales", lose_first_reply)
        ctx.set_offline(False)
        page.locator(".waiting-list li").first.wait_for(state="detached", timeout=120000)
        check(lost["n"] == 1, "the first reply was lost after the server had saved the sale")
        ctx.close()

    shutil.rmtree(profile, ignore_errors=True)
    after = requests.get(f"{BASE}/api/v1/sales/shifts/current", headers={"Authorization": f"Bearer {cashier['token']}"}).json()
    check(after["id"] == shift_id and after["orders"] - before["orders"] == 5,
          f"the server has exactly five sales on that till, none twice ({after['orders'] - before['orders']})")
    check(after["sales_ngwee"] - before["sales_ngwee"] == 5 * drink["price_ngwee"], "the till's takings include them once")
    review_after = len(api("GET", "/offline/devices", owner).json()["to_review"])
    check(review_after == review_before, "each sale checked out against its pass and the device's signature")
    dev = next(d for d in api("GET", "/offline/devices", owner).json()["devices"] if d["id"] == dev["id"])
    check(dev["reported_waiting"] == 0 and dev["last_sync_at"], "the device reported in with nothing left to send")
    print(f"\n{ok_count} checks passed")


if __name__ == "__main__":
    main()
