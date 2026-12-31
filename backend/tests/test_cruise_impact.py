"""同词异义、对象归属、跨准备单只读提示和人工改写。"""
import json
from copy import deepcopy
from datetime import datetime

import pytest

from app.models import BusinessRule, Document, Evidence, Requirement, ReviewRecord, TestCase, TestCaseVersion
from app.requirement import answer_impact, preparation
from app.requirement.assistant import Delivery, deliver
from tests.test_assistant_delivery import STORY
from tests.test_cruise_preparation import APPROVAL, CHANGE, CHECKIN, RELEASE, RISK, SYNC, SWAP, TICKET
from tests.test_preparation import api, preview, read, save
from tests.test_preparation_impact import answered, apply, report

PARTIAL = "同行游客部分退票时，只要同房仍有有效乘客，不释放整间房。"
FULL = "整单全退时，按订单实际占用的库存池释放名额。"
QUESTION = "部分退票时释放的是人数、床位还是整间房？"


def scenario(name, step):
    return {
        "name": name, "kind": "state_transition", "precondition": "同房型分布在两个池。",
        "data": "隔离样本甲乙两池", "steps": ["核对占用明细", step, "复查池内变更、隔离标记和可售数"],
        "expected": "释放记录只关联原占用订单。",
    }


def submit(api, answer=PARTIAL, question=QUESTION):
    c, sessions = api
    work = {
        **STORY, "title": "退票与实际占用归属", "rule_name": "退票与库存释放",
        "source": "业务手册 · 审批", "text": RELEASE, "quote": RELEASE, "questions": [question],
        "cases": [
            scenario("同房型两个池只释放实际占用池", "通过目标订单的全退申请"),
            scenario("同房仍有一人时的库存释放", "仅给一人退票，另一人保留"),
            scenario("处理超时后核对退票单", "模拟受理时发生超时"),
        ],
    }
    submitted = deliver(sessions.kw["bind"], Delivery.model_validate({"project": "受理与库存", "stories": [work]}), write=True)
    d = read(c, submitted["requirements"][0], submitted["project_id"]).json()
    return answered(c, d, answer)


@pytest.mark.parametrize("answer,question,pos", [
    (PARTIAL, QUESTION, 2),
    ("只退一张票时同住房间不对外释放。", "退票怎么释放？", 2),
    (FULL, "整单全退时如何释放？", 1),
])
def test_recommendation_reads_steps_without_exposing_them(api, answer, question, pos):
    c, sessions = api
    d = submit(api, answer, question)
    before = deepcopy(d["sheet"])
    with sessions() as db:
        audits = db.query(ReviewRecord).count()
    v = report(c, d)
    assert "隔离标记" not in json.dumps(v, ensure_ascii=False)
    assert [r["position"] for r in v["rows"] if r["action"] == "edit"] == [pos]
    by_pos = {r["position"]: r for r in v["rows"] if r.get("case_id")}
    other = by_pos[3-pos]
    assert other["action"] == "review" and not other["proposed"]
    assert "全退" in other["reason"] and "部分" in other["reason"]
    assert by_pos[3]["action"] == "review"
    assert read(c, d["id"], d["project_id"]).json()["sheet"] == before
    with sessions() as db:
        assert db.query(ReviewRecord).count() == audits
        assert db.query(TestCaseVersion).count() == 3
        assert all(case.status == "needs_review" for case in db.query(TestCase))
        item = db.get(TestCase, by_pos[pos]["case_id"])
        item.steps = ["以最新步骤复核", "改为不同适用范围"]
        db.commit()
    assert apply(c, d, v, rule=answer).status_code == 409


@pytest.mark.parametrize("question,answer,label,expected", [
    ("同房游客退票怎么释放？", PARTIAL, "同房型退票释放", "核对同房型实际占用。"),
    ("部分退票怎么退？", "部分退票不释放整间房，整单全退才释放。", "整单全退", "核对释放记录。"),
    ("甲订单如何释放库存？", "甲订单退票释放原库存池。", "乙订单退票", "核对库存释放。"),
    ("订单号 A-01 退票何时回补？", "订单号 A-01 退票后回补库存。", "订单号 B-01 退票", "回补库存。"),
    ("期票核销时如何记录时间？", "期票核销用回执时间。", "接站时核销", "核销时间为登记时间。"),
    ("经销商退尾款的条件？", "退尾款要核对申请人。", "经销商退定金", "核对申请人和定金。"),
])
def test_disjoint_rules_never_get_replacement(question, answer, label, expected):
    context = {"question": question, "answer": answer, "rules": [], "blocked": "", "focus": 1}
    rows = [dict(key="scenario:1", label=label, expected=expected)]
    answer_impact.advise(context, rows)
    item = next(r for r in rows if r["key"] == "scenario:1")
    assert item["action"] == "review" and item["proposed"] == ""
    assert any(r["action"] == "add" for r in rows)


