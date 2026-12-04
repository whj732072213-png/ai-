"""add chunk_fp to analysis_chunk_checkpoint

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-03

检查点内容指纹守卫（docs/plans/16 第 2 步）：续跑复用前校验块文本指纹，
防止分块逻辑演进后同 index 不同内容被旧检查点错误复用。
只加可空列：存量行 chunk_fp=NULL 不参与复用（一次性重抽，保守安全）；
downgrade 直接删列，数据无损。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("analysis_chunk_checkpoint") as batch_op:
        batch_op.add_column(sa.Column("chunk_fp", sa.String(32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("analysis_chunk_checkpoint") as batch_op:
        batch_op.drop_column("chunk_fp")
