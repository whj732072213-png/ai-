"""同一套对照样本，分别卡住误报、漏报、重复记账、人工资产保护。"""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models as m
from app.casegen import functional as gen
from app.core.conflict import obj_has_unresolved
from app.core.db import Base
from app.requirement import ambiguity, impact

ALLOW = "核销后，经销商允许申请尾款退款"
DENY = "核销后，经销商禁止申请尾款退款"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)() as session:
        yield session
    engine.dispose()


def requirement(db, text, **extra):
    item = m.Requirement(document_id=1, module_name="订单", title="退款权限", description=text, **extra)
    db.add(item)
    db.flush()
    return item


def rule(db, req, name="尾款权限", text=DENY, **extra):
    item = m.BusinessRule(requirement_id=req.id, name=name, description=text, **extra)
    db.add(item)
    db.flush()
    return item


def point(db, req, *rules):
    item = m.TestPoint(
        requirement_id=req.id,
        title="经销商尾款申请",
        source="requirement",
        category="permission",
        rule_refs=[{"rule_id": r.id, "name": r.name} for r in rules],
    )
    db.add(item)
    db.flush()
    return item


def proposal(title="经销商尾款退款被拒绝", expected=DENY, amount=100, **kw):
    return gen.FunctionalCase(
        title=title,
        steps=["提交尾款退款申请"],
        expected_result=expected,
        test_data={"amount": amount},
        covered_rules=["尾款权限"],
        **kw,
    )


def generate(db, monkeypatch, points, cases, **kwargs):
    db.commit()
    monkeypatch.setattr(
        gen, "call_structured", lambda *a, **k: (gen.FunctionalCaseResult(cases=cases), False)
    )
    return gen.generate_cases_for_points(db, [p.id for p in points], **kwargs)


def test_opposed_scope_on_rules_appears_on_both_requirements_once(db):
    a, b = requirement(db, ALLOW), requirement(db, "经销商退款权限见规则")
    rule(db, b)
    retired = requirement(db, DENY)
    retired.stale = True
    doc = SimpleNamespace(id=1)
    for _ in range(2):
        ambiguity.detect_document_ambiguities(db, doc, [a, b, retired])
        db.commit()
    rows = db.query(m.Clarification).all()
    assert sorted(c.requirement_id for c in rows) == [a.id, b.id]
    assert all(c.kind == "inconsistency" and "尾款退款" in c.question for c in rows)


@pytest.mark.parametrize(
    "other",
    [
        "未核销后，经销商禁止申请尾款退款",
        "核销后，游客禁止申请尾款退款",
        "核销后，经销商禁止执行尾款退款",
        "核销后，经销商禁止申请尾款退款，征用除外",
        "原来核销后，经销商禁止申请尾款退款",
        "核销后，经销商可以申请尾款退款",
    ],
)
def test_scope_and_exceptions_are_not_interchangeable(db, other):
    a, b = requirement(db, ALLOW), requirement(db, other)
    rule(db, b, review_status="rejected")
    assert not ambiguity.detect_document_ambiguities(db, SimpleNamespace(id=1), [a, b])["deterministic"]


def test_repeated_unresolved_marker_retains_every_target(db):
    a, b = requirement(db, "尾款时限另行规定"), requirement(db, "定金时限另行规定")
    out = ambiguity.detect_deterministic_conflicts([a, b], {})
    assert len(out) == 1 and out[0]["requirement_ids"] == [a.id, b.id]


def test_renamed_repeats_and_batch_rule_counts(db, monkeypatch):
    req = requirement(db, DENY)
    r = rule(db, req)
    points = [point(db, req, r) for _ in range(10)]
    cases = [proposal(f"经销商申请尾款退款第{i}种写法", amount=i % 2) for i in range(10)]
    stats = generate(db, monkeypatch, points, cases)
    assert stats["inserted"] == 100 and db.query(m.TestCaseVersion).count() == 100
    assert stats["rules_total"] == stats["rules_covered"] == 1
    audit = stats["coverage_audit"]
    assert (audit["distinct_checks"], audit["duplicate_cases"], audit["review_cases"]) == (2, 98, 98)
    assert db.query(m.TestCase).filter_by(status="needs_review").count() == 98


