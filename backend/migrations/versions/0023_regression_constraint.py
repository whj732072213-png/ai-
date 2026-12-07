"""docs/plans/29 阶段 4：缺陷回灌——regression_constraint 回归约束表

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "regression_constraint",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=True, index=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("document.id"), nullable=True, index=True),
        sa.Column("chain", sa.String(16), nullable=False, server_default="requirement"),
        sa.Column("kind", sa.String(32), nullable=False, server_default="must_include"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_quote", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft", index=True),
        sa.Column("last_check_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("last_checked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("regression_constraint")
