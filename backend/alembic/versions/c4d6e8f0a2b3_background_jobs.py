"""background jobs kept in the database

Revision ID: c4d6e8f0a2b3
Revises: b3c5e7a9d1f4
Create Date: 2026-12-14 20:00:00

Additive: one new table. Nothing existing changes.
"""
from __future__ import annotations

from alembic import op

revision = 'c4d6e8f0a2b3'
down_revision = 'b3c5e7a9d1f4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS background_jobs (
            id VARCHAR(32) PRIMARY KEY,
            kind VARCHAR(32) NOT NULL,
            ref VARCHAR(64) NOT NULL DEFAULT '',
            priority INTEGER NOT NULL DEFAULT 50,
            status VARCHAR(12) NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            run_after TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            lease_until TIMESTAMP WITH TIME ZONE,
            idempotency_key VARCHAR(120) UNIQUE,
            payload TEXT NOT NULL DEFAULT '{}',
            result_ref VARCHAR(64) NOT NULL DEFAULT '',
            last_error VARCHAR(300) NOT NULL DEFAULT '',
            requested_by VARCHAR(80) NOT NULL DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            started_at TIMESTAMP WITH TIME ZONE,
            finished_at TIMESTAMP WITH TIME ZONE
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_background_jobs_ref ON background_jobs (ref)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_background_jobs_due ON background_jobs (status, priority, run_after)")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
