"""Bringing an existing database up to date with the models.

`create_all` makes tables that are missing but never touches a table that
already exists, so a stage that adds a column to `orders` would quietly do
nothing on a restaurant that has been trading for a month. This module closes
that gap: it compares every model against the live database and adds the
columns that are missing.

It only ever adds. Nothing here drops a column, changes a type or deletes a
row, so running it against a database full of real sales is safe, and running
it twice does nothing the second time.

A column that the model says cannot be null is added in three steps, because
existing rows have no value for it yet: add it nullable, fill the rows with
the model's default, then apply the NOT NULL rule.
"""
from __future__ import annotations

from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateIndex

from app.models import Base


def _default_value(column):
    """The value to fill existing rows with, or None if there isn't one."""
    default = column.default
    if default is None:
        return None
    if getattr(default, "is_scalar", False):
        return default.arg
    return None


def add_missing_columns(engine: Engine) -> list[str]:
    """Adds any column a model has that the database does not. Returns what it did."""
    inspector = sa_inspect(engine)
    present = set(inspector.get_table_names())
    changes: list[str] = []

    for table in Base.metadata.sorted_tables:
        if table.name not in present:
            continue  # create_all will make the whole table
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in have:
                continue

            kind = column.type.compile(dialect=engine.dialect)
            fill = _default_value(column)
            with engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}'))
                if fill is not None:
                    conn.execute(
                        text(f'UPDATE "{table.name}" SET "{column.name}" = :value WHERE "{column.name}" IS NULL'),
                        {"value": fill},
                    )
                if not column.nullable:
                    if fill is None:
                        # Nothing sensible to put in the existing rows, so the
                        # rule is left off rather than failing the update. The
                        # application still requires a value on new rows.
                        changes.append(f"{table.name}.{column.name} (added, left optional)")
                        continue
                    conn.execute(
                        text(f'ALTER TABLE "{table.name}" ALTER COLUMN "{column.name}" SET NOT NULL')
                    )
            changes.append(f"{table.name}.{column.name}")

    # Indexes declared on new columns are created separately: create_all skips
    # them on a table that already exists.
    existing_indexes = {
        (table, index["name"])
        for table in present
        for index in inspector.get_indexes(table)
    }
    for table in Base.metadata.sorted_tables:
        if table.name not in present:
            continue
        for index in table.indexes:
            if (table.name, index.name) in existing_indexes:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(CreateIndex(index))
                changes.append(f"index {index.name}")
            except Exception:
                # An index that cannot be built is not worth failing an update
                # for; the system works without it, only slower.
                pass

    return changes


# ---------------------------------------------------------------------------
# What stage 20 retired is kept, not deleted
# ---------------------------------------------------------------------------

# The customer-ordering features (deliveries, delivery areas, functions, the
# message outbox, the old points scheme) left the code in stage 20. Their
# tables and columns stay in the database: they hold order, customer,
# catering and delivery history, and retiring a feature is no reason to lose
# its records. Earlier versions dropped them with DROP ... CASCADE on every
# update; that is gone, and nothing in routine start-up, seeding or updating
# deletes data now. Removing any of it would be a separate, approved, backed-up
# migration.
RETIRED_TABLES = ("messages", "catering_bookings", "delivery_zones")
RETIRED_COLUMNS = {
    "orders": (
        "channel", "fulfilment", "track_status", "public_token", "requested_for",
        "accepted_at", "accepted_by", "reject_reason", "zone_id", "zone_name", "address",
        "directions", "delivery_fee_ngwee", "rider_name", "rider_phone", "dispatched_at",
        "delivered_at", "points_earned", "points_spent",
    ),
    "customers": ("points", "is_blocked", "block_reason"),
}


def keep_retired(engine: Engine) -> list[str]:
    """Makes retired columns optional so new rows can be written without
    them, and reports what retired history is still held. Changes no data:
    the only statement it can run is DROP NOT NULL, which loosens a rule and
    removes nothing."""
    kept: list[str] = []
    with engine.begin() as conn:
        inspector = sa_inspect(conn)
        tables = set(inspector.get_table_names())
        kept += [t for t in RETIRED_TABLES if t in tables]
        for table, columns in RETIRED_COLUMNS.items():
            if table not in tables:
                continue
            for column in inspector.get_columns(table):
                if column["name"] not in columns:
                    continue
                kept.append(f"{table}.{column['name']}")
                if not column.get("nullable", True) and engine.dialect.name == "postgresql":
                    conn.execute(text(f'ALTER TABLE "{table}" ALTER COLUMN "{column["name"]}" DROP NOT NULL'))
    return kept


AUDIT_GUARD = """
CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'The audit log cannot be changed or deleted';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log;
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only();
"""


UNIQUE_INDEXES = [
    # One offline sale id is one sale, even if two requests race each other.
    'CREATE UNIQUE INDEX IF NOT EXISTS orders_offline_id_once ON orders (offline_id) WHERE offline_id IS NOT NULL',
    # One open recovery task per thing that failed to post.
    'CREATE UNIQUE INDEX IF NOT EXISTS accounting_tasks_open_once ON accounting_tasks (kind, object_id) '
    "WHERE status = 'open'",
    # One overtime claim per person per day, unless the earlier one was turned down.
    'CREATE UNIQUE INDEX IF NOT EXISTS overtime_once_a_day ON overtime_records (employee_id, day) '
    "WHERE status <> 'rejected'",
    # Plain indexes for analytics, so period queries do not scan whole tables
    # while the till is busy. Additive only.
    'CREATE INDEX IF NOT EXISTS orders_paid_at ON orders (paid_at) WHERE paid_at IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS payments_created_at ON payments (created_at)',
    'CREATE INDEX IF NOT EXISTS stock_moves_kind_created ON stock_moves (kind, created_at)',
    'CREATE INDEX IF NOT EXISTS kitchen_items_created_at ON kitchen_items (created_at)',
    'CREATE INDEX IF NOT EXISTS journal_entries_date ON journal_entries (entry_date)',
]


def ensure_unique_indexes(engine: Engine) -> None:
    """Adds the unique rules that add_missing_columns cannot add on its own."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        for statement in UNIQUE_INDEXES:
            conn.exec_driver_sql(statement)


def protect_audit_log(engine: Engine) -> None:
    """Makes the audit log append-only inside PostgreSQL itself.

    The application never edits or deletes an audit row; this makes sure no
    one else can either, through the application or a stray script. Someone
    with full database rights could still drop the trigger, which is why
    backups are kept off the machine too.
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql(AUDIT_GUARD)


def synchronize_schema(engine: Engine) -> list[str]:
    """Everything the application does to bring a database up to date, in
    one call: missing tables, missing columns, the append-only audit log and
    the unique indexes. Adds only; returns the columns it added (empty when
    the database was already up to date, so a second run returns [])."""
    Base.metadata.create_all(engine)
    added = add_missing_columns(engine)
    protect_audit_log(engine)
    ensure_unique_indexes(engine)
    return added


def drop_retired(engine: Engine | None) -> None:
    """There is no automatic removal of retired tables or columns, and this
    function exists only to say so. Removing them would delete history (old
    orders, payments, messages). It must be a deliberate, reviewed job:
    archive and verify historical data first, in a copy of the database, with
    the owners' approval. Nothing in the application calls this."""
    raise RuntimeError("Retired tables and columns are never dropped automatically: archive and verify historical "
                       "data first, then remove them by hand in a reviewed change.")

