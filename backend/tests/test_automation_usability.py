"""自动化大项目走查。检查内容、查询上界、引用保真和切换范围，避免依赖机器耗时。"""
from datetime import datetime

import pytest

from app.models import (BusinessRule, Document, E2EEnvironment, E2ERun, E2EScenario, E2EScenarioVersion,
                        E2ESuite, Environment, Execution, Requirement, ReviewRecord, TestCase as Case, TestPoint as Point)
from tests.test_project_module_integrity import platform  # noqa: F401
from tests.test_project_page_counts import reads


@pytest.mark.parametrize("field", ["name", "code"])
def test_scenario_required_fields_cannot_be_blank_on_create_or_edit(platform, field):
    client, sessions = platform
    path = "/api/e2e/scenarios"
    data = dict(name="订单页就绪", code="orders-ready", project_id=1, steps=[
        {"action":"navigate","url":"/demo"},
        {"action":"assert_visible","target":{"type":"text","name":"就绪","exact":True}},
    ])
    assert client.post(path,json={**data,field:" 　"}).status_code in (400,422)
    valid = client.post(path,json=data)
    assert valid.status_code == 200
    item = valid.json()
    assert item["steps"] == data["steps"]
    assert client.put(path+f"/{item['id']}",json={**data,field:""}).status_code in (400,422)
    with sessions() as db:
        assert db.query(E2EScenario).count() == 1
        assert getattr(db.get(E2EScenario,item["id"]),field) == data[field]
        assert db.query(E2EScenarioVersion).count() == 1
        assert db.query(ReviewRecord).filter_by(target_type="e2e_scenario").count() == 1

@pytest.fixture
def library(platform):
    client, sessions = platform
    with sessions() as db:
        for i in range(1, 81):
            db.add(Point(id=i, title=f"取货点{i}", project_id=1))
            db.add(Case(id=i, test_point_id=i, name=f"用例{i}", status="approved", project_id=1))
            db.add(E2EScenario(id=i, name=f"核对{i}", code=f"ck-{i}", project_id=1, module="付款" if i==2 else "",
                               source_test_case_id=i, source_test_point_id=i, review_status="approved",
                               steps=[{"action":"navigate", "url":"/do-not-download"}]))
        db.add_all([
            E2EScenario(id=81, project_id=1, code="hidden", name="已删", deleted_at=datetime.now()),
            E2EScenario(id=82, project_id=2, code="ck-2", name="核对2"),
            E2EScenario(id=83, project_id=None, code="ck-2", name="核对2"),
            E2EScenario(id=84, project_id=1, code="special", name="100%_回查", enabled=False),
            E2ESuite(id=1, project_id=1, name="回查", scenario_refs=[{"scenario_id": 1, "version": 1}]),
        ])
        db.commit()
    return client, sessions


def test_linked_scenarios_fetch_source_titles_once(library):
    client, sessions = library
    with reads(sessions) as sql:
        data = client.get("/api/e2e/scenarios?project_id=1&size=500").json()
    assert len(sql) <= 5
    assert data["total"] == 81
    row = data["items"][-1]
    assert row["source_test_case_title"] == "用例1"
    assert row["source_test_case_status"] == "approved"
    assert row["source_test_point_title"] == "取货点1"


CHOICES = "/api/e2e/scenarios/choices"


def test_choices_small_scoped_and_bounded(library):
    client, sessions = library
    with reads(sessions) as sql:
        response = client.get(CHOICES, params={"project_id": 1, "size": 10, "page": 2})
    assert response.status_code == 200
    data = response.json()
    assert len(sql) == 2 and all("e2e_scenario.steps" not in q for q in sql)
    assert data["total"] == 81 and len(data["items"]) == 10 and data["items"][0]["id"] == 71
    assert set(data["items"][0]) == {"id", "name", "project_id", "code", "module", "current_version", "review_status", "enabled"}
    for project, expected in [(1, [2]), (0, [83, 82, 2]), (-1, [83]), (2, [82])]:
        hits = client.get(CHOICES, params={"ids":"2,81,82,83,82", "project_id": project}).json()
        assert [row["id"] for row in hits["items"]] == expected
    for key, expected in [("付款", 2), ("#1", 1), ("%_", 84), ("ck-80", 80), ("  核对18 ", 18)]:
        hits = client.get(CHOICES, params={"keyword": key, "project_id": 1}).json()
        assert [row["id"] for row in hits["items"]] == [expected]
    assert client.get(CHOICES, params={"approved_only": True, "project_id": 1}).json()["total"] == 80
    for ids in ("", "x", "0", "-1", "99" * 50, "1,,2", ",".join(str(i) for i in range(1, 202))):
        assert client.get(CHOICES, params={"ids": ids}).status_code in (400, 422)


def test_suite_reference_batch_and_mismatch_message(library):
    client, sessions = library
    refs = [{"scenario_id": i} for i in range(1, 81)]
    payload = dict(name="长链", project_id=1, scenario_refs=refs, setup_refs=refs[:1])
    with reads(sessions) as sql:
        assert client.post("/api/e2e/suites", json=payload).status_code == 200
    assert len(sql) <= 5
    payload["scenario_refs"] = [{"scenario_id": i} for i in (82, 82, 81, 500)]
    response = client.post("/api/e2e/suites", json=payload)
    assert response.status_code == 400
    errors = response.json()["detail"]["errors"]
    assert len(errors) == 4 and "乙" in errors[0] and "甲" in errors[0] and "重复" in errors[1]


def test_stale_suite_edit_never_overwrites_another_tab(library):
    client, sessions = library
    path = "/api/e2e/suites/1"
    stamp = client.get(path).json()["updated_at"]
    assert client.put(path, json=dict(name="已改", expected_updated_at=stamp)).status_code == 200
    response = client.put(path, json=dict(name="旧标签", expected_updated_at=stamp, scenario_refs=[]))
    assert response.status_code == 409
    latest = client.get(path).json()
    assert latest["name"] == "已改" and latest["scenario_refs"] == [{"scenario_id":1, "version":1}]
    with sessions() as db:
        assert db.query(ReviewRecord).filter_by(target_type="e2e_suite", target_id=1).count() == 1
    assert client.put(path, json={"name":"兼容旧客户端"}).status_code == 200


