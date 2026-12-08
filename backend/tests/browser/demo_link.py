"""The private demo link in a real browser (1.38.0).

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/demo_link.py

Starts a second isolated test server on 127.0.0.1:18001 with a demo key.
"""
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

KEY = secrets.token_urlsafe(24)
BASE = "http://localhost:18001"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def main():
    backend = Path(__file__).resolve().parents[2]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18001"],
                            cwd=backend, env=dict(os.environ, DEMO_LINK_KEY=KEY),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(BASE + "/api/v1/health", timeout=2).ok:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            page.goto(f"{BASE}/demo")
            page.wait_for_selector("text=needs the full demo link", timeout=20000)
            check(page.locator(".demo-account").count() == 0, "without the key nothing is listed")

            page.goto(f"{BASE}/demo#wrong-key-{secrets.token_hex(4)}")
            page.reload()
            page.wait_for_selector(".alert.error", timeout=20000)
            check("not valid" in page.inner_text(".alert.error"), "a wrong key is refused")

            page.goto(f"{BASE}/demo#{KEY}")
            page.reload()
            page.wait_for_selector(".demo-account", timeout=20000)
            check(KEY not in page.url, "the key is taken out of the address bar")
            text = page.inner_text("body")
            check("@" not in text and "password" not in text.lower().split("demo accounts can")[0],
                  "no email addresses or passwords are shown")
            roles = page.locator(".demo-role").all_inner_texts()
            check(len(roles) >= 1, f"demo accounts listed: {', '.join(roles)}")

            page.locator(".demo-account").first.click()
            page.wait_for_url(lambda u: "/demo" not in u, timeout=30000)
            page.wait_for_selector(".demo-strip", timeout=20000)
            check(True, "one tap opens the account, with the demo strip on screen")

            page.click("button:has-text('Switch demo account')")
            # A confirmation may appear when a sale is open; none here.
            page.wait_for_url("**/demo", timeout=20000)
            page.wait_for_selector(".demo-account", timeout=20000)
            check(True, "Switch demo account comes back to the list without the link again")

            check(not errors, f"no script errors {errors}")
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=20)
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
