"""Forgotten password, end to end in a real browser: asking for the link,
the email, the link's page, choosing a new password, and signing in with it.

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/password_reset.py

Isolated test server only, with EMAIL_MODE=file: the link is read from the
email file the server wrote, as a person would open it from their inbox.
"""
import email as email_lib
import email.policy
import os
import re
import sys
import uuid
from datetime import datetime, timezone

import requests
from playwright.sync_api import sync_playwright
from sqlalchemy import select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.core.database import SessionLocal  # noqa: E402
from app.models.access import User  # noqa: E402
from test_email import MAIL  # noqa: E402
from test_money_flows import OWNER, login, make_user  # noqa: E402

BASE = "http://localhost:18000"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1
    print(f"  ok  {what}")


def mails_to(address):
    out = []
    for path in sorted(MAIL.glob("*.eml"), reverse=True):
        msg = email_lib.message_from_bytes(path.read_bytes(), policy=email_lib.policy.default)
        if msg["To"] == address:
            out.append((msg["Subject"], msg.get_body(preferencelist=("plain",)).get_content()))
    return out


def newest(address, pattern):
    for subject, body in mails_to(address):
        m = re.search(pattern, subject + "\n" + body)
        if m:
            return m.group(1)
    raise AssertionError(f"no email matching {pattern}")


def main():
    owner = login(**OWNER)
    person = make_user(owner, "cashier")
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == person["email"]))
        u.two_step_method = "email"
        u.email_verified_at = datetime.now(timezone.utc)
        db.commit()
    new_password = "Kp-new-" + uuid.uuid4().hex[:10]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        # ---- the sign-in page shows nobody ----
        page.goto(f"{BASE}/login")
        page.wait_for_selector("h1:has-text('Staff sign in')", timeout=15000)
        text = page.inner_text("body")
        check("@" not in text and "Test password" not in text and "I am signing in as" not in text,
              "the sign-in page shows no names, addresses, passwords or role cards")
        page.fill("#password", "abc")
        check(page.get_attribute("#password", "type") == "password", "the password is hidden at first")
        page.click("button[aria-controls='password']")
        check(page.get_attribute("#password", "type") == "text", "Show reveals the password")
        page.fill("#password", "")

        # ---- asking for the link ----
        page.click("a.forgot")
        page.wait_for_selector("h1:has-text('Forgot your password?')", timeout=10000)
        page.fill("#em", "not-an-address")
        page.locator("#em").blur()
        check(page.locator("text=Enter an email address like").count() == 1, "a malformed address is caught before sending")
        page.fill("#em", person["email"])
        page.click("button:has-text('Send reset link')")
        page.wait_for_selector("h1:has-text('Check your inbox')", timeout=15000)
        masked = person["email"][0] + "***@" + person["email"].split("@")[1]
        check(page.locator(f"text={masked}").count() >= 1, "the inbox page shows the address partly hidden")
        check(page.locator("text=stops working in").count() == 0, "no countdown of a link that may not exist")
        check(page.locator("button:has-text('Resend link in')").count() == 1, "resend waits, with the server's wait shown")
        check(page.locator("button:has-text('Change email address')").count() == 1
              and page.locator("text=Back to sign in").count() >= 1, "change address and back to sign in are offered")
        link = newest(person["email"], r"(https?://\S+/reset-password#token=\S+)")
        check("#token=" in link, "the email holds a link with the token after #, never sent to a server log")

        # The same answer for an address with no account.
        page.goto(f"{BASE}/forgot-password")
        page.fill("#em", f"nobody-{uuid.uuid4().hex[:6]}@test.zm")
        page.click("button:has-text('Send reset link')")
        page.wait_for_selector("h1:has-text('Check your inbox')", timeout=15000)
        check(True, "an unknown address gets the same answer")

        # ---- opening the link ----
        path = link.split("://", 1)[1].split("/", 1)[1]
        page.goto(f"{BASE}/{path}")
        page.wait_for_selector("h1:has-text('Choose a new password')", timeout=15000)
        check("token" not in page.url, "the token is taken out of the address bar")
        check(page.locator(f"text={masked}").count() >= 1 and page.locator(f"text={person['email']}").count() == 0,
              "the page names the account with its address partly hidden")
        check(page.locator("#cur").count() == 0, "the forgotten password is never asked for")
        page.fill("#np", "short")
        page.fill("#np2", "short")
        check(page.locator(".rules li:not(.ok) >> text=At least 10 characters").count() == 1,
              "the checklist shows the length rule is not met")
        page.click("button:has-text('Reset password')")
        check(page.locator("text=does not meet every requirement").count() == 1, "a short password is refused before it is sent")
        page.fill("#np", new_password)
        page.fill("#np2", new_password + "x")
        page.click("button:has-text('Reset password')")
        check(page.locator("text=do not match").count() == 1, "two different passwords are caught")
        page.fill("#np2", new_password)
        check(page.locator(".rules li.ok").count() == 5, "every rule is ticked for a good password")
        page.click("button:has-text('Reset password')")
        page.wait_for_selector("h1:has-text('Password reset')", timeout=15000)
        check(True, "the new password is saved")

        # ---- the link works once ----
        again = browser.new_page(viewport={"width": 390, "height": 844})
        again.goto(f"{BASE}/{path}")
        again.wait_for_selector("h1:has-text(\"This link can't be used\")", timeout=15000)
        check(again.locator("text=already been used").count() == 1, "and says plainly that it was already used")
        check(again.locator("a:has-text('Request a new link')").count() == 1, "and offers a new link")
        again.close()

        # ---- the old password no longer works; the new one does, with its code ----
        old = requests.post(f"{BASE}/api/v1/auth/login", json={"email": person["email"], "password": person["password"]})
        check(old.status_code == 401, "the old password is refused")
        page.goto(f"{BASE}/login")
        page.wait_for_selector("#email", timeout=15000)
        page.fill("#email", person["email"])
        page.fill("#password", new_password)
        page.click("button.primary:has-text('Sign in')")
        page.wait_for_selector("#code", timeout=15000)
        subject = mails_to(person["email"])[0][0]
        check(not re.search(r"\b\d{6}\b", subject), "the code is not in the email subject")
        page.fill("#code", newest(person["email"], r"Your code is: (\d{6})"))
        page.click("button:has-text('Verify and sign in')")
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
        check(True, "signing in with the new password and the emailed code works, with no role chosen")
        check(any("password was reset" in s.lower() for s, _ in mails_to(person["email"])[:6]),
              "a security email tells the person their password was reset")
        check(not errors, f"no script errors {errors}")
        check(page.evaluate("document.scrollingElement.scrollWidth") <= 390, "the pages fit a phone")
        browser.close()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
