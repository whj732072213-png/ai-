"""Web 场景步骤 DSL 版本（docs/plans/49 阶段 1a · 独立评审 P1-6，2026-12-10 拍板）：

e2e_scenario 加 schema_version（String(16)，默认 "1.0"）——存量场景自动补 "1.0"；
阶段 1b 引入 when/loop 后，新 DSL 结构凭该字段做新旧兼容判断。
本迁移只加字段，不改变任何执行行为（旧场景零改动可运行）。

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.add_column(
            sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="1.0")
        )


def downgrade() -> None:
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.drop_column("schema_version")
