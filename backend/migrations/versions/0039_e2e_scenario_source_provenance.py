"""E2E 场景来源链与可逆迁移（方案 57 v2）。

新增来源字段用于把功能用例转换成可审核的浏览器场景草稿。downgrade 不丢失
新增字段：先写入迁移内部归档表；再次 upgrade 时恢复并删除归档表。
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

ARCHIVE = "_atp_0039_e2e_scenario_source_archive"
NEW_COLUMN_NAMES = (
    "source_type",
    "source_test_case_id",
    "source_test_point_id",
    "source_case_version",
    "source_case_hash",
    "source_meta",
)


def _new_columns() -> list[sa.Column]:
    return [
        sa.Column("source_type", sa.String(32), nullable=True),
        sa.Column("source_test_case_id", sa.Integer(), nullable=True),
        sa.Column("source_test_point_id", sa.Integer(), nullable=True),
        sa.Column("source_case_version", sa.Integer(), nullable=True),
        sa.Column("source_case_hash", sa.String(64), nullable=True),
        sa.Column("source_meta", sa.JSON(), nullable=True),
    ]


def _archive_table() -> None:
    op.create_table(
        ARCHIVE,
        sa.Column("scenario_id", sa.Integer(), primary_key=True),
        sa.Column("source_type", sa.String(32), nullable=True),
        sa.Column("source_test_case_id", sa.Integer(), nullable=True),
        sa.Column("source_test_point_id", sa.Integer(), nullable=True),
        sa.Column("source_case_version", sa.Integer(), nullable=True),
        sa.Column("source_case_hash", sa.String(64), nullable=True),
        sa.Column("source_meta", sa.JSON(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=False),
        sa.Column("archive_version", sa.Integer(), nullable=False, server_default="1"),
    )


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def _columns() -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_columns("e2e_scenario")}


def upgrade() -> None:
    existing = _columns()
    missing = [column for column in _new_columns() if column.name not in existing]
    if missing:
        with op.batch_alter_table("e2e_scenario") as batch:
            for column in missing:
                batch.add_column(column)

    bind = op.get_bind()
    indexes = {item["name"] for item in sa.inspect(bind).get_indexes("e2e_scenario")}
    if "uq_e2e_scenario_source_case_active" not in indexes:
        op.create_index(
            "uq_e2e_scenario_source_case_active",
            "e2e_scenario",
            ["source_test_case_id"],
            unique=True,
            sqlite_where=sa.text(
                "deleted_at IS NULL AND source_test_case_id IS NOT NULL AND source_type = 'testcase_ai'"
            ),
        )
    if "ix_e2e_scenario_source_test_point" not in indexes:
        op.create_index("ix_e2e_scenario_source_test_point", "e2e_scenario", ["source_test_point_id"])
    if "ix_e2e_scenario_source_type" not in indexes:
        op.create_index("ix_e2e_scenario_source_type", "e2e_scenario", ["source_type"])

    if not _has_table(ARCHIVE):
        return

    archive_columns = {item["name"] for item in sa.inspect(bind).get_columns(ARCHIVE)}
    required = {"scenario_id", *NEW_COLUMN_NAMES, "archived_at", "archive_version"}
    if not required.issubset(archive_columns):
        raise RuntimeError(f"{ARCHIVE} 结构不完整，拒绝静默恢复")
    orphan = bind.execute(
        sa.text(
            f"SELECT a.scenario_id FROM {ARCHIVE} a "
            "LEFT JOIN e2e_scenario s ON s.id = a.scenario_id "
            "WHERE s.id IS NULL LIMIT 1"
        )
    ).first()
    if orphan:
        raise RuntimeError(f"{ARCHIVE} 存在孤儿场景 {orphan[0]}，拒绝继续升级")

    for name in ("source_type", "source_test_case_id", "source_test_point_id", "source_case_version", "source_case_hash", "source_meta"):
        conflict = bind.execute(
            sa.text(
                f"SELECT a.scenario_id FROM {ARCHIVE} a "
                f"JOIN e2e_scenario s ON s.id = a.scenario_id "
                f"WHERE s.{name} IS NOT NULL AND a.{name} IS NOT NULL AND s.{name} != a.{name} LIMIT 1"
            )
        ).first()
        if conflict:
            raise RuntimeError(f"{ARCHIVE} 与 e2e_scenario.{name} 冲突，拒绝覆盖")

    bind.execute(
        sa.text(
            f"UPDATE e2e_scenario SET "
            "source_type = COALESCE(source_type, (SELECT source_type FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id)), "
            "source_test_case_id = COALESCE(source_test_case_id, (SELECT source_test_case_id FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id)), "
            "source_test_point_id = COALESCE(source_test_point_id, (SELECT source_test_point_id FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id)), "
            "source_case_version = COALESCE(source_case_version, (SELECT source_case_version FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id)), "
            "source_case_hash = COALESCE(source_case_hash, (SELECT source_case_hash FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id)), "
            "source_meta = COALESCE(source_meta, (SELECT source_meta FROM " + ARCHIVE + " a WHERE a.scenario_id = e2e_scenario.id))"
        )
    )
    op.drop_table(ARCHIVE)


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(ARCHIVE):
        op.drop_table(ARCHIVE)
    _archive_table()
    bind.execute(
        sa.text(
            f"INSERT INTO {ARCHIVE} "
            "(scenario_id, source_type, source_test_case_id, source_test_point_id, source_case_version, source_case_hash, source_meta, archived_at, archive_version) "
            "SELECT id, source_type, source_test_case_id, source_test_point_id, source_case_version, source_case_hash, source_meta, CURRENT_TIMESTAMP, 1 "
            "FROM e2e_scenario WHERE source_type IS NOT NULL OR source_test_case_id IS NOT NULL "
            "OR source_test_point_id IS NOT NULL OR source_case_version IS NOT NULL "
            "OR source_case_hash IS NOT NULL OR source_meta IS NOT NULL"
        )
    )
    for index_name in ("uq_e2e_scenario_source_case_active", "ix_e2e_scenario_source_test_point", "ix_e2e_scenario_source_type"):
        try:
            op.drop_index(index_name, table_name="e2e_scenario")
        except Exception:
            pass
    with op.batch_alter_table("e2e_scenario") as batch:
        for name in ("source_meta", "source_case_hash", "source_case_version", "source_test_point_id", "source_test_case_id", "source_type"):
            batch.drop_column(name)
