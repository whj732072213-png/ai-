"""迁移 0024（stale_reason/stale_at + test_case.meta + execution.skipped_conflict）可回退与回填验证。"""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings
from app.core.db import _alembic_config

_TABLES_WITH_REASON = ("requirement", "test_point", "test_case", "business_rule")


def _columns(db_path, table):
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return {col["name"] for col in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def _indexes(db_path, table):
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return {idx["name"] for idx in inspect(engine).get_indexes(table)}
    finally:
        engine.dispose()


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "migrate_0024.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0024_upgrade_adds_columns_and_index(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")

    for table in _TABLES_WITH_REASON:
        cols = _columns(temp_db, table)
        assert "stale_reason" in cols, table
        assert "stale_at" in cols, table

    assert "meta" in _columns(temp_db, "test_case")
    assert "skipped_conflict" in _columns(temp_db, "execution")
    assert "ix_requirement_stale" in _indexes(temp_db, "requirement")


def test_migration_0024_downgrade_removes_columns(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "0023")

    for table in _TABLES_WITH_REASON:
        cols = _columns(temp_db, table)
        assert "stale_reason" not in cols, table
        assert "stale_at" not in cols, table

    assert "meta" not in _columns(temp_db, "test_case")
    assert "skipped_conflict" not in _columns(temp_db, "execution")
    assert "ix_requirement_stale" not in _indexes(temp_db, "requirement")


def test_migration_0024_backfills_reason_and_cleans_legacy_meta(temp_db):
    """P0 双源消解：已核实 meta.stale_reason 精确映射到列，且迁移内清理旧 meta 键。"""
    config = _alembic_config()
    command.upgrade(config, "0023")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO requirement (document_id, module_name, title, description, priority, confidence, reasoning_type, review_status, fingerprint, locked, manual_edited, stale, created_at, updated_at, meta) "
                "VALUES (1, '', '历史失效需求', '', 'P2', 0.0, 'unknown', 'draft', '', 0, 0, 1, '2026-12-07 00:00:00', '2026-12-07 00:00:00', '{\"stale_reason\": \"document_reanalysis_absent\"}')"
            )
        )
    engine.dispose()

    command.upgrade(config, "0024")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT stale_reason, stale_at, json_extract(meta, '$.stale_reason') "
                "FROM requirement WHERE title = '历史失效需求'"
            )
        ).fetchone()
    engine.dispose()

    assert row[0] == "absent_in_reanalysis"  # 已核实映射
    assert row[1] is None                     # 历史 stale_at 无可信来源 → 保持 NULL
    assert row[2] is None                     # 旧 meta.stale_reason 键已被 json_remove 清理


def test_migration_0024_leaves_unknown_reason_null(temp_db):
    """P0-1：未知历史原因不得猜测映射，保持 NULL。"""
    config = _alembic_config()
    command.upgrade(config, "0023")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO requirement (document_id, module_name, title, description, priority, confidence, reasoning_type, review_status, fingerprint, locked, manual_edited, stale, created_at, updated_at, meta) "
                "VALUES (2, '', '未知原因失效', '', 'P2', 0.0, 'unknown', 'draft', '', 0, 0, 1, '2026-12-07 00:00:00', '2026-12-07 00:00:00', '{}')"
            )
        )
    engine.dispose()

    command.upgrade(config, "0024")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT stale_reason FROM requirement WHERE title = '未知原因失效'")
        ).fetchone()
    engine.dispose()

    assert row[0] is None
