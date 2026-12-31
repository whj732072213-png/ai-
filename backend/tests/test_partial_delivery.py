"""退谁、保留谁、退多少必须各有依据。使用非等价样本以便发现串票、合计或均摊冒充原价。"""
import pytest

from app.requirement.partial_claims import partial_claim
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.design_delivery_checks import assert_delivered
from tests.test_cruise_preparation import RELEASE
from tests.test_design_text_contracts import items
from tests.test_preparation import api

PAIR = "同一订单有两名游客，只取消其中一人的预订时，必须保留另一人的床位"
MONEY = "只退被取消游客的票款"
BOTH = PAIR + "，" + MONEY
THREE = "同单3人仅退1人，剩余乘客的床位不得释放"
PAYEE = "同一订单有两名游客，取消其中一人后，只退款给被取消的游客，另一人的预订仍然有效"
SEAT = "同行两人只退一人，另一人的座位保持不变"
FARE = "同一笔订单中两位旅客，仅取消一人的预订时，只退还该旅客的票款"


@pytest.mark.parametrize("raw", [BOTH, PAIR+"；"+MONEY, PAIR+"。"+MONEY, PAIR+"。\n"+MONEY,
                                "同一订单有四名旅客，若其中一名旅客退票，仅退该旅客的票款，其余旅客的床位必须保留"])
def test_person_binding_and_refund_need_different_checks(raw):
    checks = items(raw)
    decided = [r for r in checks if not r.exploratory]
    places = [r for r in decided if "床位" in r.outcome]
    fees = [r for r in decided if "票款" in r.outcome]
    assert places and fees and not any("部分取消" in r.outcome for r in checks)
    assert len({r.data["退订票"] for r in fees}) >= 2
    for r in fees:
        assert r.data["票款（元）"][r.data["退订票"]] in r.outcome
        assert "流水" in "".join(r.steps) and len(set(r.data["票款（元）"].values())) > 1
    assert any("重复" in r.question and r.exploratory for r in checks)
    assert any("订单状态" in r.question for r in checks)
    assert all(r.basis == raw for r in checks)


@pytest.mark.parametrize("raw,word,absent", [(THREE,"床位","票款"), (SEAT,"座位","床位"),
        (FARE,"票款","床位"), (PAYEE,"有效","元")])
def test_only_promised_effects(raw,word,absent):
    rows = items(raw)
    assert word in "".join(r.outcome for r in rows)
    assert not any(absent in r.outcome for r in rows)
    if raw == THREE:
        assert all(len(r.data["保留票"]) == 2 for r in rows)
    if raw == PAYEE:
        assert any("退款对象" in r.outcome for r in rows)
        assert any("金额" in r.question for r in rows)


@pytest.mark.parametrize("text", ["背景："+BOTH, "下期才支持："+BOTH, "示例："+BOTH,
        BOTH+"。此规则是否生效仍待确认。", BOTH+"。该要求是否启用？", BOTH+"。上述规则是否采用待确认。",
        "仅修改文案为「"+BOTH+"」", "不要求"+BOTH, BOTH+"吗？", "假设"+BOTH])
def test_not_current(text):
    assert not preview_text(text, False, with_actions=True)["action_preview"]["planned"]
    if "是否" in text:
        assert not quote_preserves_scope(text, BOTH)


@pytest.mark.parametrize("text", [PAIR+"，暂不退款", PAIR+"，但会员除外", PAIR+"，不能"+MONEY,
    PAIR.replace("其中一人","其中两人"), PAIR.replace("两名","三名"), PAIR.replace("两名","十二名"),
    "同单两人只退一人，另一人的床位是否保留", "同单两人退票，保留床位",
    "同单两人均退票，保留另一人的床位", "同单两人只退一人，取消另一人的床位",
    "同单两人只退一人，保留另一人的床位，但是否退款待确认", "退票后系统释放库存池名额"])
def test_no_loose_matches(text):
    assert not partial_claim(text)


