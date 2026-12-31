from types import SimpleNamespace

from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import llm_client
from app.core.db import Base
from app.models import BusinessRule, Evidence, Requirement, RequirementTestPoint, TestPoint
from app.testpoint import requirement_rules
from app.testpoint.requirement_rules import _llm_points, regenerate_for_requirement


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed(db):
    requirement = Requirement(
        document_id=1,
        module_name="员工管理",
        title="员工入职审批",
        description="审批通过后才能创建账号，存在状态流转，金额与长度有边界要求。",
        priority="P1",
        reasoning_type="explicit",
        fingerprint="req-fp-1",
    )
    db.add(requirement)
    db.flush()
    db.add(
        BusinessRule(
            requirement_id=requirement.id,
            name="审批通过后才能创建账号",
            description="未审批通过不得创建",
            rule_type="state",
            is_explicit=True,
            fingerprint="rule-fp-1",
        )
    )
    db.commit()
    return requirement


def test_generate_requirement_testpoints_and_links():
    db = _session()
    requirement = _seed(db)

    stats = regenerate_for_requirement(db, requirement.id, use_llm=False)
    assert stats["inserted"] >= 2

    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    assert len(points) == stats["inserted"]
    assert all(point.api_spec_id is None for point in points)
    assert all(point.source == "requirement" for point in points)
    assert db.query(RequirementTestPoint).filter(RequirementTestPoint.requirement_id == requirement.id).count() == len(points)

    duplicates = (
        db.query(TestPoint.fingerprint, func.count(TestPoint.id))
        .filter(TestPoint.requirement_id == requirement.id)
        .group_by(TestPoint.fingerprint)
        .having(func.count(TestPoint.id) > 1)
        .all()
    )
    assert duplicates == []


def test_regenerate_protects_and_dry_run():
    db = _session()
    requirement = _seed(db)
    regenerate_for_requirement(db, requirement.id, use_llm=False)

    protected = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).first()
    protected.review_status = "approved"
    protected.locked = True
    db.commit()

    second = regenerate_for_requirement(db, requirement.id, use_llm=False)
    assert second["inserted"] == 0
    assert second["skipped_protected"] >= 1

    before = db.query(TestPoint).count()
    preview = regenerate_for_requirement(db, requirement.id, use_llm=False, dry_run=True)
    assert preview["dry_run"] is True
    assert db.query(TestPoint).count() == before


def test_regenerate_defers_needs_review_points():
    """needs_review（人工待复核）测试点不能被重生成静默覆盖。"""
    db = _session()
    requirement = _seed(db)
    regenerate_for_requirement(db, requirement.id, use_llm=False)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    for point in points:
        point.review_status = "needs_review"
        point.review_reason = "human_review"
    db.commit()

    second = regenerate_for_requirement(db, requirement.id, use_llm=False)
    assert second["updated"] == 0
    assert second["deferred"] == len(points)
    db.expire_all()
    for point in points:
        reloaded = db.get(TestPoint, point.id)
        assert reloaded.review_status == "needs_review"
        assert reloaded.review_reason == "human_review"


def test_generate_does_not_change_requirement_review_status():
    """生成测试点是下游动作，不改变需求的人工审核状态（需求 #38 现象回归）。"""
    db = _session()
    requirement = _seed(db)
    requirement.review_status = "approved"
    requirement.locked = True
    db.commit()

    regenerate_for_requirement(db, requirement.id, use_llm=False)

    db.expire_all()
    reloaded = db.get(Requirement, requirement.id)
    assert reloaded.review_status == "approved"
    assert reloaded.locked is True


def _fake_llm_result(content: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
    )


def _mock_llm(monkeypatch, content: str):
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: _fake_llm_result(content)))
    )
    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config: client)
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, response: None)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)


