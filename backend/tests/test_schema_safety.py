"""Additive schema synchronization preserves representative legacy data.

The suite-level safety hook requires a disposable loopback PostgreSQL target.
This test creates and drops only a UUID-named schema inside that test DB.
"""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.schema_update import drop_retired, synchronize_schema
from app.models.customers import Customer
from app.models.sales import Order, Payment


def test_retired_cleanup_refuses_without_explicit_data_loss_opt_in():
    with pytest.raises(RuntimeError, match="archive and verify historical data"):
        drop_retired(None)


def test_additive_schema_sync_preserves_legacy_records_and_is_repeatable():
    schema = "gb_migration_test_" + uuid4().hex[:16]
    root = create_engine(settings.DATABASE_URL)
    engine = None
    try:
        with root.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = make_url(settings.DATABASE_URL).update_query_dict(
            {"options": f"-csearch_path={schema}"}
        )
        engine = create_engine(url)
        synchronize_schema(engine)

        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE delivery_zones (id varchar(32) PRIMARY KEY, name text NOT NULL)"))
            conn.execute(text("CREATE TABLE messages (id varchar(32) PRIMARY KEY, body text NOT NULL)"))
            conn.execute(text("CREATE TABLE catering_bookings (id varchar(32) PRIMARY KEY, deposit_ngwee integer NOT NULL)"))
            conn.execute(text("ALTER TABLE orders ADD COLUMN channel varchar(24)"))
            conn.execute(text("ALTER TABLE orders ADD COLUMN address varchar(200)"))
            conn.execute(text("ALTER TABLE orders ADD COLUMN zone_id varchar(32) REFERENCES delivery_zones(id)"))
            conn.execute(text("ALTER TABLE orders ADD COLUMN delivery_fee_ngwee integer"))
            conn.execute(text("ALTER TABLE customers ADD COLUMN points integer"))
            conn.execute(text("INSERT INTO delivery_zones VALUES ('zone-old', 'Old delivery area')"))
            conn.execute(text("INSERT INTO messages VALUES ('msg-old', 'Synthetic retained message')"))
            conn.execute(text("INSERT INTO catering_bookings VALUES ('cater-old', 25000)"))

        with Session(engine) as db:
            customer = Customer(phone="0960000001", name="Synthetic legacy customer")
            db.add(customer)
            db.flush()
            order = Order(number="LEGACY-ORDER-1", customer_id=customer.id,
                          customer_name=customer.name, total_ngwee=50000, subtotal_ngwee=50000)
            db.add(order)
            db.flush()
            db.add(Payment(order_id=order.id, method="cash", amount_ngwee=50000,
                           created_by="Synthetic legacy cashier"))
            db.flush()
            db.execute(text("UPDATE orders SET channel='delivery', address='Synthetic address', "
                            "zone_id='zone-old', delivery_fee_ngwee=5000 WHERE id=:id"), {"id": order.id})
            db.execute(text("UPDATE customers SET points=37 WHERE id=:id"), {"id": customer.id})
            db.commit()

        before = _financial_snapshot(engine)
        assert synchronize_schema(engine) == []
        assert synchronize_schema(engine) == []
        assert _financial_snapshot(engine) == before

        inspector = inspect(engine)
        assert {"messages", "catering_bookings", "delivery_zones"} <= set(inspector.get_table_names())
        assert {"channel", "address", "zone_id", "delivery_fee_ngwee"} <= {
            col["name"] for col in inspector.get_columns("orders")
        }
        assert "points" in {col["name"] for col in inspector.get_columns("customers")}
        assert any(fk["constrained_columns"] == ["zone_id"] and
                   fk["referred_table"] == "delivery_zones" for fk in inspector.get_foreign_keys("orders"))
        assert any(idx["name"] == "orders_offline_id_once" for idx in inspector.get_indexes("orders"))
        assert any(item["name"] == "uq_idempotency"
                   for item in inspector.get_unique_constraints("idempotency_keys"))
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM messages WHERE id='msg-old'")) == 1
            assert conn.scalar(text("SELECT count(*) FROM catering_bookings WHERE id='cater-old'")) == 1
            assert conn.scalar(text("SELECT count(*) FROM orders o JOIN delivery_zones z ON z.id=o.zone_id "
                                    "WHERE o.number='LEGACY-ORDER-1'")) == 1
    finally:
        if engine is not None:
            engine.dispose()
        with root.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        root.dispose()


def _financial_snapshot(engine):
    with engine.connect() as conn:
        return (
            conn.scalar(text("SELECT count(*) FROM orders WHERE number='LEGACY-ORDER-1'")),
            conn.scalar(text("SELECT sum(total_ngwee) FROM orders WHERE number='LEGACY-ORDER-1'")),
            conn.scalar(text("SELECT sum(amount_ngwee) FROM payments p JOIN orders o ON o.id=p.order_id "
                             "WHERE o.number='LEGACY-ORDER-1'")),
            conn.scalar(text("SELECT points FROM customers WHERE phone='0960000001'")),
            conn.scalar(text("SELECT count(*) FROM catering_bookings WHERE id='cater-old'")),
            conn.scalar(text("SELECT count(*) FROM messages WHERE id='msg-old'")),
        )
