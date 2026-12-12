"""attendance breaks

Revision ID: f1a3c5e7b9d2
Revises: e7f2a4c9d1b6
Create Date: 2026-12-12 16:30:00

Additive: two columns on attendance with safe defaults. Staff records for
accounts made earlier are created by the application at start-up
(services/staffrecord.repair), not here, so the audit log records them.
"""
from __future__ import annotations

from alembic import op

revision = 'f1a3c5e7b9d2'
down_revision = 'e7f2a4c9d1b6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS break_started_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS break_seconds INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