@pytest.mark.parametrize("expected", ["结果符合预期。", ALLOW])
def test_rule_name_does_not_validate_the_assertion(db, monkeypatch, expected):
    req = requirement(db, DENY)
    p = point(db, req, rule(db, req))
    stats = generate(db, monkeypatch, [p], [proposal(expected=expected)])
    case = db.query(m.TestCase).one()
    assert case.status == "needs_review" and case.quality_issues
    assert stats["rules_covered"] == 1 and stats["coverage_audit"]["draft_rules"] == 0


def test_different_conditions_and_typed_data_preserved(db, monkeypatch):
    req = requirement(db, DENY)
    p = point(db, req, rule(db, req))
    stats = generate(
        db,
        monkeypatch,
        [p],
        [
            proposal("经销商申请尾款退款" + str(i), amount=v, preconditions=[cond])
            for i, (v, cond) in enumerate([(1, "已付款"), (True, "已付款"), (1, "已核销"), ("1", "已付款")])
        ],
    )
    assert stats["coverage_audit"]["distinct_checks"] == 4
    assert stats["coverage_audit"]["draft_rules"] == 1


def test_ambiguous_names_cannot_link_two_distinct_rules(db, monkeypatch):
    req = requirement(db, DENY)
    p = point(db, req, rule(db, req), rule(db, req, text="游客允许申请尾款退款"))
    stats = generate(db, monkeypatch, [p], [proposal()])
    assert stats["rules_total"] == 2 and stats["rules_covered"] == 0
    assert not db.query(m.TestCase).one().rule_refs


@pytest.mark.parametrize("status", ["rejected", "approved", "needs_review"])
def test_skipped_proposals_never_count_as_written_links(db, monkeypatch, status):
    req = requirement(db, DENY)
    p = point(db, req, rule(db, req))
    generate(db, monkeypatch, [p], [proposal()])
    c = db.query(m.TestCase).one()
    c.status = status
    stats = generate(db, monkeypatch, [p], [proposal(expected=ALLOW)])
    assert stats["rules_total"] == 1 and stats["rules_covered"] == 0
    assert stats["coverage_audit"]["distinct_checks"] == 0
    assert db.get(m.TestCase, c.id).expected_result == DENY


@pytest.mark.parametrize("changed", [True, False])
def test_mixed_point_only_spares_independently_bound_siblings(db, changed):
    req = requirement(db, DENY)
    a, b = rule(db, req), rule(db, req, "实名同步", "开航当天同步实名信息")
    p = point(db, req, a, b)

    def child(ids, locked=False):
        c = m.TestCase(
            requirement_id=req.id,
            test_point_id=p.id,
            name="原有用例",
            case_type="functional",
            rule_refs=[{"rule_id": i} for i in ids],
            locked=locked,
        )
        db.add(c)
        db.flush()
        return c

    hit, safe, unbound, broken, both, manual, unrelated = [
        child(ids, lock)
        for ids, lock in [
            ([a.id], False),
            ([b.id], False),
            ([], False),
            ([b.id, 999], False),
            ([a.id, b.id], False),
            ([a.id], True),
            ([b.id], True),
        ]
    ]
    impact.mark_rule_impact(db, req.id, [a], version_id=2 if changed else None)
    assert p.stale and all(c.stale for c in (hit, unbound, broken, both))
    assert not safe.stale and not obj_has_unresolved(unrelated)
    assert obj_has_unresolved(manual) and not manual.stale


