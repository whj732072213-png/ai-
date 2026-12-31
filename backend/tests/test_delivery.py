"""登记 122 · 报告按业务行为复核，普通执行和其他构建不能充当本次证据。"""
from datetime import datetime

import pytest

from app.e2e import service
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, E2ESuite, ReviewWorksheet
from tests.test_p0_candidate import client, execute, freeze
from tests.test_p0_evidence import add_case, db

URL = "/api/reports/delivery/"
BASE = dict(project_id=1, build="rc-12", environment="集成", owner="甲")


def review(client, **sources):
    result = client.post(URL + "scope", json={"scope": dict(BASE, **sources)})
    assert result.status_code == 200, result.text
    out = result.json()
    assert "plan" not in out and out["review_key"]
    return out


def lock(client, groups=None, **sources):
    draft = review(client, **sources)
    res = client.post(URL + "scope", json={"scope":dict(BASE, **sources), "groups":groups or [],
                      "confirm_key": draft["review_key"], "targets_confirmed":True})
    assert res.status_code == 200, res.text
    return res.json()["plan"]


def assess(client, plan, **fields):
    data = dict(plan=plan, observed_build="rc-12", reviewer="乙", cleanup_confirmed=True)
    res = client.post(URL + "assess", json={**data, **fields})
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["release_authorized"] is False
    for value in ("private detail", "no-echo", "seal", "target_digest", "http://", "inputs", "auth_config"):
        assert value not in res.text
    assert sum(out["counts"].values()) == len(out["behaviors"]) == out["total"]
    return out


def sheet(client):
    res = client.post("/api/reports/worksheets", json=dict(BASE, title="购票", preparation="测试票",
                      cleanup="按流程回收", items=[dict(label="验票", expected="核销")]))
    assert res.status_code == 200, res.text
    return res.json()["id"]


def event(client, sid, status, revision, item=1):
    data = dict(BASE, revision=revision, item_id=item, status=status, actual="private detail",
                evidence="no-echo", reviewer="乙")
    data.pop("owner")
    res = client.post(f"/api/reports/worksheets/{sid}/events", json=data)
    assert res.status_code == 200, res.text


def web(db, monkeypatch, skipped=False, multiple=False):
    monkeypatch.setattr(service, "_start_worker", lambda run_id: None)
    db.add(E2EEnvironment(project_id=1, name="沙箱", code="qa", base_url="http://127.0.0.1",
                          isolated=True, auth_config={"username":"private detail"}))
    for sid in (1, 2):
        db.add(E2EScenario(id=sid, project_id=1, name="验票", code=f"check{sid}", enabled=sid == 1,
                            steps=[{"action":"assert_text","target":{"type":"css","name":"#result"},
                                    "expected":"private detail"}],
                            review_status="approved", current_version=1))
    refs = [dict(scenario_id=1, version=1)]
    db.add(E2ESuite(project_id=1, name="链", setup_refs=refs if multiple else [],
                    scenario_refs=refs + ([dict(scenario_id=2, version=1)] if skipped else [])))
    db.commit()
    return dict(web_suite_id=1, web_environment_id=1)


def launch(client, db, plan, **kwargs):
    res = client.post(URL + "web", json=dict(plan=plan, observed_build="rc-12", confirmed=True, **kwargs))
    assert res.status_code == 200, res.text
    assert set(res.json()) == {"run_id"}
    return db.get(E2ERun, res.json()["run_id"])


def finish(db, run, status="passed", partial=False):
    run.status = status
    run.finished_at = datetime.utcnow()
    run.passed_count = run.total_count if status == "passed" else 0
    run.failed_count = run.total_count if status == "failed" else 0
    for entry in run.scenario_snapshot:
        if partial and entry["phase"] == "setup":
            continue
        for index, action in [(0, "assert_text"), (-1, "scenario:result")]:
            db.add(E2EStepResult(run_id=run.id, scenario_id=entry["scenario_id"],
                                  scenario_version=entry["version"], step_index=index, action=action,
                                  status=status, phase=entry["phase"], error_message="private detail"))
    db.commit()