@pytest.mark.parametrize("gap", ["。\n\n", "。\n背景：", "。\n2. ", "。\n【其他订单】\n"])
def test_never_borrow_another_subject(gap):
    raw = PAIR+gap+MONEY
    assert not any("票款" in r["outcome"] for r in preview_text(raw,False,with_actions=True)["action_preview"]["rows"])


def test_full_receipt_checked_against_the_original_pool():
    rows=items(RELEASE[:-1])
    assert any("审批" in r.outcome and "释放" in r.outcome and "2" in r.outcome and "3" in r.outcome for r in rows)
    assert any(r.exploratory and "床位" in r.question for r in rows)
    assert not any("到账" in r.outcome for r in rows)


@pytest.mark.parametrize("raw",[BOTH, THREE, SEAT, FARE, PAYEE, PAIR+"。"+MONEY, RELEASE[:-1]])
def test_original_to_worksheet(api,raw):
    assert_delivered(api, [raw])


@pytest.mark.parametrize("suffix", ["该需求已经废弃", "上述约定不再生效", "这条规则已作废", "此项已取消"])
def test_retired_requirement_blocks_old_and_new_evidence(suffix):
    raw = BOTH + "。" + suffix + "。"
    assert not review_source(raw).eligible and not quote_preserves_scope(raw, BOTH)


@pytest.mark.parametrize("raw", [
    "同一个订单有两位游客，只取消其中一人的预订时，必须保留另一人的床位，只退被取消游客的票款",
    "同一订单两人同行，仅为其中一人办理退票时，只退该人的票款，同行另一人的床位不受影响",
    "一张船票订单包括两位乘客，其中一位申请退票并审核通过后，仅退还该乘客的票款，另一位乘客的床位继续保留",
])
def test_common_wording_including_approval(raw):
    rows = items(raw)
    assert any("床位" in r.outcome for r in rows) and any("票款" in r.outcome for r in rows)
    if "审核" in raw:
        assert all("审核通过" in r.setup + "".join(r.steps) for r in rows)


FEE = "退款金额应扣除已经发生的港务费"
RETRY = "再次提交同一笔退订不得重复退款"
TWO = "同单三位游客，若其中两位退票，则仅返还退票两人的票价，保留第三人的床位"
EXACT = "同一订单两名游客，甲的票价为500元，乙的票价为800元。仅取消乙时，退还乙的全部票款，甲的床位不得释放"


@pytest.mark.parametrize("raw", [BOTH+"。"+FEE,BOTH+"，需扣除每人50元手续费",BOTH+"。"+RETRY,TWO,EXACT])
def test_qualified_cancellation_reaches_review_and_worksheet(api,raw):
    rows = items(raw)
    result = "".join(r.outcome for r in rows)
    if "扣除" in raw:
        fee = "港务费" if "港务" in raw else "手续费"
        assert all(fee in r.outcome for r in rows if "票款" in r.outcome)
        assert any(fee in r.outcome and "70.00" in r.outcome for r in rows) if fee=="手续费" else any(fee in r.outcome for r in rows)
    if RETRY in raw:
        assert "不得重复退款" in result
        assert not any("重复" in r.question for r in rows)
    if raw == TWO:
        assert any("295.00" in r.outcome and "TA" in r.outcome for r in rows)
        assert any(len(r.data["保留票"])==1 and "床位" in r.outcome for r in rows)
    if raw == EXACT:
        assert "800.00" in result and "120.00" not in str(rows)
        assert not any("500.00" in r.outcome and "退还甲" in r.outcome for r in rows)
    if raw.startswith(BOTH+"。"):
        assert not quote_preserves_scope(raw, BOTH)
    assert_delivered(api,[raw])


@pytest.mark.parametrize("suffix", ["退款需扣除服务费，具体办法另行通知", "另扣税费", "退款按含税票款的八折计算",
                                     "只退未使用票款的一半", "不退票款", "仅原价票支持以上退订"])
