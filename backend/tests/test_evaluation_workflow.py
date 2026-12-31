"""从选样到待办的用户操作。用真实的 SQLite 查询和 API 验证范围。"""

from datetime import datetime

import pytest

from app.models import Document, EvaluationRun, EvaluationSampleResult, Requirement, TestCase, TestPoint
from tests.test_evaluation_truth import env, _make_case, _run, _seed


def candidates(client, pid, target="functional_testcase", **params):
    result = client.get("/api/evaluations/candidates", params={"project_id": pid, "target_type": target, **params})
    assert result.status_code == 200, result.text
    return result.json()


def test_search_and_pick_across_pages(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    with factory() as db:
        for n in range(637):
            db.add(TestCase(project_id=pid, requirement_id=rid, test_point_id=point, name=f"舱位_{n}%",
                            case_type="functional", status="draft" if n == 0 else "approved", level=f"P{n % 3}"))
        db.commit()
    _make_case(factory, pid, rid, point, stale=True)
    _make_case(factory, pid, rid, point, deleted_at=datetime.utcnow())
    with factory() as db:
        db.add(TestCase(project_id=pid, test_point_id=point, name="接口", case_type="api"))
        db.commit()
    _make_case(factory, *_seed(factory, "另一项目"))
    page = candidates(client, pid, page=32, size=20)
    assert page["total"] == 637 and len(page["items"]) == 17
    last = page["items"][-1]
    assert set(last) == {"title", "id", "priority", "status"}
    assert candidates(client, pid, q="位_636%")["items"] == [last]
    assert candidates(client, pid, q=f"#{last['id']}")["items"] == [last]
    assert candidates(client, pid, q="_%")["total"] == 0
    assert candidates(client, pid, approved_only=True)["total"] == 636
    assert candidates(client, pid, priority="P0")["total"] == 213
    assert candidates(client, pid, "api_testcase")["total"] == 1
    first = candidates(client, pid, size=500)
    rest = candidates(client, pid, size=500, page=2)
    assert len({r["id"] for r in first["items"] + rest["items"]}) == 637
    draw = candidates(client, pid, size=200, shuffle=True, priority="P0", approved_only=True)
    assert draw["total"] == 212 and len({r["id"] for r in draw["items"]}) == 200
    assert all(r["priority"] == "P0" and r["status"] == "approved" for r in draw["items"])


@pytest.mark.parametrize("target", ["functional_testcase", "requirement", "testpoint"])
def test_scope_preview_and_exact_submit(env, target):
    client, factory = env
    pid, rid, point = _seed(factory)
    _make_case(factory, pid, rid, point)
    with factory() as db:
        db.add(Document(id=1, name="退票", project_id=pid, raw="示例", content_hash="x"))
        db.commit()
    scope = dict(source_type="document", source_ref="doc:1")
    result = candidates(client, pid, target, **scope)
    assert result["total"] == 1
    item = result["items"][0]
    payload = dict(project_id=pid, target_type=target, **scope, exact_selection=True, case_ids=[item["id"]])
    assert client.post("/api/evaluations/runs", json=payload).json()["total_samples"] == 1
    for invalid in ([], [item["id"], 99999]):
        assert client.post("/api/evaluations/runs", json={**payload, "case_ids": invalid}).status_code == 400
    with factory() as db:
        db.get({"functional_testcase": TestCase, "requirement": Requirement, "testpoint": TestPoint}[target], item["id"]).stale = True
        db.commit()
    assert client.post("/api/evaluations/runs", json=payload).status_code == 400
    with factory() as db:
        assert db.query(EvaluationRun).count() == 1


def test_pending_counts_follow_human_review_and_history_search(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    cid = _make_case(factory, pid, rid, point, name="查看退款进度", expected="成功")
    second = _make_case(factory, pid, rid, point, name="可核对")
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[cid, second], name="核对航次"))
    client.post("/api/evaluations/runs", json=dict(project_id=pid, source_type="manual_selection", case_ids=[second]))
    def listing(**params):
        return client.get("/api/evaluations/runs", params=dict(project_id=pid, include_pending=True, size=1, **params)).json()
    page = listing(q="航次", status="completed")
    assert page["total"] == 1 and page["pending_counts"] == {str(run): 1}
    assert listing(source_type="sampling")["total"] == 0
    assert [r["id"] for r in listing(pending_only=True)["items"]] == [run]
    path = f"/api/evaluations/runs/{run}/samples"
    sample = client.get(path, params={"q": "退款"}).json()
    assert sample["total"] == 1
    client.patch(f"{path}/{sample['items'][0]['id']}/review", json={"human_review_status": "confirmed_issue"})
    assert listing(q=f"#{run}")["pending_counts"] == {str(run): 0}
    assert listing(pending_only=True)["total"] == 0


