import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.functional import FunctionalCase, FunctionalCaseResult, generate_cases_for_points
from app.core.db import Base, get_db
from app.core.llm_client import LLMGenerationError, LLMUnavailableError
from app.main import app
from app.models import BusinessRule, Requirement, TestCase, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed(db, point_rule_refs=None, requirement_preconditions=None, requirement_clarifications=None):
    requirement = Requirement(
        document_id=1,
        module_name="请假管理",
        title="员工请假审批",
        description="员工请假需提前一天提交；超过三天需 HR 二次审批。",
        preconditions=requirement_preconditions or [],
        clarifications=requirement_clarifications or [],
        fingerprint="req-cq",
    )
    db.add(requirement)
    db.flush()
    db.add(
        BusinessRule(
            requirement_id=requirement.id,
            name="请假超过三天需二次审批",
            description="超过三天需要 HR 二次审批，未经二次审批不生效",
            rule_type="state",
            is_explicit=True,
            fingerprint="rule-cq-1",
        )
    )
    db.add(
        BusinessRule(
            requirement_id=requirement.id,
            name="请假提前一天提交",
            description="提前一天提交",
            rule_type="business",
            is_explicit=True,
            fingerprint="rule-cq-2",
        )
    )
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id,
        module_name="请假管理",
        title="请假超过三天需二次审批",
        description="超过三天触发 HR 二次审批",
        source="requirement",
        category="state",
        priority="P1",
        expected_behavior="超过三天进入 HR 二次审批",
        review_status="draft",
        fingerprint="point-cq",
        rule_refs=point_rule_refs,
    )
    db.add(point)
    db.commit()
    return point


def test_tc001_only_linked_rules_injected(monkeypatch):
    captured = {}

    def fake_call(system, user, schema, **kwargs):
        captured["user"] = user
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假超过三天提交后进入 HR 二次审批",
                    steps=["提交请假申请，时长 4 天", "主管审批通过", "检查进入 HR 待审批"],
                    expected_result="申请状态为 HR 待审批",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    rules = db.query(BusinessRule).all()
    state_rule = next(rule for rule in rules if "二次审批" in rule.name)
    point.rule_refs = [{"rule_id": state_rule.id, "name": state_rule.name, "explicit": True}]
    db.commit()

    generate_cases_for_points(db, [point.id])
    assert "请假超过三天需二次审批" in captured["user"]
    assert "请假提前一天提交" not in captured["user"], "无关规则不应注入当前测试点生成上下文"


def test_tc002_context_includes_preconditions_and_clarifications(monkeypatch):
    captured = {}

    def fake_call(system, user, schema, **kwargs):
        captured["user"] = user
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假超过三天提交后进入 HR 二次审批",
                    steps=["提交请假申请"],
                    expected_result="进入 HR 待审批状态",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(
        db,
        requirement_preconditions=["员工账号已完成 HR 资料校验"],
        requirement_clarifications=["提前一天的时分秒口径需确认"],
    )
    generate_cases_for_points(db, [point.id])
    assert "员工账号已完成 HR 资料校验" in captured["user"]
    assert "时分秒口径需确认" in captured["user"]


def test_tc003_multi_scenario_split(monkeypatch):
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="主管通过后进入 HR 待审批",
                    scenario_type="state_transition",
                    steps=["主管审批通过"],
                    expected_result="申请状态为 HR 待审批",
                ),
                FunctionalCase(
                    title="HR 通过后请假生效",
                    scenario_type="state_transition",
                    steps=["HR 审批通过"],
                    expected_result="请假生效",
                ),
                FunctionalCase(
                    title="HR 驳回后请假不生效",
                    scenario_type="state_transition",
                    steps=["HR 审批驳回"],
                    expected_result="请假不生效，状态为已驳回",
                ),
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    stats = generate_cases_for_points(db, [point.id])
    assert stats["inserted"] == 3
    cases = db.query(TestCase).filter(TestCase.test_point_id == point.id).all()
    assert {case.name for case in cases} == {"主管通过后进入 HR 待审批", "HR 通过后请假生效", "HR 驳回后请假不生效"}


