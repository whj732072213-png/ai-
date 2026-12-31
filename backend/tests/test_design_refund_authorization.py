"""退款入口、财审、审计、全额资格和权益。资格通过不能推出渠道已收到资金。"""
from decimal import Decimal
from itertools import product

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

ENTRY = "退款可由三个入口发起：客服工作台（按订单号发起）、商家后台（仅限本店铺订单）、运营后台（批量与人工补退）"
FINANCE = "财务人员拥有退款审核权限，单笔退款金额大于 5000 元时必须由财务二次审核，审核通过后才向渠道发起"
LOG = "所有退款请求必须记录操作人、操作入口、退款原因、退款金额与请求来源 IP，操作日志不可删除、不可修改"
AUDIT = "所有资金相关操作记录审计日志，日志不可删除、不可篡改"
DEFINITION = "全额退款指退款金额等于订单实付金额"
ELIGIBLE = "发起全额退款时，系统校验订单状态为已支付或部分退款，且不存在处理中的退款单"
APPLIED = "全额退款成功后，支付单状态置为已全额退款，订单附加全额退款标识，同步扣回已发放的积分与成长值"
VOUCHER = "全额退款默认同时返还用户使用的优惠券，返还条件以券的规则为准：标注“退款可返”的券按原面额返还并重置有效期 7 天；标注“退款不返”的券不予返还，仅在退款详情中说明"
ALL = [ENTRY, FINANCE, LOG, AUDIT, DEFINITION, ELIGIBLE, APPLIED, VOUCHER]


