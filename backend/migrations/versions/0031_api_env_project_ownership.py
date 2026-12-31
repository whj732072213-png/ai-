"""接口环境/接口执行项目归属补齐（docs/plans/44 方向 C · 43 §4 下一批次，2026-12-09 拍板）：

1. environment 加 project_id（项目归属）+ deleted_at（软删除）；
2. environment.name 唯一约束从「全表唯一」改为「仅活跃行部分唯一」（uq_environment_name_active，
   WHERE deleted_at IS NULL）——软删行不再占用名称，可同名重建；
3. execution 加 project_id（执行时归属快照，取自环境；历史行 NULL=未归属）。

SQLite 上改列+改约束用显式重建表（AGENTS.md 迁移规范；真实库副本 up→down→up 往返验证）。
downgrade 会丢弃 project_id/deleted_at 归属信息（列删除属 alembic 惯例，升级前如有重要归属请先备份）。

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # environment 显式重建：加 project_id / deleted_at，唯一约束改部分唯一
    op.execute(
        """
        CREATE TABLE environment_new (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128) NOT NULL,
            base_url VARCHAR(512) NOT NULL DEFAULT '',
            static_token VARCHAR(1024) NOT NULL DEFAULT '',
            isolation_tag VARCHAR(64) NOT NULL DEFAULT 'test',
            allow_hosts JSON,
            timeout FLOAT,
            max_response_bytes INTEGER,
            project_id INTEGER,
            deleted_at DATETIME,
            created_at DATETIME NOT NULL
        )
        """
    )
    op.execute(
        """
        INSERT INTO environment_new
            (id, name, base_url, static_token, isolation_tag, allow_hosts, timeout, max_response_bytes, created_at)
        SELECT id, name, COALESCE(base_url, ''), COALESCE(static_token, ''), COALESCE(isolation_tag, 'test'),
               allow_hosts, timeout, max_response_bytes, created_at
        FROM environment
        """
    )
    op.execute("DROP TABLE environment")
    op.execute("ALTER TABLE environment_new RENAME TO environment")
    op.execute("CREATE UNIQUE INDEX uq_environment_name_active ON environment (name) WHERE deleted_at IS NULL")
    op.execute("CREATE INDEX ix_environment_project_id ON environment (project_id)")
    op.execute("CREATE INDEX ix_environment_deleted_at ON environment (deleted_at)")

    # execution 加归属快照列（不改既有行为；历史行 NULL=未归属）
    with op.batch_alter_table("execution") as batch:
        batch.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        batch.create_index("ix_execution_project_id", ["project_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("execution") as batch:
        batch.drop_index("ix_execution_project_id")
        batch.drop_column("project_id")

    op.execute(
        """
        CREATE TABLE environment_old (
            id INTEGER PRIMARY KEY,
            name VARCHAR(128) NOT NULL,
            base_url VARCHAR(512) NOT NULL DEFAULT '',
            static_token VARCHAR(1024) NOT NULL DEFAULT '',
            isolation_tag VARCHAR(64) NOT NULL DEFAULT 'test',
            allow_hosts JSON,
            timeout FLOAT,
            max_response_bytes INTEGER,
            created_at DATETIME NOT NULL
        )
        """
    )
    op.execute(
        """
        INSERT INTO environment_old
            (id, name, base_url, static_token, isolation_tag, allow_hosts, timeout, max_response_bytes, created_at)
        SELECT id, name, COALESCE(base_url, ''), COALESCE(static_token, ''), COALESCE(isolation_tag, 'test'),
               allow_hosts, timeout, max_response_bytes, created_at
        FROM environment
        """
    )
    op.execute("DROP TABLE environment")
    op.execute("ALTER TABLE environment_old RENAME TO environment")
    op.execute("CREATE UNIQUE INDEX uq_environment_name ON environment (name)")
