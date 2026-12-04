from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.functional import FunctionalCase, FunctionalCaseResult, generate_cases_for_points
from app.core.db import Base
from app.core.llm_client import LLMGenerationError
from app.models import BusinessRule, Requirement, TestCase, TestCaseVersion, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed_point(db):
    requirement = Requirement(document_id=1, module_name="员工管理", title="员工入职审批", fingerprint="req-2")
    db.add(requirement)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id,
        module_name="员工管理",
        title="员工入职审批 正常流程",
        description="正常提交入职申请",
        source="requirement",
        category="positive",
        priority="P1",
        expected_behavior="审批通过后创建账号",
        review_status="draft",
        fingerprint="point-2",
    )
    db.add(point)
    db.commit()
    return point


def _canned(*args, **kwargs):
    return (
        FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="正常入职并创建账号",
                    preconditions=["主管已登录"],
                    steps=["提交入职申请", "主管审批通过", "检查账号创建"],
                    test_data={"name": "张三"},
                    expected_result="审批通过后账号创建成功",
                    priority="P1",
                )
            ]
        ),
        False,
    )


def test_generate_functional_case_and_regenerate(monkeypatch):
    monkeypatch.setattr("app.casegen.functional.call_structured", _canned)
    db = _session()
    point = _seed_point(db)

    stats = generate_cases_for_points(db, [point.id])
    assert stats["inserted"] == 1
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case.case_type == "functional"
    assert case.steps and len(case.steps) == 3
    assert case.expected_result
    assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case.id).count() == 1

    case.status = "approved"
    case.locked = True
    db.commit()
    second = generate_cases_for_points(db, [point.id])
    assert second["skipped_protected"] == 1
    db.expire_all()
    assert db.get(TestCase, case.id).name == "正常入职并创建账号"


def test_regenerate_defers_needs_review_case(monkeypatch):
    calls = {"n": 0}

    def canned(*args, **kwargs):
        calls["n"] += 1
        result_text = "审批通过后账号创建成功" if calls["n"] == 1 else "改版后的预期结果"
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常入职并创建账号",
                        preconditions=["主管已登录"],
                        steps=["提交入职申请"],
                        test_data={},
                        expected_result=result_text,
                        priority="P1",
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", canned)
    db = _session()
    point = _seed_point(db)

    stats = generate_cases_for_points(db, [point.id])
    assert stats["inserted"] == 1
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    case.status = "needs_review"
    case.review_reason = "human_review"
    db.commit()

    second = generate_cases_for_points(db, [point.id])
    assert second["inserted"] == 0
    assert second["updated"] == 0
    assert second["deferred"] == 1
    db.expire_all()
    reloaded = db.get(TestCase, case.id)
    assert reloaded.expected_result == "审批通过后账号创建成功"
    assert reloaded.status == "needs_review"
    assert reloaded.review_reason == "human_review"


def test_functional_case_cache_key_tracks_content(monkeypatch):
    captured: list[str | None] = []

    def canned(*args, **kwargs):
        captured.append(kwargs.get("operation_id"))
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常入职并创建账号",
                        preconditions=["主管已登录"],
                        steps=["提交入职申请"],
                        test_data={},
                        expected_result="审批通过后账号创建成功",
                        priority="P1",
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", canned)
    db = _session()
    point = _seed_point(db)

    generate_cases_for_points(db, [point.id])
    point.description = "描述已更新（需求依据变化）"
    db.commit()
    generate_cases_for_points(db, [point.id])

    assert len(captured) == 2
    assert captured[0] != captured[1]
    assert captured[0].endswith(f":{point.id}")
    assert captured[1].endswith(f":{point.id}")


def test_generation_failure_does_not_persist(monkeypatch):
    def boom(*args, **kwargs):
        raise LLMGenerationError("bad json")

    monkeypatch.setattr("app.casegen.functional.call_structured", boom)
    db = _session()
    point = _seed_point(db)
    stats = generate_cases_for_points(db, [point.id])
    assert stats["failed"] == 1
    assert db.query(TestCase).count() == 0


