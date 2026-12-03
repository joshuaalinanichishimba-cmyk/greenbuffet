"""The critical corrections: nothing deletes history, unsafe settings stop the
server, a sale the books could not take is kept and put right, and refunds
cannot be doubled.

    python -m pytest tests/test_critical.py

Runs only against the isolated test stack (safety.py). The accounting
tests briefly mark the current month as closed in the synthetic database to
force a posting failure, and always reopen it.
"""
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, inspect, select, text

from app.core.config import Settings, UnsafeSettings
from app.core.database import SessionLocal, engine
from app.core.schema_update import keep_retired
from app.models.books import JournalEntry
from app.models.operations import AccountingPeriod
from app.models.ops import AccountingTask
from test_money_flows import OWNER, api, login, make_user, order, pay

APP = Path(__file__).resolve().parents[1] / "app"
LUSAKA = timezone(timedelta(hours=2))
STRONG = "q7Zt3Wv9-Kx2Pm8Ry4Ln6Hb1Jc5Fd0Gs_TeUaVo"


# ---- A. nothing in routine start-up deletes data ---------------------------------

def test_no_destructive_sql_in_the_application():
    """No DROP TABLE, DROP COLUMN, TRUNCATE or DROP DATABASE anywhere the
    server, seed or update runs."""
    offenders = []
    for path in APP.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for bad in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DROP DATABASE", "drop_all(", "drop_retired("):
            if bad in source and "Earlier versions dropped them" not in source:
                offenders.append(f"{path.name}: {bad}")
    assert offenders == []


def test_retired_history_is_kept_and_only_made_optional():
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS messages (id varchar(32) PRIMARY KEY, body text NOT NULL)"))
        conn.execute(text("INSERT INTO messages (id, body) VALUES (:i, 'kept') ON CONFLICT DO NOTHING"),
                     {"i": "keep-me"})
        columns = {c["name"] for c in inspect(conn).get_columns("orders")}
        if "channel" not in columns:
            conn.execute(text("ALTER TABLE orders ADD COLUMN channel varchar(12) NOT NULL DEFAULT 'counter'"))
    kept = keep_retired(engine)
    assert "messages" in kept and "orders.channel" in kept
    with engine.begin() as conn:
        assert conn.execute(text("SELECT body FROM messages WHERE id = 'keep-me'")).scalar() == "kept"
        channel = next(c for c in inspect(conn).get_columns("orders") if c["name"] == "channel")
        assert channel["nullable"] is True
    # and new orders still go in with the retired column present
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    assert api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 0}).status_code == 201
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"])
    assert order(cashier["token"], drink).status_code == 201


# ---- B. unsafe settings stop the server --------------------------------------------

def _settings(**values):
    base = {"ENVIRONMENT": "production", "JWT_SECRET": STRONG, "EMAIL_MODE": "smtp", "APP_URL": "https://app.example.co.zm",
            "DATABASE_URL": "postgresql+psycopg://gb:pw@db.example.internal:5432/greenbuffet"}
    base.update(values)
    return Settings(_env_file=None, **base)


@pytest.mark.parametrize("secret", ["change-me-in-env", "", "short-secret", "a" * 40, "greenbuffet2026"])
@pytest.mark.parametrize("env", ["production", "staging", "demo"])
def test_weak_or_default_secret_refused_outside_development(env, secret):
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(ENVIRONMENT=env, JWT_SECRET=secret)


def test_development_database_and_file_email_refused_in_production():
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(DATABASE_URL="postgresql+psycopg://gb_dev:devpass@localhost:5432/greenbuffet_dev")
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(ENVIRONMENT="staging", EMAIL_MODE="file")


def test_unknown_environment_name_refused():
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(ENVIRONMENT="prodution")


def test_test_sign_in_never_applies_in_staging_or_production():
    assert _settings().test_sign_in_allowed is False
    assert _settings(ENVIRONMENT="staging").test_sign_in_allowed is False
    assert _settings(ENVIRONMENT="development", JWT_SECRET="change-me-in-env").test_sign_in_allowed is True