@pytest.mark.parametrize("kind", ["suites", "environments"])
def test_run_choices_omit_details_and_credentials(library, kind):
    client, sessions = library
    with sessions() as db:
        for i in range(2, 250):
            key = dict(id=i, project_id=1, enabled=i != 4, name=f"对象 {i}")
            if kind == "suites":
                db.add(E2ESuite(**key, config={"config": "private"}))
            else:
                db.add(E2EEnvironment(**key, code=f"test-{i}", base_url="http://127.0.0.1:1",
                                      auth_config={"password":"private"}, isolated=True))
        db.commit()
    path = f"/api/e2e/{kind}/choices"
    with reads(sessions) as sql:
        res = client.get(path, params={"project_id":1, "size":20, "enabled_only": True})
    assert res.status_code == 200 and "private" not in res.text
    assert len(sql) == 2 and all("auth_config" not in q and "scenario_refs" not in q for q in sql)
    assert res.json()["total"] == (248 if kind == "suites" else 247)
    assert len(res.json()["items"]) == 20
    row = client.get(path, params={"project_id":1, "keyword":"#2"}).json()["items"][0]
    assert row["name"] == "对象 2"
    if kind == "environments":
        assert row["isolated"] and row["code"] == "test-2" and "browser_config" not in row
    else:
        assert "config" not in row and "scenario_refs" not in row
    assert not client.get(path, params={"project_id":2, "ids":"2"}).json()["items"]
    assert not client.get(path, params={"project_id":1, "ids":"4", "enabled_only":True}).json()["items"]
    assert client.get(path, params={"project_id":1, "ids":"4"}).json()["items"][0]["enabled"] is False


def test_run_search_names_with_missing_old_and_removed_assets(library):
    client, sessions = library
    with sessions() as db:
        db.add(E2EEnvironment(id=1, project_id=1, name="旧沙箱", code="legacy", base_url="http://127.0.0.1:1",
                              auth_config={"password":"private"}, deleted_at=datetime.now()))
        db.get(E2ESuite, 1).deleted_at = datetime.now()
        db.add_all([
            E2ERun(id=5, suite_id=1, environment_id=1, project_id=1, status="failed", error_summary="订单_1%"),
            E2ERun(id=6, project_id=2, status="failed", error_summary="订单_1%"),
            E2ERun(id=7, project_id=1, status="passed", scenario_snapshot=[{"name":"手动验证付款"}]),
            E2ERun(id=8, project_id=1, status="passed", error_summary="订单单10"),
        ])
        db.commit()
    url = "/api/e2e/runs"
    for word in ["#5", "回查", "沙箱", "订单_1%"]:
        with reads(sessions) as sql:
            response = client.get(url, params={"project_id": 1, "keyword": word})
        assert response.status_code == 200
        assert response.json()["total"] == 1 and "private" not in response.text
        assert len(sql) <= 6 and all("e2e_environment.auth_config" not in q for q in sql)
        entry = response.json()["items"][0]
        assert entry["id"] == 5 and entry["environment_name"] == "旧沙箱" and entry["suite_name"] == "回查"
    detail = client.get(url + "/5").json()
    assert detail["environment_name"] == "旧沙箱" and detail["suite_name"] == "回查"
    assert client.get(url, params={"project_id": 2, "keyword": "#5"}).json()["total"] == 0
    assert client.get(url, params={"status": "passed", "keyword":"沙箱"}).json()["total"] == 0
    single = client.get(url, params={"project_id":1,"keyword":"手动验证付款"}).json()
    assert single["total"] == 1 and single["items"][0]["scenario_name"] == "手动验证付款"


def test_single_scenario_preview_is_local_and_stale_environment_is_rejected(library):
    client, sessions = library
    with sessions() as db:
        db.add(E2EEnvironment(id=1, project_id=1, name="审核沙箱", code="qa", base_url="http://127.0.0.1:1",
                              isolated=True, auth_config={"password":"private"}))
        db.add(E2EEnvironment(id=2, project_id=2, name="其他", code="qa", base_url="http://127.0.0.1:1"))
        db.get(E2EScenario, 1).steps = [{"action": "navigate", "url":"/orders"},
                                       {"action":"assert_text", "target":{"type":"css","name":"#status"}, "expected":"就绪"}]
        db.commit()
    pattern = "/api/e2e/scenarios/{}/preflight?environment_id={}"
    response = client.get(pattern.format(1, 1))
    assert response.status_code == 200 and "private" not in response.text and "#status" not in response.text
    plan = response.json()
    assert plan["can_run"] and plan["scenario_id"] == 1 and len(plan["items"]) == 1
    assert plan["items"][0]["version"] == 1 and plan["items"][0]["phase"] == "main"
    assert not client.get(pattern.format(1, 2)).json()["can_run"]
    assert not client.get(pattern.format(84, 1)).json()["can_run"]
    assert client.get(pattern.format(81, 1)).status_code == 404
    with sessions() as db:
        db.get(E2EEnvironment, 1).base_url = "http://127.0.0.1:2"
        db.commit()
    changed = client.post("/api/e2e/runs", json=dict(scenario_ids=[1], environment_id=1,
                                                      preflight_key=plan["preflight_key"]))
    assert changed.status_code == 409
    with sessions() as db:
        assert db.query(E2ERun).count() == 1


@pytest.mark.parametrize("change", ["version", "steps"])
def test_trial_rejects_changed_scenario_without_creating_or_starting_run(library, monkeypatch, change):
    from app.e2e import service

    client, sessions = library
    launched = []
    monkeypatch.setattr(service, "_start_worker", launched.append)
    with sessions() as db:
        db.add(E2EEnvironment(id=1, project_id=1, name="沙箱", code="qa", base_url="http://127.0.0.1:1",
                              isolated=True))
        db.commit()
    path = "/api/e2e/scenarios/1/preflight?environment_id=1"
    initial = client.get(path).json()
    assert initial["can_run"] and initial["preflight_key"]
    with sessions() as db:
        scene = db.get(E2EScenario, 1)
        if change == "version":
            scene.current_version += 1
        else:
            scene.steps = [{"action":"navigate","url":"/different"}]
        db.commit()
    attempted = client.post("/api/e2e/runs", json={
        "scenario_ids":[1], "environment_id":1, "preflight_key":initial["preflight_key"],
    })
    assert attempted.status_code == 409 and "重新检查" in attempted.json()["detail"]
    assert launched == []
    with sessions() as db:
        assert db.query(E2ERun).count() == 1
    current = client.get(path).json()
    assert current["preflight_key"] != initial["preflight_key"]
    assert current["items"][0]["version"] == (2 if change == "version" else 1)
    accepted = client.post("/api/e2e/runs", json={
        "scenario_ids":[1], "environment_id":1, "preflight_key":current["preflight_key"],
    })
    assert accepted.status_code == 200 and launched == [accepted.json()["run_id"]]
    with sessions() as db:
        snapshot = db.get(E2ERun, launched[0]).scenario_snapshot
        assert len(snapshot) == 1 and snapshot[0]["version"] == current["items"][0]["version"]
        assert snapshot[0]["steps"] == db.get(E2EScenario, 1).steps


