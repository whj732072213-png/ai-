"""test case quality tracing

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('test_case', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rule_refs', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('scenario_type', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('quality_issues', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('reasoning_type', sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('test_case', schema=None) as batch_op:
        batch_op.drop_column('reasoning_type')
        batch_op.drop_column('quality_issues')
        batch_op.drop_column('scenario_type')
        batch_op.drop_column('rule_refs')