def test_one_behavior_needs_all_sources_and_latest_cleanup(db, client, monkeypatch):
    opts = web(db, monkeypatch)
    case = add_case(db, name="验票")
    db.commit()
    api = freeze(client, [case]).json()
    sid = sheet(client)
    sources = dict(sheet_id=sid, api=api, **opts)
    separate = lock(client, **sources)
    assert assess(client, separate)["total"] == 3  # 同名不代表同一行为
    group = dict(label="一次核销", keys=["manual:1","api:1","web:1"])
    plan = lock(client, [group], **sources)
    execute(db, case)  # 无接口清单
    finish(db, service.create_run(db, 1, 1))
    event(client, sid, "passed", 1)
    event(client, sid, "done", 2, None)
    out = assess(client, plan)
    assert out["counts"]["missing"] == out["total"] == 1
    assert len(out["behaviors"][0]["members"]) == 3
    execute(db, case, plan=api)
    run = launch(client, db, plan)
    finish(db, run)
    result = assess(client, plan)
    assert result["state"] == "covered" and result["counts"]["passed"] == 1
    assert assess(client, plan, reviewer="")["state"] == "needs_review"
    assert assess(client, plan, observed_build="wrong")["counts"]["passed"] == 0
    assert assess(client, plan, cleanup_confirmed=False)["state"] == "insufficient"
    event(client, sid, "failed", 3, None)
    assert assess(client, plan)["state"] == "blocked"
    event(client, sid, "done", 4, None)
    event(client, sid, "failed", 5)
    assert assess(client, plan)["counts"]["failed"] == 1
    event(client, sid, "passed", 6)
    assert assess(client, plan)["state"] == "insufficient"
    event(client, sid, "done", 7, None)
    retry = assess(client, plan)
    assert retry["state"] == "needs_review" and retry["counts"]["review"] == 1
    manual = retry["behaviors"][0]["members"][0]
    assert manual["first_failure"] == 5 and manual["event"] == 6


def test_scope_cannot_hide_missing_or_duplicate_members(db, client):
    sid = sheet(client)
    args = dict(sheet_id=sid, pending=["优惠核销","撤销"])
    before = review(client, **args)
    payload = dict(scope=dict(BASE, **args), confirm_key=before["review_key"], targets_confirmed=True)
    group = dict(label="合并", keys=["pending:1", "manual:1"])
    for invalid in ([group,group], [dict(group, keys=["manual:1","manual:1"])],
                    [dict(group, keys=["manual:1","web:1"])]):
        assert client.post(URL+"scope", json=dict(payload, groups=invalid)).status_code == 422
    assert client.post(URL+"scope", json=dict(payload, targets_confirmed=False)).status_code == 409
    plan = lock(client, [group], **args)
    event(client, sid, "passed", 1)
    event(client, sid, "not_needed", 2, None)
    out = assess(client, plan)
    assert out["counts"]["missing"] == 2 and out["total"] == 2
    plan["members"].pop()
    assert client.post(URL+"assess", json={"plan":plan,"observed_build":"rc-12"}).status_code == 409


@pytest.mark.parametrize("bad", [
    {}, {"sheet_id":1, "build":"other"}, {"sheet_id":1, "project_id":2}, {"sheet_id":1, "environment":"other"},
    {"pending":[" A ", "Ａ"]}, {"pending":["token=no-echo"]}, {"pending":["验票"], "owner":"https://no-echo"},
    {"web_suite_id":1}, {"pending":["待测"], "web_environment_id":1}, {"pending":["验票"], "project_id":True},
])
def test_invalid_scope_and_safe_error(db, client, bad):
    sheet(client)
    res = client.post(URL+"scope", json={"scope":dict(BASE, **bad)})
    assert res.status_code in {400, 404, 409, 422}
    assert "no-echo" not in res.text


