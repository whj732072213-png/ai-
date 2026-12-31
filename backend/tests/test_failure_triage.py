"""登记 123 · 本地证据先行。故障、缺陷、定位器修改均须明确区分。"""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from app.e2e import ai, probe
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, ReviewRecord, Project
from app.runner.assertion_diagnostics import KEY
from tests.test_p0_candidate import client, execute
from tests.test_p0_evidence import add_case, db

ROOT = "/api/reports/failures/"
PRIVATE = "NO-ECHO-9911"


def api(db, case=None, *, status="failed", reason="PATH_MISSING", project=1, version=1, http=200):
    case = case or add_case(db)
    run = execute(db, case, status, project=project, version=version)
    row = run.results[0]
    row.error_message = PRIVATE
    row.response_snapshot = {
        "body": PRIVATE,
        "status_code": http,
        KEY: {
            "version": 1,
            "failed_total": 1,
            "items": [
                {
                    "reason": reason,
                    "assertion": 2,
                    "path": "$." + PRIVATE,
                    "actual": {"state": "visible", "value": PRIVATE},
                }
            ],
        },
    }
    db.commit()
    return dict(kind="api", project_id=project, run_id=run.id, result_id=row.id)


def web(db, code="E2E_001", *, status="failed", sid=1, version=1, phase="main", action="assert_visible"):
    if not db.get(E2EEnvironment, 1):
        db.add(
            E2EEnvironment(
                id=1,
                project_id=1,
                code="stage",
                name="stage",
                base_url="http://127.0.0.1:1",
                isolated=True,
                auth_config={"username": PRIVATE},
            )
        )
    scene = db.get(E2EScenario, sid)
    if not scene:
        scene = E2EScenario(
            id=sid,
            name=PRIVATE,
            code="check-" + str(sid),
            project_id=1,
            review_status="approved",
            steps=[
                {"action": "navigate", "url": "/receipts"},
                {"action": action, "target": {"type": "test_id", "value": "save-receipt"}},
            ],
        )
        db.add(scene)
        db.flush()
    run = E2ERun(
        project_id=1,
        environment_id=1,
        status=status,
        total_count=1,
        failed_count=1,
        error_summary=PRIVATE,
        started_at=datetime.utcnow(),
        finished_at=datetime.utcnow(),
        scenario_snapshot=[
            {"scenario_id": sid, "version": version, "phase": phase, "steps": deepcopy(scene.steps)}
        ],
    )
    db.add(run)
    db.flush()
    step = E2EStepResult(
        run_id=run.id,
        scenario_id=sid,
        scenario_version=version,
        phase=phase,
        action=action,
        step_index=1,
        error_message=PRIVATE,
        error_code=code,
        status=status,
    )
    db.add(step)
    db.commit()
    return dict(kind="web", project_id=1, run_id=run.id, result_id=step.id)


def diagnose(client, ref, **extra):
    result = client.post(ROOT + "inspect", json={**ref, **extra})
    assert result.status_code == 200, result.text
    assert PRIVATE not in result.text and "127.0.0.1" not in result.text
    detail = result.json()
    for key in ("run_id", "kind", "project_id", "result_id"):
        if ref.get(key):
            assert detail[key] == ref[key]
    assert detail["facts"] and detail["checks"]
    return detail


def association(client, ref, code="QA-37", revision=0, **changes):
    body = dict(**ref, defect=code, expected_revision=revision, reviewer="复核人", confirmed=True)
    return client.post(ROOT + "link", json={**body, **changes})


def test_api_matches_only_real_failure_with_same_case_project_reason_and_status(db, client):
    case = add_case(db)
    older = api(db, case, version=2)
    current = api(db, case)
    assert not diagnose(client, older)["history"]  # 不把后来的记录当历史
    assert not diagnose(client, current)["history"][0]["defect"]
    assert association(client, older).status_code == 200
    inspect = diagnose(client, current)
    assert inspect["history"][0]["defect"] == "QA-37"
    assert inspect["history"][0]["run_id"] == older["run_id"]
    assert inspect["history"][0]["version"] == 2 and inspect["version"] == 1
    assert inspect["code"] == "PATH_MISSING" and inspect["step"] == 1
    for ref in (
        api(db),
        api(db, case, reason="VALUE_MISMATCH"),
        api(db, case, project=2),
        api(db, case, http=500),
    ):
        assert not diagnose(client, ref)["history"]


