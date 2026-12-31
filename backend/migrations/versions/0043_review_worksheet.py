"""登记 103 · 冻结人工核验范围，降级保留所有已写入的核验单（含软删）。"""
import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

TABLE = "review_worksheet"
ARCHIVE = "_atp_0043_review_worksheet_archive"


def upgrade():
    if sa.inspect(op.get_bind()).has_table(ARCHIVE):
        # SQLite 表改名保留自建索引、原始主键和归档前的软删除状态。
        op.rename_table(ARCHIVE, TABLE)
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("build", sa.String(120), nullable=False),
        sa.Column("environment", sa.String(120), nullable=False),
        sa.Column("owner", sa.String(80), nullable=False),
        sa.Column("preparation", sa.Text(), nullable=False),
        sa.Column("cleanup", sa.Text(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    )
    for column in ("project_id", "deleted_at"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM review_worksheet LIMIT 1")).first():
        op.rename_table(TABLE, ARCHIVE)
    else:
        op.drop_table(TABLE)
