"""登记 113。单批拥有活动样本，回退保留已写内容、原始编号和软删状态。"""
import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None
TABLE = "fixture_batch"
ARCHIVE = "_atp_0044_fixture_batch_archive"


def upgrade():
    if sa.inspect(op.get_bind()).has_table(ARCHIVE):
        op.rename_table(ARCHIVE, TABLE)
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("preparation_id", sa.Integer(), sa.ForeignKey("requirement.id"), nullable=False),
        sa.Column("source_token", sa.String(64), nullable=False),
        sa.Column("source_title", sa.String(160), nullable=False),
        sa.Column("request_id", sa.String(32), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("recipe", sa.String(32), nullable=False),
        sa.Column("recipe_digest", sa.String(64), nullable=False),
        sa.Column("recipe_version", sa.Integer(), nullable=False),
        sa.Column("exclusive", sa.Boolean(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("manifest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    )
    for key in ("project_id", "preparation_id", "deleted_at"):
        op.create_index(f"ix_{TABLE}_{key}", TABLE, [key])
    op.create_index("uq_fixture_request", TABLE, ["project_id", "request_id"], unique=True)
    op.create_index(
        "uq_fixture_live_source",
        TABLE,
        ["project_id", "preparation_id"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL AND status != 'cleaned'"),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM fixture_batch LIMIT 1")).first():
        op.rename_table(TABLE, ARCHIVE)
    else:
        op.drop_table(TABLE)
