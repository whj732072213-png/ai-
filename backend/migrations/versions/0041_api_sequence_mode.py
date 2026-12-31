"""接口原生顺序模式；历史执行保持独立模式。"""
import sqlalchemy as sa
from alembic import op

revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('execution') as batch:
        batch.add_column(sa.Column('execution_mode', sa.String(16), nullable=False, server_default='independent'))


def downgrade():
    with op.batch_alter_table('execution') as batch:
        batch.drop_column('execution_mode')