@pytest.mark.parametrize("one,two", [("订单甲", "订单乙"), ("甲订单", "乙订单"), ("订单号 A-01", "订单号 B-01"),
                                     ("航次 V1", "航次 V2"), ("订单 1001", "订单 1002"),
                                     ("订单号 CR/001", "订单号 CR/002"), ("订单号「CR-A」", "订单号「CR-B」"),
                                     ("订单号『HX-01』", "订单号『HX-02』"), ("订单号“蓝海一号”", "订单号“蓝海二号”"),
                                     ("订单（A01）", "订单（B02）"), ("订单【HX-004】", "订单【HX-009】"),
                                     ("订单[HX01]", "订单[HX02]")])
def test_only_identity_changes(one, two):
    def matching(first, second):
        text = f"{first}换房后系统自动更新库存占用。{second}退票后系统自动释放库存池名额。"
        result = preparation.preview_text(text, False)
        assert len(result["analysis"]["rules"]) == 2
        return [i for i in result["sheet"]["scenarios"] if "换房" in i["label"] and "退票" in i["label"]]
    assert len(matching(one, one)) == 1
    assert not matching(one, two)
    for other, decision in ((one, "edit"), (two, "review")):
        context = {"question": f"{one}何时释放库存？", "answer": f"{one}退票后释放库存池名额。",
                   "rules": [], "blocked": "", "focus": 1}
        row = dict(key="scenario:1", label=other + "退票", expected="核对库存池释放。")
        answer_impact.advise(context, [row])
        assert row["action"] == decision and bool(row["proposed"]) == (decision == "edit")


def test_cross_requirement_hints_are_separate_from_write_targets(api):
    c, sessions = api

    def add(text, project=11):
        return save(c, preview(c, text, project_id=project))

    primary = add(CHANGE)
    approval = add(APPROVAL)
    add(CHANGE, 12)
    add("【背景】\n" + CHANGE)
    add("只改按钮名称为「换房更新库存占用」。")
    other = add("换房时系统自动更新库存占用。")
    with sessions() as db:
        db.get(Requirement, other["id"]).stale = True
        db.commit()
    target = preview(c, RELEASE, project_id=11)
    expected = {row["id"] for row in [primary, approval]}
    assert {r["id"] for r in target["related_checks"]} == expected
    d = answered(c, save(c, target), PARTIAL)
    view = report(c, d)
    assert {r["id"] for r in view["related_checks"]} == expected
    assert all(set(r) == {"id", "title", "reason"} and r["reason"] for r in view["related_checks"])
    assert all(not row.get("case_id") for row in view["rows"])
    assert apply(c, d, view, choices=[{"key":f"related:{primary['id']}", "action":"keep"}]).status_code == 409
    assert read(c, primary["id"]).json()["revision"] == 1
    # Stale or hidden neighbours may disappear, but can't invalidate this answer's own draft.
    with sessions() as db:
        db.get(Requirement, primary["id"]).deleted_at = datetime.now()
        req = db.get(Requirement, approval["id"])
        db.get(Document, req.document_id).version += 1
        db.commit()
    after = report(c, d)
    assert not after.get("related_checks") and after["token"] == view["token"]
    assert read(c, d["id"]).json()["related_checks"] == []


@pytest.mark.parametrize("mutation", ["rejected", "conflict", "archive_doc", "changed", "other", "unsafe"])
def test_hints_review_current_source_and_do_not_disclose_private_fields(api, mutation):
    c, sessions = api
    peer = save(c, preview(c, SWAP, project_id=11))
    assert preview(c, SYNC, project_id=11)["related_checks"][0]["id"] == peer["id"]
    with sessions() as db:
        item = db.get(Requirement, peer["id"])
        doc = db.get(Document, item.document_id)
        if mutation == "conflict":
            item.meta = {**item.meta, "conflicts":[{"acked": False}]}
        elif mutation == "archive_doc":
            doc.deleted_at = datetime.now()
        elif mutation == "changed":
            doc.raw = "临时替换"
        elif mutation == "other":
            item.project_id = 12
        elif mutation == "unsafe":
            item.title = "password=test-untrusted-title"
        else:
            item.review_status = "rejected"
        db.commit()
    assert not preview(c, SYNC, project_id=11).get("related_checks")


