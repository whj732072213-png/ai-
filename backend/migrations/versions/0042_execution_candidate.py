"""Optional attribution for explicitly confirmed candidate executions only."""
import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("execution") as batch:
        batch.add_column(sa.Column("candidate_binding", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    with op.batch_alter_table("execution") as batch:
        batch.drop_column("candidate_binding")
