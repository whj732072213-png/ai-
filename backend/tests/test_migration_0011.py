"""迁移 0011 的可回退性验证（AGENTS.md 硬约束：必须可 downgrade、数据不丢）。

用临时 SQLite 文件跑完整迁移链：upgrade head → downgrade 0010 → upgrade head。
"""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.core.db import _alembic_config


def _columns(db_path, table):
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return {col["name"] for col in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def _tables(db_path):
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "migrate_test.db"
    url = f"sqlite:///{db_path}"
    monkeypatch.setattr(settings, "database_url", url)
    yield db_path
    # 让后续用例回到真实配置
    monkeypatch.undo()


def test_migration_0011_upgrade_downgrade_roundtrip(temp_db):
    config = _alembic_config()

    # 升级到 head：应包含 0011 新增的列与表
    command.upgrade(config, "head")
    business_rule_cols = _columns(temp_db, "business_rule")
    assert {"stale", "superseded_by", "analysis_revision"} <= business_rule_cols
    clarification_cols = _columns(temp_db, "clarification")
    assert "kind" in clarification_cols
    assert "requirement_embedding" in _tables(temp_db)

    # 回退到 0010：新增的列与表应被移除
    command.downgrade(config, "0010")
    business_rule_cols = _columns(temp_db, "business_rule")
    assert not ({"stale", "superseded_by", "analysis_revision"} & business_rule_cols)
    clarification_cols = _columns(temp_db, "clarification")
    assert "kind" not in clarification_cols
    assert "requirement_embedding" not in _tables(temp_db)

    # 再次升级：可重复执行
    command.upgrade(config, "head")
    business_rule_cols = _columns(temp_db, "business_rule")
    assert {"stale", "superseded_by", "analysis_revision"} <= business_rule_cols
    assert "requirement_embedding" in _tables(temp_db)


def test_migration_0011_preserves_existing_rows(temp_db):
    """回退再升级后，0010 时代写入的业务数据不得丢失。"""
    from sqlalchemy import text

    config = _alembic_config()
    command.upgrade(config, "0010")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO requirement (id, document_id, project_id, title, description, "
                "module_name, priority, confidence, reasoning_type, review_status, fingerprint, "
                "locked, manual_edited, stale, created_at, updated_at) "
                "VALUES (1, 1, 1, '保留的需求', '描述', '', 'P2', 0.5, 'explicit', 'draft', "
                "'fp-keep', 0, 0, 0, datetime('now'), datetime('now'))"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")
    command.downgrade(config, "0010")
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT title FROM requirement WHERE id = 1")).fetchall()
    engine.dispose()
    assert rows and rows[0][0] == "保留的需求"