def test_link_confirmation_retraction_audit_and_optimistic_revision(db, client):
    ref = web(db)
    first = association(client, ref)
    assert first.status_code == 200
    rev = first.json()["revision"]
    assert rev > 0 and first.json()["defect"] == "QA-37"
    assert association(client, ref, code="BUG-123").status_code == 409
    assert association(client, ref, code=None, revision=rev).status_code == 200
    assert diagnose(client, ref)["defect"] is None
    more = diagnose(client, web(db))
    assert more["history"][0]["defect"] is None
    records = db.query(ReviewRecord).order_by(ReviewRecord.id).all()
    assert [r.action for r in records] == ["link_defect", "unlink_defect"]
    assert all(r.target_type == "web_failure" and PRIVATE not in str(r.after) for r in records)
    assert db.get(E2ERun, ref["run_id"]).status == "failed"


@pytest.mark.parametrize(
    "bad",
    [
        {"confirmed": False},
        {"reviewer": ""},
        {"defect": "https://" + PRIVATE},
        {"defect": "token=" + PRIVATE},
        {"defect": "13800000000"},
        {"expected_revision": True},
        {"defect": "<script>"},
        {"project_id": 2},
    ],
)
def test_reject_unsafe_and_wrong_scope_links(db, client, bad):
    ref = api(db)
    res = association(client, ref, **bad)
    assert res.status_code in {400, 404, 409, 422}
    assert PRIVATE not in res.text
    assert db.query(ReviewRecord).count() == 0


def test_refuses_success_in_progress_and_wrong_run_or_hidden_scope(db, client):
    good = api(db, status="passed")
    bad = api(db)
    w = web(db)
    for ref in (
        good,
        dict(good, result_id=bad["result_id"]),
        dict(bad, project_id=2),
        dict(w, result_id=999),
    ):
        assert client.post(ROOT + "inspect", json=ref).status_code in {400, 404, 409}
    db.get(E2ERun, w["run_id"]).status = "running"
    db.commit()
    assert client.post(ROOT + "inspect", json=w).status_code == 409
    db.get(Project, 1).status = "archived"
    db.commit()
    assert association(client, bad).status_code in {404, 409}
    assert db.query(ReviewRecord).count() == 0


def test_web_history_is_same_phase_operation_and_step_not_just_scenario(db, client):
    source = web(db)
    association(client, source, code="WEB-28")
    web(db, code="E2E_002")
    web(db, phase="setup")
    web(db, sid=2)
    web(db, action="click")
    last = web(db)
    out = diagnose(client, last)
    assert out["code"] == "E2E_001" and "定位" in out["title"]
    assert len(out["history"]) == 1 and out["history"][0]["defect"] == "WEB-28"
    assert out["history"][0]["result_id"] == source["result_id"]
    assert out["locator"]["available"]


def test_model_off_by_default_explicit_safe_metadata_only_and_graceful_fallback(db, client, monkeypatch):
    ref = api(db)
    observed = []

    def boom(system, user, schema, **kwargs):
        observed.append(user)
        raise RuntimeError("password=" + PRIVATE)

    monkeypatch.setattr(ai, "call_structured", boom)
    base = diagnose(client, ref)
    assert not observed and base["model"] is None
    out = diagnose(client, ref, use_model=True)
    assert len(observed) == 1 and PRIVATE not in observed[0] and "PATH_MISSING" in observed[0]
    assert out["degraded"] and out["checks"] == base["checks"]

    def answer(system, user, schema, **kwargs):
        return (
            schema(
                summary="先查契约",
                recommendation="核对字段是否改名",
                failure_category="ASSERTION",
                confidence=0.8,
                evidence=[PRIVATE],
            ),
            False,
        )

    monkeypatch.setattr(ai, "call_structured", answer)
    out = diagnose(client, ref, use_model=True)
    assert out["model"]["summary"] == "先查契约" and not out["degraded"]


def test_whole_web_ai_context_and_error_have_no_raw_text_even_on_fallback(db, client, monkeypatch, tmp_path):
    from app.e2e import paths

    ref = web(db)
    seen = []
    monkeypatch.setattr(paths, "run_dir", lambda i: tmp_path)
    (tmp_path / "result.json").write_text(
        '{"scenarios":[{"events":{"network":[{"url":"' + PRIVATE + '"}]}}]}'
    )

    def failed(system, user, schema, **kwargs):
        seen.append(user)
        raise ValueError(PRIVATE)

    monkeypatch.setattr(ai, "call_structured", failed)
    res = client.post(f"/api/e2e/runs/{ref['run_id']}/analyze-failure")
    assert res.status_code == 200 and seen and "E2E_001" in seen[0]
    assert PRIVATE not in seen[0] + res.text
    data = res.json()
    assert data["degraded"] and data["analysis"]["evidence"]
    assert "定位" in data["analysis"]["recommendation"]
    assert db.get(E2ERun, ref["run_id"]).analysis is None


