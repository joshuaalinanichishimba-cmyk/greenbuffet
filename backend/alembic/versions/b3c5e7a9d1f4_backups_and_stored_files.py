"""backup records, and uploaded files kept in the database

Revision ID: b3c5e7a9d1f4
Revises: a2b4d6f8c0e1
Create Date: 2026-12-12 19:00:00

Additive: one new table and two nullable columns on documents. Nothing
existing changes.
"""
from __future__ import annotations

from alembic import op

revision = 'b3c5e7a9d1f4'
down_revision = 'a2b4d6f8c0e1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS content_bytes BYTEA")
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS thumb_bytes BYTEA")
    op.execute("""
        CREATE TABLE IF NOT EXISTS backup_records (
            id VARCHAR(32) PRIMARY KEY,
            reference VARCHAR(24) NOT NULL UNIQUE,
            kind VARCHAR(16) NOT NULL DEFAULT 'manual',
            status VARCHAR(16) NOT NULL,
            started_by VARCHAR(80) NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE NOT NULL,
            finished_at TIMESTAMP WITH TIME ZONE,
            app_version VARCHAR(16) NOT NULL DEFAULT '',
            schema_head VARCHAR(32) NOT NULL DEFAULT '',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 VARCHAR(64) NOT NULL DEFAULT '',
            tables INTEGER NOT NULL DEFAULT 0,
            rows INTEGER NOT NULL DEFAULT 0,
            destination VARCHAR(160) NOT NULL DEFAULT '',
            note VARCHAR(300) NOT NULL DEFAULT '',
            failure VARCHAR(300) NOT NULL DEFAULT '',
            verified_at TIMESTAMP WITH TIME ZONE,
            verified_by VARCHAR(80) NOT NULL DEFAULT '',
            restore_tested_at TIMESTAMP WITH TIME ZONE,
            restore_report TEXT NOT NULL DEFAULT ''
        )""")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
