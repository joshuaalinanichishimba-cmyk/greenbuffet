"""digital receipts: customer-safe receipt snapshots and share links, and the
durable avatar bytes column on documents

Revision ID: c4d8e2a6f1b3
Revises: b7f3a1c9e2d4
Create Date: 2026-12-11 08:00:00

Adds only: two new tables (digital_receipts, receipt_shares), their indexes,
and one nullable column (documents.avatar_bytes). Nothing existing is
changed or removed. The application makes the same additions itself at
start-up (schema_update), so a database it already updated is left as it is.
The downgrade refuses.
"""
from __future__ import annotations

from alembic import op

revision = 'c4d8e2a6f1b3'
down_revision = 'b7f3a1c9e2d4'
branch_labels = None
depends_on = None

STATEMENTS = [
    "ALTER TABLE documents ADD COLUMN IF NOT EXISTS avatar_bytes BYTEA",
    """CREATE TABLE IF NOT EXISTS digital_receipts (
        order_id VARCHAR(32) PRIMARY KEY REFERENCES orders(id),
        snapshot TEXT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
        created_by VARCHAR(80))""",
    """CREATE TABLE IF NOT EXISTS receipt_shares (
        id VARCHAR(32) PRIMARY KEY,
        order_id VARCHAR(32) NOT NULL REFERENCES digital_receipts(order_id),
        token_digest VARCHAR(64) NOT NULL,
        expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
        revoked_at TIMESTAMP WITH TIME ZONE,
        actor_id VARCHAR(32) NOT NULL REFERENCES users(id),
        channel VARCHAR(16) NOT NULL,
        email_message_id VARCHAR(32) REFERENCES email_messages(id),
        delivery_state VARCHAR(24) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
        created_by VARCHAR(80))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_receipt_shares_token_digest ON receipt_shares (token_digest)",
    "CREATE INDEX IF NOT EXISTS ix_receipt_shares_order_id ON receipt_shares (order_id)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade; receipts and their links are never dropped "
                       "automatically.")
