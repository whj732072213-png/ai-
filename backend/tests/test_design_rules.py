"""116 复验。原文冲突在起草之前处理，旧记录按同一规则复查。"""
import pytest

from app.core.conflict import obj_has_unresolved
from app.models import BusinessRule, Execution, Requirement, TestCase, TestPoint, TestCaseVersion
from app.requirement import preparation_rules
from app.requirement.preparation import analyze
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_advance import advance
from tests.test_design_document_scope import exported, read
from tests.test_design_guidance import approve, prepare, progress
from tests.test_preparation import api, preview
from tests.test_preparation_generation import cases, create, generate


LIMIT = "同一员工同一天只能提交一次改班申请。"
TIME = "支付后1小时内可以撤销订单。支付30分钟后禁止撤销订单。"
AMOUNT = "退款金额大于100元时必须主管审批"
EXEMPT = "退款金额大于100元时无需主管审批"
PAIR = AMOUNT+"。退款金额不超过100元时无需主管审批。"
NOTICE = "提交成功后必须向申请人发送通知"
RELEASE = "取消成功后释放名额"
CAPACITY = "同一场次只剩一个名额时，两人同时提交，最多一人成功。失败者不得扣款。"+RELEASE+"。"
CONFLICTS = [
    TIME, TIME.replace("1小时", "60分钟"), TIME.replace("1小时", "3600秒钟"),
    TIME.replace("支付30分钟后","支付后1800秒后"),
    TIME.replace("支付30分钟后","支付超过30分钟后"),
    "支付后15分钟内允许取消订单。支付后10分钟内禁止取消订单。",
    "退款金额100元以上（含100元）必须主管审批。退款金额100元及以下无需主管审批。",
    "退款金额100元以下（含100.00元）必须主管审批。退款金额大于等于100元无需主管审批。",
    "退款金额大于等于100元必须主管审批。退款金额100元及以下无需主管审批。",
    "1. "+AMOUNT+"。\n2. "+EXEMPT+"。", "（1）"+AMOUNT+"。\n（2）"+EXEMPT+"。",
    "1、"+AMOUNT+"。\n2、"+EXEMPT+"。", AMOUNT+"，"+EXEMPT+"。", AMOUNT+"。"+EXEMPT+"。",
    AMOUNT.replace("时","时，")+"，"+EXEMPT.replace("时","时，")+"。",
    "财务专员只能查看本部门账单，不得下载。财务专员可以下载本部门的账单。",
    "财务专员只能查看本部门的账单，不得下载。财务专员可以下载本部门账单。",
    LIMIT+"已撤回的申请仍占用次数。已撤回的申请不占用次数。",
    LIMIT+"\n已撤回的申请仍占用次数。\n已撤回的申请不占用次数。",
    "已撤回的申请仍占用次数。已撤回的申请不占用次数。",
    "已撤回的申请仍计入次数。已撤回的申请不占用次数。",
    "订单取消后15分钟内自动释放库存。人工冻结的订单除外。人工冻结的订单取消后15分钟内自动释放库存。",
]


@pytest.mark.parametrize("raw", CONFLICTS)
def test_equivalent_conflicts_do_not_reach_the_design_queue(api, raw):
    c, sessions = api
    groups, issues = analyze(raw)
    assert not groups["rules"] and issues, (groups, issues)
    assert all(line in raw for line in groups["unclear"])
    assert not supported_quotes(raw)
    assert "冲突" in str(preview(c,raw)["sheet"]["questions"])
    rid = create(c,raw)
    assert advance(c,rid)["step"] == "clarify"
    generate(c,rid)
    with sessions() as db:
        assert not db.query(BusinessRule).filter_by(requirement_id=rid).count()
        assert not db.query(TestPoint).filter_by(requirement_id=rid).count()
        assert not db.query(TestCase).count()


