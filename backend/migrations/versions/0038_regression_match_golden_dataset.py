"""回归约束绑定金标数据集（docs/plans/56，2026-12-13）：

regression_constraint 增加 dataset_id——match_golden 约束绑定指定金标数据集，
避免多个金标集包含同一用例时取到不确定的参考快照。存量数据默认 NULL（旧约束无绑定）。

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("regression_constraint") as batch:
        batch.add_column(
            sa.Column(
                "dataset_id",
                sa.Integer(),
                sa.ForeignKey("evaluation_dataset.id", name="fk_regression_constraint_dataset_id"),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("regression_constraint") as batch:
        batch.drop_column("dataset_id")
