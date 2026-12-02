"""shopping list, card machines and counted stock packs

Revision ID: 3d7a1c5e9b20
Revises: 24caec6d2633
Create Date: 2026-12-02 18:30:00

Added in 1.32.0. Adds only: two new tables, two columns on ingredients and
one on payments. The application adds the same itself on start-up
(app/core/schema_update.py), so a database that already has them is left as
it is. The downgrade refuses, like the baseline: nothing is dropped
automatically.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = '3d7a1c5e9b20'
down_revision = '24caec6d2633'
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_table('card_terminals'):
        op.create_table('card_terminals',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=40), nullable=False),
        sa.Column('bank', sa.String(length=60), nullable=False),
        sa.Column('terminal_number', sa.String(length=40), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_by', sa.String(length=80), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name')
        )
    if not _has_table('shopping_items'):
        op.create_table('shopping_items',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('ingredient_id', sa.String(length=32), nullable=True),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('quantity_milli', sa.Integer(), nullable=False),
        sa.Column('unit_text', sa.String(length=20), nullable=False),
        sa.Column('note', sa.String(length=200), nullable=False),
        sa.Column('state', sa.String(length=10), nullable=False),
        sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('done_by', sa.String(length=80), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_by', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id']),
        sa.PrimaryKeyConstraint('id')
        )
        op.create_index('ix_shopping_items_ingredient_id', 'shopping_items', ['ingredient_id'])
        op.create_index('ix_shopping_items_state', 'shopping_items', ['state'])
    if not _has_column('ingredients', 'pack_name'):
        op.add_column('ingredients', sa.Column('pack_name', sa.String(length=20), server_default='', nullable=False))
    if not _has_column('ingredients', 'pack_size_milli'):
        op.add_column('ingredients', sa.Column('pack_size_milli', sa.Integer(), server_default='0', nullable=False))
    if not _has_column('payments', 'terminal_id'):
        op.add_column('payments', sa.Column('terminal_id', sa.String(length=32), nullable=True))
        op.create_foreign_key('payments_terminal_id_fkey', 'payments', 'card_terminals', ['terminal_id'], ['id'])
        op.create_index('ix_payments_terminal_id', 'payments', ['terminal_id'])


def downgrade() -> None:
    raise RuntimeError("This revision has no automatic downgrade: tables and columns are only removed by hand, "
                       "after the history in them is archived and checked.")