@pytest.mark.parametrize(
    "old,new,q1,q2,expected",
    [
        ("经销商允许退款。游客禁止退款。", "经销商禁止退款。游客允许退款。", "允许退款", "禁止退款", True),
        ("经销商可退款。", "经销商不可退款。", "可退款", "可退款", True),
        ("超时1小时扣款。", "超时11小时扣款。", "1小时", "1小时", True),
        ("经销商可退款。", "改签另行处理。经销商可退款。", "可退款", "经销商可退款", False),
        ("经销商可退款。", "经销商 可 退款。", "可退款", "可 退款", False),
    ],
)
def test_local_quote_context(db, old, new, q1, q2, expected):
    v = m.DocumentVersion(document_id=1, raw=old, content_hash="v1")
    db.add(v)
    db.flush()
    db.add(
        m.Evidence(
            document_id=1, document_version_id=v.id, target_type="business_rule", target_id=1, quote=q1
        )
    )
    db.flush()
    assert (
        impact.changed_evidence(
            db,
            "business_rule",
            1,
            [SimpleNamespace(quote=q2)],
            SimpleNamespace(id=v.id + 1, document_id=1, raw=new),
        )
        is expected
    )


@pytest.mark.parametrize(
    "variant, count",
    [
        ("已核销期票发起退款", 2),
        ("未核销期票发起退款", 0),
        ("已核销期票由主管特批退款", 0),
        ("已核销期票由经销商发起退款", 0),
        ("已核销订单发起退款", 0),
    ],
)
def test_point_dilemma_asks_both_owners_without_touching_protected(db, variant, count):
    from app.testpoint.requirement_rules import regenerate_for_requirement

    a, b = requirement(db, "渠道退款说明"), requirement(db, "期票处理说明")
    x, y = point(db, a), point(db, b)
    x.title = "已自动核销的期票发起退款"
    x.expected_behavior = "退款请求被拒绝并提示期票已核销"
    x.locked = True
    y.title = variant
    y.expected_behavior = "退款申请可正常受理并退款成功"
    y.review_status = "needs_review"
    db.commit()
    regenerate_for_requirement(db, b.id, use_llm=False, dry_run=True)
    assert not db.query(m.Clarification).count()
    for _ in range(2):
        regenerate_for_requirement(db, b.id, use_llm=False)
    rows = db.query(m.Clarification).all()
    assert len(rows) == count
    assert all(f"#{x.id}" in c.reason and f"#{y.id}" in c.reason for c in rows)
    assert x.locked and x.review_status == "draft" and y.review_status == "needs_review"


def test_numeric_limits_scope_includes_role_module_and_preconditions(db):
    first = requirement(db, "经销商尾款退款时限为24小时")
    second = requirement(db, "游客尾款退款时限为48小时")
    extra = requirement(db, "经销商尾款退款时限为36小时", preconditions=["特殊航次"])
    default = requirement(db, "经销商尾款退款时限为72小时")
    rows = ambiguity.detect_numeric_conflicts([first, second, extra, default])
    assert len(rows) == 1 and rows[0]["requirement_ids"] == [first.id, default.id]


def test_foreign_rule_id_never_falls_back_to_same_name_or_copies_evidence(db, monkeypatch):
    req = requirement(db, DENY)
    r = rule(db, req)
    foreign = rule(db, requirement(db, ALLOW))
    p = point(db, req, foreign)
    db.add(m.Evidence(document_id=1, target_type="business_rule", target_id=r.id, quote=DENY))
    stats = generate(db, monkeypatch, [p], [proposal()])
    case = db.query(m.TestCase).one()
    assert not case.evidence and not case.rule_refs and stats["rules_covered"] == 0
    assert case.status == "needs_review"


def test_case_evidence_tracks_only_the_rule_actually_named(db, monkeypatch):
    req = requirement(db, DENY)
    r = rule(db, req)
    other = rule(db, req, "实名同步", "开航当天发起同步")
    p = point(db, req, r, other)
    for item in (r, other):
        db.add(
            m.Evidence(document_id=1, target_type="business_rule", target_id=item.id, quote=item.description)
        )
    generate(db, monkeypatch, [p], [proposal()])
    assert db.query(m.TestCase).one().evidence == [{"section": "", "quote": DENY}]


