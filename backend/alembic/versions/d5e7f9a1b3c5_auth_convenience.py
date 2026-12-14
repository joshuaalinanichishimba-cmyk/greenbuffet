"""quick sign-in, remembered devices and confirm-it's-you

Revision ID: d5e7f9a1b3c5
Revises: c4d6e8f0a2b3
Create Date: 2026-12-14 23:50:00

Additive: three new columns with safe defaults. Nothing existing changes;
every current session, passkey and remembered device keeps working.
"""
from __future__ import annotations

from alembic import op

revision = 'd5e7f9a1b3c5'
down_revision = 'c4d6e8f0a2b3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS strong_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE trusted_devices ADD COLUMN IF NOT EXISTS name VARCHAR(60) NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE trusted_devices ADD COLUMN IF NOT EXISTS role_id VARCHAR(40) NOT NULL DEFAULT ''")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