def test_resume_counts_completed_work_beyond_five_recent_runs(env):
    client, factory = env
    pid, _, _ = _seed(factory)
    other, _, _ = _seed(factory, "第二个项目")
    url = "/api/evaluations/overview"

    def overview(project):
        result = client.get(url, params={"project_id": project, "include_pending": True})
        assert result.status_code == 200, result.text
        return result.json()

    with factory() as db:
        def run(project, *rows, status="completed", source="manual_selection"):
            row = EvaluationRun(name="待办定位", project_id=project, status=status, source_type=source,
                                target_type="mixed", total_samples=len(rows), config_snapshot={"source_context": "原文"})
            db.add(row)
            db.flush()
            for fields in rows:
                db.add(EvaluationSampleResult(run_id=row.id, **fields))
            return row.id
        held = run(pid, {"human_review_status": "needs_info"}, {"overall_status": "failed"},
                   {"human_review_status": "confirmed_clean", "overall_status": "failed"})
        blind = run(pid, {"target_snapshot": {"blind": True, "hidden_answer": "原文"}}, source="sampling")
        for _ in range(6):
            run(pid, {"overall_status": "passed"})
        run(pid, {"overall_status": "failed"}, status="failed")
        latest = run(pid, {"overall_status": "failed"}, status="running")
        second = run(other, {"overall_status": "needs_review"})
        standalone = run(None, {"judge_results": {"status": "invalid_evidence"}})
        db.commit()

    assert "pending_samples" not in client.get(url).json()
    data = overview(pid)
    assert data["latest_run"]["id"] == latest
    assert (data["pending_runs"], data["pending_samples"]) == (2, 3)
    assert data["resume_run"]["id"] == blind and data["resume_pending"] == 1
    assert "原文" not in str(data)
    assert overview(other)["resume_run"]["id"] == second
    assert overview(-1)["resume_run"]["id"] == standalone
    assert overview(0)["pending_samples"] == 5
    assert overview(8888)["resume_run"] is None
    assert overview(8888)["pending_samples"] == 0
    with factory() as db:
        db.query(EvaluationSampleResult).filter_by(run_id=blind).update({"human_review_status": "confirmed_clean"})
        db.commit()
    data = overview(pid)
    assert data["resume_run"]["id"] == held and data["resume_pending"] == 2
    assert (data["pending_runs"], data["pending_samples"]) == (1, 2)


def test_weekly_no_duplicate_and_opt_out(env, monkeypatch):
    client, factory = env
    pid, _, _ = _seed(factory)
    monkeypatch.setattr("app.evaluation.service.call_structured", lambda *a, **kw: pytest.fail("规则抽检不应发给模型"))
    plan = client.get("/api/evaluations/sampling-plan", params={"project_id": pid}).json()
    ids = [(i["chain"], i["test_point_id" if i["chain"] == "testpoint" else "requirement_id"]) for i in plan["items"]]
    assert len(ids) == len(set(ids)) == 2
    run = client.post("/api/evaluations/sampling", json={"project_id": pid, "judge_enabled": False}).json()
    assert run["config_snapshot"]["judge"]["enabled"] is False
    assert run["total_samples"] == len(ids)


def test_weekly_even_clean_samples_still_require_a_person(env):
    client, factory = env
    pid, _, _ = _seed(factory)
    run = client.post("/api/evaluations/sampling", json={"project_id": pid, "judge_enabled": False}).json()
    base = "/api/evaluations/runs"
    path = f"{base}/{run['id']}"

    def check(remaining):
        report = client.get(path + "/report").json()
        assert report["review_summary"]["pending"] == remaining
        samples = client.get(path + "/samples?review_filter=pending").json()
        assert samples["total"] == remaining
        page = client.get(base, params={"project_id": pid, "pending_only": True, "include_pending": True}).json()
        assert page["pending_counts"] == ({str(run["id"]): remaining} if remaining else {})
        return samples["items"]

    samples = check(run["total_samples"])
    assert any(row["overall_status"] == "passed" for row in samples)
    for index, row in enumerate(samples, start=1):
        saved = client.patch(f"{path}/samples/{row['id']}/review", json={"human_review_status": "confirmed_clean"})
        assert saved.status_code == 200
        check(len(samples) - index)