def test_failed_point_cannot_make_a_partial_batch_look_complete(db, monkeypatch):
    req = requirement(db, DENY)
    one = point(db, req, rule(db, req))
    two = point(db, req, rule(db, req, "同步", "安排自动同步"))
    db.commit()

    def fake(*args, **kw):
        if int(kw["operation_id"].split(":")[-1]) == two.id:
            raise gen.LLMGenerationError("模拟失败")
        return gen.FunctionalCaseResult(cases=[proposal()]), False

    monkeypatch.setattr(gen, "call_structured", fake)
    stats = gen.generate_cases_for_points(db, [one.id, two.id])
    assert stats["failed"] == 1 and (stats["rules_covered"], stats["rules_total"]) == (1, 2)


def test_renaming_the_same_input_cannot_hide_opposed_expectations(db, monkeypatch):
    req = requirement(db, "按角色判断退款权")
    p = point(db, req, rule(db, req, text="按角色判断退款权"))
    cases = [proposal("经销商发起尾款退款被受理", ALLOW), proposal()]
    stats = generate(db, monkeypatch, [p], cases)
    assert stats["coverage_audit"]["review_cases"] == 2
    assert stats["coverage_audit"]["draft_rules"] == 0
    assert all(any("相反" in s for s in c.quality_issues) for c in db.query(m.TestCase))


def test_unrelated_result_even_with_the_right_rule_name_requires_review(db, monkeypatch):
    req = requirement(db, DENY)
    p = point(db, req, rule(db, req))
    stats = generate(db, monkeypatch, [p], [proposal(expected="编辑后个人头像显示为新上传图片")])
    assert stats["coverage_audit"]["draft_rules"] == 0
    assert db.query(m.TestCase).one().status == "needs_review"


@pytest.mark.parametrize("dry_run", [True, False])
def test_skipped_point_proposal_cannot_replace_persisted_coverage(db, dry_run):
    from app.testpoint.requirement_rules import regenerate_for_requirement

    req = requirement(db, DENY)
    rule(db, req)
    db.commit()
    regenerate_for_requirement(db, req.id, use_llm=False)
    saved = db.query(m.TestPoint).filter_by(title="尾款权限").one()
    saved.locked = True
    saved.rule_refs = []
    db.commit()
    result = regenerate_for_requirement(db, req.id, use_llm=False, dry_run=dry_run)
    assert result["skipped_protected"] == 1 and not saved.rule_refs
    assert result["rules_covered"] == 0 and result["rules_uncovered"] == 1
    assert result["coverage_plan"]["unresolved"][0]["unverified_dimensions"] == []


def test_coverage_plan_includes_an_existing_dimension_when_new_point_fills_gap(db):
    from app.testpoint.requirement_rules import regenerate_for_requirement

    req = requirement(db, "按角色处理")
    r = rule(db, req, text="需要对应权限")
    saved = point(db, req, r)
    saved.category = "positive"
    saved.locked = True
    db.add(m.Evidence(document_id=1, target_type="business_rule", target_id=r.id, quote=r.description))
    db.commit()
    plan = regenerate_for_requirement(db, req.id, use_llm=False)["coverage_plan"]
    assert plan["gap_count"] == 1 and plan["resolved_count"] == 1 and not plan["unresolved"]


def test_rejected_source_never_reaches_either_model_or_persists(db, monkeypatch):
    from app.testpoint import requirement_rules as tp

    req = requirement(db, DENY, review_status="rejected")
    p = point(db, req, rule(db, req))
    db.commit()
    monkeypatch.setattr(tp, "_llm_points", lambda *a, **kw: pytest.fail("已驳回需求不能发给模型"))
    monkeypatch.setattr(gen, "call_structured", lambda *a, **kw: pytest.fail("已驳回需求不能发给模型"))
    assert tp.regenerate_for_requirement(db, req.id)["inserted"] == 0
    assert gen.generate_cases_for_points(db, [p.id])["skipped_by_status"] == 1
    assert db.query(m.TestPoint).count() == 1 and db.query(m.TestCase).count() == 0


