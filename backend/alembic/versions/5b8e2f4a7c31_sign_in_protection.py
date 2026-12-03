"""sign-in protection: shared rate limit counts and trusted devices

Revision ID: 5b8e2f4a7c31
Revises: 3d7a1c5e9b20
Create Date: 2026-12-03 10:00:00

Added in 1.34.0. Adds only two new tables. The application makes the same
itself on start-up (app/core/schema_update.py), so a database that already
has them is left as it is. The downgrade refuses, like the baseline: nothing
is dropped automatically.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = '5b8e2f4a7c31'
down_revision = '3d7a1c5e9b20'
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table('rate_counts'):
        op.create_table('rate_counts',
        sa.Column('bucket', sa.String(length=200), nullable=False),
        sa.Column('hits', sa.Integer(), nullable=False),
        sa.Column('window_end', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('bucket')
        )
        op.create_index(op.f('ix_rate_counts_window_end'), 'rate_counts', ['window_end'], unique=False)
    if not _has_table('trusted_devices'):
        op.create_table('trusted_devices',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('user_id', sa.String(length=32), nullable=False),
        sa.Column('secret_hash', sa.String(length=64), nullable=False),
        sa.Column('device', sa.String(length=60), nullable=False),
        sa.Column('browser', sa.String(length=60), nullable=False),
        sa.Column('ip', sa.String(length=60), nullable=False),
        sa.Column('token_version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_why', sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('secret_hash')
        )
        op.create_index(op.f('ix_trusted_devices_user_id'), 'trusted_devices', ['user_id'], unique=False)


def downgrade() -> None:
    raise RuntimeError("This revision has no automatic downgrade: tables are only removed by hand, "
                       "after the history in them is archived and checked.")