def test_duplicate_signals_consistent_with_inbox_and_compare(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    ids = [_make_case(factory, pid, rid, pt, name="查询受理进度", expected="状态为通过") for _ in range(2)]
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=ids))
    path = f"/api/evaluations/runs/{run}"
    report = client.get(path + "/report").json()
    assert report["review_summary"]["pending"] == 1
    assert report["sample_counts"]["passed"] == 1
    assert report["quality_conclusion"]["code"] == "issues_found"
    assert report["metric_summary"]["duplicate_detection"]["numerator"] == 1
    sample = client.get(path + "/samples", params={"review_filter": "pending"}).json()["items"][0]
    assert sample["issue_codes"] == ["duplicate_candidate"]
    assert sample["target_ref"] == f"case:{ids[1]}"
    assert sample["rule_results"]["duplicate_of"] == f"case:{ids[0]}"


@pytest.mark.parametrize("expected, status", [
    ("成功", "needs_review"),
    ("系统操作成功，结果符合预期。", "needs_review"),
    ("页面显示正常，无异常。", "needs_review"),
    ("TBD", "needs_review"),
    ("符合预期，系统运行正常", "needs_review"),
    ("状态为通过", "passed"),
    ("显示“成功”", "passed"),
    ("订单状态显示为“已支付”，退款金额为 0 元。", "passed"),
    ("退款成功，余额增加 30 元", "passed"),
    ("退款金额为0", "passed"),
])
def test_verifiable_outcome_is_not_a_character_count(expected, status):
    from app.evaluation.metrics import metric_expected_verifiability
    assert metric_expected_verifiability({"expected_result": expected})["status"] == status


def test_assumptions_are_separate_from_automatic_failures(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    ids = [_make_case(factory, pid, rid, pt, name=reason, reasoning_type=reason) for reason in ("explicit", "inferred", "unknown")]
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=ids))
    path = f"/api/evaluations/runs/{run}"
    report = client.get(path + "/report").json()
    assert report["sample_counts"]["passed"] == 3
    assert report["config_snapshot"]["basis_counts"] == {"explicit":1,"inferred":1,"unknown":1}
    with factory() as db:
        db.get(TestCase, ids[2]).reasoning_type = "explicit"
        db.commit()
    response = client.get(path+"/samples", params={"basis":"unknown"}).json()
    assert response["total"] == 1 and response["items"][0]["target_snapshot"]["name"] == "unknown"


def test_duplicate_requires_matching_preconditions_and_steps():
    from app.evaluation.metrics import metric_duplicate
    case = {"name": "核对退款", "steps": ["提交", "查看进度"], "preconditions": ["已支付"], "expected_result": "进入审核"}
    variants = [case, {**case, "preconditions": ["未支付"]}, {**case, "steps": ["提交查看", "进度"]}, dict(case)]
    assert metric_duplicate(variants)["groups"] == [{"sample_index": 3, "primary_index": 0}]


def test_review_inbox_prioritizes_new_and_keeps_unknown_separate(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    ids = [_make_case(factory, pid, rid, point, name=f"核对进度 {i}", expected=("成功" if i < 2 else "已进入待确认列表"),
                      reasoning_type="unknown") for i in range(3)]
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=ids))
    path = f"/api/evaluations/runs/{run}"
    result = client.get(path + "/report").json()
    assert result["config_snapshot"]["basis_counts"]["unknown"] == 3
    assert result["review_summary"]["pending"] == 2
    assert result["review_summary"]["unreviewed_unknown"] == 3
    items = client.get(path + "/samples", params={"review_filter": "pending"}).json()["items"]
    assert len(items) == 2
    r = client.patch(f"{path}/samples/{items[0]['id']}/review", json={"human_review_status": "needs_info"})
    assert r.status_code == 200
    pending = client.get(path + "/samples", params={"review_filter": "pending", "size": 1}).json()
    assert pending["total"] == 2 and pending["items"][0]["id"] == items[1]["id"]
    assert client.get(path + "/report").json()["review_summary"]["unreviewed_unknown"] == 2
    unreviewed = client.get(path + "/samples", params={"review_filter": "unreviewed", "basis": "unknown"}).json()
    assert unreviewed["total"] == 2
    assert client.get(path + "/samples", params={"basis": "explicit"}).json()["total"] == 0


