"""requirement analysis checkpoint & job heartbeat

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0013'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('ai_job', schema=None) as batch_op:
        batch_op.add_column(sa.Column('updated_at', sa.DateTime(), nullable=True))
    op.create_table(
        'analysis_chunk_checkpoint',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('job_id', sa.Integer(), nullable=False, index=True),
        sa.Column('document_id', sa.Integer(), nullable=False, index=True),
        sa.Column('document_version_id', sa.Integer(), nullable=True),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('section', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column('result', sa.JSON(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('job_id', 'chunk_index', name='uq_analysis_chunk_job_chunk'),
    )


def downgrade() -> None:
    op.drop_table('analysis_chunk_checkpoint')
    with op.batch_alter_table('ai_job', schema=None) as batch_op:
        batch_op.drop_column('updated_at')