def test_ambiguous_price_extension_is_not_ignored(suffix):
    raw = BOTH + "。" + suffix + "。"
    assert not any("120.00" in row["outcome"] for row in preview_text(raw,False,with_actions=True)["action_preview"]["rows"])
    assert not quote_preserves_scope(raw, BOTH)

LAST = BOTH+"。\n但若另一人的床位随后也被取消，则应释放整间客房"
REVIEW = "一笔订单含甲、乙两名游客。退订甲，审核通过后只释放甲的床位；甲的退款被拒绝时，不改变乙的入住资格"


@pytest.mark.parametrize("raw",[LAST,REVIEW,REVIEW.replace("甲","丙").replace("乙","甲").replace("丙","乙")])
def test_last_and_decision_are_not_a_permanent_hold_or_immediate_release(api,raw):
    rows=items(raw)
    if raw==LAST:
        assert any("最后一人" in r.outcome and "释放整间" in r.outcome for r in rows)
    else:
        assert len(rows)==2
        assert "通过" in rows[0].outcome and "被拒绝" in rows[1].outcome
        assert not any("出款" in r.outcome for r in rows)
    assert_delivered(api,[raw])


def test_dont_mix_people_or_fixed_amounts():
    for broken in [REVIEW.replace("只释放甲","只释放乙"), REVIEW.replace("乙的入住","甲的入住"),
                   REVIEW.replace("甲的退款","乙的退款"), EXACT.replace("退还乙","退还甲"),
                   EXACT.replace("甲的床位","乙的床位")]:
        assert not partial_claim(broken)


def test_valid_partial_rejects_conflicting_policy():
    assert not review_source(BOTH+"。"+BOTH.replace("只退","不退")).eligible


@pytest.mark.parametrize("fee",["每人扣除50元手续费","退票金额按实际支付金额的80%计算","手续费另计","直接扣除税费",
                                  "退款扣掉已发生的保险费","实际退款以出票方结算为准","只退七成票款"])
def test_following_fee_never_defaults_to_unqualified_full_price(fee):
    raw = BOTH+"。"+fee+"。"
    assert not quote_preserves_scope(raw,BOTH)
    assert not any("120.00 元" in row["outcome"] for row in preview_text(raw,False,with_actions=True)["action_preview"]["rows"])


def test_positional_remaining_person_not_used_as_a_second_refund_target():
    rows=items(TWO)
    assert all(row.data["保留票"]==["TB2"] for row in rows)
    assert all("TB2" not in row.data["退订票"] for row in rows)


@pytest.mark.parametrize("raw",[
    "申请提交后必须锁定金额。申请提交成功后允许修改金额。",
    "库存预留失败时不得扣款，必须提示库存不足。库存预留失败时必须扣款，必须提示库存不足。",
    "库存预留失败时不得扣款，必须提示库存不足。库存预留失败时必须提示库存不足，仍须扣款。"
])
def test_conflicting_commit_and_failure_actions_never_count_as_checks(raw):
    result=review_source(raw)
    assert result.conflicts and not result.eligible


@pytest.mark.parametrize("tail", ["该功能已取消。","该规则已取消！","该条款已经失效。"])
def test_clear_withdrawal_is_never_shown_as_live(tail):
    assert not review_source(BOTH + "。" +tail).eligible


def test_whitespace_does_not_change_deduction_or_amount():
    for space in (" ","　","\t","\u00a0"):
        rows=items(BOTH+"。"+space+"需扣除每人50元手续费")
        assert any("70.00" in r.outcome for r in rows)
    assert not partial_claim(BOTH+"，需扣除每人5 0元手续费")


def test_no_ambiguous_recipient_after_second_subject():
    assert not partial_claim(PAIR+"，仅向该人退款")


@pytest.mark.parametrize("lead,tail",[
    ("申请提交后必须锁定金额","但主管可以修改金额"),
    ("申请提交后必须锁定金额","该需求是否生效待确认"),
    ("库存预留失败时不得扣款，必须提示库存不足","但是内部账户可以扣款"),
    (BOTH,"退票金额按实际支付金额的80%计算"),
])
@pytest.mark.parametrize("sep",["。","。\n","；","；\n"])
def test_separate_permission_or_price_restricts_the_whole_claim(lead,tail,sep):
    raw=lead+sep+tail+"。"
    assert not preview_text(raw,False,with_actions=True)["action_preview"]["planned"]
    assert not quote_preserves_scope(raw,lead)


