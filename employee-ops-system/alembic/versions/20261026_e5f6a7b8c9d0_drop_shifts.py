"""drop_shifts

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-10-26 00:00:00.000000

Removes the Shift feature entirely: employees.shift_id and the shifts catalog
table (plus any leftover employee_shift_assignments history table).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    emp_cols = {c["name"] for c in sa.inspect(bind).get_columns("employees")}

    if "employee_shift_assignments" in existing:
        try:
            op.drop_index("ix_employee_shift_assignments_id", table_name="employee_shift_assignments")
        except Exception:
            pass
        op.drop_table("employee_shift_assignments")

    if "shift_id" in emp_cols:
        with op.batch_alter_table("employees") as batch:
            try:
                batch.drop_constraint("fk_employees_shift_id", type_="foreignkey")
            except Exception:
                pass
            batch.drop_column("shift_id")

    existing = set(sa.inspect(bind).get_table_names())
    if "shifts" in existing:
        try:
            op.drop_index("ix_shifts_id", table_name="shifts")
        except Exception:
            pass
        op.drop_table("shifts")


def downgrade() -> None:
    # Shift feature is retired — no restore path.
    pass
