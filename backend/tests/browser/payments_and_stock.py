"""Card machines, the mobile money prompt, the shopping list and counted
stock, in a real browser.

    PYTHONPATH=backend python3 backend/tests/browser/payments_and_stock.py

Isolated test server only. Lenco is switched off on the test server, so the
mobile money part answers the till's Lenco calls inside the browser (a
stand-in for the server's answers, not for Lenco): it checks what the cashier
sees while waiting, after a refusal, and that the number picks the network.
The server's own Lenco handling is covered by tests/test_lenco.py. Card,
stock and shopping list run against the real test server.
"""
import json
import os
import sys
import uuid

import requests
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


def place(page, drink):
    page.goto(f"{BASE}/till")
    page.wait_for_selector(f".tile:has-text('{drink['name']}')", timeout=15000)
    page.click(f".tile:has-text('{drink['name']}')")
    page.click("button:has-text('Go to payment')")
    page.wait_for_selector(".paying", timeout=10000)


def main():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    manager = make_user(owner, "manager")
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 10000}).status_code == 201
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"]
                 and p["price_ngwee"] == 5000)
    made_machines = []

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---- card, with two machines on the counter ----
        for name in ("Front", "Back"):
            r = api("POST", "/sales/card-terminals", owner, json={"name": f"{name} {uuid.uuid4().hex[:4]}", "bank": "Zanaco"})
            made_machines.append(r.json())
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            sign_in(page, cashier)
            place(page, drink)
            page.click(".method:has-text('Card')")
            check(page.locator("text=types their PIN on the machine").count() == 1, "card steps tell the cashier what to do")
            page.fill("input[placeholder='004512']", "12")
            page.click("button:has-text('Take payment')")
            check(page.locator("text=Choose which card machine").count() == 1, "with two machines, one must be chosen")
            page.select_option("select", label=made_machines[0]["name"])
            page.click("button:has-text('Take payment')")
            check(page.locator("text=approval code printed").count() == 1, "a code that is too short is refused on the till")
            code = uuid.uuid4().hex[:6].upper()
            page.fill("input[placeholder='004512']", code)
            page.click("button:has-text('Take payment')")
            check(page.locator("text=printed APPROVED. If it said DECLINED").count() == 1,
                  "nothing is taken until the cashier says the machine approved it")
            page.check("label:has-text('The card machine printed APPROVED') input")
            page.click("button:has-text('Take payment')")
            page.wait_for_selector("text=Print the receipt", timeout=10000)
            check(True, "card payment taken with the machine and approval code")
            # The same slip on another order is refused.
            page.click("button:has-text('Next order')")
            place(page, drink)
            page.click(".method:has-text('Card')")
            page.select_option("select", label=made_machines[0]["name"])
            page.fill("input[placeholder='004512']", code)
            page.check("label:has-text('The card machine printed APPROVED') input")
            page.click("button:has-text('Take payment')")
            page.wait_for_selector("text=never typed in twice", timeout=10000)
            check(True, "the same approval code from the same machine is refused")
            page.close()
        finally:
            for m in made_machines:
                api("PATCH", f"/sales/card-terminals/{m['id']}", owner,
                    json={"name": m["name"], "bank": m["bank"], "terminal_number": "", "is_active": False})

        # ---- mobile money prompt, with the server's Lenco answers stood in ----
        page = browser.new_page(viewport={"width": 390, "height": 844})
        sign_in(page, cashier)
        state = {"status": "pending", "polls": 0}

        def lenco(route):
            url, method = route.request.url, route.request.method
            if url.endswith("/lenco/status"):
                return route.fulfill(json={"enabled": True, "mode": "sandbox", "operators": ["airtel", "mtn", "zamtel"]})
            body = {"id": "c1", "order_id": "o", "order_number": "X", "reference": "GB-x", "phone_last4": "4567",
                    "amount_ngwee": 5000, "reason": "", "payment_id": None, "mode": "sandbox",
                    "created_at": "2026-01-01T00:00:00Z", "created_by": "t"}
            if method == "POST" and url.endswith("/lenco/collections"):
                sent = json.loads(route.request.post_data)
                state["sent"] = sent
                state["key"] = route.request.headers.get("idempotency-key")
                return route.fulfill(status=201, json={**body, "operator": sent["operator"], "status": "pending",
                                                       "created_at": __import__("datetime").datetime.utcnow().isoformat() + "Z"})
            if method == "GET" and "/lenco/collections/" in url:
                state["polls"] += 1
                return route.fulfill(json={**body, "operator": "mtn", "status": state["status"],
                                           "reason": "Customer declined" if state["status"] == "failed" else ""})
            return route.continue_()
        page.route("**/api/v1/lenco/**", lenco)
        place(page, drink)
        page.click(".method:has-text('Airtel Money')")
        page.wait_for_selector("text=Customer's mobile money number", timeout=10000)
        check(page.locator("input[placeholder='MP26112412345']").count() == 0,
              "with Lenco on, the cashier types the customer's number, not a transaction number")
        page.fill("input[placeholder='0971234567']", "096 123 4567")
        page.wait_for_selector("text=MTN MoMo number", timeout=5000)
        check(page.locator(".method.on:has-text('MTN MoMo')").count() == 1, "an MTN number switches the network to MTN")
        page.click("button:has-text('Send payment request')")
        page.wait_for_selector("text=Waiting for the customer", timeout=10000)
        check(state["sent"]["operator"] == "mtn" and state["sent"]["phone"] == "0961234567"
              and "pin" not in json.dumps(state["sent"]).lower(), "the request carries the number and network, never a PIN")
        check(page.locator("text=Never ask for their PIN").count() == 1, "the cashier is reminded never to ask for the PIN")
        check(page.locator("button:has-text('Stop waiting (in')").is_disabled(), "stopping is not offered straight away")
        check(page.locator("button:has-text('Send payment request')").is_disabled(), "a second request cannot be sent while waiting")
        page.wait_for_timeout(3500)
        check(state["polls"] >= 1, "the till checks by itself while waiting")
        state["status"] = "failed"
        page.wait_for_selector("text=Not paid", timeout=10000)
        check(page.locator("text=Customer declined").count() == 1, "a refusal is shown in plain words")
        first_key = state["key"]
        page.click("button:has-text('Try again')")
        state["status"] = "pending"
        page.click("button:has-text('Send payment request')")
        page.wait_for_selector("text=Waiting for the customer", timeout=10000)
        check(state["key"] != first_key, "a new attempt after a refusal is a new request")
        page.close()

        # ---- inventory: counted items and the shopping list ----
        cola = api("POST", "/menu/ingredients", owner, json={
            "name": f"Cola {uuid.uuid4().hex[:4]}", "unit": "bottle", "cost_ngwee": 1200,
            "pack_name": "crate", "pack_size_milli": 24000}).json()
        api("POST", "/stock/count", owner, json={"ingredient_id": cola["id"], "counted_milli": 6000})
        api("POST", "/stock/reorder-level", owner, json={"ingredient_id": cola["id"], "reorder_milli": 12000})
        page = browser.new_page(viewport={"width": 390, "height": 844})
        sign_in(page, manager)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/stock")
        page.wait_for_selector(f".stock-card:has-text('{cola['name']}')", timeout=10000)
        card = page.locator(f".stock-card:has-text('{cola['name']}')")
        check("6 bottles" in card.inner_text() and "Running low" in card.inner_text(),
              "a drink is shown in bottles and marked running low")
        page.fill("input[aria-label='Find an item']", cola["name"])
        check(page.locator(".stock-card").count() == 1, "the search finds one item")
        page.click("button:has-text('Shopping list')")
        page.wait_for_selector(f".suggest li:has-text('{cola['name']}')", timeout=10000)
        check("1 crate" in page.locator(f".suggest li:has-text('{cola['name']}')").inner_text(),
              "the suggestion is in whole crates")
        page.click(f".suggest li:has-text('{cola['name']}') button:has-text('Add')")
        line = page.locator(f".cards .stock-card:has-text('{cola['name']}')")
        line.wait_for(timeout=10000)
        page.click(f".cards .stock-card:has-text('{cola['name']}') button[aria-label='More {cola['name']}']")
        page.wait_for_selector(f".cards .stock-card:has-text('{cola['name']}') .qty:has-text('2 crates')", timeout=10000)
        check(True, "plus adds a whole crate")
        page.click("button:has-text('Add an item')")
        page.fill("input[placeholder='Washing-up liquid']", "Serviettes")
        page.fill("input[placeholder='2']", "3")
        page.fill("input[placeholder='bottles, packets']", "packets")
        page.click("button:has-text('Add to the list')")
        page.wait_for_selector(".cards .stock-card:has-text('Serviettes')", timeout=10000)
        check("3 packets" in page.locator(".cards .stock-card:has-text('Serviettes')").inner_text(),
              "something that is not a stock item can be added")
        page.click(".cards .stock-card:has-text('Serviettes') button:has-text('Remove')")
        page.wait_for_selector(".cards .stock-card:has-text('Serviettes')", state="detached", timeout=10000)
        check(True, "a line can be taken off the list")
        page.click(f".cards .stock-card:has-text('{cola['name']}') button:has-text('Bought')")
        page.wait_for_selector(f".cards .stock-card:has-text('{cola['name']}')", state="detached", timeout=10000)
        check(True, "a line can be ticked off as bought")
        # The count sheet, typed in a number box.
        page.click("button:has-text('Stock levels')")
        page.click(f".stock-card:has-text('{cola['name']}') button:has-text('Update')")
        page.fill(".sheet input[type='number']", "10")
        page.click(".sheet button:has-text('Save')")
        page.wait_for_selector(f".stock-card:has-text('{cola['name']}'):has-text('10 bottles')", timeout=10000)
        check(True, "counting the shelf in bottles saves")
        check(not errors, f"no script errors on the page {errors}")
        width = page.evaluate("document.scrollingElement.scrollWidth")
        check(width <= 390, "the inventory fits a phone without sideways scrolling")
        page.close()
        browser.close()
    print(f"{passed} checks passed")


if __name__ == "__main__":
    main()