def test_false_friends_and_unscoped_preview_have_no_foreign_hints(api):
    c, _ = api
    save(c, preview(c, CHECKIN, project_id=11))
    assert not preview(c, RISK+"。\n"+TICKET, project_id=11).get("related_checks")
    save(c, preview(c, CHANGE, project_id=11))
    assert not preview(c, RELEASE).get("related_checks")
    assert not preview(c, "【待确认】\n"+RELEASE, project_id=11).get("related_checks")


@pytest.mark.parametrize("left,right", [
    ("订单 ID: TT-07", "订单 ID: TT-70"), ("订单号为Ａ０１", "订单编号 B01"),
    ("对甲订单", "对乙订单"), ("订单号#1201", "订单号#1202"),
    ("房间号 12A", "房间号 12B"), ("审批单 A-12", "审批单 A-13"),
    ("订单 A.1", "订单 A.2"), ("工单编号=IN_03", "工单编号=IN_04"),
])
def test_same_verbs_different_business_keys(left, right):
    from app.requirement.related_checks import combinations

    def pair(subject):
        return list(combinations([left + "换房后自动更新库存占用", subject + "退票后释放库存池名额"]))

    assert not pair(right) and len(pair(left)) == 1


@pytest.mark.parametrize("peer", [
    "退票后不释放库存池名额", "退票后暂缓释放库存池名额", "禁止退票后释放库存池名额",
    "导出退票后的库存池释放明细", "只列出退票的库存池释放记录", "退票后释放库存池名额吗？",
    "退票后库存池是否释放尚待确认", "仅供示例，退票后释放库存池名额",
    "系统只展示退票释放库存池流水", "退款单审批通过后同步释放库存池名额", "退单后释放库存池名额",
])
def test_no_branch_for_negative_or_read_only_action(peer):
    from app.requirement.related_checks import combinations

    assert not list(combinations([CHANGE, peer]))


@pytest.mark.parametrize("other", [
    "请假申请单待审批时显示操作列审批按钮", "待审批的报销申请单才显示操作列审批按钮",
    "采购申请单仅在待审核时显示审批入口",
])
def test_explicit_non_refund_approval_does_not_suggest_balance_or_inventory(other):
    from app.requirement.related_checks import combinations, comparisons
    from tests.test_preparation_generation import REFUND

    assert not list(combinations([REFUND, other]))
    assert not comparisons([other])


def test_a_roster_status_is_not_a_delivery_instruction():
    from app.requirement.related_checks import combinations

    assert not list(combinations([SWAP, "开航当天仅核对实名同步状态。"]))


def test_partial_answer_does_not_pretend_a_single_operator_is_one_of_many_travellers():
    ctx = dict(question=QUESTION, answer=PARTIAL, rules=[], blocked="", focus=1)
    other = dict(key="case:18", label="同房型退票", expected="退票时核对释放记录")
    rows = [other]
    answer_impact.advise(ctx, rows, conditions={"case:18":"仅一名审批人办理退票。"})
    assert other["action"] == "review" and not other["proposed"]
    fresh = next(x for x in rows if x["action"] == "add")
    assert "部分退票" in fresh["label"]
    assert all(term in fresh["proposed"] for term in ("票号", "同房", "整间房", "占用", "全退"))
    assert "必须释放" not in fresh["proposed"]


def test_order_in_test_data_can_block_a_textual_match_but_cannot_supply_a_rule(api):
    c, sessions = api
    d = submit(api, answer="订单 ID: AB-01 整单全退，释放该订单占用的库存池。", question="整单全退怎么释放？")
    with sessions() as db:
        item = db.query(TestCase).order_by(TestCase.id).first()
        item.test_data = {"订单 ID":"AB-02", "备注":"不可回传的样本"}
        db.commit()
    v = report(c, d)
    assert "不可回传的样本" not in str(v) and "AB-02" not in str(v)
    first = next(x for x in v["rows"] if x.get("position")==1)
    assert first["action"] == "review" and not first["proposed"]
    assert "编号" in first["reason"]


@pytest.mark.parametrize("ambiguous", [
    "订单号：HX01、HX02", "订单号：HX01, HX02", "订单号 HX01 和 HX02", "订单号「HX01」「HX02」",
    "订单号 HX01、订单号 HX02", "订单号 HX01@01", "订单号「HX01", "订单号：[未指明]", "订单号：…",
    "订单【HX01】、【HX02】", "订单 HX01 / HX02", "订单（HX01）及（HX02）", "订单编号未填",
])
def test_ambiguous_or_incomplete_ids_do_not_become_unspecified(ambiguous):
    from app.requirement.related_checks import combinations

    assert not list(combinations([ambiguous + "换房后更新库存占用", "订单号 HX01 退票后释放库存池名额"]))
    assert not list(combinations([ambiguous + "换房后更新库存占用", "退票后释放库存池名额"]))
    context = {"question": f"{ambiguous}退票怎么释放？", "answer": "退票后释放库存池名额。",
               "rules": [], "blocked": "", "focus": 1}
    row = dict(key="scenario:1", label="订单号 HX01 退票", expected="核对库存池释放。")
    answer_impact.advise(context, [row])
    assert row["action"] == "review" and row["scope_check"] and not row["proposed"]


