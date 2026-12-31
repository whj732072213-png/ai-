"""人数、时段、月份与角色是不同的计数范围。相同数字不代表同一条限制。"""
import pytest
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from app.casegen.preparation_cases import structured_plan
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

MONTH = "每人每月最多领取3张餐券。上月领过的餐券不计入本月限额"
PEOPLE = "发票作废必须由两名不同的财务人员分别确认。同一人重复确认只计一次"
BOOK = "同一用户同一时段只能预约一个会议室。取消后该时段立即释放"
ROLES = "普通会员最多上传4个附件，企业会员最多上传6个附件"
STORE = "分店闭店时禁止下单，但已付款的订单仍可退款"
REPORT = "本期只调整报表按钮颜色，不改变结算金额和审批规则"
DOC = "。\n\n".join((MONTH, PEOPLE, BOOK, ROLES, STORE)) + "。"


def explicit(text):
    report = review_source(text + "。")
    assert report.eligible == [text] and not report.pending and not report.conflicts
    plan = structured_plan(text, text + "。")
    assert not plan.unmapped and plan.items
    assert all(
        r.basis == text and len(r.steps) >= 2 and r.setup and r.data and r.outcome for r in plan.items
    )
    return plan.items


@pytest.mark.parametrize("person,n,ticket", [("人", 3, "餐券"), ("名员工", 5, "交通券"), ("个用户", 1, "优惠券")])
def test_monthly_counter_has_explicit_reset_and_separate_person(person, n, ticket):
    text = f"每{person}每月最多领取{n}张{ticket}。上月领过的{ticket}不计入本月限额"
    rows = explicit(text)
    same = [r for r in rows if "本次序号" in r.data]
    assert {n, n + 1} <= {r.data["本次序号"] for r in same}
    for r in same:
        assert r.data["限额内"] == (r.data["本次序号"] <= n)
        assert str(r.data["本次序号"]) in r.outcome
    rollover = next(r for r in rows if "上月已领" in r.data)
    assert rollover.data["上月已领"] == n and "本月" in rollover.outcome
    assert "上月" in str(rollover.steps) and "明细" in str(rollover.steps)
    assert any("乙" in r.outcome and "甲" in r.outcome for r in rows)
    assert all(ticket in r.title and "券种不限" not in str(r) for r in rows)


@pytest.mark.parametrize("task,who", [("发票作废", "财务人员"), ("付款放行", "审核员"), ("合同生效", "法务人员")])
def test_confirmations_count_people_not_attempts(task, who):
    text = f"{task}必须由两名不同的{who}分别确认。同一人重复确认只计一次"
    rows = explicit(text)
    by_ids = {tuple(r.data["确认人顺序"]): r for r in rows}
    assert by_ids["甲", "甲"].data["有效人数"] == 1
    assert by_ids["甲", "乙"].data["有效人数"] == 2
    assert by_ids["甲", "甲", "乙"].data["有效人数"] == 2
    assert "不能" in by_ids["甲", "甲"].outcome
    assert "必要条件" in by_ids["甲", "乙"].outcome
    assert "甲再次" not in str(by_ids["甲", "乙"].steps)
    assert "另一个会话" in str(by_ids["甲", "甲"].steps)
    assert all(task in r.title and who in str(r) and "一定成功" not in r.outcome for r in rows)


@pytest.mark.parametrize("actor,item", [("用户", "会议室"), ("员工", "工位"), ("会员", "场地")])
def test_booking_lock_release_and_neighbor(actor, item):
    text = f"同一{actor}同一时段只能预约一个{item}。取消后该时段立即释放"
    rows = explicit(text)
    assert any("同一时段" in r.outcome and "两" in r.outcome for r in rows)
    release = next(r for r in rows if "取消" in r.title)
    assert "首个" in str(release.steps) and "取消成功" in str(release.steps) and "对照" in release.outcome
    assert "立即" in release.outcome and "秒" not in release.outcome
    assert "首个写请求" in str(release.steps)
    assert any("另一时段" in str(r.steps) for r in rows)
    assert all(item in r.title and actor in str(r) for r in rows)


@pytest.mark.parametrize(
    "a,b,m,n,unit,name",
    [
        ("普通会员", "企业会员", 4, 6, "个", "附件"),
        ("正式员工", "实习员工", 7, 2, "张", "图片"),
        ("个人用户", "机构用户", 1, 2, "份", "材料"),
    ],
)
def test_role_limits_use_different_inputs_and_a_common_probe(a, b, m, n, unit, name):
    raw = f"{a}最多上传{m}{unit}{name}，{b}最多上传{n}{unit}{name}"
    rows = explicit(raw)
    lookup = {(r.data["身份"], r.data["数量"]): r for r in rows}
    assert len(lookup) == len(rows)
    for role, cap in [(a, m), (b, n)]:
        for x in [cap, cap + 1, min(m, n) + 1]:
            row = lookup[role, x]
            assert row.data["上限"] == cap and row.data["限额内"] == (x <= cap)
            assert role in row.outcome and name in row.outcome
            assert "回查" in str(row.steps) and "整批拒绝" not in row.outcome