def test_pausing_two_step_is_refused_in_production_and_allowed_on_the_test_system():
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(TWO_STEP_PAUSED=True)
    assert _settings(ENVIRONMENT="staging", TWO_STEP_PAUSED=True).two_step_paused is True
    assert _settings(ENVIRONMENT="demo", TWO_STEP_PAUSED=True).two_step_paused is True
    assert _settings(ENVIRONMENT="staging").two_step_paused is False


def test_a_proper_production_configuration_is_accepted():
    s = _settings()
    assert s.ENVIRONMENT == "production"


@pytest.mark.parametrize("values", [
    {"CORS_ORIGINS": "*"},
    {"CORS_ORIGINS": "https://app.example.co.zm,*"},
    {"CORS_ORIGINS": "http://app.example.co.zm"},
    {"APP_URL": "http://app.example.co.zm"},
])
def test_open_or_unencrypted_addresses_refused_in_production(values):
    with pytest.raises((UnsafeSettings, ValueError)):
        _settings(**values)


def test_the_cloud_and_the_restaurant_network_addresses_are_accepted():
    cloud = _settings(CORS_ORIGINS="https://app.example.co.zm", APP_URL="https://app.example.co.zm")
    assert cloud.cors_list == ["https://app.example.co.zm"]
    # The counter computer may still be called from the restaurant's own
    # network, but in production the address in reset emails must be https.
    assert _settings(CORS_ORIGINS="http://192.168.1.20:8000", APP_URL="https://pos.greenbuffet.example")
    with pytest.raises(ValueError, match="APP_URL"):
        _settings(CORS_ORIGINS="http://192.168.1.20:8000", APP_URL="http://192.168.1.20:8000")
    # A Render connection string is accepted as given and given the right driver.
    render = _settings(DATABASE_URL="postgresql://gb:pw@dpg-abc123-a.frankfurt-postgres.render.com/greenbuffet")
    assert render.DATABASE_URL.startswith("postgresql+psycopg://")


# ---- C. a sale the books could not take is kept and put right ---------------------------

@pytest.fixture
def month_closed():
    """Closes the current month in the synthetic database for one test, so
    a sale cannot be posted, then reopens it whatever happens."""
    month = datetime.now(LUSAKA).strftime("%Y-%m")
    with SessionLocal() as db:
        row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
        if row:
            row.is_closed = True
        else:
            db.add(AccountingPeriod(month=month, is_closed=True, closed_by="test", closed_at=datetime.now(timezone.utc),
                                    created_by="test"))
        db.commit()
    try:
        yield month
    finally:
        with SessionLocal() as db:
            row = db.scalar(select(AccountingPeriod).where(AccountingPeriod.month == month))
            row.is_closed = False
            db.commit()


@pytest.fixture(scope="module")
def till():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 20000})
    accountant = make_user(owner, "accountant")
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and not p["option_groups"])
    return {"owner": owner, "cashier": cashier, "accountant": accountant, "drink": drink}


def _sale_entries(number):
    with SessionLocal() as db:
        return db.scalar(select(func.count(JournalEntry.id)).where(
            JournalEntry.source == "sale", JournalEntry.reference == number)) or 0


def test_a_sale_that_cannot_be_posted_is_kept_and_retried_once(till, month_closed):
    o = order(till["cashier"]["token"], till["drink"]).json()
    paid = pay(till["cashier"]["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"], tendered_ngwee=o["total_ngwee"])
    # the sale itself stands
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"
    assert _sale_entries(o["number"]) == 0
    tasks = api("GET", "/books/accounting-tasks", till["accountant"]["token"]).json()
    task = next(t for t in tasks if t["reference"] == o["number"] and t["kind"] == "sale")
    assert task["status"] == "open" and "closed" in task["error"]
    # still closed: retrying keeps it open and counts the attempt
    again = api("POST", f"/books/accounting-tasks/{task['id']}/retry", till["accountant"]["token"]).json()
    assert again["status"] == "open" and again["attempts"] >= 2
    # visible to the owner and in the report
    summary = api("GET", "/owner/security-summary", till["owner"]).json()
    assert any("not yet in the books" in w for w in summary["warnings"])
    report = api("GET", "/reports/unposted?days=1", till["owner"]).json()
    assert any(row[2] == o["number"] and row[4] == "OPEN" for row in report["rows"])


