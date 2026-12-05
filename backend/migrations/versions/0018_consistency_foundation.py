"""v1.2 阶段 2a：Fact / IssueCandidate 表 + requirement_embedding 元数据列

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-05

docs/plans/20 §5.2/§5.3/§6.2、docs/plans/21 §9 T2-0/T2-1/T2-2：
- fact：需求可比较业务事实（确定性规则优先抽取），字段按 §5.2.2 裁剪；
- issue_candidate：候选关系（A<B 规范排序 + 唯一约束防双向重复），judge_result 承接精审结论；
- requirement_embedding 加 dimension/embedding_version（§5.3B 元数据要求），存量 NULL 兼容。
downgrade 删表删列，无数据改写。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fact",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("document.id"), nullable=False),
        sa.Column("requirement_id", sa.Integer(), sa.ForeignKey("requirement.id"), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=True),
        sa.Column("business_entity", sa.String(128), nullable=True),
        sa.Column("business_module", sa.String(128), nullable=True),
        sa.Column("field_name", sa.String(128), nullable=True),
        sa.Column("operator", sa.String(32), nullable=True),
        sa.Column("value", sa.String(64), nullable=True),
        sa.Column("unit", sa.String(32), nullable=True),
        sa.Column("scope", sa.String(255), nullable=True),
        sa.Column("condition", sa.String(255), nullable=True),
        sa.Column("time_window", sa.String(32), nullable=True),
        sa.Column("rule_type", sa.String(32), nullable=True),
        sa.Column("source_evidence_id", sa.Integer(), nullable=True),
        sa.Column("extraction_method", sa.String(32), nullable=False, server_default="rule"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("extraction_version", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_fact_document_id", "fact", ["document_id"])
    op.create_index("ix_fact_requirement_id", "fact", ["requirement_id"])
    op.create_index("ix_fact_fingerprint", "fact", ["fingerprint"])
    op.create_index("ix_fact_field_unit", "fact", ["document_id", "field_name", "unit"])

    op.create_table(
        "issue_candidate",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("document.id"), nullable=False),
        sa.Column("requirement_a_id", sa.Integer(), sa.ForeignKey("requirement.id"), nullable=False),
        sa.Column("requirement_b_id", sa.Integer(), sa.ForeignKey("requirement.id"), nullable=False),
        sa.Column("candidate_type", sa.String(32), nullable=False),
        sa.Column("candidate_fingerprint", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("judge_result", sa.JSON(), nullable=True),
        sa.Column("model_version", sa.String(128), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint(
            "document_id",
            "requirement_a_id",
            "requirement_b_id",
            "candidate_type",
            name="uq_issue_candidate_pair_type",
        ),
    )
    op.create_index("ix_issue_candidate_document_id", "issue_candidate", ["document_id"])
    op.create_index("ix_issue_candidate_status", "issue_candidate", ["status"])

    with op.batch_alter_table("requirement_embedding") as batch_op:
        batch_op.add_column(sa.Column("dimension", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("embedding_version", sa.String(32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("requirement_embedding") as batch_op:
        batch_op.drop_column("embedding_version")
        batch_op.drop_column("dimension")
    op.drop_index("ix_issue_candidate_status", table_name="issue_candidate")
    op.drop_index("ix_issue_candidate_document_id", table_name="issue_candidate")
    op.drop_table("issue_candidate")
    op.drop_index("ix_fact_field_unit", table_name="fact")
    op.drop_index("ix_fact_fingerprint", table_name="fact")
    op.drop_index("ix_fact_requirement_id", table_name="fact")
    op.drop_index("ix_fact_document_id", table_name="fact")
    op.drop_table("fact")
