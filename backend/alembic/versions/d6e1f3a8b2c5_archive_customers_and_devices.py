"""archive markers for customers and offline devices (record management)

Revision ID: d6e1f3a8b2c5
Revises: c4d8e2a6f1b3
Create Date: 2026-12-12 05:00:00

Adds two nullable columns only. Nothing existing changes. The application
adds the same columns itself at start-up (schema_update), so a database it
already updated is left as it is. The downgrade refuses.
"""
from __future__ import annotations

from alembic import op

revision = 'd6e1f3a8b2c5'
down_revision = 'c4d8e2a6f1b3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE customers ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE offline_devices ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
