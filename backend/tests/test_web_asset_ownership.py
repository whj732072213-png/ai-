"""未归属资产按实际全量复核，预览无写入，确认后保持版本和历史。"""
from datetime import datetime

import pytest

from app.models import (E2EEnvironment, E2ERun, E2EScenario, E2EScenarioVersion, E2ESuite,
                        ReviewRecord, TestCase as Case, TestPoint as Point)
from tests.test_project_module_integrity import platform  # noqa: F401
from tests.test_project_page_counts import reads

PREVIEW = "/api/e2e/ownership/preview"
ASSIGN = "/api/e2e/ownership/assign"


def preview(client, kind, project=1):
    response = client.get(PREVIEW, params={"asset_type":kind,"project_id":project})
    assert response.status_code == 200
    assert "private" not in response.text and "127.0.0.1" not in response.text
    return response.json()


def confirm(plan):
    return {"project_id":plan["project_id"], "types":[plan["asset_type"]], "preview_key":plan["preview_key"],
            "reset_target_settings":bool(plan["protected_environments"])}


@pytest.fixture
def unclaimed(platform):
    client, sessions = platform
    with sessions() as db:
        db.add_all([
            E2EEnvironment(id=1, name="待归属沙箱", code="one", base_url="http://127.0.0.1:1", isolated=True,
                           auth_config={"mode":"form","username":"private-user","password_encrypted":"private-token"},
                           allow_origins=["http://127.0.0.1:7"], browser_config={"locale":"zh-CN"}),
            E2EEnvironment(id=2, name="未授权", code="two", base_url="http://127.0.0.1:2"),
            E2EEnvironment(id=3, name="已删除", code="three", base_url="http://127.0.0.1:3", deleted_at=datetime.now()),
            E2EEnvironment(id=4, project_id=2, name="他处环境", code="one", base_url="http://127.0.0.1:4"),
            E2EScenario(id=1, name="待认领场景", code="first", review_status="approved", current_version=3),
            E2EScenario(id=2, name="另一个场景", code="second", review_status="rejected"),
            E2EScenario(id=3, name="已归属场景", code="third", project_id=2),
            E2ESuite(id=1, name="无归属套件", setup_refs=[{"scenario_id":1,"version":3}]),
            E2ERun(id=1, suite_id=1, environment_id=1, status="passed"),
        ])
        db.commit()
    return client, sessions


@pytest.mark.parametrize("change", ["unchanged","project","type","new","changed","remove","collision"])
def test_environment_ownership_requires_exact_scope_and_explicit_reset(unclaimed,change):
    client, sessions = unclaimed
    scope = preview(client,"environments")
    assert scope["total"] == 2 and scope["blocked"] == 0 and scope["protected_environments"] == 1
    payload = confirm(scope)
    assert client.post(ASSIGN,json={"project_id":1,"types":["environments"]}).status_code == 409
    assert client.post(ASSIGN,json=dict(payload, reset_target_settings=False)).status_code == 409
    with sessions() as db:
        assert not db.query(ReviewRecord).filter_by(action="ownership_assign").count()
        assert db.get(E2EEnvironment,1).auth_config["password_encrypted"] == "private-token"
        if change == "project":
            payload["project_id"] = 2
        if change == "type":
            payload["types"] = ["environments","scenarios"]
        if change == "new":
            db.add(E2EEnvironment(id=5,name="刚导入",code="extra",base_url="http://127.0.0.1:5"))
        if change == "changed":
            db.get(E2EEnvironment,2).name = "已改名"
        if change == "remove":
            db.get(E2EEnvironment,2).deleted_at = datetime.now()
        if change == "collision":
            db.add(E2EEnvironment(id=6,project_id=1,name="冲突目标",code="two",base_url="http://127.0.0.1:6"))
        db.commit()
    response = client.post(ASSIGN,json=payload)
    if change != "unchanged":
        assert response.status_code in (400,409)
        with sessions() as db:
            assert all(db.get(E2EEnvironment,i).project_id is None for i in (1,2,3))
            assert db.get(E2EEnvironment,1).isolated and db.get(E2EEnvironment,1).auth_config["password_encrypted"]
            assert not db.query(ReviewRecord).filter_by(action="ownership_assign").count()
        return
    assert response.status_code == 200 and response.json()["assigned"] == {"environments":2}
    with sessions() as db:
        env = db.get(E2EEnvironment,1)
        assert env.project_id == 1 and not env.isolated and env.auth_config == {"mode":"none"} and not env.allow_origins
        assert env.browser_config == {"locale":"zh-CN"}
        assert db.get(E2EEnvironment,3).project_id is None and db.get(E2EEnvironment,4).project_id == 2
        assert db.get(E2ERun,1).project_id is None
        audit = db.query(ReviewRecord).filter_by(action="ownership_assign").one()
        assert audit.after["reset_environments"] == 1 and "private" not in str(audit.after)
    assert client.post(ASSIGN,json=payload).status_code == 409
    assert preview(client,"environments")["total"] == 0