def test_tc004_quality_validation_marks_needs_review(monkeypatch):
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="测试请假功能",
                    scenario_type="positive",
                    steps=["提交请假"],
                    expected_result="请假成功",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    stats = generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case.status == "needs_review"
    assert case.review_reason == "quality_issues"
    assert case.quality_issues


def test_tc005_rule_refs_and_reasoning_saved(monkeypatch):
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假超过三天提交后进入 HR 二次审批",
                    scenario_type="state_transition",
                    steps=["提交请假申请，时长 4 天", "主管审批通过"],
                    test_data={"days": 4, "applicant": "张三"},
                    expected_result="申请状态为 HR 待审批",
                    covered_rules=["请假超过三天需二次审批"],
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case.rule_refs
    assert case.scenario_type == "state_transition"
    assert case.reasoning_type in ("explicit", "inferred", "unknown")


def test_tc007_soft_deleted_case_not_matched(monkeypatch):
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假超过三天提交后进入 HR 二次审批",
                    steps=["提交请假申请"],
                    expected_result="进入 HR 待审批状态",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    case.deleted_at = __import__("datetime").datetime.utcnow()
    db.commit()

    second = generate_cases_for_points(db, [point.id])
    assert second["inserted"] == 1
    assert db.query(TestCase).filter(TestCase.test_point_id == point.id, TestCase.deleted_at.is_(None)).count() == 1


def test_tc009_same_title_different_scenario_not_merged(monkeypatch):
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="审批处理",
                    scenario_type="state_transition",
                    steps=["主管审批通过"],
                    expected_result="进入 HR 待审批",
                ),
                FunctionalCase(
                    title="审批处理",
                    scenario_type="negative",
                    steps=["主管审批驳回"],
                    expected_result="流程结束且不创建账号",
                ),
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed(db)
    stats = generate_cases_for_points(db, [point.id])
    assert stats["inserted"] == 2, "同标题不同场景不应合并"


def test_tc010_rejected_and_stale_points_skipped(monkeypatch):
    db = _session()
    rejected = _seed(db)
    rejected.review_status = "rejected"
    stale = TestPoint(
        requirement_id=rejected.requirement_id,
        module_name="请假管理",
        title="过期测试点",
        source="requirement",
        category="state",
        priority="P2",
        expected_behavior="x",
        review_status="draft",
        fingerprint="point-stale",
        stale=True,
    )
    db.add(stale)
    db.commit()

    stats = generate_cases_for_points(db, [rejected.id, stale.id])
    assert stats["skipped_by_status"] == 2
    assert len(stats["errors"]) == 2
    assert {item["error_code"] for item in stats["errors"]} == {"point_rejected", "point_stale"}
    assert db.query(TestCase).count() == 0


def test_tc013_error_codes_distinguishable(monkeypatch):
    db = _session()
    point = _seed(db)

    monkeypatch.setattr(
        "app.casegen.functional.call_structured",
        lambda *a, **k: (_ for _ in ()).throw(LLMUnavailableError("no key")),
    )
    stats = generate_cases_for_points(db, [point.id])
    assert stats["errors"][0]["error_code"] == "llm_unavailable"
    assert stats["errors"][0]["retryable"] is False

    monkeypatch.setattr(
        "app.casegen.functional.call_structured",
        lambda *a, **k: (_ for _ in ()).throw(LLMGenerationError("bad json")),
    )
    stats = generate_cases_for_points(db, [point.id])
    assert stats["errors"][0]["error_code"] == "llm_invalid_output"
    assert stats["errors"][0]["retryable"] is True


