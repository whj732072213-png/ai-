"""Web E2E 源码扫描结果存储（docs/plans/34 §6 · 35 轮次 6/WP4）

单表存一次扫描的快照：git commit + 扫描文件指纹 + 候选路径（含来源/不确定性/导入状态）。
候选导入即生成 Draft 场景（永不自动 Approved），写操作候选强制人工审核。

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "e2e_source_scan",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("commit", sa.String(64), nullable=True),
        sa.Column("files", sa.JSON(), nullable=True),
        sa.Column("candidates", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_source_scan_created_at", "e2e_source_scan", ["created_at"])


def downgrade() -> None:
    op.drop_table("e2e_source_scan")
