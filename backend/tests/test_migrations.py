"""Alembic baseline tests in disposable PostgreSQL schemas only."""
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
import pytest
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.models import Base
from app.migrate import stamp_existing_schema


def _alembic(connection) -> Config:
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    config.attributes["connection"] = connection
    return config


def _create_schema(root, schema: str) -> None:
    with root.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))


def _drop_schema(root, schema: str) -> None:
    with root.begin() as connection:
        connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def test_alembic_initial_revision_builds_empty_database_and_is_repeatable():
    schema = "gb_alembic_fresh_" + uuid4().hex[:16]
    root = create_engine(settings.DATABASE_URL)
    _create_schema(root, schema)
    try:
        with root.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            config = _alembic(connection)
            command.upgrade(config, "head")
            command.upgrade(config, "head")
            names = set(connection.scalars(text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema=:schema"
            ), {"schema": schema}).all())
            assert set(Base.metadata.tables) <= names
            assert "alembic_version" in names
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "3d7a1c5e9b20"
            assert connection.scalar(text("SELECT 1 FROM pg_indexes WHERE schemaname=:schema "
                                          "AND indexname='orders_offline_id_once'"), {"schema": schema}) == 1
            assert connection.scalar(text("SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                                          "JOIN pg_namespace n ON n.oid=c.relnamespace "
                                          "WHERE n.nspname=:schema AND c.relname='audit_log' "
                                          "AND t.tgname='audit_log_append_only' AND NOT t.tgisinternal"),
                                     {"schema": schema}) == 1
            with pytest.raises(RuntimeError, match="no automatic downgrade"):
                command.downgrade(config, "base")
            assert connection.scalar(text("SELECT count(*) FROM information_schema.tables "
                                          "WHERE table_schema=:schema AND table_name='orders'"),
                                     {"schema": schema}) == 1
            differences = compare_metadata(MigrationContext.configure(
                connection, opts={"compare_type": True, "compare_server_default": False},
            ), Base.metadata)
            assert all(isinstance(diff, tuple) and diff[0] in {
                "remove_table", "remove_column", "remove_index", "remove_constraint",
            } for diff in differences), differences
    finally:
        _drop_schema(root, schema)
        root.dispose()


def test_existing_schema_can_be_stamped_without_removing_retired_history():
    schema = "gb_alembic_existing_" + uuid4().hex[:16]
    root = create_engine(settings.DATABASE_URL)
    _create_schema(root, schema)
    try:
        with root.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            Base.metadata.create_all(connection)
            connection.execute(text("CREATE TABLE messages (id text PRIMARY KEY, body text NOT NULL)"))
            connection.execute(text("CREATE TABLE catering_bookings (id text PRIMARY KEY, deposit_ngwee integer NOT NULL)"))
            connection.execute(text("INSERT INTO messages VALUES ('legacy-message', 'keep')"))
            connection.execute(text("INSERT INTO catering_bookings VALUES ('legacy-booking', 12000)"))
            connection.commit()
            # Create the app-managed integrity objects that the baseline requires.
            connection.execute(text("CREATE UNIQUE INDEX orders_offline_id_once "
                                    "ON orders (offline_id) WHERE offline_id IS NOT NULL"))
            connection.execute(text("CREATE OR REPLACE FUNCTION audit_log_is_append_only() "
                                    "RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                                    "RAISE EXCEPTION 'The audit log cannot be changed or deleted'; "
                                    "END $$"))
            connection.execute(text("CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE "
                                    "ON audit_log FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only()"))
            connection.commit()
            stamp_existing_schema(connection)
            assert connection.scalar(text("SELECT count(*) FROM messages WHERE id='legacy-message'")) == 1
            assert connection.scalar(text("SELECT sum(deposit_ngwee) FROM catering_bookings")) == 12000
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "3d7a1c5e9b20"
    finally:
        _drop_schema(root, schema)
        root.dispose()