def test_api_only_exact_plan_no_sensitive_names_and_no_old_success(db, client):
    case = add_case(db, name="token=no-echo")
    db.commit()
    api = freeze(client, [case]).json()
    assert client.post(URL+"scope", json={"scope":dict(BASE, api=api, build="rc-13")}).status_code == 409
    plan = lock(client, api=api)
    assert "no-echo" not in str(plan)
    execute(db, case, plan=freeze(client, [case]).json())
    assert assess(client, plan)["counts"]["missing"] == 1
    first = execute(db, case, "failed", plan=api)
    assert assess(client, plan)["state"] == "blocked"
    last = execute(db, case, plan=api)
    out = assess(client, plan)
    member = out["behaviors"][0]["members"][0]
    assert member["first_failure"] == first.id and member["execution_id"] == last.id
    assert member["result_id"] == last.results[0].id and out["state"] == "needs_review"
    case.version += 1
    db.commit()
    assert assess(client, plan)["state"] == "insufficient"


def test_removed_sheet_cannot_disappear_from_frozen_scope(db, client):
    sid = sheet(client)
    plan = lock(client, sheet_id=sid)
    db.get(ReviewWorksheet,sid).deleted_at = datetime.utcnow()
    db.commit()
    out = assess(client, plan)
    assert out["counts"]["missing"] == 1 and out["state"] == "insufficient"


def test_web_requires_review_and_bound_run_no_ordinary_retry(db, client, monkeypatch):
    opts = web(db, monkeypatch)
    draft = review(client, **opts)
    plan = lock(client, **opts)
    for change in (dict(observed_build="wrong"), dict(confirmed=False)):
        data = dict(plan=plan, observed_build="rc-12", confirmed=True)
        assert client.post(URL+"web", json={**data, **change}).status_code == 409
    assert db.query(E2ERun).count() == 0
    run = launch(client, db, plan)
    finish(db, run, "failed")
    ordinary = service.create_run(db, 1, 1, config=run.config_snapshot, retry_of=run, trigger_type="retry")
    assert "delivery" not in ordinary.config_snapshot
    finish(db, ordinary)
    assert assess(client, plan)["state"] == "blocked"
    retry = launch(client, db, plan)
    finish(db, retry)
    result = assess(client, plan)
    assert result["state"] == "needs_review"
    assert result["behaviors"][0]["members"][0]["first_failure"] == run.id
    db.get(E2EEnvironment, 1).base_url = "http://localhost:9111"
    db.commit()
    data = dict(scope=dict(BASE,**opts), confirm_key=draft["review_key"], targets_confirmed=True)
    assert client.post(URL+"scope", json=data).status_code == 409
    assert client.post(URL+"web", json=dict(plan=plan,observed_build="rc-12",confirmed=True)).status_code == 409
    assert assess(client, plan)["state"] == "insufficient"


@pytest.mark.parametrize("change", ["skipped", "partial", "snapshot", "interrupted", "step", "cleanup", "time", "build", "mode"])
def test_incomplete_web_and_each_phase_remain_visible(db, client, monkeypatch, change):
    opts = web(db, monkeypatch, multiple=True, skipped=change=="skipped")
    plan = lock(client, **opts)
    run = launch(client, db, plan)
    finish(db, run, partial=change=="partial")
    if change == "snapshot": run.scenario_snapshot = run.scenario_snapshot[1:]
    if change == "interrupted": run.status = "interrupted"
    if change == "step": db.query(E2EStepResult).first().status = "skipped"
    if change == "cleanup": db.add(E2EStepResult(run_id=run.id, action="cleanup:result", status="failed"))
    if change == "time": run.finished_at = None
    if change == "build": run.config_snapshot = dict(run.config_snapshot, delivery={**run.config_snapshot["delivery"], "build":"wrong"})
    if change == "mode": run.execution_mode = "smoke"
    db.commit()
    out = assess(client, plan)
    assert out["state"] in {"insufficient","blocked"}
    assert out["counts"]["passed"] == 0
    assert out["total"] == (2 if change=="skipped" else 1)
    assert out["behaviors"][0]["members"][0]["phases"] == ["setup","main"]


