"""A restaurant's working day as load on the API, for capacity testing.

    source /tmp/gbscale/env.sh
    python tests/scale/load_users.py 40            # once: makes test people
    locust -f tests/scale/locustfile.py --host http://127.0.0.1:18100 \\
           --headless -u 50 -r 5 -t 3m --csv /tmp/gbscale/load-50

Isolated scale stack only (synthetic data, file email, no payment provider).
The mix follows a lunchtime rush: most simulated people are cashiers taking
cash orders, then the kitchen working its tickets, managers checking stock and
orders, owners on the dashboards and analytics, an accountant on the books,
and the odd sign-in. Every person waits 1 to 4 seconds between actions, as
people do, so "50 users" means 50 people working at once, not 50 requests
in a tight loop.
"""
import json
import random
import uuid

from locust import HttpUser, between, task

PEOPLE = json.load(open("/tmp/gbscale/people.json"))
PRODUCTS = PEOPLE["products"]


def key():
    return {"Idempotency-Key": uuid.uuid4().hex}


class Person(HttpUser):
    abstract = True
    wait_time = between(1, 4)
    role = ""

    def on_start(self):
        me = random.choice(PEOPLE[self.role])
        r = self.client.post("/api/v1/auth/login", json={"email": me["email"], "password": me["password"]},
                             name="sign in")
        self.h = {"Authorization": f"Bearer {r.json().get('token', '')}"}


class Cashier(Person):
    weight = 10
    role = "cashier"

    @task(6)
    def cash_sale(self):
        p = random.choice(PRODUCTS)
        o = self.client.post("/api/v1/sales/orders", headers={**self.h, **key()}, name="till: new order",
                             json={"lines": [{"product_id": p["id"], "quantity": random.randint(1, 3)}]})
        if o.status_code != 201:
            return
        o = o.json()
        self.client.post(f"/api/v1/sales/orders/{o['id']}/payments", headers={**self.h, **key()},
                         name="till: take cash", json={"method": "cash", "amount_ngwee": o["total_ngwee"],
                                                       "tendered_ngwee": o["total_ngwee"]})

    @task(2)
    def till_screens(self):
        self.client.get("/api/v1/menu/products", headers=self.h, name="till: menu")
        self.client.get("/api/v1/sales/shifts/current", headers=self.h, name="till: my till")

    @task(1)
    def home(self):
        self.client.get("/api/v1/home/cashier", headers=self.h, name="cashier home")


class Kitchen(Person):
    weight = 3
    role = "kitchen"

    @task(5)
    def board(self):
        # A cook reads the board and moves the oldest tickets on: waiting ones to
        # preparing, the rest out as served. Up to three per look, so the
        # board stays the length of a real service instead of growing without
        # end (each simulated cashier sells far faster than a real one).
        r = self.client.get("/api/v1/kitchen/tickets", headers=self.h, name="kitchen: board")
        if r.status_code != 200:
            return
        for t in r.json()[:3]:
            step = "preparing" if t["status"] == "waiting" else "served"
            self.client.post(f"/api/v1/kitchen/tickets/{t['order_id']}/status", headers=self.h,
                             name="kitchen: bump ticket", json={"status": step})


class Manager(Person):
    weight = 2
    role = "manager"

    @task
    def look(self):
        self.client.get(random.choice(["/api/v1/stock/levels", "/api/v1/dashboard/orders",
                                       "/api/v1/sales/shifts", "/api/v1/home/stock", "/api/v1/home/attention"]),
                        headers=self.h, name="manager screens")


class Owner(Person):
    weight = 1
    role = "owner"

    @task
    def dashboards(self):
        self.client.get(random.choice(["/api/v1/dashboard/overview", "/api/v1/dashboard/analytics",
                                       "/api/v1/home/money", "/api/v1/reports/dashboard",
                                       "/api/v1/dashboard/payments", "/api/v1/home/month"]),
                        headers=self.h, name="owner dashboards")


class Accountant(Person):
    weight = 1
    role = "accountant"

    @task
    def books(self):
        self.client.get(random.choice(["/api/v1/books/trial-balance", "/api/v1/books/profit-and-loss",
                                       "/api/v1/books/balance-sheet", "/api/v1/books/periods",
                                       "/api/v1/books/cash-flow"]),
                        headers=self.h, name="accountant books")