def test_cross_sheet_compares_raw_identifiers_before_masking(api):
    c, _ = api
    original = save(c, preview(c, "订单号「CR-A」换房后系统自动更新库存占用。", project_id=11))
    def suggestions(ident):
        response = preview(c, f"订单号{ident}退票后系统自动释放库存池名额。", project_id=11)
        return [i["id"] for i in response["related_checks"]]
    assert suggestions("「CR-A」") == [original["id"]]
    assert suggestions("「CR-B」") == []
    assert suggestions(" CR-A、CR-B ") == []


def test_parentheses_with_states_are_not_identifiers():
    from app.requirement.related_checks import combinations, object_ids

    assert object_ids("订单（已付款）换房，订单【待审批】退票") == {}
    assert object_ids("订单（Ａ－０１）换房") == object_ids("订单号 A-01 退票") == {"订单": {"A-01"}}
    assert list(combinations(["订单（已付款）换房后更新库存占用", "订单（已审批）退票后释放库存池名额"]))


def test_completed_move_compares_the_original_subject_and_delayed_response():
    def labels(order, delayed):
        text = (f"订单号「CR-A」换房已完成，库存占用已更新。订单号「{order}」只给甲退票。"
                f"订单号「{delayed}」提交退票请求超时。")
        return [x["label"] for x in preparation.preview_text(text, False)["sheet"]["scenarios"]]
    assert not any("换房后部分退票" in label for label in labels("CR-B", "CR-B"))
    same = labels("CR-A", "CR-A")
    assert any("换房后部分退票" in label for label in same)
    assert any("原回执迟到" in label for label in same)
    assert not any("原回执迟到" in label for label in labels("CR-A", "CR-B"))


@pytest.mark.parametrize("change", ["missing_evidence", "rule_review", "not_snapshot", "reclassified"])
def test_reference_needs_live_evidence_and_respects_manual_review(api, change):
    c, sessions = api
    peer = save(c, preview(c, CHANGE, project_id=11))
    assert preview(c, RELEASE, project_id=11)["related_checks"]
    with sessions() as db:
        req = db.get(Requirement, peer["id"])
        doc = db.get(Document, req.document_id)
        evidence = db.query(Evidence).filter_by(target_id=req.id, target_type="requirement").one()
        if change == "missing_evidence":
            evidence.quote = "没有原句"
        elif change == "rule_review":
            db.query(BusinessRule).filter_by(requirement_id=req.id).one().review_status = "needs_review"
        elif change == "not_snapshot":
            doc.meta = {**doc.meta, "review_snapshot": False}
        else:
            req.meta = {**req.meta, "semantic_review": {"manual_classifications": {
                f"{evidence.id}:0":{"kind":"context","document_version_id":req.document_version_id}
            }}}
        db.commit()
    assert not preview(c, RELEASE, project_id=11)["related_checks"]


def test_same_topic_does_not_crowd_out_a_different_control(api):
    c, _ = api
    old = save(c, preview(c, CHANGE, project_id=11))
    for name in ("一", "二", "三", "四", "五"):
        save(c, preview(c, "类别" + name + "，" + APPROVAL, project_id=11))
    refs = preview(c, RELEASE, project_id=11)["related_checks"]
    assert len(refs) == 4 and old["id"] in {r["id"] for r in refs}
    assert len({r["reason"] for r in refs}) == 2


def test_only_load_possible_companions_in_one_query(api):
    from sqlalchemy import event
    from app.requirement.preparation_impact import related

    c, sessions = api
    target = preview(c, RELEASE, project_id=11)
    peer = save(c, preview(c, CHANGE, project_id=11))
    for n in range(8):
        save(c, preview(c, f"订单金额大于{n+1}元时必须经过主管审批。", project_id=11))
    loaded, queries = [], []
    with sessions() as db:
        event.listen(db, "loaded_as_persistent", lambda s,x: loaded.append(x.id) if isinstance(x,Requirement) else None)
        event.listen(db, "do_orm_execute", lambda state: queries.append(state.is_select))
        refs = related(db,target)
    assert [r["id"] for r in refs] == [peer["id"]]
    assert queries == [True] and set(loaded) <= {peer["id"]}
