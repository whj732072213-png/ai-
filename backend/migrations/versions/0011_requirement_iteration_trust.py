"""requirement iteration trust & embedding dedup

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('business_rule', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stale', sa.Boolean(), nullable=True, server_default=sa.text('0')))
        batch_op.add_column(sa.Column('superseded_by', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('analysis_revision', sa.Integer(), nullable=True, server_default=sa.text('0')))
    with op.batch_alter_table('clarification', schema=None) as batch_op:
        batch_op.add_column(sa.Column('kind', sa.String(length=32), nullable=True, server_default=sa.text("'general'")))
    op.create_table(
        'requirement_embedding',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('requirement_id', sa.Integer(), sa.ForeignKey('requirement.id'), nullable=False, index=True),
        sa.Column('model', sa.String(length=128), nullable=False),
        sa.Column('text_hash', sa.String(length=64), nullable=False, index=True),
        sa.Column('vector', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('requirement_embedding')
    with op.batch_alter_table('clarification', schema=None) as batch_op:
        batch_op.drop_column('kind')
    with op.batch_alter_table('business_rule', schema=None) as batch_op:
        batch_op.drop_column('analysis_revision')
        batch_op.drop_column('superseded_by')
        batch_op.drop_column('stale')
