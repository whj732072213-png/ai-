"""迁移 0035（e2e_run.execution_mode / e2e_scenario.suggested_mode）可回退验证（49 号 1b T2.3）。"""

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
    db_path = tmp_path / "migrate_0035.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0035_upgrade_adds_mode_columns(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    assert "execution_mode" in _columns(temp_db, "e2e_run")
    assert "suggested_mode" in _columns(temp_db, "e2e_scenario")


def test_migration_0035_downgrade_removes_mode_columns(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "0034")
    assert "execution_mode" not in _columns(temp_db, "e2e_run")
    assert "suggested_mode" not in _columns(temp_db, "e2e_scenario")
