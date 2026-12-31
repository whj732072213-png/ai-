"""迁移 0034（e2e_step_result.round）可回退验证（docs/plans/49 阶段 1b T2.2）。"""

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
    db_path = tmp_path / "migrate_0034.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0034_upgrade_adds_round_with_default(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    assert "round" in _columns(temp_db, "e2e_step_result")


def test_migration_0034_downgrade_removes_round(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "0033")
    assert "round" not in _columns(temp_db, "e2e_step_result")