def test_scoped_requirement_choices_do_not_read_full_content(platform):
    client, sessions = platform
    with sessions() as db:
        db.add(Document(id=1, project_id=1, name="退款说明", fmt="text", raw="不回传原文",
                        doc_type="prd", content_hash="a"*64))
        db.flush()
        for rid, pid in [(1,1), (2,1), (3,1), (4,2), (5,1)]:
            db.add(Requirement(id=rid, project_id=pid, document_id=1, title=f"退款要求 {rid}", module_name="销售",
                               fingerprint=f"r-{rid}", description="不得读取正文", stale=rid == 2,
                               deleted_at=datetime.now() if rid == 3 else None))
        db.commit()
    path = "/api/e2e/requirements/choices"
    with reads(sessions) as sql:
        res = client.get(path, params={"project_id":1, "keyword":"退款"})
    assert res.status_code == 200
    data = res.json()
    assert len(sql) <= 3 and all("requirement.description" not in q for q in sql)
    assert [row["id"] for row in data["items"]] == [5, 1]
    assert set(data["items"][0]) == {"id", "title", "module_name", "project_id"}
    assert client.get(path,params={"project_id":1,"keyword":"销售","page":2,"size":1}).json()["items"][0]["id"] == 1
    assert client.get(path,params={"project_id":1,"ids":"2,3,4"}).json()["total"] == 0
    assert client.get(path,params={"project_id":1,"keyword":"#1"}).json()["total"] == 1
    for pid in (0, -1, 999):
        assert client.get(path,params={"project_id":pid}).status_code in (400, 422)
    assert client.get(path).status_code in (400, 422)


@pytest.mark.parametrize("kind", ["environments", "scenarios", "suites"])
def test_web_asset_lists_support_scoped_id_lookup_and_literal_wildcards(library, kind):
    client, sessions = library
    with sessions() as db:
        db.add(E2EEnvironment(id=1, project_id=1, name="测试", code="qa", base_url="http://127.0.0.1:1"))
        db.commit()
    path = f"/api/e2e/{kind}"
    data = client.get(path, params={"project_id":1, "keyword":"#1"}).json()
    assert data["total"] == 1 and data["items"][0]["id"] == 1
    assert client.get(path, params={"project_id":2,"keyword":"#1"}).json()["total"] == 0
    assert client.get(path, params={"project_id":1,"keyword":"%"}).json()["total"] == (1 if kind=="scenarios" else 0)


def test_stale_environment_edit_cannot_redirect_later_runs(platform):
    client, sessions = platform
    with sessions() as db:
        db.add(E2EEnvironment(id=1, name="沙箱", project_id=1, code="qa", base_url="http://127.0.0.1:1",
                              browser_config={"locale":"zh-CN"}, auth_config={"password_encrypted":"private"}))
        db.commit()
    path = "/api/e2e/environments/1"
    old = client.get(path).json()
    body = dict(name="当前环境", code="qa", base_url="http://127.0.0.1:2", expected_updated_at=old["updated_at"],
                reset_target_settings=True)
    assert client.put(path,json=body).status_code == 200
    body.update(name="旧窗口", base_url="http://127.0.0.1:3", isolated=True)
    assert client.put(path,json=body).status_code == 409
    latest = client.get(path).json()
    assert latest["name"] == "当前环境" and latest["base_url"].endswith(":2")
    assert not latest["isolated"] and not latest["has_password"] and latest["browser_config"]["locale"] == "zh-CN"
    assert "private" not in str(latest)


DRAFT_IMPORT = "/api/e2e/ai/import-draft"


@pytest.fixture
def preview(platform, monkeypatch):
    from app.e2e import ai
    from tests.test_e2e_ai_draft import VALID_DRAFT, _chain_llm

    client, sessions = platform
    with sessions() as db:
        db.add(Document(id=1, project_id=1, name="员工说明", fmt="text", raw="原文", content_hash="b"*64))
        db.flush()
        for rid in (1, 2):
            db.add(Requirement(id=rid, document_id=1, project_id=1, title=f"员工需求 {rid}",
                               module_name="人员", fingerprint=f"emp-{rid}"))
        db.add(E2EEnvironment(id=1, project_id=1, name="本地", code="local", base_url="http://127.0.0.1:1",
                              auth_config={"mode":"form", "password_encrypted":"never-include-this"}))
        db.add(E2EEnvironment(id=2, project_id=1, name="同项目", code="other", base_url="http://127.0.0.1:2"))
        db.flush()
        db.add(BusinessRule(id=1, project_id=1, requirement_id=1, name="工号唯一"))
        db.commit()

    def generate(kind="scenario", env=None):
        chain = kind == "chain"
        value = _chain_llm() if chain else VALID_DRAFT.model_copy(deep=True)
        monkeypatch.setattr(ai, "call_structured", lambda *args, **kwargs: (value, False))
        path = "generate-chain-draft" if chain else "generate-draft"
        payload = {"requirement_id": 1}
        if chain:
            payload["environment_id"] = env
        res = client.post(f"/api/e2e/ai/{path}", json=payload)
        assert res.status_code == 200 and "never-include-this" not in res.text
        draft = res.json()
        assert not draft["degraded"] and draft.get("preview_key")
        return dict(project_id=1, kind=kind, draft=draft, **payload)

    return client, sessions, generate


def _draft_counts(sessions):
    with sessions() as db:
        return [db.query(m).count() for m in (E2EScenario, E2EScenarioVersion, E2ESuite, ReviewRecord, E2ERun)]


