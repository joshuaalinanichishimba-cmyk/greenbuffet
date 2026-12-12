"""inventory categories, an item's category, and extra roles for a person

Revision ID: e7f2a4c9d1b6
Revises: d6e1f3a8b2c5
Create Date: 2026-12-12 06:00:00

Additive only: one new table, two new columns with safe defaults. Nothing
existing changes and no rows are added. The application adds the same columns
itself at start-up (schema_update). The downgrade refuses.
"""
from __future__ import annotations

from alembic import op

revision = 'e7f2a4c9d1b6'
down_revision = 'd6e1f3a8b2c5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS inventory_categories (
            id VARCHAR(32) PRIMARY KEY,
            name VARCHAR(60) NOT NULL UNIQUE,
            sort INTEGER NOT NULL DEFAULT 0,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            created_by VARCHAR(80)
        )""")
    op.execute("ALTER TABLE ingredients ADD COLUMN IF NOT EXISTS category_id VARCHAR(32) "
               "REFERENCES inventory_categories(id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ingredients_category_id ON ingredients (category_id)")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS extra_role_ids VARCHAR(200) NOT NULL DEFAULT ''")


def downgrade() -> None:
    raise RuntimeError("Refused: there is no automatic downgrade.")
