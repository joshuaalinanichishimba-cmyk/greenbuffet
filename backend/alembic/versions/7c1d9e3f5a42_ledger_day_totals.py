"""ledger day totals (a summary of posted journal lines) and indexes for the newest orders and stock moves

Revision ID: 7c1d9e3f5a42
Revises: 5b8e2f4a7c31
Create Date: 2026-12-03 07:00:00

Added in 1.35.0. Adds one table and three indexes, nothing else. The triggers
that keep the table equal to the journal, and the first fill from the
existing journal, are installed by app/core/schema_update.py
(keep_ledger_totals) at every update, in one transaction with the journal
locked against writes. The application also creates the table and index on
its own (create_all, UNIQUE_INDEXES), so a database it already updated is
left as it is. The downgrade refuses: nothing is dropped automatically.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = '7c1d9e3f5a42'
down_revision = '5b8e2f4a7c31'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table('ledger_day_totals'):
        op.create_table('ledger_day_totals',
        sa.Column('account_id', sa.String(length=32), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('debit_ngwee', sa.BigInteger(), nullable=False),
        sa.Column('credit_ngwee', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id']),
        sa.PrimaryKeyConstraint('account_id', 'day')
        )
    op.execute('CREATE INDEX IF NOT EXISTS orders_created_at ON orders (created_at)')
    op.execute('CREATE INDEX IF NOT EXISTS stock_moves_created_at ON stock_moves (created_at)')
    op.execute('CREATE INDEX IF NOT EXISTS stock_moves_ingredient_created ON stock_moves (ingredient_id, created_at)')


def downgrade() -> None:
    raise RuntimeError("This revision has no automatic downgrade: tables are only removed by hand, "
                       "after the history in them is archived and checked.")