def test_llm_points_generate_business_scenarios(monkeypatch):
    db = _session()
    requirement = _seed(db)
    content = (
        '{"points": ['
        '{"title": "审批通过后创建员工账号", "priority": "P1", "category": "state", "expected_behavior": "账号创建成功", "reasoning_type": "inferred"},'
        '{"title": "审批驳回后流程结束", "priority": "P2", "category": "state", "expected_behavior": "流程终止", "reasoning_type": "inferred"}]}'
    )
    _mock_llm(monkeypatch, content)

    points, status = _llm_points(requirement, [])
    assert status["status"] == "ok"
    assert len(points) == 2
    assert all(point["source"] == "llm" for point in points)
    assert all(point["requirement_id"] == requirement.id for point in points)
    assert all(point["reasoning_type"] == "inferred" for point in points)
    assert points[0]["title"] == "审批通过后创建员工账号"
    assert points[0]["fingerprint"] != points[1]["fingerprint"]


def test_regenerate_with_llm_merges_and_links(monkeypatch):
    db = _session()
    requirement = _seed(db)
    content = '{"points": [{"title": "审批通过后创建员工账号", "priority": "P1", "category": "state", "expected_behavior": "x", "reasoning_type": "inferred"}]}'
    _mock_llm(monkeypatch, content)

    stats = regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["inserted"] >= 3
    sources = {point.source for point in db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()}
    assert sources == {"requirement", "llm"}
    linked = db.query(RequirementTestPoint).filter(RequirementTestPoint.requirement_id == requirement.id).count()
    assert linked == stats["inserted"]


def test_regenerate_with_llm_unavailable_falls_back(monkeypatch):
    db = _session()
    requirement = _seed(db)
    monkeypatch.setattr(
        requirement_rules,
        "call_structured",
        lambda *a, **k: (_ for _ in ()).throw(llm_client.LLMUnavailableError("no key")),
    )
    stats = regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["llm"]["status"] == "unavailable"
    assert stats["inserted"] >= 2
    sources = {point.source for point in db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()}
    assert sources == {"requirement"}


def test_regenerate_dedup_between_llm_and_template(monkeypatch):
    db = _session()
    requirement = _seed(db)
    content = (
        '{"points": [{"title": "员工入职审批", "priority": "P1", "category": "positive", "expected_behavior": "x", "reasoning_type": "explicit"}]}'
    )
    _mock_llm(monkeypatch, content)
    stats = regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    normal = [point for point in points if point.title == "员工入职审批"]
    assert len(normal) == 1
    assert set(normal[0].sources) == {"requirement", "llm"}
    assert len(points) == stats["inserted"]


def test_llm_unknown_point_marked_needs_review(monkeypatch):
    db = _session()
    requirement = _seed(db)
    content = (
        '{"points": [{"title": "某业务场景", "priority": "P2", "category": "business", '
        '"expected_behavior": "x", "reasoning_type": "unknown"}]}'
    )
    _mock_llm(monkeypatch, content)
    points, status = _llm_points(requirement, [])
    assert status["status"] == "ok"
    assert points[0]["reasoning_type"] == "unknown"
    assert points[0]["review_status"] == "needs_review"


def test_title_only_inferred_point_is_unbound_and_needs_review(monkeypatch):
    db = _session()
    requirement = _seed(db)
    rules = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).all()
    # 方案102：标题命中只用于候选展示，不再形成可核验规则关联。
    content = (
        '{"points": [{"title": "审批通过后才能创建账号", "priority": "P1", "category": "state", '
        '"expected_behavior": "账号创建成功", "reasoning_type": "inferred"}]}'
    )
    _mock_llm(monkeypatch, content)
    points, status = _llm_points(requirement, rules)
    assert status["status"] == "ok"
    assert points[0]["review_status"] == "needs_review"
    assert points[0]["rule_refs"] == []


def test_inferred_template_positive_point_needs_review():
    db = _session()
    requirement = Requirement(
        document_id=1,
        module_name="员工管理",
        title="员工入职审批",
        description="员工入职需要审批。",
        priority="P1",
        reasoning_type="inferred",
        fingerprint="req-fp-inferred",
    )
    db.add(requirement)
    db.flush()
    rule = BusinessRule(
        requirement_id=requirement.id,
        name="入职需审批",
        description="入职必须审批",
        rule_type="state",
        is_explicit=True,
        fingerprint="rule-fp-inferred",
    )
    db.add(rule)
    db.commit()
    points, _ = requirement_rules._template_points(db, requirement, [rule])
    assert points
    assert points[0]["reasoning_type"] == "inferred"
    assert points[0]["review_status"] == "needs_review"


