"""智能发现多目标化（docs/plans/40 方案 B · 43 §4 原 P2 转正 · 用户指示 2026-12-09）：

1. 新增 e2e_source_config：项目级「被测系统源码位置」配置（仓库根 + 路由文件 + 视图/API 目录 + 后端路由注册文件），
   内置项目使用平台默认布局（不建配置行）；非内置项目配置后可对其源码执行智能发现扫描；
2. e2e_source_scan 加 warnings（扫描的结构层警告，如路由文件缺失/未发现候选），随扫描快照落库。

downgrade：删表 + 删列（扫描警告丢失，属可接受的历史列；按 AGENTS.md 用真实库副本演练）。

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "e2e_source_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("repo_root", sa.String(512), nullable=False),
        sa.Column("routes_file", sa.String(512), nullable=False),
        sa.Column("views_dir", sa.String(512), nullable=True),
        sa.Column("api_dir", sa.String(512), nullable=True),
        sa.Column("backend_route_files", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("uq_e2e_source_config_project", "e2e_source_config", ["project_id"], unique=True)

    with op.batch_alter_table("e2e_source_scan") as batch:
        batch.add_column(sa.Column("warnings", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_index("uq_e2e_source_config_project", table_name="e2e_source_config")
    op.drop_table("e2e_source_config")
    with op.batch_alter_table("e2e_source_scan") as batch:
        batch.drop_column("warnings")
