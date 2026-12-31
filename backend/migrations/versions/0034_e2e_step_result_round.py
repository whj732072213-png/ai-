"""Web 场景固定次数循环结果轮次（docs/plans/49 阶段 1b T2.2 · 独立评审 P0-4，2026-12-10 拍板）：

e2e_step_result 加 round（Integer，默认 0）——循环展开的子步骤行按轮次落库
（round=1..N），非循环步骤保持 0 兼容存量；循环摘要行 action="repeat"/"repeat:round"。
本迁移只加字段，不改变既有执行记录语义。

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("e2e_step_result") as batch:
        batch.add_column(sa.Column("round", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("e2e_step_result") as batch:
        batch.drop_column("round")
