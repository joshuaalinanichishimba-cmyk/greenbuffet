"""staff sign-in without email: optional email, username and staff number,
server-checked staff PIN, session method and till, quick-login devices,
passkeys, one-time challenges and codes, sign-in help requests

Revision ID: b7f3a1c9e2d4
Revises: 9a4e2c7b1d63
Create Date: 2026-12-09 22:00:00

Added in 1.40.0. Adds only: new columns (each with a default), three new
tables and two unique indexes. The one change to an existing rule is
users.email DROP NOT NULL, which loosens it and changes no value. The
application makes the same changes itself at start-up (schema_update), so a
database it already updated is left as it is. The downgrade refuses.
"""
from __future__ import annotations

from alembic import op

revision = 'b7f3a1c9e2d4'
down_revision = '9a4e2c7b1d63'
branch_labels = None
depends_on = None

COLUMNS = {
    "users": [
        ("username", "VARCHAR(40)"),
        ("employee_no", "VARCHAR(20)"),
        ("pin_hash", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("pin_set_at", "TIMESTAMP WITH TIME ZONE"),
        ("pin_failed", "INTEGER NOT NULL DEFAULT 0"),
        ("pin_locked_until", "TIMESTAMP WITH TIME ZONE"),
        ("pin_lock_count", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "user_sessions": [
        ("method", "VARCHAR(10) NOT NULL DEFAULT 'password'"),
        ("till_id", "VARCHAR(32) NOT NULL DEFAULT ''"),
    ],
    "offline_devices": [
        ("quick_login", "BOOLEAN NOT NULL DEFAULT false"),
        ("staff_list", "BOOLEAN NOT NULL DEFAULT false"),
        ("assigned", "TEXT NOT NULL DEFAULT ''"),
    ],
}

TABLES = [
    """CREATE TABLE IF NOT EXISTS passkey_credentials (
        id VARCHAR(32) PRIMARY KEY,
        user_id VARCHAR(32) NOT NULL REFERENCES users(id),
        credential_id VARCHAR(512) NOT NULL UNIQUE,
        public_key TEXT NOT NULL,
        sign_count BIGINT NOT NULL,
        transports VARCHAR(120) NOT NULL,
        name VARCHAR(60) NOT NULL,
        device VARCHAR(80) NOT NULL,
        aaguid VARCHAR(40) NOT NULL,
        backed_up BOOLEAN NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        last_used_at TIMESTAMP WITH TIME ZONE,
        revoked_at TIMESTAMP WITH TIME ZONE,
        revoked_by VARCHAR(80) NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_id ON passkey_credentials (user_id)",
    """CREATE TABLE IF NOT EXISTS auth_challenges (
        id VARCHAR(32) PRIMARY KEY,
        purpose VARCHAR(20) NOT NULL,
        user_id VARCHAR(32) NOT NULL,
        device_id VARCHAR(32) NOT NULL,
        value_hash VARCHAR(64) NOT NULL UNIQUE,
        value VARCHAR(200) NOT NULL,
        created_by VARCHAR(80) NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
        used_at TIMESTAMP WITH TIME ZONE,
        tries BIGINT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_auth_challenges_purpose ON auth_challenges (purpose)",
    "CREATE INDEX IF NOT EXISTS ix_auth_challenges_user_id ON auth_challenges (user_id)",
    """CREATE TABLE IF NOT EXISTS sign_in_help_requests (
        id VARCHAR(32) PRIMARY KEY,
        user_id VARCHAR(32) NOT NULL,
        typed VARCHAR(120) NOT NULL,
        what VARCHAR(10) NOT NULL,
        at TIMESTAMP WITH TIME ZONE NOT NULL,
        ip VARCHAR(60) NOT NULL,
        till_id VARCHAR(32) NOT NULL,
        status VARCHAR(10) NOT NULL,
        handled_by VARCHAR(80) NOT NULL,
        handled_at TIMESTAMP WITH TIME ZONE)""",
    "CREATE INDEX IF NOT EXISTS ix_sign_in_help_requests_user_id ON sign_in_help_requests (user_id)",
    "CREATE INDEX IF NOT EXISTS ix_sign_in_help_requests_at ON sign_in_help_requests (at)",
    "CREATE INDEX IF NOT EXISTS ix_sign_in_help_requests_status ON sign_in_help_requests (status)",
]


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        for name, kind in columns:
            op.execute(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "{name}" {kind}')
    op.execute('ALTER TABLE users ALTER COLUMN email DROP NOT NULL')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username ON users (username)')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS ix_users_employee_no ON users (employee_no)')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower ON users (lower(username)) WHERE username IS NOT NULL')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_employee_no_lower ON users (lower(employee_no)) '
               'WHERE employee_no IS NOT NULL')
    for statement in TABLES:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade; staff credentials and passkeys are never dropped "
                       "automatically.")
