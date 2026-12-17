"""add_shifts

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-10-16 00:00:01.000000

Creates shifts catalog + employee_shift_assignments history
(same from_date / to_date pattern as team_memberships).

Idempotent: skips create if tables already exist (e.g. from
models.Base.metadata.create_all on first app import).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "shifts" not in existing:
        op.create_table(
            "shifts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(), nullable=False, unique=True),
            sa.Column("start_time", sa.Time(), nullable=False),
            sa.Column("end_time", sa.Time(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_shifts_id", "shifts", ["id"])

    if "employee_shift_assignments" not in existing:
        op.create_table(
            "employee_shift_assignments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("shift_id", sa.Integer(), sa.ForeignKey("shifts.id"), nullable=False),
            sa.Column("from_date", sa.Date(), nullable=False),
            sa.Column("to_date", sa.Date(), nullable=True),
        )
        op.create_index("ix_employee_shift_assignments_id", "employee_shift_assignments", ["id"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "employee_shift_assignments" in existing:
        op.drop_index("ix_employee_shift_assignments_id", table_name="employee_shift_assignments")
        op.drop_table("employee_shift_assignments")
    if "shifts" in existing:
        op.drop_index("ix_shifts_id", table_name="shifts")
        op.drop_table("shifts")