def test_conflict_boundary_reviews_negative_and_rejects_success():
    rules = [SimpleNamespace(id=1, name="组织编码不可修改", description="编码创建后不可修改", is_explicit=True, needs_confirmation=False)]
    negative = {
        "title": "修改组织编码为重复编码",
        "expected_behavior": "系统拒绝保存",
        "review_status": "draft",
        "review_reason": None,
    }
    success = {
        "title": "修改组织编码成功",
        "expected_behavior": "保存成功",
        "review_status": "draft",
        "review_reason": None,
    }
    keep = {
        "title": "修改组织时保持本组织原组织编码不变并提交",
        "expected_behavior": "保存成功",
        "review_status": "draft",
        "review_reason": None,
    }
    requirement_rules._apply_conflict_boundary([negative, success, keep], rules)
    assert negative["review_status"] == "needs_review"
    assert "修改入口" in negative["review_reason"]
    assert success["review_status"] == "rejected"
    assert "不允许修改成功" in success["review_reason"]
    assert keep["review_status"] == "draft"


# ---------------------------------------------------------------- B2 生成前覆盖规划（docs/plans/17 三态口径）

def test_b2_coverage_plan_before_and_after(monkeypatch):
    """规则无规则级证据：关联维度为「未验证」，不消除缺口（docs/plans/17 §3.5）。"""
    db = _session()
    requirement = _seed(db)
    stats = regenerate_for_requirement(db, requirement.id, use_llm=False)
    plan = stats["coverage_plan"]
    assert plan["rules_total"] == 1
    assert plan["gap_count"] == 1, "生成前应有 1 条规则缺口（positive+state）"
    # 模板点：状态点关联了规则，但规则无 business_rule 证据 → state 只是未验证关联，不得消除缺口
    assert plan["unresolved_count"] == 1
    entry = plan["unresolved"][0]
    assert set(entry["missing_dimensions"]) == {"positive", "state"}
    assert set(entry["unverified_dimensions"]) == {"state"}
    assert plan["resolved_count"] == 0


def test_b2_coverage_plan_rule_evidence_verifies_coverage():
    """规则有规则级证据：关联维度进入「已验证」，仅真正无关联的维度保持缺口。"""
    db = _session()
    requirement = _seed(db)
    rule = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).first()
    db.add(
        Evidence(
            document_id=1,
            target_type="business_rule",
            target_id=rule.id,
            quote="审批通过后才能创建账号",
            section="需求说明",
        )
    )
    db.commit()

    stats = regenerate_for_requirement(db, requirement.id, use_llm=False)
    plan = stats["coverage_plan"]
    assert plan["gap_count"] == 1
    assert plan["unresolved_count"] == 1
    entry = plan["unresolved"][0]
    assert entry["missing_dimensions"] == ["positive"], "state 已验证覆盖，仅 positive 无关联点"
    assert entry["unverified_dimensions"] == []


def test_template_positive_point_does_not_claim_all_rules():
    """docs/plans/17 验收④：泛化主流程点不得声明覆盖全部规则。"""
    db = _session()
    requirement = _seed(db)
    regenerate_for_requirement(db, requirement.id, use_llm=False)
    positive = [
        point
        for point in db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
        if point.title == requirement.title
    ]
    assert len(positive) == 1
    assert positive[0].category == "positive"
    assert positive[0].rule_refs == []


def test_llm_unmatched_point_does_not_link_all_rules(monkeypatch):
    """docs/plans/17 验收③：LLM 点精确匹配失败时保持空关联，不得兜底全关联。"""
    db = _session()
    requirement = _seed(db)
    rules = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).all()
    content = (
        '{"points": [{"title": "与规则无关的某个场景", "priority": "P2", "category": "business", '
        '"expected_behavior": "x", "reasoning_type": "inferred"}]}'
    )
    _mock_llm(monkeypatch, content)
    points, status = _llm_points(requirement, rules)
    assert status["status"] == "ok"
    assert points[0]["rule_refs"] == []