def fake_probe(monkeypatch, new_count=1, old_count=0, changed=False):
    hits = []

    def collect(scenario, env, requested_url=None, **options):
        hits.append(options)
        assert env.id == 1
        checks = []
        for item in options["locators"]:
            old = item["target"].get("value") == "save-receipt"
            n = old_count if old else new_count
            checks.append(
                dict(
                    phase="main",
                    index=item["index"],
                    action=item["action"],
                    locator=item["target"],
                    visible=n > 0,
                    match_count=n,
                    status="verified" if n == 1 else "not_found" if n == 0 else "multiple",
                )
            )
        return dict(
            status="FAILED",
            page=dict(
                url="http://127.0.0.1:1/" + ("other" if changed else "receipts"),
                elements=[
                    dict(tag="button", visible=True, data_testid="save-receipt-now", text="保存"),
                    dict(tag="button", visible=True, data_testid="other", text="删除"),
                    dict(tag="button", visible=True, data_testid="token=" + PRIVATE, text=PRIVATE),
                    dict(tag="button", visible=False, data_testid="save-receipt-hidden", text=PRIVATE),
                ],
            ),
            checks=checks,
            dom_excerpt=PRIVATE,
        )

    monkeypatch.setattr(probe, "run_probe", collect)
    return hits


def suggest(client, ref):
    local = diagnose(client, ref)
    assert local["locator"]["available"]
    data = dict(**ref, source=local["locator"]["source"], confirmed=True)
    res = client.post(ROOT + "locators", json=data)
    assert res.status_code == 200 and PRIVATE not in res.text, res.text
    return data, res.json()


def test_probe_only_visible_corresponding_candidate_rechecks_then_previews_no_asset_write(
    db, client, monkeypatch
):
    ref = web(db)
    before = deepcopy(db.get(E2EScenario, 1).steps)
    hits = fake_probe(monkeypatch)
    payload, out = suggest(client, ref)
    assert len(hits) == 1 and len(out["choices"]) == 1
    candidate = out["choices"][0]
    assert candidate["target"] == {"type": "test_id", "value": "save-receipt-now"}
    assert (
        client.post(
            ROOT + "locators",
            json=dict(payload, choice=dict(candidate, target={"type": "css", "name": "#other"})),
        ).status_code
        == 409
    )
    res = client.post(ROOT + "locators", json=dict(payload, choice=candidate))
    assert res.status_code == 200 and len(hits) == 2 and PRIVATE not in res.text
    ticket = res.json()["preview"]
    assert ticket["target"] == candidate["target"] and ticket["step_index"] == 1
    checked = client.post(ROOT + "preview", json={"preview": ticket})
    assert checked.status_code == 200 and checked.json()["target"] == candidate["target"]
    assert len(hits) == 2  # 进入编辑器只读验证，不发新请求
    scene = db.get(E2EScenario, 1)
    assert scene.steps == before and scene.review_status == "approved" and scene.current_version == 1
    assert db.query(E2ERun).count() == 1 and not db.query(ReviewRecord).count()
    assert client.post(ROOT + "preview", json={"preview": dict(ticket, step_index=0)}).status_code == 409
    scene.current_version = 3
    db.commit()
    assert client.post(ROOT + "preview", json={"preview": ticket}).status_code == 409


@pytest.mark.parametrize(
    "change",
    [
        "multiple",
        "missing",
        "redirect",
        "recovered",
        "version",
        "changed_target",
        "stale",
        "approval",
        "expiry",
    ],
)
def test_probe_never_proposes_invalid_or_drifted_repair(db, client, monkeypatch, change):
    ref = web(db)
    fake_probe(monkeypatch)
    payload, out = suggest(client, ref)
    choice = out["choices"][0]
    calls = fake_probe(
        monkeypatch,
        new_count=2 if change == "multiple" else 0 if change == "missing" else 1,
        old_count=1 if change == "recovered" else 0,
        changed=change == "redirect",
    )
    if change == "version":
        db.get(E2EScenario, 1).current_version = 2
    if change == "changed_target":
        db.get(E2EEnvironment, 1).base_url = "http://127.0.0.1:9"
    if change == "stale":
        db.get(E2EScenario, 1).deleted_at = datetime.utcnow()
    if change == "approval":
        db.get(E2EScenario, 1).review_status = "draft"
    if change == "expiry":
        from app.e2e import locator_advice

        monkeypatch.setattr(locator_advice, "_now", lambda: datetime.utcnow() + timedelta(hours=1))
    db.commit()
    res = client.post(ROOT + "locators", json=dict(payload, choice=choice))
    assert res.status_code in {400, 404, 409} and PRIVATE not in res.text
    if change in ("stale", "version", "approval", "changed_target", "expiry"):
        assert calls == []
    assert db.get(E2EScenario, 1).steps[1]["target"]["value"] == "save-receipt"


