"""Web E2E 冒烟测试模块数据模型（docs/plans/33/34/35 · WP2a）

7 张表：e2e_environment / e2e_scenario / e2e_scenario_version / e2e_suite /
        e2e_run / e2e_step_result / e2e_artifact。
软删：environment/scenario/suite 带 deleted_at（部分唯一索引只约束活跃行，软删后可同名重建）；
历史：run/step_result/artifact 为不可变历史，不软删（保留策略清理）。

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-08

注意（downgrade）：drop_table 直接删除 7 张表（E2E 配置与执行历史全部丢失）；
生产回滚优先用「停服 + 备份恢复」，downgrade 仅用于副本演练。
"""
import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "e2e_environment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("auth_config", sa.JSON(), nullable=True),
        sa.Column("browser_config", sa.JSON(), nullable=True),
        sa.Column("timeout_config", sa.JSON(), nullable=True),
        sa.Column("allow_origins", sa.JSON(), nullable=True),
        sa.Column("isolated", sa.Boolean(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_environment_project_id", "e2e_environment", ["project_id"])
    op.create_index("ix_e2e_environment_deleted_at", "e2e_environment", ["deleted_at"])
    op.create_index(
        "uq_e2e_environment_code_active",
        "e2e_environment",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "e2e_scenario",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("module", sa.String(128), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("priority", sa.String(8), nullable=True),
        sa.Column("preconditions", sa.JSON(), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=True),
        sa.Column("cleanup_steps", sa.JSON(), nullable=True),
        sa.Column("source", sa.String(16), nullable=True),
        sa.Column("review_status", sa.String(32), nullable=True),
        sa.Column("requires_write", sa.Boolean(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("current_version", sa.Integer(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_scenario_project_id", "e2e_scenario", ["project_id"])
    op.create_index("ix_e2e_scenario_review_status", "e2e_scenario", ["review_status"])
    op.create_index("ix_e2e_scenario_requires_write", "e2e_scenario", ["requires_write"])
    op.create_index("ix_e2e_scenario_deleted_at", "e2e_scenario", ["deleted_at"])
    op.create_index(
        "uq_e2e_scenario_code_active",
        "e2e_scenario",
        ["code"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "e2e_scenario_version",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scenario_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("change_source", sa.String(32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_scenario_version_scenario_id", "e2e_scenario_version", ["scenario_id"])

    op.create_table(
        "e2e_suite",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scenario_refs", sa.JSON(), nullable=True),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_suite_project_id", "e2e_suite", ["project_id"])
    op.create_index("ix_e2e_suite_deleted_at", "e2e_suite", ["deleted_at"])

    op.create_table(
        "e2e_run",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("suite_id", sa.Integer(), nullable=True),
        sa.Column("environment_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("trigger_type", sa.String(16), nullable=True),
        sa.Column("config_snapshot", sa.JSON(), nullable=True),
        sa.Column("scenario_snapshot", sa.JSON(), nullable=True),
        sa.Column("total_count", sa.Integer(), nullable=True),
        sa.Column("passed_count", sa.Integer(), nullable=True),
        sa.Column("failed_count", sa.Integer(), nullable=True),
        sa.Column("error_count", sa.Integer(), nullable=True),
        sa.Column("blocked_count", sa.Integer(), nullable=True),
        sa.Column("skipped_count", sa.Integer(), nullable=True),
        sa.Column("runner_pid", sa.Integer(), nullable=True),
        sa.Column("chromium_pid", sa.Integer(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_e2e_run_project_id", "e2e_run", ["project_id"])
    op.create_index("ix_e2e_run_suite_id", "e2e_run", ["suite_id"])
    op.create_index("ix_e2e_run_environment_id", "e2e_run", ["environment_id"])
    op.create_index("ix_e2e_run_status", "e2e_run", ["status"])

    op.create_table(
        "e2e_step_result",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("scenario_id", sa.Integer(), nullable=True),
        sa.Column("scenario_version", sa.Integer(), nullable=True),
        sa.Column("step_index", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(32), nullable=True),
        sa.Column("target_snapshot", sa.JSON(), nullable=True),
        sa.Column("expected", sa.JSON(), nullable=True),
        sa.Column("actual", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(16), nullable=True),
        sa.Column("error_code", sa.String(16), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_e2e_step_result_run_id", "e2e_step_result", ["run_id"])
    op.create_index("ix_e2e_step_result_scenario_id", "e2e_step_result", ["scenario_id"])

    op.create_table(
        "e2e_artifact",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("step_result_id", sa.Integer(), nullable=True),
        sa.Column("artifact_type", sa.String(32), nullable=True),
        sa.Column("relative_path", sa.String(512), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_e2e_artifact_run_id", "e2e_artifact", ["run_id"])
    op.create_index("ix_e2e_artifact_step_result_id", "e2e_artifact", ["step_result_id"])


def downgrade() -> None:
    for table in (
        "e2e_artifact",
        "e2e_step_result",
        "e2e_run",
        "e2e_suite",
        "e2e_scenario_version",
        "e2e_scenario",
        "e2e_environment",
    ):
        op.drop_table(table)
