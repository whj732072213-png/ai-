"""Web 场景需求追溯（docs/plans/45 P0-T1 · 43 §3 P9 转正，2026-12-10 用户拍板）：

e2e_scenario 加 requirement_id（场景可选关联所测需求；NULL=未关联）。
关联校验在应用层：需求必须存在且未软删；场景与需求同项目（跨项目 400）。

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.add_column(sa.Column("requirement_id", sa.Integer(), nullable=True))
        batch.create_index("ix_e2e_scenario_requirement_id", ["requirement_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("e2e_scenario") as batch:
        batch.drop_index("ix_e2e_scenario_requirement_id")
        batch.drop_column("requirement_id")