def test_suite_cross_project_or_removed_member_stops_entire_batch(unclaimed):
    client, sessions = unclaimed
    plan = preview(client,"suites")
    assert plan["total"] == 1 and plan["blocked"] == 1 and plan["issues"][0]["id"] == 1
    assert client.post(ASSIGN,json=confirm(plan)).status_code == 409
    scenes = preview(client,"scenarios")
    assert scenes["total"] == 2 and not scenes["blocked"]
    assert client.post(ASSIGN,json=confirm(scenes)).status_code == 200
    allowed = preview(client,"suites")
    assert allowed["blocked"] == 0
    with sessions() as db:
        assert db.get(E2EScenario,1).current_version == 3 and db.get(E2EScenario,1).review_status == "approved"
        assert db.get(E2EScenario,2).review_status == "rejected" and db.get(E2EScenario,3).project_id == 2
        assert db.query(E2EScenarioVersion).count() == 0
        db.get(E2EScenario,1).deleted_at = datetime.now()
        db.commit()
    assert client.post(ASSIGN,json=confirm(allowed)).status_code == 409
    with sessions() as db:
        assert db.get(E2ESuite,1).project_id is None
        db.get(E2EScenario,1).deleted_at = None
        db.commit()
    assert client.post(ASSIGN,json=confirm(preview(client,"suites"))).json()["assigned"] == {"suites":1}


def test_bulk_scenario_validation_is_batched_and_never_skips_bad_sources(unclaimed):
    client, sessions = unclaimed
    with sessions() as db:
        db.add(Point(id=1, project_id=2, title="其他项目来源"))
        db.add(Case(id=1, project_id=2, test_point_id=1, name="其他项目原用例"))
        db.add(E2EScenario(id=4, name="重名目标", project_id=1, code="first"))
        db.add_all(E2EScenario(id=i, name=f"未归属{i}", code=f"extra-{i}", steps=[{"private":"步骤"}],
                               source_test_case_id=1, source_test_point_id=1) for i in range(11, 211))
        db.commit()
    with reads(sessions) as sql:
        plan = preview(client,"scenarios")
    assert len(sql) <= 8 and not any("e2e_scenario.steps" in q or "test_case.request" in q for q in sql)
    assert plan["blocked"] == 201 and plan["total"] == 202 and 1 <= len(plan["issues"]) <= 8
    assert "标识" in plan["issues"][0]["reason"]
    assert client.post(ASSIGN,json=confirm(plan)).status_code == 409
    with sessions() as db:
        assert db.get(E2EScenario,2).project_id is None
        assert not db.query(ReviewRecord).filter_by(action="ownership_assign").count()


def test_legacy_combined_assignment_checks_references_against_final_project(unclaimed):
    client, sessions = unclaimed
    response = client.post(ASSIGN,json={"project_id":1,"types":["suites","scenarios","suites"]})
    assert response.status_code == 200 and response.json()["assigned"] == {"suites":1,"scenarios":2}
    assert client.get(PREVIEW,params={"asset_type":"junk","project_id":1}).status_code == 422
    assert client.get(PREVIEW,params={"asset_type":"suites","project_id":-1}).status_code == 422
    assert client.get(PREVIEW,params={"asset_type":"suites","project_id":99}).status_code == 404


def test_environment_reset_names_are_bounded_and_bind_to_the_entire_plan(unclaimed):
    client, sessions = unclaimed
    with sessions() as db:
        db.add_all(E2EEnvironment(id=i, code=f"extra-{i}", name=f"环境{i}", isolated=True,
                                  auth_config={"mode":"form","username":"private-account"})
                   for i in range(10, 18))
        db.commit()
    first = preview(client, "environments")
    args = {"asset_type":"environments", "project_id":1}
    assert first["total"] == 10 and first["protected_environments"] == 9
    assert first["page"] == 1 and first["size"] == len(first["resets"]) == 6
    assert first["resets"][0] == {"id":1, "name":"待归属沙箱", "reason":"登录配置、额外来源、沙箱授权"}
    response = client.get(PREVIEW, params=dict(args,page=2))
    assert response.status_code == 200 and "private" not in response.text and "127.0.0.1" not in response.text
    last = response.json()
    assert last["page"] == 2 and [item["id"] for item in last["resets"]] == [15,16,17]
    assert last["preview_key"] == first["preview_key"]
    assert client.get(PREVIEW,params=dict(args,page=0)).status_code == 422
    with sessions() as db:
        db.get(E2EEnvironment,17).isolated = False
        db.commit()
    assert client.post(ASSIGN,json=confirm(first)).status_code == 409
    assert preview(client, "environments")["total"] == 10
