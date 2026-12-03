"""The emailed-code sign-in screen in a real browser: the code's countdown,
help when the email is slow, pasting a code with spaces, "Trust this device",
and the trusted device skipping the code next time but not the password.

    source /tmp/gbtest/env.sh
    PYTHONPATH=backend python3 backend/tests/browser/sign_in_code.py

Isolated test server only, with EMAIL_MODE=file: the code is read from the
email file the server wrote, as a person would read it from their inbox.
"""
import email as email_lib
import email.policy
import os
import re
import sys
from datetime import datetime, timezone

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


def newest_code(address):
    for path in sorted(MAIL.glob("*.eml"), reverse=True):
        msg = email_lib.message_from_bytes(path.read_bytes(), policy=email_lib.policy.default)
        if msg["To"] == address:
            m = re.search(r"\b(\d{6})\b", msg["Subject"])
            if m:
                return m.group(1)
    raise AssertionError("no code emailed")


def use_email_codes(address):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == address))
        u.two_step_method = "email"
        u.email_verified_at = u.email_verified_at or datetime.now(timezone.utc)
        db.commit()


def fill_password(page, person):
    # The list of kinds of account arrives a moment after the page and may
    # fill in a test person: wait for it, so it cannot overwrite what is typed.
    with page.expect_response(lambda r: "/auth/roles" in r.url, timeout=15000):
        page.goto(f"{BASE}/login")
    page.wait_for_selector("#email", timeout=15000)
    page.wait_for_timeout(300)
    # The demo account picker may preselect a kind of account; this person
    # is a cashier, so choose that if the picker is shown.
    if page.locator(".kinds").count():
        page.click(".kinds >> text=Cashier")
    page.fill("#email", person["email"])
    page.fill("#password", person["password"])
    page.click("button.go")


def main():
    owner = login(**OWNER)
    person = make_user(owner, "cashier")
    use_email_codes(person["email"])

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        fill_password(page, person)
        page.wait_for_selector("#code", timeout=15000)
        check(page.locator("text=This code works for another").count() == 1, "the code's time left is shown")
        first = page.inner_text("p.hint >> nth=1")
        page.wait_for_timeout(2100)
        check(page.inner_text("p.hint >> nth=1") != first, "the countdown moves")
        page.click("summary:has-text('The email has not come')")
        check(page.locator("text=Look in Spam").is_visible(), "help for a slow email opens")
        check(page.locator("label.trust input").count() == 1 and not page.is_checked("label.trust input"),
              "Trust this device is offered to a cashier and starts unticked")

        code = newest_code(person["email"])
        page.focus("#code")
        page.evaluate("""(text) => {
          const box = document.querySelector('#code')
          const data = new DataTransfer()
          data.setData('text/plain', text)
          box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
        }""", f"Your code is {code[:3]} {code[3:]}")
        check(page.input_value("#code") == code, "pasting a code with words and a space keeps the six digits")
        page.check("label.trust input")
        page.click("button.go")
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
        check(page.evaluate("localStorage.getItem('gb-token')") == "cookie"
              and "gb_session" not in page.evaluate("document.cookie"),
              "the sign-in is in an HttpOnly cookie: no token in storage, none readable by scripts")
        check(any(c["name"] == "gb_session" and c["httpOnly"] and c["sameSite"] == "Strict"
                  for c in ctx.cookies()), "the browser holds it as HttpOnly and SameSite=Strict")
        kept = page.evaluate(f"localStorage.getItem('gb-trust:{person['email']}')")
        check(bool(kept) and "until" in kept, "the trusted device is remembered on this browser")

        # Sign out, then back in: password only.
        page.evaluate("localStorage.removeItem('gb-token'); localStorage.removeItem('gb-me')")
        fill_password(page, person)
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
        check(page.locator("#code").count() == 0, "on the trusted device, the password alone signs in")

        # A wrong password still fails on a trusted device.
        page.evaluate("localStorage.removeItem('gb-token'); localStorage.removeItem('gb-me')")
        fill_password(page, {**person, "password": "not-the-password-1"})
        page.wait_for_selector("text=Email or password is incorrect", timeout=10000)
        check(True, "a wrong password is refused on a trusted device")

        page.fill("#password", person["password"])
        page.click("button.go")
        # Wrong try just now: the code is asked for again, as it should be.
        page.wait_for_selector("#code", timeout=15000)
        check(True, "after a wrong password, the trusted device asks for the code again")
        width = page.evaluate("document.scrollingElement.scrollWidth")
        check(width <= 390, f"the code screen fits a phone ({width} px)")

        # The person's security page lists the trusted device and removes it.
        page.fill("#code", newest_code(person["email"]))
        page.click("button.go")
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
        page.goto(f"{BASE}/profile/security")
        page.wait_for_selector("h3:has-text('Trusted devices')", timeout=15000)
        card = page.locator(".card:has(h3:has-text('Trusted devices'))")
        check(card.locator("li").count() == 1, "the trusted device is listed on the security page")
        check(page.locator("text=Sign-in policy for everyone").count() == 0, "a cashier does not see the sign-in policy")
        card.locator("button:has-text('Remove')").click()
        card.locator("li").first.wait_for(state="detached", timeout=10000)
        check(card.locator("li").count() == 0, "removing it takes it off the list")

        # An owner sees and can change the policy.
        page.goto(f"{BASE}/login")
        page.evaluate("""(r) => {
          localStorage.setItem('gb-token', r.token)
          localStorage.setItem('gb-token-expires', String(new Date(r.expires_at).getTime()))
          localStorage.setItem('gb-me', JSON.stringify({ user: r.user, permissions: r.permissions }))
        }""", __import__("requests").post(f"{BASE}/api/v1/auth/login", json=OWNER).json())
        page.goto(f"{BASE}/profile/security")
        page.wait_for_selector("text=Sign-in policy for everyone", timeout=15000)
        check(page.is_checked("label.choice-row:has-text('Owners and IT') input")
              and page.is_disabled("label.choice-row:has-text('Owners and IT') input"),
              "owners and IT are always ticked and cannot be unticked")
        check(page.locator("button:has-text('Save the policy')").is_disabled(), "saving needs the password first")
        width = page.evaluate("document.scrollingElement.scrollWidth")
        check(width <= 390, f"the security page fits a phone ({width} px)")
        check(not errors, f"no script errors {errors}")
        browser.close()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
