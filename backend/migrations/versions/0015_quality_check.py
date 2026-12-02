"""add quality_check table for P0 quality control

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02

P0 质量控制：新增质量检查历史表。每次检查（手动/自动）独立落一条记录，
issues 以 JSON 存储（风格对齐 EvaluationRun），不触碰任何现有业务表与历史数据。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "quality_check",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=True, index=True),
        sa.Column("scope", sa.String(16), nullable=False, server_default="all"),
        sa.Column("trigger", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("job_id", sa.Integer(), nullable=True, index=True),
        sa.Column("total_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warning_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("scores", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="passed"),
        sa.Column("sections", sa.JSON(), nullable=True),
        sa.Column("issues", sa.JSON(), nullable=True),
        sa.Column("link_stats", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("quality_check")
