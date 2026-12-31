"""评测范围透明（docs/plans/52 · D3，2026-12-13）：

evaluation_run 增加 scope_total（截断前匹配候选数）与 scope_truncated（是否因样本上限截断），
报告必须区分「选中多少、实际评了多少」，不能悄悄截断。存量数据默认 0/False（未截断口径，total_samples 即范围）。

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evaluation_run") as batch:
        batch.add_column(sa.Column("scope_total", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("scope_truncated", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("evaluation_run") as batch:
        batch.drop_column("scope_truncated")
        batch.drop_column("scope_total")
