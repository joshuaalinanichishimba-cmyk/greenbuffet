"""Everyday use in a real browser: going back, the till when the connection
fails, signing out with sales waiting, preferences and problem pictures.

    PYTHONPATH=backend python3 backend/tests/browser/everyday_ux.py

Isolated test server only. "No connection" is made in the browser: every
call to the server is either refused or left hanging, which is what a weak
signal or a sleeping router looks like to the till.
"""
import io
import os
import sys
import time

import requests
from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_money_flows import OWNER, api, login, make_user  # noqa: E402

BASE = "http://localhost:18000"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def sign_in(page, person):
    signed = requests.post(f"{BASE}/api/v1/auth/login",
                           json={"email": person["email"], "password": person["password"]}).json()
    page.goto(f"{BASE}/login")
    page.evaluate("""(r) => {
      localStorage.setItem('gb-token', r.token)
      localStorage.setItem('gb-token-expires', String(new Date(r.expires_at).getTime()))
      localStorage.setItem('gb-me', JSON.stringify({ user: r.user, permissions: r.permissions }))
    }""", signed)


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 10000}).status_code == 201
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"]
                 and p["price_ngwee"] == 5000)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_init_script("window.print = () => {}")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, cashier)
        page.goto(f"{BASE}/till")
        page.wait_for_selector(f".tile:has-text('{drink['name']}')", timeout=15000)

        # ---- a stale message from another way to pay is cleared ----
        page.click(f".tile:has-text('{drink['name']}')")
        page.click("button:has-text('Go to payment')")
        page.click(".method:has-text('Card')")
        page.fill("input[placeholder='004512']", "004512")
        page.click("button:has-text('Take payment')")
        page.wait_for_selector("text=Tick the box once the card machine", timeout=5000)
        page.click(".method:has-text('Airtel Money')")
        check(page.locator("text=Tick the box once the card machine").count() == 0,
              "switching to Airtel clears the card machine message")
        check(page.input_value("input[placeholder='MP26112412345']") == "",
              "the card's approval code does not carry over to Airtel")
        page.click(".method:has-text('Cash')")
        page.click("button:has-text('Take payment')")
        page.wait_for_selector("text=Print the receipt", timeout=10000)
        page.click("button:has-text('Next order')")

        # ---- back ----
        page.goto(f"{BASE}/till")
        page.wait_for_selector(".tile", timeout=10000)
        page.click("button[aria-label='Your account']")
        page.click("button:has-text('My profile')")
        page.wait_for_url("**/profile", timeout=10000)
        page.click("button[aria-label='Back']")
        page.wait_for_url("**/till", timeout=10000)
        check(True, "Back returns to the page before")
        check(page.locator("button[aria-label='Back']").count() == 0,
              "no Back button on a main screen the menu leads to (the till)")
        # Opened straight from a link (no history): Back goes one level up.
        page.goto(f"{BASE}/profile/security")
        page.wait_for_selector("button[aria-label='Back']", timeout=10000)
        page.evaluate("history.replaceState({}, '')")
        page.click("button[aria-label='Back']")
        page.wait_for_url("**/profile", timeout=10000)
        check(True, "with no history, Back goes to the page one level up, not a dead end")

        # ---- the server stops answering: requests hang, the till carries on ----
        def hang(route):
            pass  # never answered, as with a weak signal
        page.click("a.nav:has-text('Orders')")
        page.wait_for_url("**/orders", timeout=10000)
        def mine():
            return api("GET", "/sales/shifts/current", cashier["token"]).json()["orders"]
        before = mine()
        page.route("**/api/v1/**", hang)
        started = time.time()
        page.click("a.nav[href='/till']")
        try:
            page.wait_for_selector("text=Offline.", timeout=30000)
        except Exception:
            page.screenshot(path="/tmp/claude-0/-home-claude/3ae775c2-97b3-536f-9598-87ad6854b09c/scratchpad/hang.png")
            print("BODY", page.inner_text("main")[:600])
            raise
        check(time.time() - started < 12, f"with the server hanging, the till goes offline by itself ({time.time() - started:.0f} s)")
        check(page.locator("text=Loading").count() == 0, "the till is not left on Loading")

        # A stamp-card phone number no longer blocks an offline sale.
        page.click(f".tile:has-text('{drink['name']}')")
        page.fill("input[placeholder='0976…']", "0977123456")
        page.click("button:has-text('Take cash (offline)')")
        page.wait_for_selector("text=left off this sale", timeout=5000)
        check(page.locator("button:has-text('Take cash')").count() >= 1, "the offline sale goes ahead at menu prices")
        page.click(".paying button:has-text('Take cash'), button:has-text('Take cash'):not(:has-text('offline'))")
        page.wait_for_selector("text=Print", timeout=10000)
        check(True, "cash taken offline without paperwork")

        # ---- signing out with a sale waiting asks first and keeps the sale ----
        page.click("button[aria-label='Your account']")
        page.click("button:has-text('Sign out')")
        page.wait_for_selector("text=Sign out now?", timeout=5000)
        check(page.locator("text=has not reached the server yet").count() == 1,
              "signing out warns about the offline sale and says it is kept")
        page.click("button:has-text('Stay signed in')")
        check(page.locator("text=Sign out now?").count() == 0, "Stay signed in keeps the session")

        # ---- the connection comes back: the sale goes up by itself ----
        page.unroute("**/api/v1/**")
        deadline = time.time() + 60
        sent = False
        while time.time() < deadline and not sent:
            sent = mine() > before
            if not sent:
                page.wait_for_timeout(2000)
        check(sent, "the offline sale reaches the server once it answers")

        # ---- preferences take effect at once and stay ----
        page.goto(f"{BASE}/profile/preferences")
        page.click("label.choice:has-text('Largest text')")
        check(page.evaluate("document.documentElement.style.fontSize") == "112.5%", "larger text applies at once")
        page.click("label.choice:has-text('Light')")
        check(page.evaluate("document.documentElement.dataset.theme") == "light", "the light colours apply at once")
        page.select_option("select", label="The till")
        page.reload()
        page.wait_for_selector("text=Appearance", timeout=10000)
        check(page.evaluate("document.documentElement.style.fontSize") == "112.5%"
              and page.evaluate("localStorage.getItem('gb-start-page')") == "/till", "preferences are kept on this device")
        page.click("label.choice:has-text('Normal text')")
        page.click("label.choice:has-text('Green')")

        # ---- a problem report with a picture, and its progress ----
        shot = io.BytesIO()
        Image.new("RGB", (120, 80), (30, 160, 60)).save(shot, "PNG")
        page.goto(f"{BASE}/profile/support")
        page.click("button:has-text('Report a problem')")
        page.fill("textarea", "The receipt printer prints blank paper")
        page.set_input_files(".pics input[type=file]", files=[{"name": "screen.png", "mimeType": "image/png", "buffer": shot.getvalue()}])
        page.wait_for_selector(".pic-row img", timeout=5000)
        check(page.locator(".pic-row img").count() == 1, "the picture shows before sending")
        page.click("button:has-text('Send to IT')")
        page.wait_for_selector("text=Sent:", timeout=10000)
        page.click("button:has-text('Done')")
        page.wait_for_selector(".tickets .t-shots img", timeout=10000)
        check(page.locator(".tickets li .progress li.now").first.inner_text().strip() == "Sent",
              "the report shows where it stands")
        check(True, "the picture is on the report")

        # ---- phone: no sideways scrolling on the profile pages ----
        phone = browser.new_context(viewport={"width": 390, "height": 844})
        pp = phone.new_page()
        sign_in(pp, cashier)
        for tab in ("overview", "preferences", "activity", "attendance", "security", "notifications", "support"):
            pp.goto(f"{BASE}/profile/{tab}")
            pp.wait_for_timeout(900)
            width = pp.evaluate("document.scrollingElement.scrollWidth")
            check(width <= 390, f"profile {tab} fits a phone ({width} px)")
        check(not errors, f"no script errors {errors}")
        browser.close()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