@pytest.mark.parametrize("raw", ALL)
def test_case_evidence_remains_verbatim_and_can_be_collected_only_after_review(api, raw):
    c, sessions = api
    rid, pts, ids = prepare(api, raw + "。")
    rows = items(raw)
    assert len(pts) == 1 and len(ids) == len(rows)
    before = progress(c, rid)["source_coverage"]["checks"]
    assert not before["covered"] and not before["exploratory_reviewed"]
    with sessions() as db:
        assert not db.query(Execution).count()
        for case in db.query(TestCase):
            assert case.status == "needs_review"
            assert raw == case.expected_result == case.evidence[0]["quote"]
            assert not any("条件分支" in q for q in case.quality_issues)
    approve_all(c, pts, ids)
    state = progress(c, rid, collect=True)
    checks = state["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] > 0 and not checks["unmatched_cases"] and not checks["unmapped"]
    assert len(state["bundle"]["items"]) == len(rows)


def test_three_actor_channels_include_both_operations_and_a_cross_store_control():
    rows = items(ENTRY)
    assert {r.data.get("入口") for r in rows} == {"客服工作台", "商家后台", "运营后台"}
    assert any("订单号" in "".join(r.steps) and "客服" in r.outcome for r in rows)
    merchant = [r for r in rows if r.data["入口"] == "商家后台"]
    assert len(merchant) >= 2 and all("本店" in r.outcome for r in merchant)
    assert any("其他店铺" in str(r.data) and "不得" in r.outcome and "回查" in "".join(r.steps) for r in merchant)
    ops = [r for r in rows if r.data["入口"] == "运营后台"]
    assert any("批量" in r.outcome for r in ops) and any("人工补退" in r.outcome for r in ops)
    assert not any("到账" in r.outcome for r in rows)


def test_an_absent_desk_does_not_grant_a_role_or_operation():
    raw = ENTRY.replace("三个", "两个").split("、运营后台")[0]
    rows = items(raw)
    assert {r.data["入口"] for r in rows} == {"客服工作台", "商家后台"}
    assert all("人工补退" not in r.outcome for r in rows)


@pytest.mark.parametrize("amount", ["5000", "199.99", "62", "0.02"])
@pytest.mark.parametrize("op", ["大于", "超过", "大于等于", "不低于"])
def test_amount_changes_by_one_cent_and_second_review_is_an_actual_channel_gate(op, amount):
    raw = FINANCE.replace("大于", op).replace("5000", amount)
    rows = items(raw)
    samples = [r for r in rows if "触发财务二次审核" in r.data]
    bound = Decimal(amount)
    assert {Decimal(r.data["单笔退款元"]) for r in samples} == {bound - Decimal(".01"), bound, bound + Decimal(".01")}
    for row in samples:
        value = Decimal(row.data["单笔退款元"])
        hit = value >= bound if op in ("大于等于", "不低于") else value > bound
        assert row.data["触发财务二次审核"] is hit
        assert ("必须由财务二次审核" in row.outcome) == hit
        assert "无需审核" not in row.outcome and "直接发起" not in row.outcome
    for result in ("待审核", "驳回", "通过"):
        row = next(r for r in rows if r.data.get("二审结果") == result)
        assert "渠道" in "".join(row.steps) and "审核" in "".join(row.steps)
        assert ("不得" in row.outcome) == (result != "通过")
        assert "到账" not in row.outcome and "自动成功" not in row.outcome
    assert any("财务" in r.outcome and "权限" in r.outcome for r in rows)


@pytest.mark.parametrize(
    "raw,required",
    [
        (LOG, {"操作人", "操作入口", "退款原因", "退款金额", "请求来源IP"}),
        (LOG.replace("操作入口、", ""), {"操作人", "退款原因", "退款金额", "请求来源IP"}),
        (AUDIT, set()),
    ],
)
def test_audit_fields_and_attempts_to_modify_or_delete_are_separate(raw, required):
    rows = items(raw)
    write = next(r for r in rows if r.data.get("核对") == "记录")
    assert set(write.data["原文要求字段"]) == required and all(k in write.outcome for k in required)
    assert "日志" in write.outcome and "回查" in "".join(write.steps)
    for action in ("删除", "修改"):
        row = next(r for r in rows if r.data.get("核对") == action)
        assert "不可" in row.outcome and "日志" in row.outcome
        assert "快照" in "".join(row.steps) and "回查" in "".join(row.steps)
        assert "脱敏" in "".join(row.steps) or "脱敏" in row.setup
    assert "127.0.0.1" not in str(rows)


def test_full_means_equal_to_actual_amount_without_granting_first_review_or_partial_refund():
    rows = items(DEFINITION)
    assert len(rows) >= 3
    for r in rows:
        paid, amount, listed = map(lambda k: Decimal(r.data[k]), ("订单实付元", "退款金额元", "订单原价元"))
        assert paid != listed
        assert ("符合全额退款定义" in r.outcome) == (amount == paid)
        assert ("不符合" in r.outcome) == (amount != paid)
        assert "可退款" not in r.outcome
    assert len({Decimal(r.data["退款金额元"]) - Decimal(r.data["订单实付元"]) for r in rows}) >= 3


def test_eligibility_cartesian_product_does_not_promise_money_or_a_rejection_code():
    rows = items(ELIGIBLE)
    seen = set()
    for row in rows:
        status, processing = row.data["订单状态"], row.data["存在处理中退款单"]
        seen.add((status, processing))
        ok = status in ("已支付", "部分退款") and not processing
        assert row.data["满足本条条件"] is ok
        assert ("本条校验通过" in row.outcome) == ok
        assert "必然成功" not in row.outcome and "到账" not in row.outcome
        assert "退款" in "".join(row.steps) and "回查" in "".join(row.steps)
    assert seen >= set(product(("待支付", "已支付", "部分退款", "已关闭"), (True, False)))


def test_success_event_separates_order_marker_payment_status_and_previously_issued_benefits():
    rows = items(APPLIED)
    for key in ["支付单状态", "订单标识", "积分", "成长值"]:
        r = next(r for r in rows if r.data["核对"] == key)
        assert "回查" in "".join(r.steps)
        if key in ("积分", "成长值"):
            assert str(r.data["已发放"]) in r.outcome and "扣回" in r.outcome
        elif key == "订单标识":
            assert "标识" in r.outcome and "订单状态" not in r.outcome
        else:
            assert "已全额退款" in r.outcome
    assert len({r.data["已发放"] for r in rows if "已发放" in r.data}) == 2


@pytest.mark.parametrize("days", [1, 7, 14, 30])
def test_coupon_face_value_and_expiration_are_independent_of_refund_amount(days):
    rows = items(VOUCHER.replace("7 天", f"{days} 天"))
    returned = next(r for r in rows if r.data.get("券标注") == "退款可返")
    assert str(returned.data["原面额元"]) in returned.outcome
    assert f"{days} 天" in returned.outcome and "重置" in returned.outcome
    assert "起算" in returned.question
    denied = next(r for r in rows if r.data.get("券标注") == "退款不返")
    assert "不返还" in denied.outcome and "详情" in denied.outcome
    assert "退款金额" not in denied.outcome
    assert all("回查" in "".join(r.steps) and "券" in "".join(r.steps) for r in rows)


@pytest.mark.parametrize(
    "raw",
    [
        ENTRY.replace("三个", "两个"),
        ENTRY.replace("本店铺", "所有店铺"),
        ENTRY.replace("按订单号", "不按订单号"),
        FINANCE.replace("大于", "小于"),
        FINANCE.replace("5000", "5,000"),
        FINANCE.replace("二次审核", "无需审核"),
        FINANCE.replace("审核通过后才", "审核前先"),
        FINANCE.replace("5000", "5000.002"),
        "下期" + FINANCE,
        LOG.replace("不可删除", "可以删除"),
        LOG.replace("操作入口", "操作人"),
        LOG.replace("必须", "不必"),
        AUDIT.replace("不可篡改", "可篡改"),
        DEFINITION.replace("实付", "应付"),
        ELIGIBLE.replace("且不", "或不"),
        ELIGIBLE.replace("不存在", "存在"),
        ELIGIBLE.replace("已支付", "待支付"),
        APPLIED.replace("成功", "失败"),
        APPLIED.replace("同步扣回", "不扣回"),
        VOUCHER.replace("7 天", "0 天"),
        VOUCHER.replace("不予返还", "需返还"),
        "例如：" + VOUCHER,
    ],
)
def test_opposite_scope_role_amount_or_outcome_cannot_reuse_a_refund_judgment(raw):
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize(
    "left,right",
    [
        (FINANCE, FINANCE.replace("大于", "大于等于")),
        (FINANCE, FINANCE.replace("5000", "500")),
        (VOUCHER, VOUCHER.replace("7 天", "3 天")),
    ],
)
def test_same_condition_conflicts_remain_pending(left, right):
    raw = left + "。" + right
    check = review_source(raw)
    assert check.conflicts and not check.eligible
    assert not assess_expectation(left, left, right)["eligible"]


@pytest.mark.parametrize(
    "raw",
    [
        ENTRY.replace("商家后台（仅限本店铺订单）", "客服工作台（按订单号发起）"),
        ENTRY.replace("三个", "四个"),
        LOG.replace("操作入口", "操作人"),
        ELIGIBLE.replace("已支付", "部分退款"),
        FINANCE.replace("5000", "5000.002"),
        FINANCE.replace("5000", "待核实"),
    ],
)
def test_inconsistent_entry_count_log_fields_statuses_and_unusable_thresholds_remain_review_questions(raw):
    status = review_source(raw)
    assert not status.eligible and status.pending
    assert not assess_expectation(raw, raw, raw)["eligible"]


@pytest.mark.parametrize(
    "raw,eligible",
    [
        ("单笔退款超过 800 元需经财务二审，审批通过后方可提交至渠道", False),
        ("单笔退款金额至少 800 元时需由财务二次审核，审核通过后才向渠道发起退款", True),
        ("单笔退款金额达到 800 元时须由财务二次审核，审核通过后方可向渠道发起", True),
        ("单笔退款金额 > 800 元必须由财务二审，审核通过后方可向渠道发起退款", False),
    ],
)
def test_single_refund_variant_without_permission_statement_still_checks_channel_order(raw, eligible):
    rows = items(raw)
    assert next(r for r in rows if r.data.get("单笔退款元") == "800.00").data["触发财务二次审核"] is eligible
    assert not any("权限" in r.outcome for r in rows)
    assert any("不得" in r.outcome and r.data.get("二审结果") == "驳回" for r in rows)


def test_a_zero_input_is_not_presumed_to_reach_financial_review():
    rows = items(FINANCE.replace("5000", "0.01"))
    zero = next(r for r in rows if r.data.get("单笔退款元") == "0.00")
    assert zero.exploratory and "审核" in zero.question and "零" in zero.question
    assert not any("审核" in r.outcome for r in rows if r.data.get("单笔退款元") == "0.00")


@pytest.mark.parametrize("suffix", ["，审核可以后补", "，不受此限制", "，审核前也可以发起", "，但仅限会员"])
def test_extra_scope_is_not_lost_when_shortened_financial_review_wording_is_recognized(suffix):
    base = "单笔退款超过 800 元需经财务二审，审批通过后方可提交至渠道"
    assert not structured_plan(base + suffix, base + suffix).items


@pytest.mark.parametrize(
    "raw",
    [
        LOG.replace("不可删除、不可修改", "可以删除、可以修改"),
        FINANCE.replace("二次审核", "初审"),
        FINANCE.replace("单笔", "累计"),
        FINANCE.replace("由财务", "由客服"),
        "暂不要求" + FINANCE,
        "只有跨店时，" + ENTRY,
    ],
)
def test_limited_authority_and_explicit_edits_never_reuse_the_full_finance_path(raw):
    assert not structured_plan(raw, raw).items
