"""test point rule refs

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('test_point', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rule_refs', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('test_point', schema=None) as batch_op:
        batch_op.drop_column('rule_refs')