def test_recheck_shows_only_same_target_text_changes(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    cid = _make_case(factory, pid, rid, point, expected="成功")
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[cid]))
    with factory() as db:
        case = db.get(TestCase, cid)
        case.expected_result = "提交后申请进度显示待人工确认"
        case.preconditions = ["船票已支付"]
        case.version += 1
        db.commit()
    location = f"/api/evaluations/runs/{run}/recheck"
    preview = client.post(location, json={"dry_run": True}).json()
    assert preview["changed_count"] == 1 and "不能直接比较" not in preview["note"]
    new = client.post(location, json={"dry_run": False, "expected_fingerprint": preview["fingerprint"]}).json()
    base = "/api/evaluations/runs/" + str(new["id"])
    assert client.post(base + "/execute?wait=true").status_code == 200
    report = client.get(base + "/report").json()
    sample_id = report["comparison"]["items"][0]["sample_id"]
    detail = client.get(f"{base}/samples/{sample_id}").json()
    assert detail["previous_fields"] == {"expected_result": "成功", "preconditions": []}
    assert "待人工确认" in detail["target_snapshot"]["expected_result"]
    assert "previous_fields" not in client.get(base + "/samples").json()["items"][0]
    with factory() as db:
        old = db.get(EvaluationRun, run)
        old.config_snapshot = {**old.config_snapshot, "evaluator_version": 1}
        db.commit()
    assert "不能直接比较" in client.post(location, json={"dry_run": True}).json()["note"]
    assert client.get(base + "/report").json()["comparison"]["comparable"] is False
    with factory() as db:
        db.get(EvaluationRun, run).project_id = None
        db.commit()
    assert "previous_fields" not in client.get(f"{base}/samples/{sample_id}").json()


def test_reject_ambiguous_selection_and_out_of_range_ids(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    ids = [_make_case(factory, pid, rid, point, name=f"退票{i}") for i in range(2)]
    payload = dict(project_id=pid, source_type="manual_selection", exact_selection=True)
    for invalid_ids in ([ids[0], ids[0]], [0], [2**63], []):
        assert client.post("/api/evaluations/runs", json={**payload, "case_ids": invalid_ids}).status_code == 400
    for ref in ("dataset:999999999999999999999999", "dataset:0"):
        assert client.post("/api/evaluations/runs", json=dict(project_id=pid, source_type="dataset", source_ref=ref)).status_code == 400
    assert client.post("/api/evaluations/datasets", json=dict(project_id=pid, sample_limit=1, case_ids=ids)).status_code == 400
    assert client.post("/api/evaluations/datasets", json=dict(project_id=pid, case_ids=[2**63])).status_code == 400
    assert client.get("/api/evaluations/datasets", params={"project_id": pid}).json()["total"] == 0
    assert candidates(client, pid, q="#" + "9" * 256)["total"] == 0


@pytest.mark.parametrize("judge,review,want", [
    ({"findings": [{"reason": "核对依据"}]}, None, 1), ({"findings": []}, None, 0),
    ({"status": "invalid_evidence"}, None, 1), ({"status": "unavailable"}, None, 0),
    ({"status": "invalid_evidence"}, "misreport", 0), ({}, "needs_info", 1),
])
def test_history_pending_condition_agrees_with_report(env, judge, review, want):
    from app.models import EvaluationSampleResult
    client, factory = env
    pid, rid, pt = _seed(factory)
    cid = _make_case(factory, pid, rid, pt, expected="订单进入待出票列表")
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[cid]))
    with factory() as db:
        row = db.query(EvaluationSampleResult).filter_by(run_id=run).one()
        row.judge_results = judge
        row.human_review_status = review
        db.commit()
    path = "/api/evaluations/runs"
    page = client.get(path, params={"project_id": pid, "pending_only": True, "include_pending": True}).json()
    assert page["total"] == want
    assert page["pending_counts"] == ({str(run): 1} if want else {})
    assert client.get(f"{path}/{run}/report").json()["review_summary"]["pending"] == want
    assert client.get(f"{path}/{run}/samples?review_filter=pending").json()["total"] == want


def test_pending_before_upgrade_preserves_evidence_and_records_actual_rule_version(env):
    from app.evaluation.context import EVALUATOR_VERSION
    client, factory = env
    pid, rid, point = _seed(factory)
    cid = _make_case(factory, pid, rid, point, expected="系统操作成功，结果符合预期。")
    old = client.post("/api/evaluations/runs", json=dict(project_id=pid, source_type="manual_selection", case_ids=[cid])).json()
    with factory() as db:
        run = db.get(EvaluationRun, old["id"])
        original = run.config_snapshot["source_context"]
        run.config_snapshot = {**run.config_snapshot, "evaluator_version": 1}
        db.get(TestCase, cid).expected_result = "提交后进度显示待人工确认"
        db.commit()
    path = "/api/evaluations/runs/" + str(old["id"])
    assert client.post(path + "/execute?wait=true").status_code == 200
    report = client.get(path + "/report").json()
    assert report["config_snapshot"]["evaluator_version"] == EVALUATOR_VERSION
    assert report["review_summary"]["pending"] == 1
    with factory() as db:
        assert db.get(EvaluationRun, old["id"]).config_snapshot["source_context"] == original
