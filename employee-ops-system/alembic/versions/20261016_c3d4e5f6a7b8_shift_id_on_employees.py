"""shift_id_on_employees

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-10-16 12:00:00.000000

Replaces employee_shift_assignments history with a direct employees.shift_id
FK (same pattern as team_lead_id). One current shift per employee; no timeline.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    emp_cols = {c["name"] for c in sa.inspect(bind).get_columns("employees")}

    if "employee_shift_assignments" in existing:
        # Drop index if present, then table
        try:
            op.drop_index("ix_employee_shift_assignments_id", table_name="employee_shift_assignments")
        except Exception:
            pass
        op.drop_table("employee_shift_assignments")

    if "shift_id" not in emp_cols:
        with op.batch_alter_table("employees") as batch:
            batch.add_column(sa.Column("shift_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_employees_shift_id", "shifts", ["shift_id"], ["id"]
            )


def downgrade() -> None:
    bind = op.get_bind()
    emp_cols = {c["name"] for c in sa.inspect(bind).get_columns("employees")}
    if "shift_id" in emp_cols:
        with op.batch_alter_table("employees") as batch:
            batch.drop_constraint("fk_employees_shift_id", type_="foreignkey")
            batch.drop_column("shift_id")

    existing = set(sa.inspect(bind).get_table_names())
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
