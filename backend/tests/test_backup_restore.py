"""Backup/restore verification using a UUID schema in the guarded test DB."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings


def _pg_tool(name: str) -> str:
    suffix = ".exe" if os.name == "nt" else ""
    found = shutil.which(name + suffix)
    if found:
        return found
    roots = [Path("C:/Program Files/PostgreSQL"), Path("/usr/lib/postgresql")]
    for root in roots:
        if root.exists():
            matches = sorted(root.glob(f"*/bin/{name}{suffix}"), reverse=True)
            if matches:
                return str(matches[0])
    pytest.skip(f"{name} is unavailable; isolated pg_dump/pg_restore verification cannot run")


def _run(arguments: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(arguments, env=env, capture_output=True, text=True, timeout=90)
    if result.returncode:
        # Never echo connection variables or environment values in test output.
        raise AssertionError(f"{Path(arguments[0]).name} failed with exit {result.returncode}: "
                             f"{result.stderr[-1200:]}")


def _snapshot(engine, schema: str) -> tuple:
    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        return (
            connection.scalar(text("SELECT count(*) FROM orders")),
            connection.scalar(text("SELECT sum(total_ngwee) FROM orders")),
            connection.scalar(text("SELECT count(*) FROM payments")),
            connection.scalar(text("SELECT sum(amount_ngwee) FROM payments WHERE is_refund IS FALSE")),
            connection.scalar(text("SELECT sum(amount_ngwee) FROM payments WHERE is_refund IS TRUE")),
            connection.scalar(text("SELECT sum(value_ngwee) FROM stock_moves")),
            connection.scalar(text("SELECT sum(debit_ngwee) FROM journal_lines")),
            connection.scalar(text("SELECT sum(credit_ngwee) FROM journal_lines")),
            connection.scalar(text("SELECT count(*) FROM payments p JOIN orders o ON o.id=p.order_id")),
            connection.scalar(text("SELECT count(*) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id")),
            connection.scalar(text("SELECT count(*) FROM cashiers c JOIN shifts s ON s.cashier_id=c.id")),
        )


def test_synthetic_postgres_backup_restore_preserves_financials_and_relations():
    pg_dump, pg_restore = _pg_tool("pg_dump"), _pg_tool("pg_restore")
    url = make_url(settings.DATABASE_URL)
    schema = "gb_backup_test_" + uuid4().hex[:16]
    root = create_engine(settings.DATABASE_URL)
    subprocess_env = os.environ.copy()
    subprocess_env.update({
        "PGHOST": url.host or "127.0.0.1",
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username or "",
        "PGDATABASE": url.database or "",
        "PGPASSWORD": url.password or "",
    })
    try:
        with root.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(text("CREATE TABLE cashiers (id text PRIMARY KEY)"))
            connection.execute(text("CREATE TABLE shifts (id text PRIMARY KEY, cashier_id text NOT NULL REFERENCES cashiers(id), float_ngwee integer NOT NULL)"))
            connection.execute(text("CREATE TABLE orders (id text PRIMARY KEY, shift_id text NOT NULL REFERENCES shifts(id), total_ngwee integer NOT NULL)"))
            connection.execute(text("CREATE TABLE payments (id text PRIMARY KEY, order_id text NOT NULL REFERENCES orders(id), amount_ngwee integer NOT NULL, is_refund boolean NOT NULL)"))
            connection.execute(text("CREATE TABLE stock_moves (id text PRIMARY KEY, order_id text NOT NULL REFERENCES orders(id), value_ngwee integer NOT NULL)"))
            connection.execute(text("CREATE TABLE journal_entries (id text PRIMARY KEY, order_id text NOT NULL REFERENCES orders(id))"))
            connection.execute(text("CREATE TABLE journal_lines (id text PRIMARY KEY, entry_id text NOT NULL REFERENCES journal_entries(id), debit_ngwee integer NOT NULL, credit_ngwee integer NOT NULL)"))
            connection.execute(text("CREATE UNIQUE INDEX one_order_per_shift_test ON orders (id)"))
            connection.execute(text("INSERT INTO cashiers VALUES ('cashier-synthetic')"))
            connection.execute(text("INSERT INTO shifts VALUES ('shift-synthetic', 'cashier-synthetic', 5000)"))
            connection.execute(text("INSERT INTO orders VALUES ('order-synthetic', 'shift-synthetic', 10000)"))
            connection.execute(text("INSERT INTO payments VALUES ('pay-synthetic', 'order-synthetic', 10000, false), ('refund-synthetic', 'order-synthetic', 2000, true)"))
            connection.execute(text("INSERT INTO stock_moves VALUES ('stock-synthetic', 'order-synthetic', 2500)"))
            connection.execute(text("INSERT INTO journal_entries VALUES ('sale-synthetic', 'order-synthetic'), ('refund-synthetic', 'order-synthetic')"))
            connection.execute(text("INSERT INTO journal_lines VALUES "
                                    "('line-1', 'sale-synthetic', 10000, 0), ('line-2', 'sale-synthetic', 0, 10000), "
                                    "('line-3', 'refund-synthetic', 2000, 0), ('line-4', 'refund-synthetic', 0, 2000)"))
        before = _snapshot(root, schema)
        with tempfile.TemporaryDirectory(prefix="greenbuffet-backup-restore-") as folder:
            dump = str(Path(folder) / "synthetic.dump")
            _run([pg_dump, "--format=custom", "--no-owner", "--no-acl", "--schema", schema, "--file", dump], subprocess_env)
            with root.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            _run([pg_restore, "--exit-on-error", "--no-owner", "--no-acl", "--dbname", url.database or "", dump], subprocess_env)
            assert _snapshot(root, schema) == before
            with root.connect() as connection:
                connection.execute(text(f'SET search_path TO "{schema}"'))
                assert connection.scalar(text("SELECT count(*) FROM information_schema.table_constraints "
                                              "WHERE constraint_schema=:schema AND constraint_type='FOREIGN KEY'"),
                                         {"schema": schema}) == 6
                assert connection.scalar(text("SELECT count(*) FROM pg_indexes WHERE schemaname=:schema "
                                              "AND indexname='one_order_per_shift_test'"), {"schema": schema}) == 1
    finally:
        with root.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        root.dispose()