def test_b2_coverage_hint_injected_into_prompt(monkeypatch):
    db = _session()
    requirement = _seed(db)
    captured = {}

    def fake_call(system, user, schema, **kwargs):
        captured["user"] = user
        return schema.model_validate_json('{"points": []}'), False

    monkeypatch.setattr(requirement_rules, "call_structured", fake_call)
    stats = regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert captured.get("user"), "LLM 应被调用"
    assert "覆盖规划缺口" in captured["user"], "缺口清单应注入生成提示"
    assert "审批通过后才能创建账号" in captured["user"]
    assert stats["coverage_plan"]["gap_count"] == 1


def test_negative_expectations_are_not_positive_substring_hits():
    for text in ("不允许修改组织编码", "校验未通过", "修改不成功"):
        row = {"title": "修改组织编码", "expected_behavior": text, "review_status": "draft"}
        requirement_rules._apply_conflict_boundary([row], [])
        assert row["review_status"] == "needs_review", text


def test_same_title_opposite_result_is_not_silently_merged(monkeypatch):
    db = _session()
    requirement = _seed(db)
    title = "重复提交申请的审核结果"
    def fake(*args, **kwargs):
        return SimpleNamespace(points=[
            SimpleNamespace(title=title, priority="P1", category="state", reasoning_type="explicit",
                            description="相同条件", expected_behavior=text)
            for text in ("允许提交第二次申请", "禁止提交第二次申请")
        ]), False

    monkeypatch.setattr(requirement_rules, "call_structured", fake)
    regenerate_for_requirement(db, requirement.id)
    point = db.query(TestPoint).filter_by(title=title).one()
    assert point.review_status == "needs_review"
    assert "禁止提交第二次申请" in point.review_reason


def test_model_claims_require_a_unique_consistent_rule(monkeypatch):
    import json
    db = _session()
    requirement = _seed(db)
    rules = [SimpleNamespace(id=1, name="退款额度上限", description="退款金额不超过100元",
        is_explicit=True, needs_confirmation=False, project_id=requirement.project_id,
        requirement_id=requirement.id, analysis_revision=1)]
    samples = [
        ("未知额度校验","退款金额不超过100元","R99"),
        ("退款额度上限正例","退款金额不超过100元","R01"),
        ("退款额度上限错值","退款金额不超过1000元","R01"),
        ("退款额度上限错边界","退款金额小于100元","R01"),
        ("退款额度上限空话","操作符合预期","R01"),
    ]
    _mock_llm(monkeypatch,json.dumps({"points":[{"title":title,"expected_behavior":expected,
         "reasoning_type":"explicit","category":"boundary","priority":"P0",
         "rule_keys":[alias],"rule_quotes":{alias:"退款金额不超过100元"}} for title,expected,alias in samples]},ensure_ascii=False))
    rows, status=_llm_points(requirement,rules,verified_evidence={1:[{
        "evidence_id": 1,"quote":"退款金额不超过100元","section":"目标"}]})
    assert status["status"] == "ok"
    assert [r["review_status"] for r in rows] == ["needs_review","draft","needs_review","needs_review","needs_review"]
    assert [r["reasoning_type"]=="explicit" for r in rows] == [False,True,False,False,False]


def test_pending_or_invalid_links_never_resolve_rule_gap():
    from app.testpoint.coverage_plan import covered_dimensions_of_rule
    row = {"category":"boundary", "rule_refs":[{"rule_id":1}], "review_status":"needs_review"}
    assert covered_dimensions_of_rule([row],1) == set()
    assert covered_dimensions_of_rule([{**row,"review_status":"approved"}],1) == {"boundary"}
    assert covered_dimensions_of_rule([{**row,"review_status":"draft","rule_refs":[{"rule_id":True}]}],1) == set()