def _client(monkeypatch, call_structured_mock):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr("app.casegen.functional.call_structured", call_structured_mock)

    db = session_factory()
    requirement = Requirement(document_id=1, module_name="m", title="需求", fingerprint="fp-x")
    db.add(requirement)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, module_name="m", title="测试点", source="requirement",
        category="positive", priority="P1", expected_behavior="x", review_status="draft", fingerprint="fp-y",
    )
    db.add(point)
    db.commit()
    point_id = point.id

    try:
        yield TestClient(app), point_id, session_factory
    finally:
        app.dependency_overrides.pop(get_db, None)


def _ok_cases(system, user, schema, **kwargs):
    return FunctionalCaseResult(
        cases=[
            FunctionalCase(
                title="提交请假并进入审批",
                steps=["提交请假申请"],
                expected_result="申请状态为待审批",
            )
        ]
    ), False


def _boom(system, user, schema, **kwargs):
    raise LLMUnavailableError("no key")


@pytest.fixture()
def gen_client(monkeypatch):
    yield from _client(monkeypatch, _ok_cases)


def test_tc006_job_failed_when_all_fail(monkeypatch):
    for test_client, point_id, _ in _client(monkeypatch, _boom):
        response = test_client.post("/api/testpoints/generate-cases", json={"test_point_ids": [point_id], "wait": True})
        assert response.status_code == 200
        job = test_client.get(f"/api/jobs/{response.json()['job_id']}").json()
        assert job["status"] == "failed"


def test_tc006_job_succeeded_when_all_ok(monkeypatch):
    for test_client, point_id, _ in _client(monkeypatch, _ok_cases):
        response = test_client.post("/api/testpoints/generate-cases", json={"test_point_ids": [point_id], "wait": True})
        job = test_client.get(f"/api/jobs/{response.json()['job_id']}").json()
        assert job["status"] == "succeeded"


def test_tc008_patch_approved_case_resets_status(monkeypatch):
    for test_client, point_id, _ in _client(monkeypatch, _ok_cases):
        test_client.post("/api/testpoints/generate-cases", json={"test_point_ids": [point_id], "wait": True})
        case_id = test_client.get("/api/testcases", params={"size": 10}).json()["items"][0]["id"]
        test_client.post("/api/testcases/bulk-review", json={"ids": [case_id], "action": "approve"})
        assert test_client.get(f"/api/testcases/{case_id}").json()["status"] == "approved"

        patched = test_client.patch(
            f"/api/testcases/{case_id}",
            json={"steps": ["新步骤一", "新步骤二"], "expected_result": "状态更新为待审批", "reviewer": "e2e"},
        ).json()
        assert patched["status"] == "draft"
        assert patched["version"] == 2
        assert test_client.get(f"/api/testcases/{case_id}").json()["review_reason"] == "modified_after_approval"


def test_progress_callback_fires_per_point(monkeypatch):
    from app.casegen.functional import generate_cases_for_points

    monkeypatch.setattr("app.casegen.functional.call_structured", _ok_cases)
    db = _session()
    requirement = Requirement(document_id=1, module_name="m", title="需求", fingerprint="fp-pc")
    db.add(requirement)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, module_name="m", title="测试点", source="requirement",
        category="positive", priority="P1", expected_behavior="x", review_status="draft", fingerprint="fp-pc-p",
    )
    db.add(point)
    db.commit()

    calls: list[tuple[int, int]] = []

    def cb(done: int, total: int) -> None:
        calls.append((done, total))

    stats = generate_cases_for_points(db, [point.id], dry_run=True, progress_cb=cb)
    assert stats["inserted"] == 1
    assert calls == [(0, 1), (1, 1)]


def test_async_generate_cases_returns_running_job(monkeypatch):
    from app.casegen import functional as functional_casegen

    for test_client, point_id, _ in _client(monkeypatch, _ok_cases):
        captured = {}

        class DummyThread:
            def __init__(self, target, args, daemon=False):
                captured["target"] = target
                captured["args"] = args

            def start(self):
                pass

        monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
        monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.update(target=target, args=args))
        response = test_client.post("/api/testpoints/generate-cases", json={"test_point_ids": [point_id]})
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "running"
        assert isinstance(body["job_id"], int)

        job = test_client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["status"] == "running"
        assert job["type"] == "functional_case"

        assert captured["target"] is functional_casegen.run_generation_job
        assert captured["args"] == (body["job_id"], [point_id])


