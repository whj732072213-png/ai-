"""校准池与用例链回归约束（docs/plans/55，2026-12-13）：

- evaluation_run 增加 calibration_eligible（抽样任务默认进入校准池，普通评测默认不进入）。
- regression_constraint 增加 case_type（chain=testcase 时限定 functional/api 用例范围）。
存量数据默认 0/NULL（旧抽样任务在校准统计时兼容视为 eligible）。

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evaluation_run") as batch:
        batch.add_column(sa.Column("calibration_eligible", sa.Boolean(), nullable=False, server_default="0"))
    with op.batch_alter_table("regression_constraint") as batch:
        batch.add_column(sa.Column("case_type", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("regression_constraint") as batch:
        batch.drop_column("case_type")
    with op.batch_alter_table("evaluation_run") as batch:
        batch.drop_column("calibration_eligible")
