"""offline clock events

Revision ID: a2b4d6f8c0e1
Revises: f1a3c5e7b9d2
Create Date: 2026-12-12 17:00:00

Additive: one new table for clock-ins and clock-outs made on an approved till
during an outage. Nothing existing changes.
"""
from __future__ import annotations

from alembic import op

revision = 'a2b4d6f8c0e1'
down_revision = 'f1a3c5e7b9d2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS offline_clock_events (
            id VARCHAR(36) PRIMARY KEY,
            user_id VARCHAR(32) NOT NULL REFERENCES users(id),
            employee_id VARCHAR(32) REFERENCES employees(id),
            kind VARCHAR(8) NOT NULL,
            at TIMESTAMP WITH TIME ZONE NOT NULL,
            device_id VARCHAR(32),
            grant_id VARCHAR(32),
            status VARCHAR(12) NOT NULL DEFAULT 'applied',
            note VARCHAR(300) NOT NULL DEFAULT '',
            attendance_id VARCHAR(32),
            checked_by VARCHAR(80) NOT NULL DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            created_by VARCHAR(80)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_offline_clock_events_user_id ON offline_clock_events (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_offline_clock_events_employee_id ON offline_clock_events (employee_id)")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