@pytest.mark.parametrize("raw", [
    PAIR,
    "退款金额100元以上（不含100元）必须主管审批。退款金额100元及以下无需主管审批。",
    AMOUNT+"，退款金额不超过100元时无需主管审批。",
    AMOUNT+"，退款金额大于100元时无需财务审批。",
    "1. 交易金额大于100元时必须主管审批。\n2. 退款金额大于100元时无需主管审批。",
    TIME.replace("30分钟","60分钟"), TIME.replace("支付30","发货30"),
    TIME.replace("1小时","1天"), TIME.replace("1小时","1个工作日"),
    TIME.replace("禁止撤销订单","禁止撤销申请"), TIME.replace("支付30","会员支付30"),
    "财务专员只能查看本部门账单，不得下载。财务专员可以下载其他部门的账单。",
    "财务专员只能查看本部门账单，不得下载。财务经理可以下载本部门的账单。",
    "财务专员只能查看本部门账单，不得下载。财务专员可以查看本部门的账单。",
    "订单取消后15分钟内自动释放库存。人工冻结的订单除外。人工冻结的订单取消后30分钟内自动释放库存。",
    LIMIT+"已撤回的申请仍占用次数。已驳回的申请不占用次数。",
    LIMIT+"已撤回的申请仍占用名额。已撤回的申请不占用次数。",
])
def test_distinct_time_money_object_and_actor_stay_distinct(raw):
    groups, issues = analyze(raw)
    assert groups["rules"] and not issues, (groups, issues)


def test_one_disputed_pair_never_suppresses_an_independent_rule(api):
    text = TIME+NOTICE+"。"
    assert supported_quotes(text) == [NOTICE]
    rid, pids, cids = prepare(api,text)
    assert len(pids)==1 and cids
    with api[1]() as db:
        assert {c.expected_result for c in db.query(TestCase)} == {NOTICE}
        assert {p.expected_behavior for p in db.query(TestPoint)} == {NOTICE}


def test_existing_approved_contradictions_are_blocked_without_modifying_history(api, monkeypatch, tmp_path):
    from app.casegen import exporter
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path/"export")
    c, sessions = api
    # 模拟按旧版可用原句保存的审批记录，退出该上下文后按现行口径重新核对。
    with monkeypatch.context() as old:
        # 预览、审核、导出现在共用完整的原文分析。只为这份历史样例模拟旧解析，保留所有审批和证据检查。
        current = preparation_rules.review_source

        def historical(raw):
            if raw == TIME:
                return preparation_rules.SourceReview(TIME.rstrip("。").split("。"), [], [])
            return current(raw)

        old.setattr(preparation_rules, "review_source", historical)
        rid, pids, cids = prepare(api, TIME)
        assert len(pids)==2 and cids
        for pid in pids:
            approve(c,"testpoints",pid)
        for cid in cids:
            approve(c,"testcases",cid)
        assert exported(c, project_id=11, requirement_id=rid)[0]
    assert progress(c,rid)["step"] == "clarify"
    assert exported(c, project_id=11, requirement_id=rid)[0] == set()
    for kind, idents in (("testpoints",pids),("testcases",cids)):
        for ident in idents:
            assert read(c, f"{kind}/{ident}").get("approval_blocker")
            assert c.post(f"/api/{kind}/{ident}/manual-review",json={"action":"approve"}).status_code==409
    with sessions() as db:
        assert all(case.status=="approved" and case.locked and case.version==1 for case in db.query(TestCase))
        assert not db.query(Execution).count()


def test_unambiguous_release_is_covered_without_inventing_a_time(api):
    c, sessions = api
    rid, pids, cids = prepare(api,CAPACITY)
    assert len(pids)==len(cids)==3
    with sessions() as db:
        case = db.query(TestCase).filter_by(expected_result=RELEASE).one()
        assert "取消成功" in case.name and "名额" in case.name
        assert "释放量" in str(case.steps) and "分钟" not in case.expected_result
    for ambiguous in ("是否取消成功后释放名额？","计划取消成功后释放名额。","旧版取消成功后释放名额。",
                      "取消成功后释放名额，冻结时是否同样释放？","取消后释放名额。"):
        assert not supported_quotes(ambiguous)


