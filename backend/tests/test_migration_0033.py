"""迁移 0033（e2e_scenario.schema_version）可回退验证（docs/plans/49 阶段 1a）。"""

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


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "migrate_0033.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0033_upgrade_adds_schema_version_with_default(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    assert "schema_version" in _columns(temp_db, "e2e_scenario")


def test_migration_0033_downgrade_removes_schema_version(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "0032")
    assert "schema_version" not in _columns(temp_db, "e2e_scenario")
