"""Web E2E 项目划分（docs/plans/43 §0.5 + P6 · 44 号方向 A）：

1. project 加 is_builtin（内置项目标识；R7「平台自身」判定依据，不可归档/改名）；
2. e2e_source_scan 加 project_id（扫描记录归属；存量扫描必然来自平台自身，归入内置项目）；
3. code 唯一性口径改「项目内唯一」（P6/R6）：e2e_environment / e2e_scenario 的唯一索引
   由 (code) 重建为 (project_id, code)；因保留「未归属」入口（project_id 可 NULL），
   叠加一张 (code) WHERE project_id IS NULL 的部分唯一索引兜底
   （SQLite 复合唯一索引对 NULL 不判重，否则未归属资产无限重名）；
4. 种子数据：内置项目「自动化测试平台（自身）」（is_builtin=1，幂等——同名已存在则打标复用）。

downgrade：删新索引并恢复旧 (code) 唯一索引（若存量已出现跨项目同名 code 会失败，属预期，
按 AGENTS.md 用真实库副本演练）；删 project.is_builtin / e2e_source_scan.project_id；
内置项目行保留（数据不丢，仅失去标记，再 upgrade 会重新打标）。

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

BUILTIN_PROJECT_NAME = "自动化测试平台（自身）"


def _seed_builtin_project(conn) -> int:
    """幂等：按名称查找内置项目，存在则打标复用，否则新建；返回其 id。"""
    row = conn.execute(
        sa.text("SELECT id FROM project WHERE name = :name"),
        {"name": BUILTIN_PROJECT_NAME},
    ).fetchone()
    if row is None:
        conn.execute(
            sa.text(
                "INSERT INTO project (name, description, system_url, status, is_builtin, created_at, updated_at) "
                "VALUES (:name, :desc, '', 'active', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"name": BUILTIN_PROJECT_NAME, "desc": "平台自身的 Web UI 资产与源码智能发现的默认归属（内置项目，不可归档）"},
        )
        row = conn.execute(
            sa.text("SELECT id FROM project WHERE name = :name"),
            {"name": BUILTIN_PROJECT_NAME},
        ).fetchone()
    else:
        conn.execute(
            sa.text("UPDATE project SET is_builtin = 1 WHERE id = :id"),
            {"id": row[0]},
        )
    return int(row[0])


def upgrade() -> None:
    # 1. project.is_builtin
    with op.batch_alter_table("project") as batch:
        batch.add_column(sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default="0"))

    # 2. e2e_source_scan.project_id + 索引
    with op.batch_alter_table("e2e_source_scan") as batch:
        batch.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
    op.create_index("ix_e2e_source_scan_project_id", "e2e_source_scan", ["project_id"])

    # 3. 内置项目种子数据（在索引重建前完成，不依赖新索引）
    conn = op.get_bind()
    builtin_id = _seed_builtin_project(conn)

    # 存量扫描记录归属内置项目（V1 扫描必然针对平台自身）
    conn.execute(
        sa.text("UPDATE e2e_source_scan SET project_id = :pid WHERE project_id IS NULL"),
        {"pid": builtin_id},
    )

    # 4. code 唯一索引重建：环境
    op.drop_index("uq_e2e_environment_code_active", table_name="e2e_environment")
    op.create_index(
        "uq_e2e_environment_project_code_active",
        "e2e_environment",
        ["project_id", "code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_e2e_environment_code_null_project_active",
        "e2e_environment",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL AND project_id IS NULL"),
    )

    # 5. code 唯一索引重建：场景
    op.drop_index("uq_e2e_scenario_code_active", table_name="e2e_scenario")
    op.create_index(
        "uq_e2e_scenario_project_code_active",
        "e2e_scenario",
        ["project_id", "code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_e2e_scenario_code_null_project_active",
        "e2e_scenario",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL AND project_id IS NULL"),
    )


def downgrade() -> None:
    # 先恢复旧全局唯一索引（若跨项目同名 code 已存在会失败，属预期，副本演练确认后再降）
    op.drop_index("uq_e2e_environment_project_code_active", table_name="e2e_environment")
    op.drop_index("uq_e2e_environment_code_null_project_active", table_name="e2e_environment")
    op.create_index(
        "uq_e2e_environment_code_active",
        "e2e_environment",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index("uq_e2e_scenario_project_code_active", table_name="e2e_scenario")
    op.drop_index("uq_e2e_scenario_code_null_project_active", table_name="e2e_scenario")
    op.create_index(
        "uq_e2e_scenario_code_active",
        "e2e_scenario",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    op.drop_index("ix_e2e_source_scan_project_id", table_name="e2e_source_scan")
    with op.batch_alter_table("e2e_source_scan") as batch:
        batch.drop_column("project_id")
    with op.batch_alter_table("project") as batch:
        batch.drop_column("is_builtin")
    # 内置项目行保留（数据不丢）：仅失去标记，重新 upgrade 会按名称重新打标