def test_generate_for_point_skips_unknown_reasoning():
    from app.casegen.functional import generate_for_point

    db = _session()
    requirement = Requirement(document_id=1, title="需求", fingerprint="fp-unknown")
    db.add(requirement)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, title="依据不足的测试点", source="llm",
        reasoning_type="unknown", review_status="draft", fingerprint="fp-unknown-p",
    )
    db.add(point)
    db.commit()
    rows, info = generate_for_point(db, point)
    assert rows == []
    assert info["status"] == "skipped"
    assert info["error_code"] == "point_unknown"


def test_unconfirmed_rule_forces_needs_review(monkeypatch):
    from app.casegen.functional import generate_for_point

    monkeypatch.setattr("app.casegen.functional.call_structured", _ok_cases)
    db = _session()
    requirement = Requirement(document_id=1, title="需求", fingerprint="fp-uc")
    db.add(requirement)
    db.flush()
    db.add(
        BusinessRule(
            requirement_id=requirement.id,
            name="待确认规则",
            description="需确认的规则",
            needs_confirmation=True,
            is_explicit=True,
            fingerprint="fp-uc-r",
        )
    )
    point = TestPoint(
        requirement_id=requirement.id, title="测试点", source="requirement",
        reasoning_type="inferred", review_status="draft", fingerprint="fp-uc-p",
    )
    db.add(point)
    db.commit()
    rows, info = generate_for_point(db, point)
    assert info["status"] == "ok"
    assert rows
    assert all(row["status"] == "needs_review" for row in rows)
    assert all(row["reasoning_type"] != "explicit" for row in rows)


def test_domain_guard_flags_ecommerce_object_in_hr_case():
    from types import SimpleNamespace

    from app.casegen.functional import _case_row

    point = SimpleNamespace(
        id=1,
        title="功能权限与数据范围同时满足才允许操作",
        priority="P1",
        module_name="角色与数据权限矩阵",
        project_id=1,
        requirement_id=1,
        reasoning_type="explicit",
    )
    case = FunctionalCase(
        title="普通员工查询他人档案被拒绝",
        scenario_type="permission",
        preconditions=["普通员工已登录"],
        steps=["进入订单查询页面", "输入他人订单号"],
        test_data={"订单号": "ORD-2024-001"},
        expected_result="提示权限不足",
        priority="P1",
    )
    row = _case_row(
        point,
        case,
        [],
        [],
        requirement_text="项目：E2E验收-人资\n标题：数据权限双重控制\n描述：员工数据只能查看本人范围。",
    )
    assert row["status"] == "needs_review"
    # P2-02：无来源业务对象标记为待复核，不得直接认定为领域污染
    assert any("疑似领域污染" in issue or "人工复核" in issue for issue in row["quality_issues"])


def test_domain_guard_keeps_hr_case_with_hr_objects():
    from types import SimpleNamespace

    from app.casegen.functional import _case_row

    point = SimpleNamespace(
        id=2,
        title="普通员工只能查看本人档案",
        priority="P1",
        module_name="员工档案",
        project_id=1,
        requirement_id=1,
        reasoning_type="explicit",
    )
    case = FunctionalCase(
        title="普通员工查看本人档案成功",
        scenario_type="positive",
        preconditions=["员工已登录"],
        steps=["进入员工档案页面", "查看本人档案"],
        test_data={"员工编号": "E001"},
        expected_result="展示本人档案，隐藏他人数据",
        priority="P1",
    )
    row = _case_row(
        point,
        case,
        [],
        [],
        requirement_text="项目：E2E验收-人资\n标题：员工档案查询\n描述：普通员工只能查看本人档案。",
    )
    assert row["status"] == "draft"
    assert not any("疑似领域污染" in issue for issue in row["quality_issues"])
