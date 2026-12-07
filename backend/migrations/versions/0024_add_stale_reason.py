"""B0 决策清单 v3.2：失效原因与时间字段 + 冲突存储 + 执行冲突计数

为 requirement / test_point / test_case / business_rule 增加 stale_reason/stale_at；
为 test_case 增加 meta（冲突存储）；为 execution 增加 skipped_conflict（冲突跳过计数）；
补 requirement.stale 索引；回填历史失效原因并清理旧 meta.stale_reason 键（双源消解）。

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-07

注意（downgrade）：drop_column 在 SQLite 会重建四表，新列数据（stale_reason/stale_at/meta/skipped_conflict）
永久丢失；生产回滚优先用「停服 + 备份恢复」，downgrade 仅用于副本演练。
"""
import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. 四表加 stale_reason / stale_at（nullable、无 server_default → 原生 ADD COLUMN，不重建表）
    for table in ("requirement", "test_point", "test_case", "business_rule"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column("stale_reason", sa.String(40), nullable=True))
            batch_op.add_column(sa.Column("stale_at", sa.DateTime(), nullable=True))

    # 2. test_case 加 meta JSON（D3 冲突存储）
    with op.batch_alter_table("test_case") as batch_op:
        batch_op.add_column(sa.Column("meta", sa.JSON(), nullable=True))

    # 3. execution 加 skipped_conflict（U4，与 skipped_stale 对称）
    with op.batch_alter_table("execution") as batch_op:
        batch_op.add_column(sa.Column("skipped_conflict", sa.Integer(), nullable=True))

    # 4. requirement.stale 索引（默认失效过滤的查询路径）
    op.create_index("ix_requirement_stale", "requirement", ["stale"])

    # 5. 回填历史失效原因（仅已核实的映射；stale_at 历史保持 NULL，见 v3.2 P0-2）
    #    document_reanalysis_absent → absent_in_reanalysis（28 条真实数据已核实全为该值）
    op.execute(
        "UPDATE requirement SET stale_reason = 'absent_in_reanalysis' "
        "WHERE stale = 1 AND json_extract(meta, '$.stale_reason') = 'document_reanalysis_absent'"
    )

    # 6. 清理旧 meta.stale_reason 键（P0 双源消解：迁移后独立列为唯一权威）
    #    仅对合法 JSON 且为 object 的行执行 json_remove（异常数据由迁移前只读核查保证为零）
    op.execute(
        "UPDATE requirement SET meta = json_remove(meta, '$.stale_reason') "
        "WHERE json_valid(meta) AND json_type(meta) = 'object' "
        "AND json_extract(meta, '$.stale_reason') IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_requirement_stale", table_name="requirement")

    for table in ("requirement", "test_point", "test_case", "business_rule"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column("stale_reason")
            batch_op.drop_column("stale_at")

    with op.batch_alter_table("test_case") as batch_op:
        batch_op.drop_column("meta")

    with op.batch_alter_table("execution") as batch_op:
        batch_op.drop_column("skipped_conflict")
