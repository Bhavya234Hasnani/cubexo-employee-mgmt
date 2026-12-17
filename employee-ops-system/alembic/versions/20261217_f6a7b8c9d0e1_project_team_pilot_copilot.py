"""project_team_pilot_copilot

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-17 00:00:00.000000

- Add projects.team_id (team the project is given to)
- Rename role_type owner→pilot, shadow→co_pilot
- Rename role_on_project Owner→Pilot, Shadow→Co-pilot
- Replace one-open-owner unique index with one-open-pilot
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    proj_cols = {c["name"] for c in sa.inspect(bind).get_columns("projects")}
    indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes("employee_project_assignments")}

    if "team_id" not in proj_cols:
        with op.batch_alter_table("projects") as batch:
            batch.add_column(sa.Column("team_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_projects_team_id", "teams", ["team_id"], ["id"],
            )

    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_type = 'pilot' WHERE role_type = 'owner'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_type = 'co_pilot' WHERE role_type = 'shadow'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_on_project = 'Pilot' WHERE role_on_project = 'Owner'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_on_project = 'Co-pilot' WHERE role_on_project = 'Shadow'"
    )

    if "uq_one_active_owner_per_project" in indexes:
        op.execute("DROP INDEX IF EXISTS uq_one_active_owner_per_project")
    if "uq_one_active_pilot_per_project" not in indexes:
        op.execute(
            "CREATE UNIQUE INDEX uq_one_active_pilot_per_project "
            "ON employee_project_assignments (project_id) "
            "WHERE role_type = 'pilot' AND to_date IS NULL"
        )


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes("employee_project_assignments")}
    proj_cols = {c["name"] for c in sa.inspect(bind).get_columns("projects")}

    if "uq_one_active_pilot_per_project" in indexes:
        op.execute("DROP INDEX IF EXISTS uq_one_active_pilot_per_project")
    if "uq_one_active_owner_per_project" not in indexes:
        op.execute(
            "CREATE UNIQUE INDEX uq_one_active_owner_per_project "
            "ON employee_project_assignments (project_id) "
            "WHERE role_type = 'owner' AND to_date IS NULL"
        )

    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_type = 'owner' WHERE role_type = 'pilot'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_type = 'shadow' WHERE role_type = 'co_pilot'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_on_project = 'Owner' WHERE role_on_project = 'Pilot'"
    )
    op.execute(
        "UPDATE employee_project_assignments "
        "SET role_on_project = 'Shadow' WHERE role_on_project = 'Co-pilot'"
    )

    if "team_id" in proj_cols:
        with op.batch_alter_table("projects") as batch:
            try:
                batch.drop_constraint("fk_projects_team_id", type_="foreignkey")
            except Exception:
                pass
            batch.drop_column("team_id")
