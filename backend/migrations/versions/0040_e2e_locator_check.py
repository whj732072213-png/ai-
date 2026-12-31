"""页面探测与定位器验证结果（方案 58 · 迭代 2A）。

只保存验证历史，不改变场景 steps；verified 只来自真实浏览器探测。
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "e2e_locator_check",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("scenario_id", sa.Integer(), nullable=True),
        sa.Column("phase", sa.String(16), nullable=False, server_default="main"),
        sa.Column("step_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("action", sa.String(32), nullable=False, server_default=""),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=""),
        sa.Column("match_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("page_url", sa.String(512), nullable=False, server_default=""),
        sa.Column("page_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("screenshot_path", sa.String(512), nullable=False, server_default=""),
        sa.Column("dom_excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.Column("checked_by", sa.String(128), nullable=False, server_default="ui"),
    )
    op.create_index("ix_e2e_locator_check_project_id", "e2e_locator_check", ["project_id"])
    op.create_index("ix_e2e_locator_check_scenario_id", "e2e_locator_check", ["scenario_id"])
    op.create_index("ix_e2e_locator_check_checked_at", "e2e_locator_check", ["checked_at"])


def downgrade() -> None:
    op.drop_index("ix_e2e_locator_check_checked_at", table_name="e2e_locator_check")
    op.drop_index("ix_e2e_locator_check_scenario_id", table_name="e2e_locator_check")
    op.drop_index("ix_e2e_locator_check_project_id", table_name="e2e_locator_check")
    op.drop_table("e2e_locator_check")