@pytest.mark.parametrize("kind", ["scenario", "chain"])
def test_import_honors_reviewed_source_and_preserves_audit_without_running(preview, kind):
    client, sessions, generate = preview
    body = generate(kind, 1)
    assert _draft_counts(sessions) == [0, 0, 0, 0, 1]
    for mismatch in [dict(requirement_id=2), dict(project_id=2), dict(environment_id=2)]:
        res = client.post(DRAFT_IMPORT, json={**body, **mismatch})
        assert res.status_code == 409 and "重新生成" in res.text
    assert _draft_counts(sessions) == [0, 0, 0, 0, 1]
    res = client.post(DRAFT_IMPORT, json=body)
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["project_id"] == saved["requirement_id"] == 1
    n = 3 if kind == "chain" else 1
    assert _draft_counts(sessions) == [n, n, n//3, n+n//3, 1]
    with sessions() as db:
        rows = db.query(E2EScenario).order_by(E2EScenario.id).all()
        assert [r.id for r in rows] == saved["scenario_ids"]
        assert all(r.project_id == r.requirement_id == 1 and r.source == "ai" and r.review_status == "draft"
                   and r.current_version == 1 for r in rows)
        if kind == "chain":
            suite = db.get(E2ESuite, saved["suite_id"])
            assert suite.project_id == 1 and suite.config["flow"]["reuse_session"] is True
            assert suite.setup_refs + suite.scenario_refs + suite.teardown_refs == [
                {"scenario_id": r.id, "version": 1} for r in rows]
        else:
            assert saved["suite_id"] is None and rows[0].steps == body["draft"]["steps"]
    # 同一预览的重复提交不会重复建档。
    assert client.post(DRAFT_IMPORT, json=body).status_code == 409
    assert _draft_counts(sessions) == [n, n, n//3, n+n//3, 1]


@pytest.mark.parametrize("changed", ["title", "stale", "deleted_at", "rule", "env", "disabled", "content", "key"])
def test_chain_import_rejects_changed_sources_or_preview(preview, changed):
    client, sessions, generate = preview
    body = generate("chain", 1)
    with sessions() as db:
        if changed == "rule":
            db.get(BusinessRule, 1).description = "规则已修改"
        elif changed == "env":
            db.get(E2EEnvironment, 1).base_url = "http://127.0.0.1:3"
        elif changed == "disabled":
            db.get(E2EEnvironment, 1).enabled = False
        elif changed == "content":
            body["draft"]["main"]["steps"][0]["url"] = "/some-other-page"
        elif changed == "key":
            body["draft"]["preview_key"] = "old-key"
        else:
            setattr(db.get(Requirement, 1), changed, dict(title="新需求", stale=True, deleted_at=datetime.now())[changed])
        db.commit()
    res = client.post(DRAFT_IMPORT, json=body)
    assert res.status_code == 409 and "重新生成" in res.text
    assert _draft_counts(sessions) == [0, 0, 0, 0, 1]


def test_chain_final_stage_conflict_leaves_no_partial_scenarios_versions_or_audits(preview):
    client, sessions, generate = preview
    body = generate("chain")
    with sessions() as db:
        db.add(E2EScenario(name="先到的一条", code=body["draft"]["codes"]["teardown"], project_id=1))
        db.commit()
    res = client.post(DRAFT_IMPORT, json=body)
    assert res.status_code == 409 and "重新生成" in res.text
    assert _draft_counts(sessions) == [1, 0, 0, 0, 1]


def test_chain_last_audit_failure_rolls_back_every_asset(preview, monkeypatch):
    from app.api import e2e

    client, sessions, generate = preview
    body = generate("chain")
    original = e2e.audit_record

    def fail_on_suite(db, **fields):
        if fields["target_type"] == "e2e_suite":
            raise RuntimeError("synthetic rollback")
        original(db, **fields)

    monkeypatch.setattr(e2e, "audit_record", fail_on_suite)
    with pytest.raises(RuntimeError, match="synthetic rollback"):
        client.post(DRAFT_IMPORT, json=body)
    assert _draft_counts(sessions) == [0, 0, 0, 0, 1]


def test_summary_counts_without_loading_runs_steps_or_analysis(platform):
    from datetime import timedelta
    from app.e2e.service import compute_e2e_run_stats

    _, sessions = platform
    now = datetime.utcnow()
    with sessions() as db:
        db.add_all([
            E2ERun(project_id=1, status="passed", started_at=now, passed_count=4, skipped_count=2,
                   scenario_snapshot=[{"steps": ["长快照"]}], analysis={"summary":"不应读取"}),
            E2ERun(project_id=1, status="error", started_at=now, failed_count=2, error_count=3, blocked_count=1),
            E2ERun(project_id=1, status="running", started_at=now, passed_count=2),
            E2ERun(project_id=1, status="cancelled", started_at=now - timedelta(days=31)),
            E2ERun(project_id=2, status="failed", started_at=now),
            E2EScenario(project_id=1, code="draft", name="待审"),
        ])
        db.commit()
        with reads(sessions) as sql:
            result = compute_e2e_run_stats(db, 1)
        assert result == {
            "project_id": 1, "pending_review": 1, "runs": 3, "terminal": 2, "passed": 1, "failed": 0, "error": 1,
            "cancelled": 0, "interrupted": 0, "items_passed": 6, "items_failed": 5, "items_skipped": 3,
            "excluded_no_started_at": 1, "rate": .5,
        }
        assert len(sql) <= 3
        assert all(not any(col in query for col in ("scenario_snapshot", "e2e_run.analysis", "e2e_scenario.steps"))
                   for query in sql)
        assert compute_e2e_run_stats(db, -1)["rate"] is None
        assert compute_e2e_run_stats(db, 0)["rate"] == .3333


BULK = "/api/e2e/scenarios/bulk-review"


@pytest.fixture
def bulk_scope(platform):
    client, sessions = platform
    steps = [{"action":"navigate", "url":"/home"},
             {"action":"assert_text", "target":{"type":"css","name":"#ready"}, "expected":"成功"}]
    with sessions() as db:
        db.add_all(E2EScenario(id=i, project_id=1, code=f"review-{i}", name=f"审核场景 {i}", steps=steps,
                               review_status="draft" if i != 3 else "approved") for i in (1, 2, 3))
        db.commit()
    rows = client.get("/api/e2e/scenarios?project_id=1").json()["items"]
    revisions = [{"id": r["id"], "version": r["current_version"], "updated_at": r["updated_at"]} for r in rows]
    return client, sessions, {"ids": [3, 2, 1], "action":"approve", "expected_revisions": revisions}


@pytest.mark.parametrize("mutation", ["steps", "version", "status", "deleted", "skipped", "action", "ids", "empty_key"])
def test_bulk_review_requires_unchanged_selection_and_outcome(bulk_scope, mutation):
    client, sessions, body = bulk_scope
    preview = client.post(BULK, json=dict(body, dry_run=True)).json()
    assert preview["affected"] == [2, 1] and preview["skipped"][0]["id"] == 3
    body["preview_key"] = preview.get("preview_key")
    with sessions() as db:
        scene = db.get(E2EScenario, 2)
        if mutation == "steps":
            scene.steps = [dict(scene.steps[0], url="/other"), scene.steps[1]]
        elif mutation == "version":
            scene.current_version += 1
        elif mutation == "status":
            scene.review_status = "approved"
        elif mutation == "deleted":
            scene.deleted_at = datetime.now()
        elif mutation == "skipped":
            db.get(E2EScenario, 3).review_status = "draft"
        elif mutation == "action":
            body["action"] = "reject"
        elif mutation == "ids":
            body["ids"].pop()
        elif mutation == "empty_key":
            body.pop("preview_key")
        db.commit()
        before = [db.get(E2EScenario, i).review_status for i in (1, 2, 3)]
    result = client.post(BULK, json=body)
    assert result.status_code == 409 and "重新核对" in result.text
    with sessions() as db:
        assert [db.get(E2EScenario, i).review_status for i in (1, 2, 3)] == before
        assert not db.query(ReviewRecord).count()


def test_bulk_review_cannot_start_from_stale_list_or_partial_expected_versions(bulk_scope):
    client, sessions, body = bulk_scope
    with sessions() as db:
        db.get(E2EScenario, 2).name = "同一版本的新名称"
        db.commit()
    assert client.post(BULK, json=dict(body, dry_run=True)).status_code == 409
    body["expected_revisions"].pop(1)
    assert client.post(BULK, json=dict(body, dry_run=True)).status_code == 409
    with sessions() as db:
        assert not db.query(ReviewRecord).count()


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_bulk_review_applies_only_what_was_shown_once(bulk_scope, action):
    client, sessions, body = bulk_scope
    body["action"] = action
    preview = client.post(BULK, json=dict(body, dry_run=True)).json()
    assert preview["affected"] == ([2, 1] if action == "approve" else [3])
    assert preview.get("preview_key")
    body.update(preview_key=preview["preview_key"], reason="已核对清单")
    result = client.post(BULK, json=body)
    assert result.status_code == 200 and result.json()["affected"] == preview["affected"]
    assert result.json()["skipped"] == preview["skipped"]
    assert client.post(BULK, json=body).status_code == 409
    with sessions() as db:
        logs = db.query(ReviewRecord).all()
        assert sorted(r.target_id for r in logs) == sorted(preview["affected"])
        assert all(r.action == action and r.reason == "已核对清单" for r in logs)
        assert {r.review_status for r in db.query(E2EScenario)} == {"approved" if action == "approve" else "draft"}


API_ENV_PAGE = "/api/environments/page"


@pytest.fixture
def api_targets(platform):
    client, sessions = platform
    with sessions() as db:
        for i in range(1, 404):
            db.add(Environment(
                id=i, name="读写回归 %_" if i == 1 else f"站点 {i}",
                project_id=None if i == 403 else 2 if i == 402 else 1, deleted_at=datetime.now() if i == 401 else None,
                base_url=f"http://127.0.0.1:1/t/{i}", allow_hosts=["127.0.0.1"], isolation_tag="isolated" if i==1 else "test",
                static_token="synthetic-do-not-include",
            ))
        for i in (1, 2):
            db.add(Point(id=i, title=f"订单 {i}", project_id=1, review_status="approved"))
            db.add(Case(id=i, project_id=1, test_point_id=i, name=f"核对 {i}", case_type="api", status="approved",
                        request={"method":"POST" if i == 1 else "GET", "path":"/orders"},
                        assertions=[{"type":"status_code", "expect":200}]))
        db.commit()
    return client, sessions


def test_diagnostic_preview_identifies_write_positions_without_losing_repeats(api_targets):
    client, sessions = api_targets
    data = {"environment_id": 1, "case_ids":[1,2,1], "execution_mode":"sequence"}
    path = "/api/executions/preview"
    response = client.post(path + "?include_diagnostics=true", json=data)
    assert response.status_code == 200 and "synthetic-do-not-include" not in response.text
    body = response.json()
    assert body["case_ids"] == [1,2,1]
    assert body["environment_id"] == 1 and body["allow_writes"] is True
    assert body["write_positions"] == [1,3]
    old = client.post(path, json=data).json()
    assert old["selection_digest"] == body["selection_digest"]
    assert {"write_positions", "environment_id", "allow_writes"}.isdisjoint(old)
    denied = client.post(path + "?include_diagnostics=true", json=dict(data, environment_id=2))
    assert denied.status_code == 400 and "写操作" in denied.text
    read = client.post(path + "?include_diagnostics=true", json={"environment_id": 2, "case_ids":[2]}).json()
    assert read["write_positions"] == [] and read["allow_writes"] is False
    with sessions() as db:
        assert db.query(Execution).count() == 0


def test_api_environment_page_returns_bounded_scoped_rows_and_keeps_legacy_shape(api_targets):
    client, sessions = api_targets
    with reads(sessions) as sql:
        response = client.get(API_ENV_PAGE, params={"project_id": 1, "page": 2, "size": 12})
    assert response.status_code == 200 and "synthetic-do-not-include" not in response.text
    assert len(sql) <= 3
    body = response.json()
    assert body["total"] == 400 and len(body["items"]) == 12 and body["items"][0]["id"] == 388
    assert body["items"][0]["project_name"] == "甲" and body["items"][0]["revision"]
    for pid, expected in [(0,402),(-1,1),(2,1),(1,400)]:
        assert client.get(API_ENV_PAGE, params={"project_id":pid}).json()["total"] == expected
    for keyword in ("#1", "%_", "读写回归", "/t/1 "):
        data = client.get(API_ENV_PAGE, params={"project_id":1,"keyword":keyword}).json()
        if keyword == "/t/1 ":
            assert data["total"] == 111
        else:
            assert data["total"] == 1 and data["items"][0]["id"] == 1
    for pid, eid in [(1,401),(1,402),(-1,1)]:
        assert client.get(API_ENV_PAGE, params={"project_id":pid,"id":eid}).json()["total"] == 0
    assert client.get(API_ENV_PAGE,params={"size":201}).status_code == 422
    legacy = client.get("/api/environments?project_id=1").json()
    assert len(legacy) == 400 and isinstance(legacy, list) and "revision" not in legacy[0]


@pytest.mark.parametrize("change", ["base_url", "static_token", "name", "allow_hosts", "project_id", "isolation_tag"])
def test_environment_revision_blocks_lost_updates_and_same_name_creation(api_targets, change):
    client, sessions = api_targets
    old = client.get(API_ENV_PAGE, params={"id":1}).json()["items"][0]
    payload = {k:old[k] for k in ("name","project_id","base_url","allow_hosts","timeout","max_response_bytes")}
    create = client.post("/api/environments", json=dict(payload,create_only=True,token="replacement"))
    assert create.status_code == 409
    with sessions() as db:
        env = db.get(Environment,1)
        assert env.static_token == "synthetic-do-not-include"
        newer = {"base_url":"http://127.0.0.1:1/new","name":"新名称","static_token":"new-token",
                 "allow_hosts":["example.test"],"project_id":2,"isolation_tag":"test"}[change]
        setattr(env, change, newer)
        db.commit()
    update = client.post("/api/environments", json=dict(payload,id=1,expected_revision=old["revision"]))
    assert update.status_code == 409 and "重新" in update.text and "new-token" not in update.text
    with sessions() as db:
        assert getattr(db.get(Environment,1), change) == newer
    latest = client.get(API_ENV_PAGE, params={"id":1}).json()["items"][0]
    assert latest["revision"] != old["revision"]
    new_payload = {k:latest[k] for k in ("name","project_id","base_url","allow_hosts","timeout","max_response_bytes")}
    saved = client.post("/api/environments", json=dict(new_payload,id=1,expected_revision=latest["revision"],timeout=20))
    assert saved.status_code == 200 and saved.json()["timeout"] == 20
    assert "new-token" not in saved.text and "synthetic-do-not-include" not in saved.text


@pytest.mark.parametrize("change", ["none", "targets", "token", "project", "grant", "name"])
def test_review_all_unassigned_before_ownership_change(api_targets, change):
    client, sessions = api_targets
    path = "/api/environments/ownership/assign"
    with sessions() as db:
        row = db.get(Environment, 403)
        row.isolation_tag = "isolated"
        db.add(Environment(id=404, name="待认领", project_id=None, base_url="http://127.0.0.1:1/demo"))
        db.commit()
    params = dict(project_id=1, clear_tokens=True)
    response = client.get("/api/environments/ownership/preview", params={"project_id": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2 and data["token_count"] == data["writable_count"] == 1
    assert "synthetic-do-not-include" not in response.text and "127.0.0.1" not in response.text
    assert data["revision"]
    with sessions() as db:
        row = db.get(Environment, 403)
        assert row.project_id is None and row.static_token and row.isolation_tag == "isolated"
        assert not db.query(ReviewRecord).filter_by(action="ownership_assign").count()
        if change == "targets":
            db.add(Environment(id=405, name="新导入的环境"))
        elif change == "token":
            row.static_token = "replacement-token"
        elif change == "name":
            row.name = "改名"
        elif change == "grant":
            row.isolation_tag = "test"
        elif change == "project":
            params["project_id"] = 2
        db.commit()
    response = client.post(path, json=dict(params, expected_revision=data["revision"]))
    assert response.status_code == (200 if change == "none" else 409)
    with sessions() as db:
        rows = db.query(Environment).filter(Environment.id >= 403).all()
        if change != "none":
            assert all(r.project_id is None for r in rows)
            assert db.get(Environment, 403).static_token
            assert not db.query(ReviewRecord).filter_by(action="ownership_assign").count()
            return
        assert all(r.project_id == 1 and not r.static_token and r.isolation_tag == "test" for r in rows)
        assert db.get(Environment, 1).static_token
        assert db.query(ReviewRecord).filter_by(action="ownership_assign").count() == 1
    assert client.post(path, json=dict(params, expected_revision=data["revision"])).status_code == 409


def test_deleting_old_environment_revision_requires_refresh(api_targets):
    client, sessions = api_targets
    old = client.get(API_ENV_PAGE, params={"id": 2}).json()["items"][0]
    with sessions() as db:
        db.get(Environment, 2).name = "已另作他用"
        db.commit()
    response = client.delete("/api/environments/2", params={"expected_revision": old["revision"]})
    assert response.status_code == 409
    latest = client.get(API_ENV_PAGE, params={"id": 2}).json()["items"][0]
    assert latest["name"] == "已另作他用"
    assert client.delete("/api/environments/2", params={"expected_revision": latest["revision"]}).status_code == 200
    assert client.get(API_ENV_PAGE, params={"id": 2}).json()["total"] == 0


def test_clear_credentials_requires_confirmed_ownership_scope(api_targets):
    client, sessions = api_targets
    path = "/api/environments/ownership/assign"
    payload = dict(project_id=1, clear_tokens=True)
    assert client.post(path, json=payload).status_code == 400
    plan = client.get("/api/environments/ownership/preview", params={"project_id":1}).json()
    assert client.post(path, json=dict(project_id=1, expected_revision=plan["revision"])).status_code == 400
    with sessions() as db:
        assert db.get(Environment, 403).project_id is None
        assert db.get(Environment, 403).static_token
    # 旧版仅按 project_id 归属的协议保留，沿用原来的凭据处理规则。
    assert client.post(path, json={"project_id": 1}).json()["assigned"] == 1
    with sessions() as db:
        assert db.get(Environment, 403).static_token
        assert db.get(Environment, 403).isolation_tag == "test"


@pytest.mark.parametrize("explicit", [False, True])
def test_preview_skips_unneeded_design_blobs_without_losing_upstream_checks(api_targets, explicit):
    client, sessions = api_targets
    blob = "大字段应留在设计详情里" * 180
    with sessions() as db:
        for i in range(3, 63):
            db.add(Point(id=i, title=f"验证 {i}", project_id=1, review_status="rejected" if i == 3 else "approved",
                         stale=i == 4, extra={"conflicts":[{"acked":False}]} if i == 5 else {},
                         sources=[blob], evidence=[blob], description=blob, preconditions=[blob]))
            db.add(Case(id=i, project_id=1, test_point_id=i, name=f"查询 {i}", case_type="api", status="approved",
                        stale=i == 6, meta={"conflicts":[{"acked":False}]} if i == 7 else {}, level="P2",
                        evidence=[blob], quality_issues=[blob], steps=[blob], test_data={"seed":blob}, preconditions=[blob],
                        request={"method":"GET", "path":f"/search/{i}"}, assertions=[{"type":"status_code","expect":200}]))
        db.commit()
    ids = list(range(8, 63))
    payload = {"environment_id":1, **({"case_ids": list(reversed(ids))} if explicit else {"levels":["P2"]})}
    path = "/api/executions/preview?include_diagnostics=true"
    with reads(sessions) as sql:
        response = client.post(path, json=payload)
    assert response.status_code == 200 and blob not in response.text
    data = response.json()
    assert data["case_ids"] == ids and data["total"] == len(ids)
    assert data["skipped_stale"] == (0 if explicit else 2)
    assert data["skipped_conflict"] == (0 if explicit else 3)
    assert len(sql) < 12, sql[-3:]
    for column in ("quality_issues", "steps", "test_data", "evidence", "sources", "preconditions", "description"):
        assert not any(f".{column} " in statement for statement in sql), column
    # 即使重复核对时 API 所见的版本号未变，也必须再次核实请求、上游冲突与授权。
    with sessions() as db:
        db.get(Case, 9).request = {"method":"POST", "path":"/different"}
        db.commit()
    latest = client.post(path,json=payload).json()
    assert latest["write_positions"] == [2] and latest["selection_digest"] != data["selection_digest"]
    with sessions() as db:
        db.get(Point, 9).review_status = "rejected"
        db.commit()
    changed = client.post(path,json=payload)
    if explicit:
        assert changed.status_code == 400 and "#9" in changed.text
    else:
        assert changed.json()["skipped_conflict"] == 4 and 9 not in changed.json()["case_ids"]


def test_preview_batches_semantic_review_inputs_without_changing_verdict(api_targets, monkeypatch):
    from app.runner import service
    client, sessions = api_targets
    with sessions() as db:
        for i in range(3, 43):
            meta = {"semantic_review":{"kind":"target"}}
            db.add(Point(id=i, title=f"语义 {i}", project_id=1, review_status="approved", extra=meta,
                         description=f"说明 {i}", expected_behavior=f"预期 {i}", preconditions=[i]))
            db.add(Case(id=i, project_id=1, test_point_id=i, name=f"核实 {i}", case_type="api",
                        status="approved", meta=meta, level="P2", preconditions=[i], steps=[i], test_data={"i":i},
                        expected_result=f"结果 {i}", request={"method":"GET","path":"/check"},
                        assertions=[{"type":"status_code","expect":200}]))
        db.commit()
    seen = []
    def check_inputs(db, row, *, sources):
        # 语义校验会用到这些字段，批量场景下不能延迟到每条请求一查。
        seen.append(row.id)
        assert row.preconditions == [row.id]
        if isinstance(row, Case):
            assert row.test_data == {"i":row.id} and row.steps == [row.id] and row.expected_result == f"结果 {row.id}"
        else:
            assert row.description == f"说明 {row.id}" and row.expected_behavior == f"预期 {row.id}"
        return isinstance(row, Point) and row.id == 4
    monkeypatch.setattr(service, "semantic_approval_blocked", check_inputs)
    with reads(sessions) as sql:
        data = client.post("/api/executions/preview", json={"environment_id":1,"levels":["P2"]}).json()
    assert len(sql) <= 12, sql[-3:]
    assert len(seen) == 80
    assert data["total"] == 39 and data["skipped_conflict"] == 1 and 4 not in data["case_ids"]


def test_trend_filters_run_project_before_limit_and_never_loads_run_snapshots(library):
    client, sessions = library
    path = "/api/e2e/suites/71/trend"
    with sessions() as db:
        db.add(E2ESuite(id=71, project_id=1, name="趋势查看"))
        for i, status in enumerate(["passed", "failed", "cancelled", "error", "running", "passed", "passed"], 1):
            db.add(E2ERun(id=100+i, project_id=1 if i <= 5 else 2 if i == 6 else None, suite_id=71, status=status,
                         duration_ms=i * 1000, execution_mode="regression" if i == 2 else "smoke",
                         passed_count=int(status=="passed"), failed_count=int(status=="failed"),
                         error_count=int(status=="error"), blocked_count=2 if status=="error" else 0,
                         scenario_snapshot=[{"steps": ["only-in-detail"] * 400}],
                         config_snapshot={"info":"only-in-detail"}, analysis={"notes":"only-in-detail"}))
        db.commit()
    with reads(sessions) as sql:
        result = client.get(path, params={"project_id":1, "limit":3})
    assert result.status_code == 200 and "only-in-detail" not in result.text
    data = result.json()
    assert [row["id"] for row in data["items"]] == [104,103,102]
    assert data["summary"] == {"runs":3, "pass_rate":0, "avg_duration_ms":3000}
    assert data["items"][0]["blocked"] == 2 and data["items"][0]["error"] == 1
    assert len(sql) == 2
    assert all(not any(column in query for column in (
        "scenario_snapshot", "config_snapshot", ".analysis", "error_summary", "scenario_refs",
    )) for query in sql)
    assert client.get(path, params={"project_id":1}).json()["summary"]["pass_rate"] == 0.25
    assert client.get(path, params={"project_id":2}).status_code == 404
    assert client.get(path, params={"project_id":-1}).status_code == 404
    assert client.get(path).json()["summary"]["runs"] == 6
    with sessions() as db:
        db.get(E2ESuite, 71).project_id = None
        db.commit()
    assert [r["id"] for r in client.get(path,params={"project_id":-1}).json()["items"]] == [107]
    assert client.get(path, params={"project_id":1}).status_code == 404
    with sessions() as db:
        db.get(E2ESuite, 71).deleted_at = datetime.now()
        db.commit()
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("asset", ["environments", "suites", "scenarios"])
def test_linked_editor_respects_requested_scope_without_broadening_it(library, asset):
    client, sessions = library
    with sessions() as db:
        db.add(E2EEnvironment(id=1, project_id=1, name="受控环境", code="qa", base_url="http://127.0.0.1:1"))
        db.add(E2EEnvironment(id=99, project_id=None, name="未归属环境", code="unset", base_url="http://127.0.0.1:1"))
        db.add(E2ESuite(id=99, project_id=None, name="未归属套件"))
        db.commit()
    path = "/api/e2e/" + asset + "/1"
    legacy = client.get(path)
    assert legacy.status_code == 200 and legacy.json()["project_id"] == 1
    for scope in [1, 0]:
        assert client.get(path, params={"project_id":scope}).json() == legacy.json()
    for scope in [2,-1]:
        with reads(sessions) as sql:
            response = client.get(path, params={"project_id":scope})
        assert response.status_code == 404 and legacy.json()["name"] not in response.text
        assert len(sql) == 1
    assert client.get(path, params={"project_id":-2}).status_code == 422
    empty = "/api/e2e/" + asset + ("/83" if asset == "scenarios" else "/99")
    assert client.get(empty, params={"project_id":-1}).json()["project_id"] is None
    assert client.get(empty, params={"project_id":1}).status_code == 404


@pytest.fixture
def web_login(platform):
    client, sessions = platform
    with sessions() as db:
        db.add(E2EEnvironment(id=1, name="订单站", code="qa", base_url="http://127.0.0.1:1", project_id=1,
                              browser_config={"locale":"zh-CN"}, timeout_config={"navigation":15}, isolated=True,
                              allow_origins=["http://127.0.0.1:7"],
                              auth_config={"mode":"form", "username":"qa-user", "login_url":"/login",
                                           "password_encrypted":"opaque-for-test", "success_locator":{"type":"text"}}))
        db.commit()
    return client, sessions


@pytest.mark.parametrize("change", [{"base_url":"http://127.0.0.1:9"}, {"project_id":2}, {"project_id":None}])
def test_web_target_change_requires_review_and_cannot_inherit_login_or_sandbox(web_login, change):
    client, sessions = web_login
    path = "/api/e2e/environments/1"
    old = client.get(path).json()
    body = dict(name="改地址", code=old["code"], project_id=old["project_id"], base_url=old["base_url"],
                expected_updated_at=old["updated_at"])
    body.update(change)
    refusal = client.put(path,json=body)
    assert refusal.status_code == 409 and "登录" in refusal.text and "opaque-for-test" not in refusal.text
    assert client.get(path).json() == old
    confirmation = dict(body, reset_target_settings=True)
    assert client.put(path,json={k:v for k,v in confirmation.items() if k!="expected_updated_at"}).status_code == 409
    assert client.put(path,json=dict(confirmation,isolated=True)).status_code == 400
    assert client.put(path,json=dict(confirmation,auth_password="unsubmitted")).status_code == 400
    assert client.get(path).json() == old
    saved = client.put(path,json=confirmation)
    assert saved.status_code == 200
    latest = saved.json()
    assert not latest["has_password"] and not latest["isolated"] and not latest["allow_origins"]
    assert latest["auth_config"] == {"mode":"none"} and "qa-user" not in saved.text
    assert latest["project_id"] == body["project_id"] and latest["base_url"] == body["base_url"]
    assert latest["browser_config"] == old["browser_config"] and latest["timeout_config"] == old["timeout_config"]
    assert client.put(path,json=confirmation).status_code == 409
    with sessions() as db:
        env = db.get(E2EEnvironment,1)
        assert env.auth_config == {"mode":"none"}
        audit = db.query(ReviewRecord).filter_by(target_type="e2e_environment", target_id=1).one()
        assert "opaque-for-test" not in str((audit.before,audit.after))
        assert audit.before["has_password"] and not audit.after["has_password"]


@pytest.mark.parametrize("change", [{"auth_username":"someone"}, {"login_url":"/different"}, {"auth_mode":"none"}])
def test_web_renaming_keeps_settings_but_changed_login_needs_new_or_cleared_password(web_login, change):
    client, sessions = web_login
    path = "/api/e2e/environments/1"
    old = client.get(path).json()
    rename = dict(name="只改名称", code=old["code"], base_url=old["base_url"],
                  auth_password="", expected_updated_at=old["updated_at"])
    saved = client.put(path,json=rename).json()
    assert saved["has_password"] and saved["isolated"] and saved["allow_origins"] == old["allow_origins"]
    assert saved["auth_config"] == old["auth_config"]
    body = dict(rename, expected_updated_at=saved["updated_at"], **change)
    assert client.put(path,json=body).status_code == 409
    with sessions() as db:
        assert db.get(E2EEnvironment,1).auth_config["password_encrypted"] == "opaque-for-test"
    result = client.put(path,json=dict(body,clear_saved_password=True))
    assert result.status_code == 200 and not result.json()["has_password"] and result.json()["isolated"]
    with sessions() as db:
        assert "password_encrypted" not in db.get(E2EEnvironment,1).auth_config


def test_api_reset_preview_names_are_paged_without_token_or_url(api_targets):
    client, sessions = api_targets
    with sessions() as db:
        db.add_all(Environment(id=i, name=f"受影响{i}", isolation_tag="isolated",
                               static_token="synthetic-do-not-include", base_url="http://127.0.0.1:1")
                   for i in range(404,411))
        db.add(Environment(id=411, name="无需重置"))
        db.commit()
    path = "/api/environments/ownership/preview"
    first, last = [client.get(path, params={"project_id":1, "page":p}) for p in (1,2)]
    for response in (first, last):
        assert response.status_code == 200 and "synthetic-do-not-include" not in response.text
        assert "127.0.0.1" not in response.text
    first, last = first.json(), last.json()
    assert first["protected_environments"] == 8 and first["total"] == 9 and first["writable_count"] == 7
    assert first["page"] == 1 and first["size"] == len(first["resets"]) == 6
    assert first["resets"][0] == {"id":403, "name":"站点 403", "reason":"访问令牌"}
    assert last["page"] == 2 and last["revision"] == first["revision"]
    assert [r["id"] for r in last["resets"]] == [409,410]
    assert last["resets"][-1]["reason"] == "访问令牌、写权限"
    assert client.get(path, params={"project_id":1, "page":0}).status_code == 422


def test_plain_preview_uses_read_only_inputs_and_keeps_the_entire_list(api_targets):
    from sqlalchemy import event

    client, sessions = api_targets
    with sessions() as db:
        for ident in range(3, 255):
            db.add(Point(id=ident, title="读取订单", project_id=1, review_status="approved"))
            db.add(Case(id=ident, test_point_id=ident, name=f"回查订单 {ident}", project_id=1,
                        status="approved", case_type="api", level="P2",
                        request={"method":"GET", "path":"/orders"},
                        assertions=[] if ident == 240 else [{"type":"status_code", "expect":200}]))
        db.commit()
    loaded = []

    def acquired(row, context):
        loaded.append(row.id)

    # 只读清单不能为每个普通用例和普通测试点分配可写 ORM 实体。
    for model in (Case, Point):
        event.listen(model, "load", acquired)
    try:
        with reads(sessions) as sql:
            response = client.post("/api/executions/preview?include_diagnostics=true",
                                   json={"environment_id":1,"levels":["P2"]})
    finally:
        for model in (Case, Point):
            event.remove(model, "load", acquired)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["case_ids"] == list(range(3, 255)) == [row["id"] for row in data["cases"]]
    assert data["total"] == 252 and len(sql) <= 8
    assert [r["id"] for r in data["cases"] if r.get("assertion_error")] == [240]
    assert sum(bool(r.get("outcome_warning")) for r in data["cases"]) == 251
    assert not loaded, len(loaded)


@pytest.mark.parametrize("mutation", [
    "request", "assertions", "name", "source_ref", "token", "url", "allow_hosts", "timeout", "isolation",
    "old_case", "conflict", "upstream", "upstream_conflict", "upstream_stale", "upstream_moved", "unverified",
])
def test_old_filtered_preview_cannot_be_submitted_after_change(api_targets, monkeypatch, mutation):
    from app.runner import service

    client, sessions = api_targets
    requested = {"environment_id":1, "levels":["P1"]}
    url = "/api/executions/preview?include_diagnostics=true"
    before = client.post(url, json=requested)
    assert before.status_code == 200 and before.json()["case_ids"] == [1,2]
    with sessions() as db:
        row = db.get(Case, 2)
        point = db.get(Point, 2)
        env = db.get(Environment, 1)
        # 内容虽变化，版本号仍保持原值。执行提交不能只校验编号或数量。
        if mutation == "request":
            row.request = {**row.request, "headers":{"X-Order":"new"}}
        elif mutation == "assertions":
            row.assertions = [{"type":"status_code","expect":201}]
        elif mutation == "name":
            row.name = "新版名称"
        elif mutation == "source_ref":
            row.source_ref = "different-document"
        elif mutation == "token":
            env.static_token = "synthetic-changed"
        elif mutation == "url":
            env.base_url = "http://127.0.0.1:1/changed"
        elif mutation == "allow_hosts":
            env.allow_hosts = ["localhost"]
        elif mutation == "timeout":
            env.timeout = 41
        elif mutation == "isolation":
            env.isolation_tag = "test"
        elif mutation == "old_case":
            row.stale = True
        elif mutation == "conflict":
            row.meta = {"conflicts":[{"acked":False}]}
        elif mutation == "upstream":
            point.review_status = "rejected"
        elif mutation == "upstream_conflict":
            point.extra = {"conflicts":[{"acked":False}]}
        elif mutation == "upstream_stale":
            point.stale = True
        elif mutation == "upstream_moved":
            point.project_id = 2
        elif mutation == "unverified":
            point.extra = {"semantic_review":{"kind":"target"}}
        db.commit()
    started = []
    monkeypatch.setattr(service,"_run_subprocess_and_finalize",lambda *a, **k: started.append(1))
    result = client.post("/api/executions",json={**requested,"wait":True,
                         "expected_selection_digest":before.json()["selection_digest"]})
    assert result.status_code == (400 if mutation=="isolation" else 409), result.text
    assert not started and "synthetic" not in result.text
    with sessions() as db:
        assert not db.query(Execution).count()


@pytest.mark.parametrize("model", [Case, Point])
@pytest.mark.parametrize("mode", ["filtered", "explicit", "submit"])
def test_semantic_detail_drift_during_read_stops_the_whole_plan(api_targets, model, mode, monkeypatch):
    """两次 SELECT 之间模拟另一份编辑。不能用新记录搭配此前的筛选与来源。"""
    from sqlalchemy import event
    from app.runner import service

    client, sessions = api_targets
    field = "meta" if model is Case else "extra"
    with sessions() as db:
        setattr(db.get(model, 2), field, {"semantic_review":{"kind":"target"}})
        db.commit()
    changed = []
    started = []
    monkeypatch.setattr(service, "_run_subprocess_and_finalize", lambda *a, **k: started.append(1))
    engine = sessions.kw["bind"]

    def change_before_second_read(conn, cursor, sql, params, context, executemany):
        if not changed and sql.lstrip().upper().startswith("SELECT") and model.__tablename__ + ".preconditions" in sql:
            changed.append(2)
            # 模拟已经提交的同一行新内容，撤去语义标识不应让原先未审核输入进入执行范围。
            conn.execute(model.__table__.update().where(model.id == 2).values({field:{}}))

    event.listen(engine, "before_cursor_execute", change_before_second_read)
    try:
        request = {"environment_id":1, "wait":True}
        if mode == "explicit":
            request["case_ids"] = [1, 2]
        response = client.post("/api/executions" + ("" if mode == "submit" else "/preview"), json=request)
    finally:
        event.remove(engine, "before_cursor_execute", change_before_second_read)
    assert changed == [2] and not started
    assert response.status_code == 409 and "重新" in response.text
    with sessions() as db:
        assert not db.query(Execution).count()
