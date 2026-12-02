"""ai evaluation center

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'evaluation_dataset',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id'), nullable=True, index=True),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('target_type', sa.String(length=32), nullable=True, server_default=sa.text("'functional_testcase'")),
        sa.Column('version', sa.Integer(), nullable=True, server_default=sa.text('1')),
        sa.Column('status', sa.String(length=32), nullable=True, server_default=sa.text("'active'")),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )
    op.create_table(
        'evaluation_dataset_sample',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('dataset_id', sa.Integer(), sa.ForeignKey('evaluation_dataset.id'), nullable=False, index=True),
        sa.Column('sample_key', sa.String(length=255), nullable=False),
        sa.Column('requirement_id', sa.Integer(), nullable=True),
        sa.Column('test_point_id', sa.Integer(), nullable=True),
        sa.Column('reference_case_snapshot', sa.JSON(), nullable=True),
        sa.Column('scenario_tags', sa.JSON(), nullable=True),
        sa.Column('source_type', sa.String(length=32), nullable=True, server_default=sa.text("'manual'")),
        sa.Column('is_verified', sa.Boolean(), nullable=True, server_default=sa.text('0')),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
    )
    op.create_table(
        'evaluation_run',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id'), nullable=True, index=True),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('target_type', sa.String(length=32), nullable=True, server_default=sa.text("'functional_testcase'")),
        sa.Column('source_type', sa.String(length=32), nullable=True),
        sa.Column('source_ref', sa.String(length=255), nullable=True),
        sa.Column('dataset_id', sa.Integer(), nullable=True),
        sa.Column('dataset_version', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=32), nullable=True, server_default=sa.text("'pending'"), index=True),
        sa.Column('config_snapshot', sa.JSON(), nullable=True),
        sa.Column('target_snapshot', sa.JSON(), nullable=True),
        sa.Column('total_samples', sa.Integer(), nullable=True, server_default=sa.text('0')),
        sa.Column('completed_samples', sa.Integer(), nullable=True, server_default=sa.text('0')),
        sa.Column('failed_samples', sa.Integer(), nullable=True, server_default=sa.text('0')),
        sa.Column('skipped_samples', sa.Integer(), nullable=True, server_default=sa.text('0')),
        sa.Column('metric_summary', sa.JSON(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
    )
    op.create_table(
        'evaluation_sample_result',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('evaluation_run.id'), nullable=False, index=True),
        sa.Column('target_ref', sa.String(length=255), nullable=True),
        sa.Column('target_snapshot', sa.JSON(), nullable=True),
        sa.Column('rule_results', sa.JSON(), nullable=True),
        sa.Column('reference_results', sa.JSON(), nullable=True),
        sa.Column('judge_results', sa.JSON(), nullable=True),
        sa.Column('overall_status', sa.String(length=32), nullable=True, server_default=sa.text("'passed'")),
        sa.Column('issue_codes', sa.JSON(), nullable=True),
        sa.Column('human_review_status', sa.String(length=32), nullable=True),
        sa.Column('human_review_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('evaluation_sample_result')
    op.drop_table('evaluation_run')
    op.drop_table('evaluation_dataset_sample')
    op.drop_table('evaluation_dataset')
