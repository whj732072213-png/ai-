"""v1.2 加固批次：高频点击路径缺失索引

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06

用户反馈「点击即卡/报错」，按 docs/plans/21 §7.3 审计缺口补齐索引：
- execution_result.execution_id：执行详情/轮询每次全表扫（点击执行详情、2s 轮询）
- execution.status：执行列表读取时僵尸兜底 UPDATE 全表扫
- test_case.status / test_point.review_status：列表状态筛选
- evaluation_dataset_sample.requirement_id / test_point_id：评测样本外键
downgrade 仅删索引，数据无损。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0019'
down_revision: Union[str, Sequence[str], None] = '0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_execution_result_execution_id", "execution_result", ["execution_id"])
    op.create_index("ix_execution_status", "execution", ["status"])
    op.create_index("ix_test_case_status", "test_case", ["status"])
    op.create_index("ix_test_point_review_status", "test_point", ["review_status"])
    op.create_index("ix_evaluation_sample_requirement", "evaluation_dataset_sample", ["requirement_id"])
    op.create_index("ix_evaluation_sample_test_point", "evaluation_dataset_sample", ["test_point_id"])


def downgrade() -> None:
    op.drop_index("ix_evaluation_sample_test_point", table_name="evaluation_dataset_sample")
    op.drop_index("ix_evaluation_sample_requirement", table_name="evaluation_dataset_sample")
    op.drop_index("ix_test_point_review_status", table_name="test_point")
    op.drop_index("ix_test_case_status", table_name="test_case")
    op.drop_index("ix_execution_status", table_name="execution")
    op.drop_index("ix_execution_result_execution_id", table_name="execution_result")
