"""add_updated_at_timestamps

Revision ID: a1b2c3d4e5f6
Revises: e4a7c1b90d21
Create Date: 2026-10-16 00:00:00.000000

Adds created_at / updated_at to employees, teams, projects, tech_stacks for
list "Recently Updated" sorting. Scope: stamps only when the entity's own
row is flushed — related history rows (memberships, assignments) do not
touch these columns.

SQLite cannot ALTER TABLE ADD COLUMN with a non-constant default
(CURRENT_TIMESTAMP), so columns are added nullable, then backfilled.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "e4a7c1b90d21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("employees", "teams", "projects", "tech_stacks")


def upgrade() -> None:
    for table in _TABLES:
        # No server_default here — SQLite rejects non-constant defaults on ADD COLUMN.
        op.add_column(table, sa.Column("created_at", sa.DateTime(), nullable=True))
        op.add_column(table, sa.Column("updated_at", sa.DateTime(), nullable=True))
        op.execute(f"UPDATE {table} SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")
        op.execute(f"UPDATE {table} SET updated_at = CURRENT_TIMESTAMP WHERE updated_at IS NULL")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_column(table, "updated_at")
        op.drop_column(table, "created_at")
