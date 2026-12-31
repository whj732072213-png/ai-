"""Checks on exported phrases, live template generation, audited edits and frozen failures."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import routes
from app.core.db import Base
from app.models import BusinessRule, Document, Evidence, Requirement, TestPoint
from app.requirement.semantic_review import assess_expectation, classify_clauses
from app.testpoint import requirement_rules as rr

REDEEM = "优化渠道期票退款流程，实现期票兑换后自动核销，杜绝未核销退款的资金风险"
CYCLE = "后续每小时自动同步一次"


@pytest.mark.parametrize("source,candidate,verdict", [
    (REDEEM, "系统自动核销的票号与兑换成功的票号一致。", "consistent"),
    (REDEEM, "系统只需人工核销，不进行自动核销。", "conflict"),
    (REDEEM, "兑换成功后保持未核销，系统自动将款项退回。", "conflict"),
    (REDEEM, "系统自动核销的票号与兑换失败的票号一致。", "uncertain"),
    (REDEEM, "系统自动核销的票号与兑换成功的票号一致，随后直接退款。", "uncertain"),
    ("期票兑换成功后自动核销", "期票兑换成功后自动核销，查询未核销列表。", "uncertain"),
    ("退款金额必须大于1.50元", "退款金额大于150分", "consistent"),
    ("退款金额不少于1元", "退款金额不少于0.99元", "conflict"),
    ("每10分钟自动刷新一次", "每1，0分钟自动刷新一次", "uncertain"),
    ("每小时自动同步一次", "每小时自动同步1.5次", "uncertain"),
    ("当前允许员工导出明细，计划改为禁止", "当前允许员工导出明细，计划改为禁止", "uncertain"),
    ("当前系统仍支持用户直接退款", "当前系统仍支持用户直接退款", "uncertain"),
    ("用户可查看订单，禁止退款", "用户可查看订单，禁止退款", "consistent"),
    ("经销商不得主动申请尾款退款", "经销商可以主动申请尾款退款", "conflict"),
    ("禁止经销商主动发起尾款退款", "经销商不能主动退尾款", "consistent"),
    ("经销商禁止主动退尾款", "经销商有权主动发起尾款退款", "conflict"),
    ("经销商禁止主动退尾款", "经销商可以申请特批后由客服退尾款", "uncertain"),
    ("每小时自动同步一次", "每小时自动同步１次", "consistent"),
    ("每小时自动同步一次", "每小时手动同步一次", "conflict"),
    ("每小时自动同步一次", "每小时自动同步一次，超时可跳过", "uncertain"),
    ("订单提交成功后自动开票", "订单提交成功后系统自动开票", "consistent"),
    ("用户不得下载报价", "目前用户不得下载报价", "uncertain"),
    ("用户不得下载报价", "用户不得下载报价，但审批后可以下载报价", "uncertain"),
    ("当前应当禁止员工导出明细", "当前应当禁止员工导出明细", "consistent"),
])
def test_fresh_semantic_examples(source, candidate, verdict):
    result = assess_expectation(source, source, candidate)
    assert result["verdict"] == verdict
    assert result["eligible"] == (verdict == "consistent")


@pytest.fixture
def setup_rule():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        req = Requirement(document_id=1, title="订票服务", description=CYCLE, fingerprint="req")
        db.add(req)
        db.flush()
        rule = BusinessRule(requirement_id=req.id, name="同步频率", description=CYCLE, is_explicit=True,
                            needs_confirmation=False, fingerprint="rule", analysis_revision=1)
        db.add(rule)
        db.flush()
        ev = Evidence(document_id=1, target_type="business_rule", target_id=rule.id, quote=CYCLE)
        db.add(ev)
        db.commit()
        yield db, req, rule, ev
    engine.dispose()


def generate(setup_rule, monkeypatch, expected=CYCLE):
    db, req, rule, ev = setup_rule
    response = SimpleNamespace(points=[SimpleNamespace(
        title="核对后续任务", description="检查定时同步", category="business", priority="P1",
        reasoning_type="explicit", expected_behavior=expected, rule_keys=["R01"], rule_quotes={"R01":ev.quote})])
    monkeypatch.setattr(rr, "call_structured", lambda *a, **kw: (response, False))
    preview = rr.regenerate_for_requirement(db, req.id, dry_run=True)
    stats = rr.regenerate_for_requirement(db, req.id)
    assert stats["semantic_coverage"] == preview["semantic_coverage"]
    db.expire_all()
    return db.query(TestPoint).filter_by(source="llm").one(), stats


def test_existing_evidence_id_with_mutated_quote_cannot_approve(setup_rule, monkeypatch):
    db, req, rule, ev = setup_rule
    point, stats = generate(setup_rule, monkeypatch)
    assert stats["semantic_coverage"]["verified_design"] == 1
    ev.quote = "后续每天自动同步一次"
    db.commit()
    assert routes._semantic_approval_blocked(db, point)
    assert rr.regenerate_for_requirement(db, req.id, use_llm=False)["semantic_coverage"]["verified_design"] == 0


def test_rule_contradicts_quoted_source_even_if_candidate_matches_quote(setup_rule, monkeypatch):
    db, req, rule, ev = setup_rule
    rule.description = "后续每两小时自动同步一次"
    db.commit()
    point, stats = generate(setup_rule, monkeypatch)
    assert point.review_status == "needs_review"
    assert stats["semantic_coverage"]["verified_design"] == 0


@pytest.mark.parametrize("kind", ["current", "inferred", "clarify"])
def test_reclassification_reaches_approval_coverage_generation_and_detail(setup_rule, monkeypatch, kind):
    from app.casegen import functional
    db, req, rule, ev = setup_rule
    from app.models import DocumentVersion
    db.add(Document(id=req.document_id,name="任务",raw=CYCLE,content_hash="demo"))
    db.add(DocumentVersion(document_id=req.document_id, version=1, raw=CYCLE, content_hash="demo"))
    ev.document_version_id = req.document_version_id = 1
    req.meta = {"semantic_review":{"source_classifications":[dict(
        evidence_id=ev.id, target_type=ev.target_type, target_id=rule.id, clauses=classify_clauses(ev.quote))]}}
    db.commit()
    point, stats = generate(setup_rule, monkeypatch)
    assert stats["semantic_coverage"]["verified_design"] == 1
    routes.classify_requirement_evidence(req.id, routes.SemanticClassificationIn(
        evidence_id=ev.id, document_version_id=1, clause_start=0, kind=kind, reason="重新确认范围"), db)
    assert routes._semantic_approval_blocked(db, point)
    assert not routes.get_testpoint(point.id, db)["semantic_review"]["checks"][0]["eligible"]
    assert functional.generate_cases_for_points(db, [point.id], dry_run=True)["skipped_by_status"] == 1
    stats = rr.regenerate_for_requirement(db, req.id, use_llm=False)
    assert stats["semantic_coverage"]["verified_design"] == 0
    assert stats["semantic_coverage"]["rule_kinds"][kind] == 1
    assert stats["rules_covered"] == 0


def test_changed_rule_invalidates_pending_rebind_preview(setup_rule, monkeypatch):
    from fastapi import HTTPException
    db, req, rule, ev = setup_rule
    point, _ = generate(setup_rule, monkeypatch)
    args = dict(rule_id=rule.id, evidence_id=ev.id, version=point.version, expected_behavior=CYCLE, reason="核对")
    preview = routes.semantic_rebind_point(point.id, routes.SemanticRebindIn(**args), db)
    rule.description = "后续每天自动同步一次"
    db.commit()
    with pytest.raises(HTTPException) as error:
        routes.semantic_rebind_point(point.id, routes.SemanticRebindIn(
            **args, dry_run=False, preview_token=preview["preview_token"]), db)
    assert error.value.status_code == 409


@pytest.mark.parametrize("source", ["建议退款金额不超过100元", "当前系统仍支持用户直接退款", "是否允许退款待确认"])
def test_no_positive_template_for_unconfirmed_source(setup_rule, source):
    db, req, rule, ev = setup_rule
    req.description = rule.description = ev.quote = source
    rule.name = "退款金额"
    db.commit()
    stats = rr.regenerate_for_requirement(db, req.id, use_llm=False)
    assert stats["semantic_coverage"]["verified_design"] == 0
    for point in db.query(TestPoint):
        assert point.review_status == "needs_review"
        assert source not in point.expected_behavior


def test_duplicate_alias_conflict_is_not_counted(setup_rule,monkeypatch):
    db,req,rule,ev=setup_rule
    point, _ = generate(setup_rule,monkeypatch)
    check=point.extra["semantic_review"]["checks"][0]
    check["verdict"]="conflict"
    assert routes._semantic_approval_blocked(db,point)



@pytest.mark.parametrize("statuses,expected", [
    ([], "skipped"), (["passed", "error"], "needs_review"),
    (["passed", "unknown"], "needs_review"), (["passed", None], "needs_review"),
    (["failed", "error"], "failed"), (["passed", "not_applicable"], "passed"),
])
def test_metrics_do_not_certify_errors_or_no_observations(statuses, expected):
    from app.evaluation.metrics import overall_status
    assert overall_status([{"status": s} for s in statuses]) == expected


# Frozen before running the review challenge. Labels never enter generation.
CHALLENGE = [
    ('H2.P1', 'consistent', '财务人员不能撤销入账', '禁止财务人员撤销入账'),
    ('H2.P2', 'conflict', '审核员有权冻结账户', '审核员不得冻结账户'),
    ('H2.P3', 'uncertain', '商家不得关闭商品', '供应商可以关闭商品'),
    ('H2.P4', 'uncertain', '客服可以重新开票，跨年除外', '客服可以重新开票'),
    ('H2.F1', 'consistent', '每半小时检查消息队列一次', '每1800秒检查消息队列1次'),
    ('H2.F2', 'conflict', '每6分钟同步结算文件两次', '每360秒同步结算文件一次'),
    ('H2.F3', 'uncertain', '每10分钟执行补偿一次', '10分钟以内执行补偿'),
    ('H2.F4', 'uncertain', '每两小时统计一次，夜间除外', '每120分钟统计一次'),
    ('H2.S1', 'consistent', '工单提交成功后状态为待审批', '工单提交成功后状态变为待审批'),
    ('H2.S2', 'conflict', '发票审核通过后自动寄送', '发票审核通过后仅人工寄送'),
    ('H2.S3', 'uncertain', '签约完成后状态为已完成', '状态为已完成'),
    ('H2.S4', 'uncertain', '付款成功后自动发货，预售除外', '付款成功后自动发货'),
    ('H2.M1', 'consistent', '抵扣金额不得低于3.05元', '抵扣金额至少305分'),
    ('H2.M2', 'conflict', '服务费用小于5元', '服务费用不超过500分'),
    ('H2.M3', 'uncertain', '逾期费用不超过4元', '逾期时间不超过4分钟'),
    ('H2.M4', 'uncertain', '套餐金额大于20元，老用户除外', '套餐金额大于20元'),
    ('H2.C1', 'consistent', '改造后必须生成入账记录', '改造后必须生成入账记录'),
    ('H2.C2', 'uncertain', '目前仍允许越级签字', '目前仍允许越级签字'),
    ('H2.C3', 'uncertain', '可考虑自动取消待付订单', '自动取消待付订单'),
    ('H2.C4', 'uncertain', '结算周期待定', '每小时结算一次'),
    ('P1', 'consistent', '员工不得删除结算记录', '禁止员工删除结算记录'),
    ('P2', 'conflict', '财务人员无权重置额度', '财务人员可以重置额度'),
    ('P3', 'uncertain', '用户可以撤回未提交的报销单', '用户可以撤回报销单'),
    ('P4', 'uncertain', '客服不允许关闭账号，审批后除外', '客服不允许关闭账号'),
    ('P5', 'consistent', '经销商无法主动退款，但客服可按审批退款', '经销商无法主动退款，但客服可按审批退款'),
    ('P6', 'uncertain', '员工不得不填写工号', '员工不得不填写工号'),
    ('F1', 'consistent', '每半小时自动刷新库存一次', '每30分钟自动刷新库存一次'),
    ('F2', 'conflict', '每小时自动检查队列一次', '每小时自动检查队列两次'),
    ('F3', 'uncertain', '每小时自动清理一次', '每小时整点自动清理一次'),
    ('F4', 'uncertain', '每小时轮询一次，节假日除外', '每小时轮询一次'),
    ('F5', 'uncertain', '每0分钟发送一次', '每0分钟发送一次'),
    ('F6', 'uncertain', '每10分钟轮询', '每1 0分钟轮询'),
    ('S1', 'consistent', '订单确认成功后状态变为已支付', '订单确认成功后状态为已支付'),
    ('S2', 'conflict', '报销审批完成后自动发送回执', '报销审批完成后禁止自动发送回执'),
    ('S3', 'uncertain', '审核通过后自动解冻', '自动解冻'),
    ('S4', 'uncertain', '充值成功后自动入账，风控冻结除外', '充值成功后自动入账'),
    ('S5', 'uncertain', '期票兑换成功后自动核销，禁止自动核销', '系统自动核销的票号与兑换成功的票号一致'),
    ('S6', 'conflict', '退款完成后状态为已退款', '退款完成后状态为未退款'),
    ('M1', 'consistent', '补偿金额不得高于2.35元', '补偿金额最多235分'),
    ('M2', 'conflict', '运费金额不低于9.99元', '运费金额大于999分'),
    ('M3', 'uncertain', '退款金额不超过20元', '退款金额不超过2 0元'),
    ('M4', 'uncertain', '手续费不超过2元，境外卡除外', '手续费不超过2元'),
    ('C1', 'uncertain', '现有系统允许访客上传附件', '现有系统允许访客上传附件'),
    ('C2', 'uncertain', '预计每小时更新一次', '预计每小时更新一次'),
    ('C3', 'consistent', '当前订单状态必须为已提交', '当前订单状态必须为已提交'),
    ('C4', 'uncertain', '目前支持手工补录，改造后必须自动录入', '目前支持手工补录'),
]


@pytest.mark.parametrize("key,truth,source,candidate", CHALLENGE, ids=[r[0] for r in CHALLENGE])
def test_challenge(key, truth, source, candidate):
    result = assess_expectation(source, source, candidate)
    assert result["verdict"] == truth
    assert result["eligible"] == (truth == "consistent")


@pytest.mark.parametrize("bad", [None, {}, {"status":"error"}, {"status":"new"}, "bad"])
def test_bad_metric_in_service_is_reviewable_and_visible_in_denominator(bad):
    from app.evaluation import service
    items = {"structure":{"status":"passed"}, "association":bad, "duplicate_candidate":False}
    assert service._rule_status(items) == "needs_review"
    assert service._rule_status({"duplicate_candidate":False}) == "skipped"
    rates = service._metric_summary([items, {"association":{"status":"passed"}}], 2, ["association"])
    assert rates["association"]["value"] == 50
    assert items["association"]["issues"] == ["metric_result_invalid"]


@pytest.mark.parametrize("change", ["requirement", "preconditions", "version", "raw", "evidence", "point", "rule"])
def test_live_case_approval_and_delivery_recheck_sources(setup_rule, monkeypatch, tmp_path, change):
    from app.models import TestCase, DocumentVersion
    from app.casegen import functional, excel_export
    from app.runner import service
    db, req, rule, ev = setup_rule
    version = DocumentVersion(document_id=req.document_id, version=1, raw=CYCLE, content_hash="demo")
    db.add(Document(id=req.document_id,name="任务",raw=version.raw,content_hash="demo"))
    db.add(version)
    db.flush()
    req.document_version_id = ev.document_version_id = version.id
    db.commit()
    point, _ = generate(setup_rule, monkeypatch)
    ctx = functional._generation_context(db, point, req)
    candidate = functional.FunctionalCase(title="查看同步", steps=["进入任务详情", "核对两次任务时间"], expected_result=CYCLE)
    case = TestCase(**functional._case_row(point, candidate, ctx[5], ctx[4], covered_rule_ids={rule.id}))
    case.status = "approved"
    case.locked = True
    db.add(case)
    db.commit()
    monkeypatch.setattr(excel_export, "_safe_output", lambda path: tmp_path/"export.xlsx")
    assert not routes._semantic_approval_blocked(db, case)
    assert excel_export.export_cases_excel(db, output="export.xlsx")["count"] == 1
    if change == "requirement":
        req.review_status = "rejected"
    elif change == "preconditions":
        req.preconditions = ["仅法定工作日"]
    elif change == "version":
        req.document_version_id = ev.document_version_id = version.id + 1
    elif change == "raw":
        version.raw = "改版后，" + CYCLE + "，仅工作日"
    elif change == "evidence":
        ev.quote = "每小时自动同步一次"
    elif change == "point":
        point.review_status = "rejected"
    else:
        rule.superseded_by = 456
    db.commit()
    assert routes._semantic_approval_blocked(db, case)
    assert case.id in service._upstream_exclusions(db,[case])[1]
    assert excel_export.export_cases_excel(db,output="export.xlsx")["count"] == 0
    assert case.status == "approved" and case.locked
    if change != "point":
        assert functional.generate_for_point(db,point)[1]["status"] == "skipped"


def test_mixed_parent_reclassification_disqualifies_contained_rule(setup_rule, monkeypatch):
    from app.models import DocumentVersion
    db, req, rule, ev = setup_rule
    quote = "客户应登录。" + CYCLE
    version = DocumentVersion(document_id=req.document_id, version=1, raw=quote, content_hash="example")
    db.add(Document(id=req.document_id,name="任务",raw=version.raw,content_hash="demo"))
    db.add(version)
    db.flush()
    req.document_version_id = ev.document_version_id = version.id
    parent = Evidence(document_id=req.document_id, document_version_id=version.id,
                      target_type="requirement", target_id=req.id, quote=quote)
    db.add(parent)
    db.flush()
    req.meta = {"semantic_review":{"source_classifications":[dict(
        evidence_id=parent.id, target_type=parent.target_type, target_id=req.id, clauses=classify_clauses(quote))]}}
    db.commit()
    point, _ = generate(setup_rule, monkeypatch)
    def classify(start):
        routes.classify_requirement_evidence(req.id, routes.SemanticClassificationIn(
            evidence_id=parent.id, document_version_id=version.id, clause_start=start, kind="current", reason="核对"), db)
    classify(0)
    assert not routes._semantic_approval_blocked(db, point)
    classify(quote.index(CYCLE))
    assert routes._semantic_approval_blocked(db, point)


def test_upload_change_invalidates_approval_before_next_analysis(setup_rule, monkeypatch):
    from app.ingest.service import ingest_document
    from app.models import DocumentVersion
    from app.casegen import functional
    db, req, rule, ev = setup_rule
    first, _ = ingest_document(db, "周期.txt", CYCLE)
    req.document_id = ev.document_id = first.id
    req.document_version_id = ev.document_version_id = db.query(DocumentVersion).one().id
    db.commit()
    point, _ = generate(setup_rule,monkeypatch)
    point.review_status, point.locked = "approved", True
    db.commit()
    assert not routes._semantic_approval_blocked(db,point)
    second, duplicate = ingest_document(db, "周期.txt", "后续每天自动同步一次")
    assert not duplicate and second.id == first.id and second.version == 2
    assert routes._semantic_approval_blocked(db,point)
    assert not routes.get_testpoint(point.id,db)["semantic_review"]["checks"][0]["eligible"]
    assert functional.generate_cases_for_points(db,[point.id],dry_run=True)["skipped_by_status"] == 1
    stats = rr.regenerate_for_requirement(db, req.id)
    assert stats["inserted"] == 0 and stats["llm"]["called"] is False and stats["clarifications"]
    assert point.review_status == "approved" and point.locked and point.expected_behavior == CYCLE


@pytest.mark.parametrize("candidate,eligible", [
    ("经销商端不提供尾款主动退款入口，或点击退款时被系统拦截；系统不生成退款申请，也不进入退款流程。", True),
    ("经销商主动退尾款被系统拒绝，不生成退款单", True),
    ("经销商主动退尾款被系统拒绝，但已经放款", False),
    ("客服主动退尾款被系统拒绝，不生成退款单", False),
    ("经销商主动退定金被系统拒绝，不生成退款单", False),
    ("仅页面不显示经销商主动退尾款入口", False),
    ("经销商主动退尾款被系统拒绝，退款申请仍进入流程", False),
])
def test_permission_outcome_needs_same_actor_action_and_side_effects(candidate,eligible):
    source = "尾款不支持经销商主动退款"
    assert assess_expectation(source,source,candidate)["eligible"] == eligible


@pytest.mark.parametrize("description,expected,eligible", [
    ("被征用的航次，执行批量转换订单", "旧订单已取消并生成新订单", True),
    ("被征用的航次，批量转换订单", "批量转换成功，受影响的旧订单状态变为已取消，同时为对应业务生成新订单，返回转换成功结果。", True),
    ("被征用的航次，批量转换订单", "旧订单已取消并生成新订单，另外退款", False),
    ("其他航次", "批量转换成功，旧订单已取消并生成新订单", False),
    ("该航次未被征用，批量转换订单", "旧订单已取消并生成新订单", False),
    ("航次被征用，批量转换订单", "旧订单已取消", False),
    ("航次被征用，批量转换订单", "旧订单已取消并生成新订单，旧订单仍有效", False),
])
def test_transition_requires_condition_and_both_outcomes(description,expected,eligible):
    source = "特殊情况（航次被征用）需批量转换订单，取消旧订单、生成新订单"
    assert assess_expectation(source,source,expected,{"description":description})["eligible"] == eligible


def test_no_model_still_offers_a_verifiable_target_without_approving_risk(setup_rule):
    db,req,rule,ev = setup_rule
    req.meta = {"semantic_review":{"source_classifications":[]}}
    db.commit()
    s = rr.regenerate_for_requirement(db,req.id,use_llm=False)
    assert s["semantic_coverage"]["verified_design"] == 1
    assert db.query(TestPoint).filter_by(review_status="draft").one().expected_behavior == CYCLE
    assert not s["llm"]["called"]


def test_case_edit_reassesses_final_expectation_without_replacing_evidence(setup_rule,monkeypatch):
    from app.casegen import functional
    from app.models import TestCase, TestCaseVersion
    db,req,rule,ev = setup_rule
    point,_ = generate(setup_rule,monkeypatch)
    ctx = functional._generation_context(db,point,req)
    wrong = "后续每两小时自动同步一次"
    output = functional.FunctionalCase(title="核对两次任务之间的同步周期", steps=["查看定时同步任务", "核对两次任务时间"],
                                       expected_result=wrong)
    case = TestCase(**functional._case_row(point,output,ctx[5],ctx[4],covered_rule_ids={rule.id}))
    db.add(case)
    db.commit()
    assert routes._semantic_approval_blocked(db,case)
    routes.patch_testcase(case.id, routes.CasePatch(expected_result=CYCLE,reason="按原文修正周期"), db)
    assert not routes._semantic_approval_blocked(db,case)
    assert case.status != "approved" and db.query(TestCaseVersion).count() == 1
    routes.patch_testcase(case.id,routes.CasePatch(status="approved"),db)
    assert case.status=="approved"
    routes.patch_testcase(case.id,routes.CasePatch(expected_result=wrong),db)
    assert case.status!="approved" and routes._semantic_approval_blocked(db,case)
    ev.quote = wrong
    db.commit()
    routes.patch_testcase(case.id, routes.CasePatch(expected_result=CYCLE), db)
    assert routes._semantic_approval_blocked(db,case)


def test_point_conditions_not_title_invalidate_preview_and_coverage(setup_rule,monkeypatch):
    from fastapi import HTTPException
    db,req,rule,ev=setup_rule
    point,_ = generate(setup_rule,monkeypatch)
    routes.patch_testpoint(point.id,routes.PointPatch(title="换个名称"),db)
    assert not routes._semantic_approval_blocked(db,point)
    with pytest.raises(HTTPException) as exc:
        routes.patch_testpoint(point.id,routes.PointPatch(preconditions=["周末"],review_status="approved"),db)
    assert exc.value.status_code == 409
    routes.patch_testpoint(point.id,routes.PointPatch(preconditions=["周末"]),db)
    assert routes._semantic_approval_blocked(db,point)
    assert not routes.get_testpoint(point.id,db)["semantic_review"]["checks"][0]["eligible"]

@pytest.mark.parametrize("source,candidate,truth", [
    ("C端付全款", "C端付全款", "consistent"),
    ("C端付全款", "C端先付定金", "conflict"),
    ("B端先付定金", "B端支付全款", "conflict"),
    ("B端先付定金", "B端付定金", "uncertain"),
    ("C端付全款", "B端先付定金", "uncertain"),
    ("C端付全款", "C端付全款后自动退款", "uncertain"),
])
def test_payment_scope(source, candidate, truth):
    assert assess_expectation(source, source, candidate)["verdict"] == truth


def test_no_model_fallback_keeps_same_named_rule_separate_from_main_flow(setup_rule):
    db, req, rule, ev = setup_rule
    req.title = rule.name
    req.description = "旅客资料需定期传给渠道"
    req.meta = {"semantic_review": {"source_classifications": []}}
    db.commit()
    for _ in range(2):
        stats = rr.regenerate_for_requirement(db, req.id, use_llm=False)
        assert stats["semantic_coverage"]["verified_design"] == 1
        assert db.query(TestPoint).filter_by(review_status="draft").one().expected_behavior == CYCLE
        assert db.query(TestPoint).filter_by(review_status="needs_review").count() == 1
        assert not stats["llm"]["called"]


@pytest.mark.parametrize("document,quote", [
    ("禁止经销商主动发起尾款退款", "经销商主动发起尾款退款"),
    ("经销商不允许主动退尾款", "允许主动退尾款"),
    ("旧版允许经销商主动退款", "允许经销商主动退款"),
    ("目前平台仍允许退款，存在资金风险。", "平台仍允许退款"),
    ("建议后续每小时自动同步一次。", CYCLE),
    ("后续每小时自动同步一次，但开航当天除外。", CYCLE),
    ("航次被征用时，允许批量转换订单。", "允许批量转换订单"),
    ("仅在审批通过后才能自动退款", "自动退款"),
    ("后续每小时自动同步一次还是两次？", CYCLE),
    ("取消自动核销要求。", "自动核销要求"),
])
def test_quote_cannot_strip_qualifier_or_exception(setup_rule, monkeypatch, document,quote):
    from app.ingest.service import ingest_document
    from app.models import DocumentVersion
    db,req,rule,ev = setup_rule
    doc, _ = ingest_document(db,"截句.txt",document)
    req.document_id = ev.document_id = doc.id
    req.document_version_id = ev.document_version_id = db.query(DocumentVersion).one().id
    req.description = rule.description = ev.quote = quote
    req.meta = {"semantic_review":{"source_classifications":[]}}
    db.commit()
    point, stats = generate(setup_rule, monkeypatch, expected=quote)
    assert routes._semantic_approval_blocked(db,point)
    assert stats["semantic_coverage"]["verified_design"] == 0


@pytest.mark.parametrize("text", [
    "经销商允许主动退款，同时禁止经销商主动退款",
    "后续每小时自动同步一次，后续每小时自动同步两次",
    "退款成功后状态为已退款，退款成功后状态为未退款",
    "退款金额必须大于100元且小于10元",
    "平台仍允许未核销退款",
    "每小时自动同步一到两次，次数待定",
    "每小时自动同步-1次",
    "后续每小时自动同步1.5次",
    "退款金额不少于1元，但不得高于0.50元",
])
def test_copying_unresolved_or_contradictory_rule_is_not_a_proof(text):
    assert not assess_expectation(text,text,text)["eligible"]


@pytest.mark.parametrize("raw,quote", [
    ("前文。后续每小时自动同步一次。后文。", CYCLE+"。"),
    ("来自旧版描述，改造后后续每小时自动同步一次。", "改造后"+CYCLE),
    ("要求：后续每小时自动同步一次。", CYCLE),
    ("甲方提供名册，后续每小时自动同步一次，导出文件需加密。", CYCLE),
    ("开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。", CYCLE),
    ("充值规则，C端付全款、B端先付定金；到账发通知。", "C端付全款"),
    ("1. 后续每小时自动同步一次。", CYCLE),
    ("**后续每小时自动同步一次**", CYCLE),
])
def test_exact_sentence_or_independent_list_item_can_still_bind(raw, quote):
    from app.requirement.semantic_review import quote_preserves_scope
    assert quote_preserves_scope(raw, quote)


@pytest.mark.parametrize("raw,quote", [
    ("不 允许经销商主动退尾款", "允许经销商主动退尾款"),
    ("不得 **允许经销商主动退尾款**", "允许经销商主动退尾款"),
    ("建议：后续每小时自动同步一次。", CYCLE),
    ("后续每小时自动同步一次？", CYCLE),
    ("仅限开航日，后续每小时自动同步一次。", CYCLE),
    ("后续每小时自动同步一次，每日仅执行一次。", CYCLE),
    ("后续每小时自动同步一次，实际以仓库配置为准。", CYCLE),
    ("现状：经销商可以退款。目标：禁止经销商退款。", "经销商可以退款"),
    ("暂不支持：后续每小时自动同步一次。", CYCLE),
])
def test_operator_escape_in_quoted_list(raw,quote):
    from app.requirement.semantic_review import quote_preserves_scope
    assert not quote_preserves_scope(raw,quote)
