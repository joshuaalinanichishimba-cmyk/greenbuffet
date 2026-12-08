"""Opening the app again with a kept sign-in (1.37.0), in a real browser.

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/fast_reopen.py

What it proves:
- the screens open at once from the kept sign-in, without waiting for the
  server (its answer is held back on purpose here, as a sleeping server would);
- after a few seconds of waiting the connection chip says the server is
  starting, instead of only spinning;
- if the server then refuses the sign-in, the person is sent to sign in;
- if the server cannot be reached at all, the offline sign-in is asked for:
  a kept sign-in still opens nothing by itself;
- the header does not ask for the counter wait time on roles that cannot see
  it, and does not ask again on every page change.

Isolated test server only.
"""
import os
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_money_flows import OWNER, login, make_user  # noqa: E402

BASE = "http://localhost:18000"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def sign_in(page, who):
    page.goto(f"{BASE}/login")
    page.wait_for_selector("#email", timeout=20000)
    page.fill("#email", who["email"])
    page.fill("#password", who["password"])
    page.click("button.primary:has-text('Sign in')")
    page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
    page.wait_for_selector(".link-chip", timeout=20000)


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    analyst = make_user(owner, "analyst")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        errors = []

        # ---- reopening while the server is slow ----
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, cashier)

        held = []
        page.route("**/api/v1/auth/me", lambda route: held.append(route))
        started = time.time()
        page.goto(f"{BASE}/")
        page.wait_for_selector(".link-chip", timeout=6000)
        opened = time.time() - started
        check(opened < 5, f"the app opened from the kept sign-in without waiting for the server ({opened:.1f} s)")
        page.wait_for_selector(".link-chip:has-text('Server starting')", timeout=8000)
        check(True, "while the server is slow the chip says it is starting")
        check(len(held) >= 1, "the server's answer was really being held back")
        for route in held:
            route.continue_()
        page.wait_for_selector(".link-chip:has-text('Online')", timeout=20000)
        check("/login" not in page.url, "once the server answers, the person carries on where they were")
        page.unroute("**/api/v1/auth/me")

        # ---- the server refuses the kept sign-in ----
        page.route("**/api/v1/auth/me", lambda r: r.fulfill(status=401, content_type="application/json",
                                                             body='{"detail":"ended"}'))
        page.goto(f"{BASE}/")
        page.wait_for_url("**/login", timeout=15000)
        check(True, "a refused sign-in sends the person to sign in")
        page.unroute("**/api/v1/auth/me")
        context.close()

        # ---- the server cannot be reached at all ----
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, cashier)
        page.route("**/api/v1/**", lambda r: r.abort("internetdisconnected"))
        page.goto(f"{BASE}/")
        page.wait_for_url("**/offline-unlock", timeout=60000)
        check(True, "with the server out of reach, the offline sign-in is asked for, not the screens")
        page.unroute("**/api/v1/**")
        context.close()

        # ---- the header's counter wait time ----
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        asked = []
        page.on("request", lambda r: asked.append(r.url) if "/dashboard/service" in r.url else None)
        sign_in(page, analyst)
        page.wait_for_timeout(1500)
        check(not asked, "a role that cannot see the wait time is never asked for it (no refusals every 30 s)")
        context.close()

        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        asked = []
        page.on("request", lambda r: asked.append(r.url) if "/dashboard/service" in r.url else None)
        sign_in(page, cashier)
        page.wait_for_timeout(1000)
        first = len(asked)
        for path in ("/orders", "/till", "/orders", "/"):
            page.locator(f"a[href='{path}']").first.click()
            page.wait_for_url(f"**{path}", timeout=10000)
            page.wait_for_timeout(400)
        check(first >= 1 and len(asked) == first,
              f"moving between pages does not ask for the wait time again ({first} then {len(asked)})")
        context.close()

        check(not errors, f"no script errors {errors}")
        browser.close()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
