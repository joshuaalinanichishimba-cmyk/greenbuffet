"""email delivery evidence: provider message id, delivery state, failure
category, attempts, correlation id, last check, sandbox redirect flag

Revision ID: 9a4e2c7b1d63
Revises: 7c1d9e3f5a42
Create Date: 2026-12-08 03:00:00

Added in 1.36.0. Adds columns to email_messages only, each with a default,
so existing rows keep working ("sent" rows read as "accepted"). The
application also adds missing columns itself (schema_update.add_missing_columns),
so a database it already updated is left as it is. Nothing is dropped; the
downgrade refuses.
"""
from __future__ import annotations

from alembic import op

revision = '9a4e2c7b1d63'
down_revision = '7c1d9e3f5a42'
branch_labels = None
depends_on = None

COLUMNS = [
    ("delivery", "VARCHAR(16) NOT NULL DEFAULT ''"),
    ("message_id", "VARCHAR(160) NOT NULL DEFAULT ''"),
    ("correlation_id", "VARCHAR(16) NOT NULL DEFAULT ''"),
    ("failure", "VARCHAR(24) NOT NULL DEFAULT ''"),
    ("attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("checked_at", "TIMESTAMP WITH TIME ZONE"),
    ("redirected", "BOOLEAN NOT NULL DEFAULT false"),
]


def upgrade() -> None:
    for name, kind in COLUMNS:
        op.execute(f'ALTER TABLE email_messages ADD COLUMN IF NOT EXISTS "{name}" {kind}')
    op.execute('CREATE INDEX IF NOT EXISTS ix_email_messages_message_id ON email_messages (message_id)')


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade; dropping delivery evidence is never done automatically.")