def test_rejected_requirement_is_blocked_in_single_and_preview_batch(db, monkeypatch):
    from app.api import routes
    from fastapi import HTTPException

    req = requirement(db, DENY, review_status="rejected")
    db.commit()
    monkeypatch.setattr(
        routes.requirement_rules, "regenerate_for_requirement", lambda *a, **kw: pytest.fail("不应开始生成")
    )
    with pytest.raises(HTTPException) as res:
        routes.generate_requirement_testpoints(req.id, routes.GenerateReqPointsIn(dry_run=True), db)
    assert res.value.status_code in (400, 409)
    batch = routes.generate_requirement_testpoints_bulk(
        routes.BulkGeneratePointsIn(requirement_ids=[req.id], dry_run=True), db
    )
    assert batch["results"][0]["status"] == "rejected"


def test_rejected_rules_are_not_used_for_templates(db):
    from app.testpoint.requirement_rules import regenerate_for_requirement

    req = requirement(db, DENY)
    rule(db, req, review_status="rejected")
    db.commit()
    result = regenerate_for_requirement(db, req.id, use_llm=False)
    assert result["rules_total"] == 0 and result["inserted"] == 0


def test_partial_reference_loss_is_not_a_clean_draft(db, monkeypatch):
    req = requirement(db, DENY)
    valid, old = rule(db, req), rule(db, req, name="退回旧版", stale=True)
    p = point(db, req, valid, old)
    stats = generate(db, monkeypatch, [p], [proposal()])
    c = db.query(m.TestCase).one()
    assert c.status == "needs_review" and stats["coverage_audit"]["draft_rules"] == 0
    assert [ref["rule_id"] for ref in c.rule_refs] == [valid.id]


def test_unconfirmed_other_rule_does_not_taint_only_valid_link(db, monkeypatch):
    req = requirement(db, DENY)
    valid = rule(db, req)
    rule(db, req, name="例外审批", needs_confirmation=True)
    p = point(db, req)
    stats = generate(db, monkeypatch, [p], [proposal()])
    c = db.query(m.TestCase).one()
    assert c.status == "draft" and c.rule_refs[0]["rule_id"] == valid.id
    assert stats["coverage_audit"]["draft_rules"] == 1


@pytest.mark.parametrize("change", ["rejected", "rule", "locked"])
def test_change_during_point_generation_does_not_overwrite_new_decision(db, monkeypatch, change):
    from app.testpoint import requirement_rules as tp

    req = requirement(db, DENY)
    r = rule(db, req)
    db.commit()
    tp.regenerate_for_requirement(db, req.id, use_llm=False)
    current = db.query(m.TestPoint).filter_by(title=r.name).one()
    before = current.version

    def concurrent_change(*a, **kw):
        with sessionmaker(bind=db.get_bind())() as editing:
            if change == "locked":
                item = editing.get(m.TestPoint, current.id)
                item.locked = True
                item.expected_behavior = "刚刚人工修改的预期"
            elif change == "rule":
                editing.get(m.BusinessRule, r.id).description = ALLOW
            else:
                editing.get(m.Requirement, req.id).review_status = "rejected"
            editing.commit()
        return [], {"status": "ok", "error": ""}

    monkeypatch.setattr(tp, "_llm_points", concurrent_change)
    if change == "locked":
        assert tp.regenerate_for_requirement(db, req.id)["skipped_protected"] == 1
    else:
        with pytest.raises(ValueError, match="生成期间"):
            tp.regenerate_for_requirement(db, req.id)
    db.expire_all()
    assert current.version == before
    assert current.expected_behavior == ("刚刚人工修改的预期" if change == "locked" else DENY)