def test_a2_covered_rule_refs_subset_and_uncovered_rule_ids(monkeypatch):
    """A2：用例 rule_refs 与 covered_rules 同源（只写实际覆盖的 rule_id）；未覆盖清单带 rule_ids。"""
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假提前一天提交成功",
                    steps=["填写请假单", "提前一天提交", "检查结果"],
                    expected_result="提交成功进入待审批",
                    covered_rules=["请假需提前一天"],
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    requirement = Requirement(document_id=1, module_name="考勤", title="请假管理", fingerprint="req-a2")
    db.add(requirement)
    db.flush()
    rule_a = BusinessRule(
        requirement_id=requirement.id, name="请假需提前一天", description="提前一天提交",
        is_explicit=True, fingerprint="fp-a",
    )
    rule_b = BusinessRule(
        requirement_id=requirement.id, name="请假上限五天", description="每年最多五天",
        is_explicit=True, fingerprint="fp-b",
    )
    db.add_all([rule_a, rule_b])
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, module_name="考勤", title="请假申请",
        source="requirement", category="positive", priority="P1",
        rule_refs=[
            {"rule_id": rule_a.id, "name": rule_a.name, "explicit": True},
            {"rule_id": rule_b.id, "name": rule_b.name, "explicit": True},
        ],
        fingerprint="point-a2",
    )
    db.add(point)
    db.commit()

    stats = generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case is not None
    ref_ids = {ref["rule_id"] for ref in (case.rule_refs or [])}
    assert ref_ids == {rule_a.id}, "用例 rule_refs 应只包含实际覆盖的规则（A2 同源口径）"
    assert stats["rules_total"] == 2 and stats["rules_covered"] == 1
    assert len(stats["uncovered_rules"]) == 1
    uncovered = stats["uncovered_rules"][0]
    assert uncovered["point_id"] == point.id
    assert uncovered["rule_ids"] == [rule_b.id]
    assert uncovered["rules"] == ["请假上限五天"]


def test_empty_covered_rules_no_blanket_refs(monkeypatch):
    """docs/plans/17 验收③：模型返回空规则覆盖时不得兜底全关联（虚假覆盖）。"""
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假正常提交成功",
                    steps=["填写请假单", "提交申请"],
                    expected_result="提交成功进入待审批",
                    covered_rules=[],
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    requirement = Requirement(document_id=1, module_name="考勤", title="请假管理", fingerprint="req-empty")
    db.add(requirement)
    db.flush()
    rule_a = BusinessRule(
        requirement_id=requirement.id, name="请假需提前一天", description="提前一天提交",
        is_explicit=True, fingerprint="fp-ea",
    )
    db.add(rule_a)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, module_name="考勤", title="请假申请",
        source="requirement", category="positive", priority="P1",
        rule_refs=[{"rule_id": rule_a.id, "name": rule_a.name, "explicit": True}],
        fingerprint="point-empty",
    )
    db.add(point)
    db.commit()

    stats = generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case is not None
    assert case.rule_refs == [], "空覆盖不得兜底全关联"
    assert case.reasoning_type != "explicit"
    assert stats["rules_total"] == 1 and stats["rules_covered"] == 0
    assert len(stats["uncovered_rules"]) == 1
    assert stats["uncovered_rules"][0]["rule_ids"] == [rule_a.id]


def test_c2_conditional_expected_marks_needs_review(monkeypatch):
    """C2：条件式预期（若A则X若B则Y）必须待复核，不得以 draft 落库。"""
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假申请提交处理",
                    steps=["提交请假申请", "检查结果"],
                    expected_result="若审批通过则创建账号，若驳回则流程结束",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed_point(db)
    stats = generate_cases_for_points(db, [point.id])
    assert stats["inserted"] == 1
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    assert case.status == "needs_review"
    assert case.review_reason == "quality_issues"
    assert any("条件分支" in item for item in (case.quality_issues or []))


def test_c2_prompt_version_backfilled(monkeypatch):
    """C2：功能用例 prompt_version 回填（修复版本回归追踪断裂）。"""
    def fake_call(system, user, schema, **kwargs):
        return FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="请假提前一天提交成功",
                    steps=["填写请假单", "提前一天提交"],
                    expected_result="提交成功进入待审批",
                )
            ]
        ), False

    monkeypatch.setattr("app.casegen.functional.call_structured", fake_call)
    db = _session()
    point = _seed_point(db)
    generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    from app.core.prompt import get_prompt_version

    assert case.prompt_version == get_prompt_version()
    assert case.prompt_version != ""
