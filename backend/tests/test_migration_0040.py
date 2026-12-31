"""0040 e2e_locator_check 迁移：up/down/up。"""
import pytest
from alembic import command
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.core.db import _alembic_config


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    path = tmp_path / "migrate_0040.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{path}")
    yield path
    monkeypatch.undo()


def test_migration_0040_round_trip(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{temp_db}")
    assert "e2e_locator_check" in inspect(engine).get_table_names()
    command.downgrade(config, "0039")
    assert "e2e_locator_check" not in inspect(engine).get_table_names()
    command.upgrade(config, "head")
    assert "e2e_locator_check" in inspect(engine).get_table_names()
