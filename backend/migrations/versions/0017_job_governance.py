"""v1.2 阶段 1 T1-2：AiJob 扩展（后台任务治理）

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-05

docs/plans/20 §4.3 / docs/plans/21 §9 T1-2：
- 全部新列可空/带默认，存量行 NULL 即「无此信息」，不强制回填、不破坏旧数据；
- 唯一部分索引 uq_ai_job_idempotency 只对 input_fingerprint 非空的行生效，
  防重复创建从「先查后插」升级为 DB 约束兜底（幂等键 = type+resource_type+resource_id+指纹+重试次数）；
- downgrade 删列删索引，数据无损（语义回退到旧行为）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_job") as batch_op:
        batch_op.add_column(sa.Column("resource_type", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("resource_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
        batch_op.add_column(sa.Column("input_fingerprint", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("config_snapshot", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("heartbeat_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("retry_count", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("max_retries", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("error_code", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("cancel_requested_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("current_stage", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("progress_total", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("progress_completed", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("progress_failed", sa.Integer(), nullable=True))
    op.create_index("ix_ai_job_resource", "ai_job", ["resource_type", "resource_id"])
    # 部分唯一索引：只覆盖「活跃(running/queued/pending)且指纹非空」的行——
    # 终态任务（succeeded/failed 等）离开索引，不阻塞同指纹任务的再次运行；
    # 活跃重复创建由 DB 约束兜底，不再依赖先查后插。
    op.create_index(
        "uq_ai_job_idempotency",
        "ai_job",
        ["type", "resource_type", "resource_id", "input_fingerprint", "retry_count"],
        unique=True,
        sqlite_where=sa.text("input_fingerprint IS NOT NULL AND status IN ('queued','running','pending')"),
    )


def downgrade() -> None:
    op.drop_index("uq_ai_job_idempotency", table_name="ai_job")
    op.drop_index("ix_ai_job_resource", table_name="ai_job")
    with op.batch_alter_table("ai_job") as batch_op:
        batch_op.drop_column("progress_failed")
        batch_op.drop_column("progress_completed")
        batch_op.drop_column("progress_total")
        batch_op.drop_column("current_stage")
        batch_op.drop_column("cancel_requested_at")
        batch_op.drop_column("error_code")
        batch_op.drop_column("max_retries")
        batch_op.drop_column("retry_count")
        batch_op.drop_column("heartbeat_at")
        batch_op.drop_column("config_snapshot")
        batch_op.drop_column("input_fingerprint")
        batch_op.drop_column("idempotency_key")
        batch_op.drop_column("resource_id")
        batch_op.drop_column("resource_type")