@pytest.mark.parametrize(
    "change",
    [
        "moved",
        "isolation",
        "not_locator",
        "mixed",
        "disabled",
        "version",
        "hidden",
        "scope",
        "nth",
        "cleanup",
    ],
)
def test_locator_guard_is_closed_when_scope_is_ambiguous(db, client, monkeypatch, change):
    ref = web(
        db,
        code="E2E_006" if change == "not_locator" else "E2E_001",
        action="assert_hidden" if change == "hidden" else "assert_visible",
    )
    scene = db.get(E2EScenario, 1)
    site = db.get(E2EEnvironment, 1)
    run = db.get(E2ERun, ref["run_id"])
    if change == "isolation":
        site.isolated = False
    if change == "moved":
        site.project_id = 2
    if change == "mixed":
        scene.project_id = None
    if change == "disabled":
        site.enabled = False
    if change == "version":
        scene.current_version += 1
    if change == "cleanup":
        db.get(E2EStepResult, ref["result_id"]).action = "cleanup:click"
    if change in ("nth", "scope"):
        scene.steps = [
            scene.steps[0],
            dict(
                scene.steps[1],
                **({"match": "nth", "index": 2} if change == "nth" else {"scope": {"type": "row"}}),
            ),
        ]
        run.scenario_snapshot = [dict(run.scenario_snapshot[0], steps=deepcopy(scene.steps))]
    db.commit()
    hits = fake_probe(monkeypatch)
    out = diagnose(client, ref)
    assert not out["locator"]["available"] and out["locator"]["reason"]
    res = client.post(ROOT + "locators", json=dict(**ref, source="a" * 64, confirmed=True))
    assert res.status_code in {400, 404, 409}
    assert not hits


def test_empty_ui_fields_are_compatible_but_unknown_fields_never_flow_into_choices(db, client, monkeypatch):
    ref = web(db)
    scene = db.get(E2EScenario, 1)
    run = db.get(E2ERun, ref["run_id"])
    old = scene.steps[1]
    scene.steps = [scene.steps[0], dict(old, target=dict(old["target"], role="", name=""))]
    run.scenario_snapshot = [dict(run.scenario_snapshot[0], steps=deepcopy(scene.steps))]
    db.commit()
    fake_probe(monkeypatch)
    assert suggest(client, ref)[1]["choices"]
    scene.steps = [scene.steps[0], dict(old, target=dict(old["target"], other=PRIVATE))]
    run.scenario_snapshot = [dict(run.scenario_snapshot[0], steps=deepcopy(scene.steps))]
    db.commit()
    assert not diagnose(client, ref)["locator"]["available"]


@pytest.mark.parametrize("reason,assertion", [(None, 1), ("PATH_MISSING", 0), ("DETAIL_UNAVAILABLE", 1)])
def test_no_history_from_success_http_or_unusable_assertion(db, client, reason, assertion):
    from app.models import ExecutionResult

    case = add_case(db)
    older, current = [api(db, case, reason=reason) for _ in range(2)]
    for ref in (older, current):
        row = db.get(ExecutionResult, ref["result_id"])
        value = deepcopy(row.response_snapshot)
        value[KEY]["items"][0]["assertion"] = assertion
        row.response_snapshot = value
    db.commit()
    assert association(client, older).status_code == 200
    out = diagnose(client, current)
    assert not out["history"] and out["code"] == "UNKNOWN"
    assert [s for s in out["facts"] if "HTTP" in s] == ["HTTP 200"]


def test_http_error_reason_without_assertion_only_counts_once(db, client):
    case = add_case(db)
    old, current = [api(db, case, http=503, reason=None) for _ in range(2)]
    out = diagnose(client, current)
    assert out["history"][0]["result_id"] == old["result_id"]
    assert out["code"] == "HTTP_503" and [s for s in out["facts"] if "HTTP" in s] == ["HTTP 503"]


