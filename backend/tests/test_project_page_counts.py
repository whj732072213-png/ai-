"""自动化大项目走查。检查内容、查询上界、引用保真和切换范围，避免依赖机器耗时。"""
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import event

from app.core import project_assets
from app.models import E2EScenario, E2ESuite, Project
from tests.test_project_module_integrity import platform  # noqa: F401


@contextmanager
def reads(sessions):
    engine = sessions.kw["bind"]
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_project_options_have_bounded_reads_and_exact_counts(platform, monkeypatch):
    client, sessions = platform
    with sessions() as db:
        db.add_all(Project(id=i, name=f"项目{i}") for i in range(3, 104))
        db.add(Project(id=105, name="已归档项目", status="archived"))
        db.add_all([
            E2EScenario(project_id=1, name="旧", code="a", deleted_at=datetime.now()),
            E2EScenario(project_id=1, name="在用", code="b"),
            E2EScenario(project_id=None, name="未归属", code="b"),
            E2ESuite(project_id=2, name="乙链"),
        ])
        db.commit()
    monkeypatch.setitem(project_assets._COUNT_PROVIDERS, "custom", lambda db, pid: {"added": pid + 1})
    with reads(sessions) as sql:
        data = client.get("/api/projects?size=500").json()
    assert len(sql) <= 14
    assert len(data["items"]) == data["total"] == 103
    items = {i["id"]: i for i in data["items"]}
    assert 105 not in items
    for pid in (1, 2, 3, 103):
        assert items[pid] == client.get(f"/api/projects/{pid}").json()
        assert items[pid]["added"] == pid + 1
        assert "fixture_batches" not in items[pid] and "worksheets" not in items[pid]
    assert items[1]["e2e_scenarios"] == items[1]["e2e_runs"] == items[2]["e2e_suites"] == 1
    assert items[2]["e2e_scenarios"] == items[2]["e2e_runs"] == items[1]["e2e_suites"] == 0
    with reads(sessions) as empty_sql:
        assert client.get("/api/projects?keyword=不存在").json()["items"] == []
    assert len(empty_sql) <= 2
