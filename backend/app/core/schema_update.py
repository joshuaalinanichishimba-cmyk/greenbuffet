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
    # Today's orders, the last 90 days for the IT checks, and reports by the
    # day an order was taken all filter on created_at; without this index
    # each of them read every order ever taken (1.35.0, measured on
    # 1,000,000 orders).
    'CREATE INDEX IF NOT EXISTS orders_created_at ON orders (created_at)',
    # The newest stock moves, overall and for one ingredient (the inventory
    # history and the stock home page): without these PostgreSQL sorted
    # every move ever made to find the latest few.
    'CREATE INDEX IF NOT EXISTS stock_moves_created_at ON stock_moves (created_at)',
    'CREATE INDEX IF NOT EXISTS stock_moves_ingredient_created ON stock_moves (ingredient_id, created_at)',
    # Sign-in names and staff numbers are unique whatever the letter case
    # (1.40.0); the application also stores them in lower case.
    'CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower ON users (lower(username)) WHERE username IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS users_employee_no_lower ON users (lower(employee_no)) WHERE employee_no IS NOT NULL',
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


# Keeps ledger_day_totals equal to the posted journal lines, added up per
# account per day, inside PostgreSQL. Every way a posted line can appear,
# change or go is covered: a line added to or removed from a posted entry, a
# line edited, an entry posted, un-posted or re-dated, and an entry deleted
# (its lines' share is taken off before they go). Runs in the same
# transaction as the change, so the summary can never be ahead of or behind
# the journal. CREATE OR REPLACE makes it safe to run at every start.
LEDGER_TOTALS = """
CREATE OR REPLACE FUNCTION ledger_add(acc varchar, d date, dr bigint, cr bigint) RETURNS void AS $$
BEGIN
    INSERT INTO ledger_day_totals (account_id, day, debit_ngwee, credit_ngwee) VALUES (acc, d, dr, cr)
    ON CONFLICT (account_id, day) DO UPDATE
        SET debit_ngwee = ledger_day_totals.debit_ngwee + EXCLUDED.debit_ngwee,
            credit_ngwee = ledger_day_totals.credit_ngwee + EXCLUDED.credit_ngwee;
END $$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION ledger_line_changed() RETURNS trigger AS $$
DECLARE e_status varchar; e_date date;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT status, entry_date INTO e_status, e_date FROM journal_entries WHERE id = OLD.entry_id;
        IF e_status = 'posted' THEN
            PERFORM ledger_add(OLD.account_id, e_date, -OLD.debit_ngwee, -OLD.credit_ngwee);
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        SELECT status, entry_date INTO e_status, e_date FROM journal_entries WHERE id = NEW.entry_id;
        IF e_status = 'posted' THEN
            PERFORM ledger_add(NEW.account_id, e_date, NEW.debit_ngwee, NEW.credit_ngwee);
        END IF;
    END IF;
    RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION ledger_entry_changed() RETURNS trigger AS $$
DECLARE r record;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.status = 'posted' THEN
        FOR r IN SELECT account_id, sum(debit_ngwee) dr, sum(credit_ngwee) cr FROM journal_lines
                 WHERE entry_id = OLD.id GROUP BY account_id LOOP
            PERFORM ledger_add(r.account_id, OLD.entry_date, -r.dr, -r.cr);
        END LOOP;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.status = 'posted' THEN
        FOR r IN SELECT account_id, sum(debit_ngwee) dr, sum(credit_ngwee) cr FROM journal_lines
                 WHERE entry_id = NEW.id GROUP BY account_id LOOP
            PERFORM ledger_add(r.account_id, NEW.entry_date, r.dr, r.cr);
        END LOOP;
    END IF;
    IF TG_OP = 'DELETE' THEN
        -- Lines must be deleted before their entry (the foreign key has no
        -- cascade), and each line's own trigger has already taken its share
        -- off, so by now this finds nothing left to take off.
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS ledger_line_totals ON journal_lines;
CREATE TRIGGER ledger_line_totals AFTER INSERT OR UPDATE OR DELETE ON journal_lines
    FOR EACH ROW EXECUTE FUNCTION ledger_line_changed();
DROP TRIGGER IF EXISTS ledger_entry_totals ON journal_entries;
CREATE TRIGGER ledger_entry_totals
    AFTER UPDATE OF status, entry_date ON journal_entries
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status OR OLD.entry_date IS DISTINCT FROM NEW.entry_date)
    EXECUTE FUNCTION ledger_entry_changed();
DROP TRIGGER IF EXISTS ledger_entry_deleted ON journal_entries;
CREATE TRIGGER ledger_entry_deleted BEFORE DELETE ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_changed();
"""


def keep_ledger_totals(engine: Engine) -> None:
    """Installs the ledger totals triggers, and the first time (an empty
    summary over an existing journal) fills the summary from the journal in
    one pass. Both steps run in one transaction with the journal locked
    against writes, so no posting can slip in between the fill and the
    triggers. Adds only: the journal itself is never touched."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("LOCK TABLE journal_entries, journal_lines IN SHARE ROW EXCLUSIVE MODE")
        conn.exec_driver_sql(LEDGER_TOTALS)
        empty = conn.exec_driver_sql("SELECT NOT EXISTS (SELECT 1 FROM ledger_day_totals)").scalar()
        if empty:
            conn.exec_driver_sql(
                "INSERT INTO ledger_day_totals (account_id, day, debit_ngwee, credit_ngwee) "
                "SELECT l.account_id, e.entry_date, sum(l.debit_ngwee), sum(l.credit_ngwee) "
                "FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id WHERE e.status = 'posted' "
                "GROUP BY l.account_id, e.entry_date")


# Columns a newer version made optional. DROP NOT NULL only loosens a rule;
# no value is changed or removed. (1.40.0: staff without email.)
RELAXED_COLUMNS = {"users": ("email",)}


def relax_columns(engine: Engine) -> list[str]:
    relaxed: list[str] = []
    if engine.dialect.name != "postgresql":
        return relaxed
    with engine.begin() as conn:
        inspector = sa_inspect(conn)
        tables = set(inspector.get_table_names())
        for table, names in RELAXED_COLUMNS.items():
            if table not in tables:
                continue
            for column in inspector.get_columns(table):
                if column["name"] in names and not column.get("nullable", True):
                    conn.execute(text(f'ALTER TABLE "{table}" ALTER COLUMN "{column["name"]}" DROP NOT NULL'))
                    relaxed.append(f"{table}.{column['name']}")
    return relaxed


def synchronize_schema(engine: Engine) -> list[str]:
    """Everything the application does to bring a database up to date, in
    one call: missing tables, missing columns, the append-only audit log and
    the unique indexes. Adds only; returns the columns it added (empty when
    the database was already up to date, so a second run returns [])."""
    Base.metadata.create_all(engine)
    added = add_missing_columns(engine)
    relax_columns(engine)
    protect_audit_log(engine)
    ensure_unique_indexes(engine)
    keep_ledger_totals(engine)
    return added


def drop_retired(engine: Engine | None) -> None:
    """There is no automatic removal of retired tables or columns, and this
    function exists only to say so. Removing them would delete history (old
    orders, payments, messages). It must be a deliberate, reviewed job:
    archive and verify historical data first, in a copy of the database, with
    the owners' approval. Nothing in the application calls this."""
    raise RuntimeError("Retired tables and columns are never dropped automatically: archive and verify historical "
                       "data first, then remove them by hand in a reviewed change.")