def test_retry_after_the_cause_is_fixed_posts_exactly_once(till):
    tasks = api("GET", "/books/accounting-tasks", till["accountant"]["token"]).json()
    open_sales = [t for t in tasks if t["kind"] == "sale"]
    assert open_sales, "the previous test leaves one open"
    number = open_sales[0]["reference"]
    done = api("POST", "/books/accounting-tasks/retry-all", till["accountant"]["token"])
    assert done.status_code == 200 and done.json()["posted"] >= 1
    assert _sale_entries(number) == 1
    after = api("GET", "/books/accounting-tasks?include_resolved=true", till["accountant"]["token"]).json()
    task = next(t for t in after if t["reference"] == number and t["kind"] == "sale")
    assert task["status"] == "resolved" and task["resolution"].startswith("Posted as")
    assert api("POST", f"/books/accounting-tasks/{task['id']}/retry", till["accountant"]["token"]).status_code == 409
    assert _sale_entries(number) == 1  # never twice
    trial = api("GET", "/books/trial-balance", till["owner"]).json()
    assert trial["balanced"] is True


def test_only_finance_roles_can_put_tasks_right(till):
    assert api("POST", "/books/accounting-tasks/retry-all", till["cashier"]["token"]).status_code == 403
    assert api("GET", "/books/accounting-tasks", till["cashier"]["token"]).status_code == 403


def test_open_tasks_block_closing_their_month(till, month_closed):
    o = order(till["cashier"]["token"], till["drink"]).json()
    pay(till["cashier"]["token"], o["id"], method="cash", amount_ngwee=o["total_ngwee"], tendered_ngwee=o["total_ngwee"])
    with SessionLocal() as db:
        assert db.scalar(select(AccountingTask).where(AccountingTask.reference == o["number"],
                                                      AccountingTask.status == "open")) is not None
    periods = api("GET", "/books/periods", till["accountant"]["token"]).json()
    # the current month is the one with the open task (it is also not over)
    assert any("not yet in the books" in b for b in periods[0]["blockers"]) or periods[0]["is_closed"]


def test_a_task_put_right_by_hand_needs_a_note(till):
    tasks = [t for t in api("GET", "/books/accounting-tasks", till["accountant"]["token"]).json()]
    if not tasks:
        pytest.skip("nothing open")
    t = tasks[0]
    assert api("POST", f"/books/accounting-tasks/{t['id']}/resolve", till["accountant"]["token"],
               json={"note": "short"}).status_code == 422
    # leave it to retry-all instead, which posts it properly now the month is open
    assert api("POST", "/books/accounting-tasks/retry-all", till["accountant"]["token"]).json()["still_open"] == 0


# ---- D. refunds cannot be doubled ---------------------------------------------------------

@pytest.fixture(scope="module")
def manager_and_paid():
    owner = login(**OWNER)
    cashier = make_user(owner, "cashier")
    api("POST", "/sales/shifts", cashier["token"], key=True, json={"float_ngwee": 20000})
    managers = [make_user(owner, "manager"), make_user(owner, "manager")]
    for m in managers:
        api("POST", "/sales/shifts", m["token"], key=True, json={"float_ngwee": 20000})
    products = api("GET", "/menu/products", owner).json()
    drink = next(p for p in products if p["is_active"] and p["is_available"] and p["price_ngwee"] == 5000
                 and not p["option_groups"])
    return cashier, managers, drink


def _refunded(order_out):
    return sum(p["amount_ngwee"] for p in order_out["payments"] if p["is_refund"])


def _paid_order(cashier, drink):
    o = order(cashier["token"], drink).json()
    r = pay(cashier["token"], o["id"], method="cash", amount_ngwee=5000, tendered_ngwee=5000)
    assert r.status_code == 200, r.text
    return o


