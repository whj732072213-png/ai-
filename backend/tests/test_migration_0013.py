"""迁移 0013 的可回退性验证（AGENTS.md 硬约束：必须可 downgrade、数据不丢）。"""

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
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0013_upgrade_downgrade_roundtrip(temp_db):
    config = _alembic_config()

    command.upgrade(config, "head")
    assert "updated_at" in _columns(temp_db, "ai_job")
    assert "analysis_chunk_checkpoint" in _tables(temp_db)

    command.downgrade(config, "0012")
    assert "updated_at" not in _columns(temp_db, "ai_job")
    assert "analysis_chunk_checkpoint" not in _tables(temp_db)

    command.upgrade(config, "head")
    assert "updated_at" in _columns(temp_db, "ai_job")
    assert "analysis_chunk_checkpoint" in _tables(temp_db)
