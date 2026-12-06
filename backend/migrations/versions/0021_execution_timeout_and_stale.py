"""docs/reviews/2026-12-06 P1-2/P2-4：execution 增加服务端动态超时与失效跳过数

- timeout_seconds：创建执行时按「用例数 × (环境超时+5) + 120，上限 7200」落库，
  前端轮询上限使用该服务端值，不再用固定 37 秒/用例推算（消除前后端等待上限不一致）。
- skipped_stale：筛选范围内被安全跳过的失效用例数，启动提示/结果摘要披露。

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-06
"""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("execution") as batch_op:
        batch_op.add_column(sa.Column("timeout_seconds", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("skipped_stale", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("execution") as batch_op:
        batch_op.drop_column("skipped_stale")
        batch_op.drop_column("timeout_seconds")
