"""Web E2E 执行记录加 AI 失败分析结果列（docs/plans/35 轮次 8/WP6）

analysis 只存分析结论，不改变 run 原始状态（33 §11.2：AI 失败分析不可覆盖原始结果）。

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # nullable 原生 ADD COLUMN，不重建表
    with op.batch_alter_table("e2e_run") as batch_op:
        batch_op.add_column(sa.Column("analysis", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("e2e_run") as batch_op:
        batch_op.drop_column("analysis")