@pytest.mark.parametrize(
    "text,branch",
    [
        ("不存在任一旧订单未被取消或未生成对应新订单记录的情况。", False),
        ("未登录用户无法查看视频内容", False),
        ("订单状态为退款中或已退款", True),
        ("视情况办理退款", True),
    ],
)
def test_branch_markers_respect_deterministic_assertions(text, branch):
    issues = gen._validate_case(proposal(expected=text))
    assert any("条件分支" in s for s in issues) is branch


def test_opposite_permissions_ignore_a_pause_but_retain_scope(db):
    a = requirement(db, ALLOW)
    b = requirement(db, DENY.replace("，", ""))
    c = requirement(db, DENY.replace("，", "").replace("经销商", "游客"))
    rows = ambiguity.detect_deterministic_conflicts([a, b, c], {})
    assert len(rows) == 1 and rows[0]["requirement_ids"] == [a.id, b.id]


def test_different_actors_in_titles_not_reported_as_contradiction(db):
    a = requirement(db, "允许申请退款")
    b = requirement(db, "禁止申请退款")
    a.title = "游客尾款退款权限"
    b.title = "经销商尾款退款权限"
    assert ambiguity.detect_deterministic_conflicts([a, b], {}) == []


@pytest.mark.parametrize("state", ["未完成核销", "尚未完成核销", "未核销"])
def test_unverified_ticket_is_not_a_verified_ticket(db, state):
    from app.testpoint.refund_review import review_refund_points

    a, b = requirement(db, "核销说明"), requirement(db, "退款说明")
    x, y = point(db, a), point(db, b)
    x.title = f"{state}的期票发起退款"
    x.expected_behavior = "退款申请被拒绝"
    y.title = "已核销的期票发起退款"
    y.expected_behavior = "退款申请正常受理"
    db.commit()
    assert not review_refund_points(db, b)


@pytest.mark.parametrize("expected,review", [
    ("退款金额≤100.00元", False), ("退款金额不高于100元",False),
    ("退款金额低于100元",True), ("退款金额不得超过1000元",True),
    ("退款金额≥100元",True), ("退款金额不超过100天",True),
    ("定金金额不超过200元",False), ("退款金额超过100元时提示超出限额",False),
])
def test_generated_limit_must_preserve_value_unit_and_inclusivity(db, expected, review):
    req = requirement(db,"退款金额不超过100元")
    r = rule(db, req, text=req.description, is_explicit=True)
    p = point(db, req, r)
    row = gen._case_row(p,proposal(expected=expected),[r],[],covered_rule_ids={r.id})
    assert any("阈值" in issue for issue in row["quality_issues"]) == review


def test_unverified_rule_never_confers_explicit_reasoning(db):
    req = requirement(db, DENY)
    r = rule(db, req, is_explicit=False)
    row = gen._case_row(point(db,req,r),proposal(),[r],[],covered_rule_ids={r.id})
    assert row["reasoning_type"] != "explicit"
    assert row["status"] == "needs_review"


def test_source_comparison_distinguishes_equality_boundary_from_equivalent_aliases(db):
    a = requirement(db,"经销商退款金额不超过100元")
    b = requirement(db,"经销商退款金额≤100.00元")
    c = requirement(db,"游客退款金额低于100元")
    d = requirement(db,"经销商退款金额低于100元")
    assert not ambiguity.detect_numeric_conflicts([a,b,c])
    findings = ambiguity.detect_numeric_conflicts([a,b,c,d])
    assert len(findings) == 1
    assert findings[0]["requirement_ids"] == [a.id,b.id,d.id]


def test_numbered_copies_and_meaningful_amounts(db,monkeypatch):
    req = requirement(db,DENY)
    p = point(db,req,rule(db,req))
    copy = proposal("带序号的经销商尾款案例").model_copy(update={"steps":["1. 提交尾款退款申请"]})
    other = proposal("不同金额的经销商尾款案例").model_copy(update={"steps":["1.5元提交尾款退款申请"]})
    stats = generate(db,monkeypatch,[p],[proposal(),copy,other])
    assert stats["coverage_audit"]["duplicate_cases"] == 1
    assert stats["coverage_audit"]["distinct_checks"] == 2