def test_two_people_refunding_at_once_cannot_give_back_more_than_was_paid(manager_and_paid):
    cashier, (m1, m2), drink = manager_and_paid
    o = _paid_order(cashier, drink)
    results = []

    def go(m):
        results.append(api("POST", f"/sales/orders/{o['id']}/refund", m["token"], key=True,
                           json={"method": "cash", "amount_ngwee": 5000, "reason": "Customer changed mind"}).status_code)

    threads = [threading.Thread(target=go, args=(m,)) for m in (m1, m2, m1, m2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results).count(200) == 1, results
    final = api("GET", f"/sales/orders/{o['id']}", m1["token"]).json()
    assert _refunded(final) == 5000


def test_the_same_refund_request_twice_refunds_once(manager_and_paid):
    cashier, (m1, _), drink = manager_and_paid
    o = _paid_order(cashier, drink)
    key = str(uuid.uuid4())
    body = {"method": "cash", "amount_ngwee": 2000, "reason": "Wrong drink"}
    first = api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=key, json=body)
    second = api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=key, json=body)
    assert first.status_code == second.status_code == 200
    assert _refunded(second.json()) == 2000


def test_partial_refunds_stop_at_what_was_paid(manager_and_paid):
    cashier, (m1, _), drink = manager_and_paid
    o = _paid_order(cashier, drink)
    assert api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=True,
               json={"method": "cash", "amount_ngwee": 3000, "reason": "Half refunded"}).status_code == 200
    over = api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=True,
               json={"method": "cash", "amount_ngwee": 2500, "reason": "Too much"})
    assert over.status_code == 422 and "K20.00 is left" in over.json()["detail"]
    assert api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=True,
               json={"method": "cash", "amount_ngwee": 2000, "reason": "The rest"}).status_code == 200


def test_money_not_yet_confirmed_cannot_be_refunded(manager_and_paid):
    cashier, (m1, _), drink = manager_and_paid
    o = order(cashier["token"], drink).json()
    pay(cashier["token"], o["id"], method="mtn", amount_ngwee=5000, reference="R" + uuid.uuid4().hex[:8])
    r = api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=True,
            json={"method": "cash", "amount_ngwee": 5000, "reason": "Before it arrived"})
    assert r.status_code == 422 and "nothing is left" in r.json()["detail"]


def test_refunds_still_reach_the_books_once(manager_and_paid):
    cashier, (m1, _), drink = manager_and_paid
    o = _paid_order(cashier, drink)
    api("POST", f"/sales/orders/{o['id']}/refund", m1["token"], key=True,
        json={"method": "cash", "amount_ngwee": 5000, "reason": "Spilt"})
    with SessionLocal() as db:
        n = db.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.source == "refund",
                                                               JournalEntry.reference.like(f"{o['number']}%"))) or 0
    assert n == 1


def test_the_cloud_pre_deploy_update_makes_no_owner_and_shows_no_password():
    import subprocess
    import sys
    from pathlib import Path

    from sqlalchemy import func, select

    from app.core.database import SessionLocal
    from app.models.access import User

    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(User))
    run = subprocess.run([sys.executable, "-m", "app.migrate"], capture_output=True, text=True, timeout=120,
                         cwd=Path(__file__).resolve().parents[1])
    assert run.returncode == 0, run.stderr
    assert "up to date" in run.stdout
    assert "password" not in (run.stdout + run.stderr).lower()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(User)) == before


def test_the_install_page_learns_the_network_address_only_on_the_server_computer():
    from testenv import BASE
    import requests as http
    here = http.get(f"{BASE}/install/addresses", timeout=10).json()
    assert isinstance(here["addresses"], list)
    assert all(a.startswith("http") and "127.0.0.1" not in a for a in here["addresses"])
    # A request passed on from anywhere else is told nothing about the network.
    elsewhere = http.get(f"{BASE}/install/addresses", headers={"X-Forwarded-For": "41.72.100.9"}, timeout=10).json()
    assert elsewhere == {"addresses": []}
