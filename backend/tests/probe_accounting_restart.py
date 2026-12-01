"""Restart the isolated API with a pending synthetic sale journal task.

Run only after loading the guarded disposable test environment:
    python tests/probe_accounting_restart.py
This is deliberately not a pytest test and never creates a provider payment.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests
from sqlalchemy import func, select

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from app.core.database import SessionLocal
from app.models.access import User
from app.models.books import Account, AccountingTask, JournalEntry
from app.models.sales import Order, Payment
from safety import validate_test_target


OWNER = {"email": "owner@greenbuffet.zm", "password": "greenbuffet2026"}
BASE = os.environ["GB_BASE"].rstrip("/")


def _launch():
    return subprocess.Popen(
        [sys.executable, "run_server.py", "--host", "127.0.0.1", "--port", str(urlsplit(BASE).port)],
        cwd=BACKEND, env=os.environ.copy(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _wait_for_server(process):
    until = time.monotonic() + 20
    while time.monotonic() < until:
        if process.poll() is not None:
            raise RuntimeError("Isolated API exited before becoming ready; inspect the private test log.")
        try:
            if requests.get(BASE + "/health", timeout=1).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("Isolated API did not become ready within 20 seconds.")


def _stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main():
    validate_test_target()
    process = None
    try:
        process = _launch()
        _wait_for_server(process)
        login = requests.post(BASE + "/auth/login", json=OWNER, timeout=10)
        if login.status_code != 200:
            raise RuntimeError("Synthetic owner could not sign into the isolated API.")
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        order_number = "RST" + uuid.uuid4().hex[:18]
        with SessionLocal() as db:
            if db.scalar(select(Account).where(Account.code == "1000")) is None:
                raise RuntimeError("Cash account is missing from the synthetic chart of accounts.")
            user = db.scalar(select(User).where(User.email == OWNER["email"]))
            if user is None:
                raise RuntimeError("Synthetic owner record is missing.")
            order = Order(number=order_number, status="paid", total_ngwee=5000,
                          subtotal_ngwee=5000, paid_at=datetime.now(timezone.utc),
                          created_by=user.name, accounting_status="pending")
            db.add(order)
            db.flush()
            payment = Payment(order_id=order.id, method="cash", amount_ngwee=5000,
                              status="confirmed", created_by=user.name)
            task = AccountingTask(source="sale", reference=order.number, order_id=order.id,
                                  status="pending", last_error="synthetic restart verification")
            db.add_all([payment, task])
            db.commit()
            task_id, order_id, reference = task.id, order.id, order.number

        pending = requests.get(BASE + "/books/pending-postings", headers=headers, timeout=10)
        if pending.status_code != 200 or not any(item["id"] == task_id for item in pending.json()):
            raise AssertionError("Pending journal task was not visible before restart.")

        _stop(process)
        process = None
        process = _launch()
        _wait_for_server(process)

        pending = requests.get(BASE + "/books/pending-postings", headers=headers, timeout=10)
        if pending.status_code != 200 or not any(item["id"] == task_id for item in pending.json()):
            raise AssertionError("Pending task did not survive API restart or lost owner visibility.")
        for _ in range(2):
            response = requests.post(BASE + f"/books/pending-postings/{task_id}/retry",
                                     headers=headers, timeout=10)
            if response.status_code != 200 or response.json()["status"] != "posted":
                raise AssertionError("Pending accounting task did not recover after restart.")
        with SessionLocal() as db:
            count = db.scalar(select(func.count(JournalEntry.id)).where(
                JournalEntry.source == "sale", JournalEntry.reference == reference,
            ))
            task = db.get(AccountingTask, task_id)
            order = db.get(Order, order_id)
            if count != 1 or not task or task.status != "posted" or order.accounting_status != "posted":
                raise AssertionError("Recovery was not idempotent or left inconsistent task state.")
        print("PROCESS_RESTART_RECOVERY_PASSED")
    finally:
        _stop(process)


if __name__ == "__main__":
    main()
