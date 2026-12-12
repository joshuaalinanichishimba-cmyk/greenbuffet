"""The one-time production data cleanup (app/data_cleanup.py), read-only parts.

The destructive run itself was rehearsed on a disposable copy of this test
database (greenbuffet_test_cleanup), never on this one. Here:
- the dry run changes nothing and refuses when the two kept accounts are not
  exactly one owner "Joshua…" made by the bootstrap and one cashier "Maria Mwanza";
- only the listed tables are ever emptied, even though reflection also loads
  the tables they point at (users, products ...);
- nothing runs unless DATA_CLEANUP asks for it.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app import data_cleanup
from app.core.database import engine


def test_nothing_happens_without_the_switch(monkeypatch):
    monkeypatch.delenv("DATA_CLEANUP", raising=False)
    with engine.connect() as c:
        before = c.execute(text("SELECT count(*) FROM orders")).scalar_one()
    data_cleanup.main()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM orders")).scalar_one() == before


def test_dry_run_refuses_without_exactly_the_two_kept_accounts():
    with engine.connect() as c:
        joshua = c.execute(text("SELECT count(*) FROM users WHERE role_id='owner' AND lower(name) LIKE 'joshua%' "
                                "AND created_by='bootstrap'")).scalar_one()
        maria = c.execute(text("SELECT count(*) FROM users WHERE role_id='cashier' "
                               "AND lower(btrim(name))='maria mwanza'")).scalar_one()
        if joshua == 1 and maria == 1:
            pytest.skip("this test database happens to hold both kept accounts")
        with pytest.raises(data_cleanup.Refused):
            data_cleanup.plan(c)


def test_execute_with_a_wrong_fingerprint_changes_nothing(monkeypatch):
    with engine.connect() as c:
        before = c.execute(text("SELECT count(*) FROM users")).scalar_one()
    monkeypatch.setenv("DATA_CLEANUP", "execute:0000000000000000")
    data_cleanup.main()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM users")).scalar_one() == before


def test_only_listed_tables_are_ever_emptied():
    with engine.connect() as c:
        order = data_cleanup._delete_order(c, data_cleanup.WIPE)
    assert set(order) <= set(data_cleanup.WIPE)
    for kept in ("users", "products", "accounts", "ingredients", "roles", "audit_log", "settings"):
        assert kept not in order
    # Children before parents.
    assert order.index("order_lines") < order.index("orders")
    assert order.index("journal_lines") < order.index("journal_entries")
    assert order.index("receipt_shares") < order.index("digital_receipts") < order.index("orders")
