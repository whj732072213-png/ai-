"""docs/plans/24 C1：execution 基础设施级失败原因持久化

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-06
"""
import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("execution") as batch_op:
        batch_op.add_column(sa.Column("error_code", sa.String(64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("return_code", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("error_summary", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("execution") as batch_op:
        batch_op.drop_column("error_summary")
        batch_op.drop_column("return_code")
        batch_op.drop_column("error_code")
