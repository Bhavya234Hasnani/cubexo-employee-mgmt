"""add_project_role_type

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-10-16 17:00:00.000000

Adds role_type (owner/shadow/member) to employee_project_assignments and a
partial unique index ensuring at most one open owner per project.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("employee_project_assignments")}
    if "role_type" not in cols:
        op.add_column(
            "employee_project_assignments",
            sa.Column("role_type", sa.String(), nullable=False, server_default="member"),
        )
        op.execute(
            "UPDATE employee_project_assignments SET role_type = 'member' WHERE role_type IS NULL OR role_type = ''"
        )

    # Partial unique index — SQLite enforces one open owner per project.
    indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes("employee_project_assignments")}
    if "uq_one_active_owner_per_project" not in indexes:
        op.execute(
            "CREATE UNIQUE INDEX uq_one_active_owner_per_project "
            "ON employee_project_assignments(project_id) "
            "WHERE role_type = 'owner' AND to_date IS NULL"
        )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_one_active_owner_per_project")
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("employee_project_assignments")}
    if "role_type" in cols:
        op.drop_column("employee_project_assignments", "role_type")