@pytest.mark.parametrize("party,remaining", [("三位","两人"),("四位","三人"),("6名","5名乘客")])
def test_explicit_remaining_count_must_match(party, remaining):
    text=f"同一订单有{party}乘客，只给其中一人退票时，只退该乘客的票款，另外{remaining}的床位保持不变"
    rows=items(text)
    assert any("床位" in r.outcome for r in rows) and any("票款" in r.outcome for r in rows)
    assert not partial_claim(text.replace(remaining,"七人"))


@pytest.mark.parametrize("text",[
    "下单时如果预留库存失败，系统不得扣款，并应提示用户库存不足",
    "付款时如果库存校验失败，系统不得扣费，并提示库存不足",
    "考勤报表仅允许本部门主管导出，普通员工不得导出",
    "财务档案仅限本公司经理下载，普通用户不能下载",
    "每次最多可上传 6 张图片，上传第 7 张时应拒绝，已选的 6 张图片不能丢失",
])
def test_different_word_order_keeps_the_actual_business_action(api,text):
    rows=items(text)
    if "失败" in text:
        assert all(text[:3] in "".join(row.steps)+row.setup+row.outcome for row in rows)
    if "上传" in text:
        assert any("第 7" in row.outcome and "保留" in row.outcome for row in rows)
    if "普通" in text:
        assert len(rows)>=3
    assert_delivered(api,[text])


@pytest.mark.parametrize("text",[
    "下一期再支持同一订单中部分旅客退票，本次仅做可行性调研",
    "本次不做以下变更：合同审核通过后锁定合同金额，退回后允许修改",
    "以下改动不在本次验收范围内：员工工号在同一企业内不得重复，创建后不得修改",
])
def test_exclusions_and_research_only_never_enter_the_generation_queue(text):
    result=preview_text(text+"。",False,with_actions=True)
    assert not review_source(text+"。").eligible and not result["analysis"]["rules"]


@pytest.mark.parametrize("text", [PAIR, THREE, SEAT, "两位旅客共用一间舱房；其中一人退订后，另一人的铺位须保持不变"])
def test_replaying_resource_only_cancellation_does_not_invent_payment(text):
    rows = items(text)
    retry = next(r for r in rows if "重复" in r.title)
    assert retry.exploratory and "取消次数" in str(retry.steps)
    assert all(term not in str(rows) for term in ("流水", "出款", "退款"))


def test_replaying_a_no_refund_rule_never_requires_a_first_payout():
    rows = items(PAIR + "，不退被取消游客的票款")
    retry = next(r for r in rows if "重复" in r.title)
    assert "零笔" in str(retry.steps) and "先退后冲" in str(retry.steps)
    assert "首次已结算" not in str(rows) and "是否重复退款" not in retry.question


def test_replay_verifies_first_payout_before_ruling_out_a_second_one():
    rows = items(BOTH + "。" + RETRY)
    retry = next(r for r in rows if "重复" in r.title)
    assert "首次" in retry.outcome and "不得重复退款" in retry.outcome
    assert "120.00" in retry.steps[1] and "暂停" in retry.steps[1]
    assert "重复提交" in retry.steps[2] and "冲正" in retry.steps[3]
    assert retry.data["退订票"] == "TA" and retry.data["票款（元）"]["TA"] == "120.00"


def test_approval_is_an_actual_step_before_observing_results():
    rows = items("一张船票订单包括两位乘客，其中一位申请退票并审核通过后，仅退还该乘客的票款，另一位乘客的床位继续保留")
    for r in rows:
        steps = "".join(r.steps)
        assert steps.index("待审") < steps.index("审核通过")
        if "复算" in r.title:
            assert "出款时点" in steps
