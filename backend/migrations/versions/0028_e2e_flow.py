"""业务链三阶段：suite 增 setup_refs/teardown_refs；step_result 增 phase（38 号方案 F2）。

- 纯加性：老套件（只有 scenario_refs）自动视为旧链，行为不变。
- downgrade 平铺回并：把 setup/main/teardown 引用合并回 scenario_refs（引用一条不丢，仅失去分组语义），再删列；
  phase 列直接删除（历史行默认 main，语义可忽略）。

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-09
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("e2e_suite") as batch:
        batch.add_column(sa.Column("setup_refs", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("teardown_refs", sa.JSON(), nullable=True))
    with op.batch_alter_table("e2e_step_result") as batch:
        batch.add_column(sa.Column("phase", sa.String(16), nullable=False, server_default="main"))


def downgrade():
    # 平铺回并：setup + main + teardown → scenario_refs（引用不丢）
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, scenario_refs, setup_refs, teardown_refs FROM e2e_suite")).fetchall()
    for row in rows:
        setup = json.loads(row[2]) if row[2] else []
        main = json.loads(row[1]) if row[1] else []
        teardown = json.loads(row[3]) if row[3] else []
        merged = setup + main + teardown
        conn.execute(
            sa.text("UPDATE e2e_suite SET scenario_refs = :refs WHERE id = :id"),
            {"refs": json.dumps(merged, ensure_ascii=False), "id": row[0]},
        )
    with op.batch_alter_table("e2e_suite") as batch:
        batch.drop_column("setup_refs")
        batch.drop_column("teardown_refs")
    with op.batch_alter_table("e2e_step_result") as batch:
        batch.drop_column("phase")