def test_web_failure_is_not_attributed_to_healthy_sibling(db, client, monkeypatch):
    opts = web(db, monkeypatch, skipped=True)
    db.get(E2EScenario,2).enabled = True
    db.commit()
    plan = lock(client, **opts)
    first = launch(client, db, plan)
    finish(db, first)
    first.status, first.failed_count, first.passed_count = "failed", 1, 1
    for step in db.query(E2EStepResult).filter_by(run_id=first.id, scenario_id=2):
        step.status = "failed"
    db.commit()
    latest = launch(client, db, plan)
    finish(db, latest)
    report = assess(client, plan)
    healthy, broken = [b["members"][0] for b in report["behaviors"]]
    assert not healthy["first_failure"] and healthy["status"] == "passed"
    assert report["state"] == "needs_review" and report["counts"]["review"] == 1
    assert broken["first_failure"] == first.id and broken["status"] == "review"


def test_web_cancel_before_any_step_followed_by_success_still_needs_review(db, client, monkeypatch):
    opts = web(db, monkeypatch)
    plan = lock(client, **opts)
    first = launch(client, db, plan)
    first.status, first.finished_at = "cancelled", datetime.utcnow()
    db.commit()
    latest = launch(client, db, plan)
    finish(db, latest)
    report = assess(client, plan)
    row = report["behaviors"][0]["members"][0]
    assert report["state"] == "needs_review" and row["status"] == "review"
    assert not row["first_failure"] and row["interrupted_run"] == first.id


@pytest.mark.parametrize("kind", [E2EEnvironment,E2ESuite,E2EScenario])
@pytest.mark.parametrize("pid",[2,None])
def test_foreign_or_unassigned_web_asset_cannot_be_used(db, client, monkeypatch, kind, pid):
    opts = web(db,monkeypatch)
    db.get(kind,1).project_id=pid
    db.commit()
    res = client.post(URL+"scope", json={"scope":dict(BASE,**opts)})
    assert res.status_code == 409 and "private detail" not in res.text


def test_web_changed_ref_versions_and_write_risk_auditable(db, client, monkeypatch):
    opts = web(db,monkeypatch)
    scenario = db.get(E2EScenario, 1)
    scenario.current_version = 3
    scenario.requires_write = True
    db.commit()
    row = review(client, **opts)["members"][0]
    assert row["version"] == 3 and row["ref_versions"] == [1] and row["writes"] is True
    db.get(E2EEnvironment,1).isolated = False
    db.commit()
    assert client.post(URL + "scope", json={"scope":dict(BASE,**opts)}).status_code == 409

@pytest.mark.parametrize("damage", [
    {"outcome_code": None}, {"outcome_code": False}, {"case_version": True}, {"case_version": 1.0},
])
def test_delivery_needs_valid_frozen_result_fields(db, client, damage):
    case = add_case(db)
    db.commit()
    api = freeze(client, [case]).json()
    plan = lock(client, api=api)
    run = execute(db, case, plan=api, version=damage.get("case_version", 1))
    result = run.results[0]
    result.request_snapshot = {**result.request_snapshot, **damage}
    db.commit()
    db.refresh(result)
    assert type(result.request_snapshot["case_version"]) is type(damage.get("case_version", 1))
    assessed = assess(client, plan)
    assert assessed["state"] == "insufficient"
    assert assessed["counts"]["passed"] == 0


def test_delivery_cannot_launch_with_legacy_missing_web_locator(db, client, monkeypatch):
    opts = web(db, monkeypatch)
    db.get(E2EScenario, 1).steps = [{"action": "assert_text", "expected": "private detail"}]
    db.commit()
    result = client.post(URL + "scope", json={"scope": dict(BASE, **opts)})
    assert result.status_code == 409 and "private detail" not in result.text
    assert not db.query(E2ERun).count()
