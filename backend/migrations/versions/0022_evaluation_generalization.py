"""docs/plans/29 阶段 1：评测对象通用化——evaluation_dataset.is_anchor 与 evaluation_sample_result.human_review_minutes

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-07
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evaluation_dataset") as batch_op:
        batch_op.add_column(sa.Column("is_anchor", sa.Boolean(), nullable=False, server_default="0"))
    with op.batch_alter_table("evaluation_sample_result") as batch_op:
        batch_op.add_column(sa.Column("human_review_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evaluation_sample_result") as batch_op:
        batch_op.drop_column("human_review_minutes")
    with op.batch_alter_table("evaluation_dataset") as batch_op:
        batch_op.drop_column("is_anchor")
