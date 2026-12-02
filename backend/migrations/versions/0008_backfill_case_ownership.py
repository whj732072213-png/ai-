"""backfill case ownership

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE test_case SET project_id = ("
            " SELECT project_id FROM test_point WHERE id = test_case.test_point_id"
            ") WHERE project_id IS NULL AND test_point_id IS NOT NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE test_case SET requirement_id = ("
            " SELECT requirement_id FROM test_point WHERE id = test_case.test_point_id"
            ") WHERE requirement_id IS NULL AND test_point_id IS NOT NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE test_case SET module_name = ("
            " SELECT module_name FROM test_point WHERE id = test_case.test_point_id"
            ") WHERE (module_name IS NULL OR module_name = '') AND test_point_id IS NOT NULL"
        )
    )


def downgrade() -> None:
    pass
