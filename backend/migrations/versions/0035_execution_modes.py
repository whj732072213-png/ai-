"""Smoke/Regression 双模式（docs/plans/49 阶段 1b T2.3 · 独立评审 P0-2，2026-12-10 拍板）：

execution_mode 是执行期（Run 级）策略——e2e_run 加 execution_mode（默认 "smoke"，存量兼容）；
资产层面只带「建议默认模式」元数据——e2e_scenario 加 suggested_mode（可空，仅创建执行时预填）。
不改变任何既有执行行为（旧场景/旧 Run 零改动可运行）。

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("e2e_run") as batch:
        batch.add_column(sa.Column("execution_mode", sa.String(length=16), nullable=False, server_default="smoke"))
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.add_column(sa.Column("suggested_mode", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.drop_column("suggested_mode")
    with op.batch_alter_table("e2e_run") as batch:
        batch.drop_column("execution_mode")
