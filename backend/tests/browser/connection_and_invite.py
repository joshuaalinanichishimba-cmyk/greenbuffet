"""Connection messages and the owner invitation page, in a real browser (1.41.0).

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/connection_and_invite.py

Starts a second isolated test server on http://localhost:18004 (same test
database) serving the built app. The browser's requests are intercepted to
play each server condition, so each message is checked as staff would see it:
- server starting (503 "starting") → "The server is starting…" and Retry;
- server not answering (502 from the relay) → "not answering yet";
- start-up failed (503 "failed") → "temporarily unavailable";
- network failure while the device is online → "Unable to connect…";
- device offline → "no internet connection";
- recovery: once the server answers, the message goes away by itself;
- a sign-in submitted while the server is starting says so, and only one
  request is sent for a double-click;
- an owner invitation link fills in the address and code, hides the PIN, and
  removes the code from the address bar.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

BASE = "http://localhost:18004"
API = BASE + "/api/v1"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def main():
    backend = Path(__file__).resolve().parents[2]
    env = dict(os.environ, APP_URL=BASE, CORS_ORIGINS=BASE)
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18004"],
                            cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(API + "/health", timeout=2).ok:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.5)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context()
            page = ctx.new_page()
            mode = {"health": "starting", "login": "starting", "logins": 0}

            def health(route):
                m = mode["health"]
                if m == "ok":
                    return route.continue_()
                if m == "abort":
                    return route.abort("connectionrefused")
                if m == "502":
                    return route.fulfill(status=502, body="Bad gateway")
                body = {"status": m, "database": "checking", "detail": "x", "seconds": 1}
                route.fulfill(status=503, content_type="application/json", body=json.dumps(body))

            def login(route):
                mode["logins"] += 1
                if mode["login"] == "starting":
                    time.sleep(0.4)
                    return route.fulfill(status=503, content_type="application/json", body=json.dumps(
                        {"detail": "The server is starting. This may take a moment.", "server_state": "starting"}))
                route.continue_()

            page.route("**/api/v1/health", health)
            page.route("**/api/v1/auth/login", login)

            page.goto(BASE + "/login")
            status = page.locator("[data-conn]")
            status.wait_for(timeout=15000)
            check("server is starting" in status.inner_text().lower(), "starting server: 'The server is starting'")
            check(page.get_by_role("button", name="Retry connection").is_visible(), "Retry connection button shown")

            mode["health"] = "502"
            page.get_by_role("button", name="Retry connection").click()
            page.wait_for_function("() => document.querySelector('[data-conn]')?.dataset.state === 'waking'",
                                   timeout=10000)
            check("not answering yet" in status.inner_text(), "502 from the relay: 'not answering yet'")

            mode["health"] = "failed"
            page.get_by_role("button", name="Retry connection").click()
            page.wait_for_function("() => document.querySelector('[data-conn]')?.dataset.state === 'unavailable'",
                                   timeout=10000)
            check("temporarily unavailable" in status.inner_text(), "failed start-up: 'temporarily unavailable'")

            mode["health"] = "abort"
            page.get_by_role("button", name="Retry connection").click()
            page.wait_for_function("() => document.querySelector('[data-conn]')?.dataset.state === 'unreachable'",
                                   timeout=10000)
            check("Unable to connect" in status.inner_text(), "network failure while online: 'Unable to connect'")

            mode["health"] = "ok"
            page.locator("[data-conn] button").click()
            page.wait_for_function("() => !document.querySelector('[data-conn]')", timeout=15000)
            check(True, "server answers again: the message goes away")

            # A sign-in while the server is starting: a clear message, one request.
            tab = page.get_by_role("tab", name="Password")
            if tab.count():
                tab.click()
            page.locator("input[autocomplete='username']").first.fill("owner@greenbuffet.zm")
            page.locator("input[type='password']").first.fill("not-the-real-password-1")
            submit = page.locator("form button.primary").first
            submit.dblclick()
            page.keyboard.press("Enter")
            page.wait_for_timeout(1500)
            text = page.locator("body").inner_text()
            check("server is starting" in text.lower(), "sign-in during start-up: 'The server is starting'")
            check(mode["logins"] == 1, f"double-click sent one sign-in request (sent {mode['logins']})")
            check("incorrect" not in text.lower(), "a server problem is never shown as a wrong password")

            # The device losing its internet (last: Chromium's offline mode
            # can hold intercepted requests afterwards).
            page.goto(BASE + "/login")
            page.wait_for_timeout(1000)
            ctx.set_offline(True)
            page.wait_for_function("() => document.querySelector('[data-conn]')?.dataset.state === 'offline'",
                                   timeout=10000)
            check("no internet" in page.locator("[data-conn]").inner_text(), "device offline: 'no internet connection'")
            ctx.set_offline(False)
            page.unroute("**/api/v1/health")
            page.unroute("**/api/v1/auth/login")

            # The owner invitation link.
            page.goto(BASE + "/activate#account=new.owner%40test.zm&code=ABCDE-FGH23")
            page.wait_for_selector("#account", timeout=10000)
            check(page.input_value("#account") == "new.owner@test.zm", "invitation fills in the email address")
            check(page.input_value("#code") == "ABCDE-FGH23", "invitation fills in the code")
            check("code=" not in page.url, "the code is removed from the address bar")
            check(page.locator(".pin-set").count() == 0, "an owner invitation offers no PIN")
            browser.close()
    finally:
        proc.terminate()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