def test_complementary_amount_paths_can_be_grouped_and_remain_idempotent(api):
    c, sessions = api
    rid,pids,cids = prepare(api,PAIR)
    assert len(pids)==2 and len(cids)==4
    with sessions() as db:
        rows = db.query(TestCase).order_by(TestCase.id).all()
        assert len({case.name for case in rows}) == 4
        for case in rows:
            assert case.expected_result in PAIR
            assert ("大于100元" if case.expected_result==AMOUNT else "不超过100元") in case.name
        assert sum("99.99" in row.name and "100.01" in row.name for row in rows)==2
    for pid in pids:
        approve(c,"testpoints",pid)
    for cid in cids:
        approve(c,"testcases",cid)
    data = progress(c,rid,collect=True)
    assert data["step"]=="ready" and len(data["bundle"]["items"]) == 4
    cases(c,pids)
    with sessions() as db:
        assert db.query(TestCase).count()==db.query(TestCaseVersion).count()==4
        assert all(row.locked and not obj_has_unresolved(row) for row in db.query(TestCase))
        one,two = db.query(TestCase).order_by(TestCase.id).limit(2)
        two.name=one.name
        db.commit()
    assert "重名" in c.get(f"/api/reports/requirements/{rid}/design-progress",
                        params={"project_id":11,"collect":True}).text



def test_coverage_tracks_unresolved_text_separately_from_approved_case_counts(api, monkeypatch, tmp_path):
    from app.casegen import exporter
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "storage")
    c, sessions = api
    rid,pids,cids = prepare(api,TIME+"\n"+NOTICE+"。")
    assert len(pids)==1 and cids
    before = progress(c,rid)["source_coverage"]
    assert (before["eligible"],before["covered"],before["uncovered"],before["pending"])==(1,0,1,2)
    assert any(i["line"]==2 and i["quote"]==NOTICE and i["kind"]=="uncovered" for i in before["remaining"])
    assert before["conflicts"]
    approve(c,"testpoints",pids[0])
    for cid in cids:
        approve(c,"testcases",cid)
    ready = progress(c,rid,collect=True)
    assert ready["step"]=="ready"
    assert ready["cases"]["approved"] == ready["cases"]["total"]
    proof=ready["source_coverage"]
    assert (proof["covered"],proof["uncovered"],proof["pending"])==(1,0,2)
    assert {item["quote"] for item in proof["remaining"]} == set(TIME.rstrip("。").split("。"))
    assert all(item["line"] == 1 for item in proof["remaining"])
    assert proof["questions"] and all(type(q) is str for q in proof["questions"])
    assert len(ready["bundle"]["items"])==len(cids)
    res = c.post("/api/testcases/export-excel?dry_run=true",json={"project_id":11,"requirement_id":rid})
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")
    assert res.json()["count"]==len(cids)
    assert res.json()["source_coverage"]["pending"]==2
    with sessions() as db:
        assert not db.query(Execution).count()


def test_original_coverage_reacts_to_invalidated_case_and_does_not_count_background(api):
    c, sessions = api
    text = "旧版提交后允许扣款。\n"+CAPACITY
    rid,pids,cids = prepare(api,text)
    for pid in pids:
        approve(c,"testpoints",pid)
    for cid in cids:
        approve(c,"testcases",cid)
    coverage = progress(c,rid)["source_coverage"]
    assert (coverage["covered"],coverage["eligible"],coverage["pending"])==(3,3,0)
    with sessions() as db:
        db.query(TestCase).filter_by(expected_result=RELEASE).one().stale=True
        db.commit()
    coverage = progress(c,rid)["source_coverage"]
    assert coverage["covered"]==2
    assert coverage["remaining"]==[{"kind":"uncovered","line":2,"quote":RELEASE}]


def test_evaluator_keeps_historical_conflicting_drafts_out_of_passed(api,monkeypatch):
    from tests.test_evaluation_truth import _run
    from app.models import EvaluationSampleResult
    c,sessions=api
    with monkeypatch.context() as old:
        old.setattr(preparation_rules, "supported_quotes", lambda raw: raw.rstrip("。").split("。"))
        rid,pids,cids = prepare(api,TIME+NOTICE+"。")
    assert len(pids)==3 and cids
    run_id,_ = _run(c,dict(project_id=11,source_type="manual_selection",target_type="functional_testcase",
                           case_ids=cids,judge_enabled=False))
    with sessions() as db:
        rows=db.query(EvaluationSampleResult).filter_by(run_id=run_id).all()
        assert len(rows)==len(cids)
        for row in rows:
            if row.target_snapshot["expected_result"]==NOTICE:
                assert "source_rule_conflict" not in row.issue_codes
            else:
                assert "source_rule_conflict" in row.issue_codes and row.overall_status!="passed"
        assert not db.query(Execution).count()



