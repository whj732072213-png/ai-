"""0039 来源链迁移：升级、降级归档、再次升级恢复。"""

import json

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings
from app.core.db import Base, _alembic_config
from app.models import ReviewWorksheet


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "migrate_0039.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    yield db_path
    monkeypatch.undo()


def test_migration_0039_round_trip_preserves_source_columns(temp_db):
    config = _alembic_config()
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{temp_db}")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO e2e_scenario (name, code, source, source_type, source_test_case_id, source_test_point_id, source_case_version, source_case_hash, source_meta) VALUES ('x', 'x-1', 'ai', 'testcase_ai', 7, 8, 3, 'abc', '{\"meta_version\": 2}')"))
        conn.execute(text("INSERT INTO e2e_scenario (name, code, source) VALUES ('y', 'y-1', 'manual')"))
    command.downgrade(config, "0038")
    tables = inspect(engine).get_table_names()
    assert "_atp_0039_e2e_scenario_source_archive" in tables
    assert len([name for name in tables if name != "alembic_version"]) == 43
    with engine.connect() as conn:
        archived = conn.execute(text("SELECT scenario_id, source_type, source_meta FROM _atp_0039_e2e_scenario_source_archive")).all()
        assert len(archived) == 1
        assert archived[0][1] == "testcase_ai"
        assert json.loads(archived[0][2]) == {"meta_version": 2}
        existing_indexes = {row[1] for row in conn.execute(text("PRAGMA index_list('e2e_scenario')"))}
        assert "ix_e2e_scenario_project_id" in existing_indexes
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO e2e_scenario (name, code, source) VALUES ('z', 'z-1', 'manual')"))
    command.upgrade(config, "head")
    tables = inspect(engine).get_table_names()
    assert "_atp_0039_e2e_scenario_source_archive" not in tables
    # head 已包含 0043 新表。逐表核对，防止缺表与多余表相互抵消。
    assert ReviewWorksheet.__tablename__ in tables
    assert set(tables) - {"alembic_version"} == set(Base.metadata.tables)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT source_type, source_test_case_id, source_test_point_id, source_case_version, source_case_hash, source_meta FROM e2e_scenario WHERE code='x-1'")).one()
        assert tuple(row[:5]) == ("testcase_ai", 7, 8, 3, "abc")
        assert json.loads(row[5]) == {"meta_version": 2}
        assert conn.execute(text("SELECT COUNT(*) FROM e2e_scenario WHERE code='y-1'")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM e2e_scenario WHERE code='z-1'")).scalar() == 1
        indexes = {row[1] for row in conn.execute(text("PRAGMA index_list('e2e_scenario')"))}
        assert "uq_e2e_scenario_source_case_active" in indexes
        assert "ix_e2e_scenario_source_test_point" in indexes