@pytest.mark.parametrize(
    "branch,state,action,past,work",
    [
        ("分店", "闭店", "下单", "已付款", "退款"),
        ("门店", "打烊", "下单", "已支付", "申请退款"),
        ("店铺", "暂停营业", "创建订单", "已付款", "申请退款"),
    ],
)
def test_closure_is_not_an_account_wide_ban(branch, state, action, past, work):
    text = f"{branch}{state}时禁止{action}，但{past}的订单仍可{work}"
    rows = explicit(text)
    assert len(rows) == 2
    one, two = rows
    assert state in one.outcome and "不得" in one.outcome and action in one.outcome
    assert past in two.outcome and work in two.outcome and "不得" in two.outcome
    assert "到账" not in two.outcome and "未付款" not in two.outcome
    assert all("编号" in str(r.steps) and branch in str(r) for r in rows)


def test_appearance_does_not_invent_amount_or_routing():
    # 与 128 统一，明确未改的范围不占测试点，缺色值必须留待确认。
    d = preview_text(REPORT + "。", False, with_actions=True)
    v = d["action_preview"]
    assert v["exploratory"] == v["planned"] == v["eligible"] == 0
    assert v["pending"] == 1 and not v["rows"]
    question, = d["sheet"]["questions"]
    assert REPORT in question["question"] and "色值" in question["question"]
    assert not structured_plan(REPORT, REPORT).items
    assert all(k not in str(d["sheet"]) for k in ("币种", "审批节点", "旧页", "主管", "放款"))


@pytest.mark.parametrize("before", ["新建时默认状态为待确认", "创建申请后默认状态为待审核", STORE])
@pytest.mark.parametrize("after", ["只有复核通过的工单才允许打印", "只有本部门主管能导出当月考勤"])
def test_a_complete_export_is_not_a_qualification_of_a_different_action(before, after):
    raw = before + "。" + after
    approval = review_source(raw)
    assert approval.eligible == [before, after] and not approval.pending
    assert all(quote_preserves_scope(raw, q) and structured_plan(q, raw).items for q in approval.eligible)


@pytest.mark.parametrize("tail", ["只有夜间门店例外", "但周末除外", "仅供参考", "仅限总部直营店"])
def test_implicit_restriction_is_still_part_of_the_action(tail):
    raw = STORE + "。" + tail
    assert not quote_preserves_scope(raw, STORE)
    assert STORE not in review_source(raw).eligible


def test_special_channel_and_time_both_remain_questions():
    draft = preview_text("商户应尽快完成退款，大客户可走特殊通道。", False, with_actions=True)
    assert not draft["action_preview"]["planned"]
    msg = "".join(q["question"] for q in draft["sheet"]["questions"])
    assert all(k in msg for k in ("大客户", "如何识别", "最迟", "记录", "特殊通道"))


@pytest.mark.parametrize("text", [MONTH, PEOPLE, BOOK])
def test_cannot_reuse_half_an_old_quote_after_reading_the_other_constraint(text):
    first, second = text.split("。")
    assert quote_preserves_scope(text, text)
    assert not quote_preserves_scope(text, first)
    assert not quote_preserves_scope(text, second)
    assert not review_source("旧版：" + text + "。").eligible


@pytest.mark.parametrize(
    "text",
    [
        MONTH.replace("的餐券", "的电影券"),
        MONTH.replace("不计入", "是否计入"),
        PEOPLE.replace("只计一次", "每次都计数"),
        PEOPLE.replace("两名", "三名"),
        BOOK.replace("立即", "次日"),
        BOOK.replace("取消后", "拒绝后"),
        BOOK.replace("同一时段", "任意时段"),
        ROLES.replace("企业会员", "普通会员"),
        ROLES.replace("个附件", "张附件"),
        STORE.replace("仍可", "是否允许"),
        STORE.replace("已付款", "未付款"),
        REPORT.replace("不改变", "改变"),
        REPORT + "，但财务审批例外",
        MONTH + "。但实习生不受限制",
        PEOPLE + "。仅供参考",
    ],
)
def test_wrong_key_or_missing_qualifier_cannot_supply_the_joined_case(text):
    rows = [r for q in review_source(text).eligible for r in structured_plan(q, text).items]
    assert not any(set(r.data) & {"上月已领", "确认人顺序", "时段", "限额内", "核对项", "闭店状态"} for r in rows)


@pytest.mark.parametrize(
    "src",
    [
        MONTH + "。" + MONTH.replace("3张", "5张"),
        ROLES + "。" + ROLES.replace("6个", "8个"),
    ],
)
def test_conflicting_limits_for_one_scope_never_both_approved(src):
    result = review_source(src)
    assert result.conflicts and not result.eligible


def test_all_five_keep_their_own_evidence_and_reach_export(api):
    c, _ = api
    preview = preview_text(DOC, False, with_actions=True)["action_preview"]
    assert preview["eligible"] == 5 and not preview["pending"] and not preview["unmapped"]
    expected = {MONTH, PEOPLE, BOOK, ROLES, STORE}
    assert {r["basis"] for r in preview["rows"]} == expected
    assert all(r["basis"] in DOC.splitlines()[r["line"] - 1] for r in preview["rows"])
    rid, pids, cids = prepare(api, DOC)
    assert len(pids) == 5 and len(cids) == preview["planned"]
    approve_all(c, pids, cids)
    report = progress(c, rid, collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(cids)
    assert len(report["bundle"]["items"]) == len(cids)