@pytest.mark.parametrize("grouped,plain", [
    ("1,000", "1000"), ("10,000.50", "10000.5"), ("1,000,000", "1000000"),
    ("１，０００", "1000"), ("1,000", "500"),
])
def test_possible_grouped_currency_conflict_is_never_resolved_by_approving_only_one_side(grouped,plain):
    quoted = f"退款金额大于{grouped}元时必须主管审批"
    reverse = f"退款金额大于{plain}元时无需主管审批"
    raw = quoted+"。"+reverse+"。"+NOTICE+"。"
    report = preparation_rules.review_source(raw)
    assert report.conflicts
    assert report.eligible == [NOTICE]
    assert set(report.pending)=={quoted,reverse}
    assert all(q in raw for q in report.pending)


def test_uncertain_separator_is_not_permission_to_rewrite_money():
    grouped = "退款金额大于1,000元时必须主管审批"
    assert not supported_quotes(grouped)
    for other in ("退款金额不超过1000元时无需主管审批","退款金额大于1000元时无需经理审批"):
        report=preparation_rules.review_source(grouped+"。"+other+"。")
        assert not report.conflicts and report.eligible==[other]
    for number in ("1,00","1,0,00","1,0000","10,0"):
        assert not analyze(grouped.replace("1,000",number)+"。退款金额大于1000元时无需主管审批。")[1]


@pytest.mark.parametrize("text", [
    "支付后5分钟内可撤销。支付10分钟后不可撤销。",
    "支付后10分钟内可撤销。发货5分钟后不可撤销。",
    "支付后10分钟内可撤销订单。支付10分钟后不可撤销订单。",
    "提交后发送通知。取消成功后释放名额。",
])
def test_plain_actions_and_true_time_gaps_keep_their_own_conditions(api,text):
    c,sessions=api
    expected=text.rstrip("。").split("。")
    assert supported_quotes(text)==expected
    rid,pids,cids=prepare(api,text)
    assert len(pids)==2
    with sessions() as db:
        assert {row.expected_result for row in db.query(TestCase)}==set(expected)
    for pid in pids:
        approve(c,"testpoints",pid)
    for cid in cids:
        approve(c,"testcases",cid)
    proof=progress(c,rid,collect=True)
    assert (proof["source_coverage"]["covered"],proof["source_coverage"]["pending"])==(2,0)
    assert len(proof["bundle"]["items"])==len(cids)


@pytest.mark.parametrize("text", [
    "旧版支付后10分钟内可撤销。", "计划支付后5分钟内可撤销。", "支付后5分钟内可撤销吗？",
    "支付后5分钟内可撤销。支付4分钟后不可撤销。", "如果提交后发送通知。", "提交后发送通知？",
    "提交后是否发送通知？", "可能提交后发送通知。", "用户反馈支付后5分钟内可撤销。",
])
def test_no_positive_window_or_notification_extracted_from_an_uncertain_label(text):
    assert not supported_quotes(text)


def test_notification_does_not_invent_an_unconfirmed_channel(api):
    c,sessions = api
    text="提交后发送通知，渠道待定。"
    rid,points,_=prepare(api,text)
    proof=progress(c,rid)["source_coverage"]
    assert len(points)==1
    assert proof["pending"]==1
    assert {row["quote"] for row in proof["remaining"]}=={"提交后发送通知","渠道待定"}
    with sessions() as db:
        assert {r.expected_result for r in db.query(TestCase)}=={"提交后发送通知"}
        for case in db.query(TestCase):
            assert not any(channel in str(case.steps) for channel in ("短信","邮件","站内信"))