def test_repeated_api_step_does_not_borrow_other_occurrences(db, client):
    from app.models import Execution, ExecutionResult

    case, other = add_case(db), add_case(db)

    def failure(first):
        ref = api(db, first)
        run = db.get(Execution, ref["run_id"])
        run.execution_mode, run.case_ids, run.total = "sequence", [first.id, case.id], 2
        row = run.results[0]
        result = ExecutionResult(
            execution_id=run.id,
            case_id=case.id,
            status="failed",
            request_snapshot=deepcopy(row.request_snapshot),
            response_snapshot=deepcopy(row.response_snapshot),
        )
        db.add(result)
        db.commit()
        return {**ref, "result_id": result.id}

    old = failure(case)
    failure(other)
    out = diagnose(client, failure(case))
    assert out["step"] == 2 and out["occurrence"] == 2
    assert [r["result_id"] for r in out["history"]] == [old["result_id"]]


def test_loop_history_requires_matching_sub_step(db, client):
    def failure(sub_index):
        ref = web(db)
        step = db.get(E2EStepResult, ref["result_id"])
        step.round = 2
        step.actual = {"sub_index": sub_index, "value": PRIVATE} if sub_index is not None else {}
        db.commit()
        return ref

    older = failure(0)
    failure(1)
    failure(None)
    assert not diagnose(client, failure(None))["history"]
    out = diagnose(client, failure(0))
    assert [r["result_id"] for r in out["history"]] == [older["result_id"]]
    assert "子步骤 1" in " ".join(out["facts"])


@pytest.mark.parametrize("change", ["changed_before_inspection", "unknown_start"])
def test_probe_never_opens_reconfigured_site_or_unverifiable_history(db, client, monkeypatch, change):
    ref = web(db)
    if change == "changed_before_inspection":
        db.get(E2EEnvironment, 1).base_url = "http://127.0.0.1:9"
    else:
        db.get(E2ERun, ref["run_id"]).started_at = None
    db.commit()
    calls = fake_probe(monkeypatch)
    out = diagnose(client, ref)
    assert not out["locator"]["available"] and "环境" in out["locator"]["reason"]
    assert (
        client.post(ROOT + "locators", json=dict(**ref, source="0" * 64, confirmed=True)).status_code == 409
    )
    assert not calls


@pytest.mark.parametrize(
    "address, target",
    [
        ("/receipts", "http://127.0.0.1:1/receipts"),
        ("receipts", "http://127.0.0.1:1/orders/receipts"),
        ("//elsewhere.test/path", None),
        ("/receipts?auth=test", None),
        ("/receipts", None),
    ],
)
def test_check_matches_real_runner_navigation_and_rejects_conditional_or_external(
    db, client, address, target
):
    from app.e2e import locator_advice
    from app.reports import failure_facts, triage

    ref = web(db)
    scene = db.get(E2EScenario, 1)
    env = db.get(E2EEnvironment, 1)
    env.base_url = "http://127.0.0.1:1/orders/"
    navigate = {"action": "navigate", "url": address}
    if address == "/receipts" and target is None:
        navigate["when"] = {"condition": "visible"}
    scene.steps = [navigate, scene.steps[1]]
    run = db.get(E2ERun, ref["run_id"])
    run.scenario_snapshot = [dict(run.scenario_snapshot[0], steps=deepcopy(scene.steps))]
    db.flush()
    run.started_at = datetime.utcnow()
    db.commit()
    info = failure_facts.inspect(db, triage.FailureRef(**ref))
    if not target:
        assert not diagnose(client, ref)["locator"]["available"]
    else:
        assert locator_advice._scope(db, info)[-2] == target

@pytest.mark.parametrize("slot", ["version", "failed_total", "assertion"])
def test_invalid_boolean_diagnostic_never_matches_history(db, client, slot):
    from sqlalchemy.orm.attributes import flag_modified
    from app.models import ExecutionResult

    case = add_case(db)
    older, current = [api(db, case) for _ in range(2)]
    for ref in (older, current):
        row = db.get(ExecutionResult, ref["result_id"])
        value = deepcopy(row.response_snapshot)
        target = value[KEY]["items"][0] if slot == "assertion" else value[KEY]
        target[slot] = True
        row.response_snapshot = value
        # Python 的 True 与 1 比较相等。确保写入的确实是布尔值。
        flag_modified(row, "response_snapshot")
        db.flush()
        db.refresh(row)
        saved = row.response_snapshot[KEY]
        assert (saved["items"][0] if slot == "assertion" else saved)[slot] is True
    db.commit()
    assert association(client, older).status_code == 200
    out = diagnose(client, current)
    assert not out["history"] and out["code"] == "UNKNOWN"
