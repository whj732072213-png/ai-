"""盘点仅用本地测试库。历史绿灯不能代替本版本放行决定。"""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.models import (Document, E2ERun, E2EScenario, Execution, Project, Requirement,
                        TestCase, TestPoint, RegressionConstraint)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gate-readiness.py"


@pytest.fixture
def dbfile(tmp_path):
    db = tmp_path / "pilot db.sqlite"
    engine = create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all([Project(id=1, name="秘密项目名称"), Project(id=2, name="乙"),
                   Project(id=3, name="归档", status="archived")])
        s.add(Document(id=1, project_id=1, name="文件", raw="私有内容", content_hash="doc"))
        s.add(Requirement(id=1, project_id=1, document_id=1, priority="P0", title="机密", review_status="approved"))
        s.add(TestPoint(id=1, project_id=1, requirement_id=1, title="测试点", review_status="approved"))
        s.add(TestCase(id=1, name="用例", project_id=1, test_point_id=1, case_type="api",
                       requirement_id=1, status="approved"))
        s.add(E2EScenario(id=1, project_id=2, requirement_id=1, name="场景", code="UI", review_status="approved"))
        s.add(Execution(id=1, project_id=1, status="completed", total=1, passed=1))
        s.add(E2ERun(id=1, project_id=2, status="passed", total_count=1, passed_count=1))
        s.add(RegressionConstraint(project_id=1, status="confirmed", last_check_status="skipped"))
        s.commit()
    engine.dispose()
    return db


def invoke(db, *options, rc=0):
    proc = subprocess.run([sys.executable, str(SCRIPT), "--db", str(db), *options],
                          text=True, capture_output=True, timeout=15)
    assert proc.returncode == rc, proc.stderr
    assert "秘密项目名称" not in proc.stdout and "机密" not in proc.stdout
    if rc == 0:
        return json.loads(proc.stdout)


def test_no_cross_project_or_release_authorization(dbfile):
    before = dbfile.read_bytes()
    report = invoke(dbfile)
    assert dbfile.read_bytes() == before
    assert report["mode"] == "inventory" and report["release_authorized"] is False
    a, b = report["projects"]
    assert a["api_runs"] == 1 and a["web_runs"] == a["approved_web"] == 0
    assert b["api_runs"] == 0 and b["web_runs"] == 1
    assert a["critical"] == a["reviewed"] == a["linked"] == 1
    assert a["unresolved_constraints"] == 1
    assert "WEB_EVIDENCE" in a["gaps"] and "RELEASE_BINDING" in a["gaps"]
    assert "CRITICAL_SCOPE" in b["gaps"] and "API_EVIDENCE" in b["gaps"]


@pytest.mark.parametrize("update", [
    "update test_point set stale=1", "update test_point set project_id=2",
    "update test_case set status='draft'", "update test_case set stale=1",
    "update test_case set deleted_at=CURRENT_TIMESTAMP", "update test_case set project_id=2",
    "update requirement set review_status='needs_review'",
])
def test_unusable_asset_breaks_critical_link(dbfile, update):
    with sqlite3.connect(dbfile) as c:
        c.execute(update)
    a, = invoke(dbfile, "--project-id", "1")["projects"]
    assert a["critical"] == 1 and a["linked"] == 0 and "CRITICAL_LINK" in a["gaps"]


def test_no_implicit_db_creation_or_unknown_scope(tmp_path, dbfile):
    missing = tmp_path / "missing.sqlite"
    invoke(missing, rc=2)
    assert not missing.exists()
    for invalid in ("0", "-1", "3", "99"):
        invoke(dbfile, "--project-id", invalid, rc=2)


def test_profile_only_changes_inventory_scope_and_never_authorizes(dbfile):
    with sqlite3.connect(dbfile) as c:
        c.execute("update regression_constraint set last_check_status='passed'")
    report = invoke(dbfile, "--project-id", "1", "--profile", "api")
    assert report["projects"][0]["gaps"] == ["RELEASE_BINDING"]
    assert report["release_authorized"] is False


def test_document_and_scenario_eligibility(dbfile):
    with sqlite3.connect(dbfile) as c:
        c.execute("update test_case set status='draft'")
        c.execute("update e2e_scenario set project_id=1")
    assert invoke(dbfile)["projects"][0]["linked"] == 1
    with sqlite3.connect(dbfile) as c:
        c.execute("update e2e_scenario set enabled=0")
    assert invoke(dbfile)["projects"][0]["linked"] == 0
    with sqlite3.connect(dbfile) as c:
        c.execute("update document set deleted_at=CURRENT_TIMESTAMP")
    assert invoke(dbfile)["projects"][0]["critical"] == 0
