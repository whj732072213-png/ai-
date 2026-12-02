"""normalize test_point review_status: generated -> draft

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-01

测试点状态收敛：接口链历史生成的 generated 与功能链 draft 语义相同（均为“已生成待审核”），
统一为 draft，列表不再出现“AI 生成”与“草稿”两种同义标签。本迁移只做数据归一化，不改表结构。
downgrade 不还原（语义合并不可逆，数据不丢失）。
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE test_point SET review_status = 'draft' WHERE review_status = 'generated'")


def downgrade() -> None:
    # 语义合并不可逆：draft 无法可靠区分“原本就是 draft”与“由 generated 归一而来”，
    # 为避免误改功能链数据，此处不做反向更新；数据本身完整保留。
    pass
