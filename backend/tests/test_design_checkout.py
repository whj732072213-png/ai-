"""收银台顺序、金额、倒计时与准入检查。使用可区分的权重、金额和虚拟时间。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

MAX = "收银台按用户当前终端能力展示可用支付方式，同一终端下最多展示 6 种方式，超出部分收纳至“更多支付方式”"
DEFAULT = "1. 默认支付方式置顶：优先取该用户在 90 天内最近一次支付成功使用的方式；无历史记录时取运营后台为该端配置的默认方式"
ORDER = "2. 其余方式按运营后台配置的权重降序排列，权重相同按方式编码升序排列"
DISABLED = "3. 不可用方式排在可用方式之后，并置灰不可点击"
FIELDS = "每种支付方式需展示图标、名称、优惠文案与可用状态"
OFFER = "优惠文案仅在该方式存在可用优惠时展示，格式为“立减 10 元”“满 100 减 20”等，同一方式存在多个优惠时展示优惠力度最大的一个"
WHY = "不可用方式的置灰必须同时给出原因文案，禁止只置灰不说明"
REASONS = "原因文案取值限定为：该支付方式维护中、当前版本不支持、余额不足、交易受限"
NONE = "当全部支付方式均不可用时，收银台展示空态提示“暂无可用的支付方式，请稍后重试”，并保留返回订单详情的入口，不得展示空白页面"
MONEY = "全链路金额以分为单位进行整数运算，展示层统一转换为元并保留两位小数，千分位使用逗号分隔"
EXPAND = "优惠明细默认收起，用户点击后展开逐项展示：优惠券名称与抵扣金额、平台活动优惠、积分抵扣、余额抵扣"
ZERO = "当应付金额为 0 元时，收银台不展示任何支付方式，直接展示“确认支付”按钮，点击后调用零元支付接口完成支付，订单直接置为已支付，支付单记录为支付成功且渠道字段标记为内部结算"
REMAIN = "剩余时间少于 60 秒时，倒计时文字变为提示色并展示“订单即将关闭，请尽快完成支付”"
END = "倒计时归零后，页面立即置为“订单已关闭”状态，支付按钮不可点击，用户再次操作时提示订单已关闭并引导重新下单"
VERIFY = "创建前必须完成以下校验，任一校验不通过即返回对应错误码，且不生成支付单：订单存在且属于当前用户；订单状态为待支付；订单未超过支付超时时间；请求金额与订单应付金额一致（误差为 0）；所选支付方式在表 7 判定中为可用"
ID = "支付单号生成规则为字母 P 加 14 位时间戳（yyyyMMddHHmmss）再加 6 位随机数字，全局唯一"
ALL = (MAX, DEFAULT, ORDER, DISABLED, FIELDS, OFFER, WHY, REASONS, NONE, MONEY, EXPAND, ZERO, REMAIN, END, VERIFY, ID)


@pytest.mark.parametrize("raw", ALL)
def test_saved_checkout_preserves_review_scope_and_worksheet_evidence(api, raw):
    rows = items(raw)
    c, sessions = api
    rid, pts, ids = prepare(api, raw + "。")
    assert len(pts) == 1 and len(ids) == len(rows)
    with sessions() as db:
        assert not db.query(Execution).count()
        for r in db.query(TestCase):
            assert r.status == "needs_review" and r.expected_result == r.evidence[0]["quote"] == raw
            assert not any("条件分支" in msg for msg in r.quality_issues) or r.reasoning_type == "unknown"
    approve_all(c, pts, ids)
    result = progress(c, rid, collect=True)
    checks = result["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] > 0 and not checks["unmatched_cases"]
    assert len(result["bundle"]["items"]) == len(ids)


@pytest.mark.parametrize("limit", [1, 3, 6, 12])
def test_overflow_without_guessing_an_unspecified_sort(limit):
    rows = items(MAX.replace("6", str(limit)))
    assert {limit - 1, limit, limit + 1} <= {r.data.get("候选方式数") for r in rows}
    assert any(r.data.get("候选方式数") == limit + 1 and str(limit) in r.outcome and "更多支付方式" in r.outcome for r in rows)
    assert any("终端" in str(r.data) and "终端" in "".join(r.steps) for r in rows)
    assert all("权重" not in r.outcome for r in rows)


@pytest.mark.parametrize("days", [7, 30, 90])
def test_default_only_uses_same_user_successes_and_fallback_for_empty_history(days):
    rows = items(DEFAULT.replace("90", str(days)))
    assert any(r.data.get("距今自然日") == days - 1 and "成功" in "".join(r.steps) and "最近" in r.outcome for r in rows)
    assert any(r.data.get("距今自然日") == days and r.exploratory for r in rows)
    assert any("无历史" in str(r.data) and "后台" in r.outcome and "默认" in r.outcome for r in rows)
    assert any("其他用户" in str(r.data) and "失败" in str(r.data) for r in rows)


@pytest.mark.parametrize("order,match", [("降序", "升序"), ("降序", "降序"), ("升序", "降序"), ("升序", "升序")])
def test_independent_sort_and_equal_weight_control(order, match):
    rows = items(ORDER.replace("权重降序", "权重" + order).replace("编码升序", "编码" + match))
    for r in rows:
        before = r.data["原顺序"]
        assert len(before) >= 3 and len({t["权重"] for t in before}) < len(before)
        by_code = sorted(before, key=lambda t: t["编码"], reverse=match == "降序")
        expected = [t["编码"] for t in sorted(by_code, key=lambda t: t["权重"], reverse=order == "降序")]
        assert r.data["独立排序"] == expected and "、".join(expected) in r.outcome
        assert "置顶" not in r.outcome
    assert len({str(r.data["原顺序"]) for r in rows}) > 1


def test_availability_messages_and_largest_applicable_offer():
    assert any("置灰" in r.outcome and "不可点击" in r.outcome and "之后" in r.outcome for r in items(DISABLED))
    assert any("原因" in r.outcome for r in items(WHY))
    reason = items(REASONS)
    assert all(any(k in r.outcome for r in reason) for k in ("该支付方式维护中", "当前版本不支持", "余额不足", "交易受限"))
    assert all(any(k in r.outcome for r in items(FIELDS)) for k in ("图标", "名称", "可用状态", "优惠文案"))
    offers = items(OFFER)
    assert any("无可用" in str(r.data) and "不展示" in r.outcome for r in offers)
    assert any("最大" in r.outcome and len(r.data.get("可用优惠", [])) >= 2 for r in offers)
    assert any("同" in r.question for r in offers)
    assert any("暂无可用的支付方式，请稍后重试" in r.outcome and "订单详情" in r.outcome for r in items(NONE))


def test_integer_cents_and_grouping_are_checked_together():
    rows = items(MONEY)
    cents = [r.data["金额分"] for r in rows]
    assert {0, 1, 99999, 100000, 100001} <= set(cents)
    for row in rows:
        value = row.data["金额分"]
        assert isinstance(value, int) and f"{value//100:,}.{value%100:02}" in row.outcome
        assert "分" in "".join(row.steps) and "整数" in row.outcome
    assert any("收起" in r.outcome and "展开" in r.outcome for r in items(EXPAND))


def test_zero_payment_has_independent_order_payment_record_and_channel_oracles():
    rows = items(ZERO)
    for word in ("不展示", "确认支付", "零元支付接口", "已支付", "支付成功", "内部结算"):
        assert any(r.data.get("应付金额元") == "0.00" and word in r.outcome for r in rows)
    assert any(r.data.get("应付金额元") == "0.01" and r.exploratory for r in rows)
    assert len({tuple(r.steps) for r in rows if r.outcome}) >= 3


@pytest.mark.parametrize("seconds", [2, 15, 60, 120])
def test_reminder_strict_comparison_and_closed_phase(seconds):
    rows = items(REMAIN.replace("60", str(seconds)))
    assert {seconds - 1, seconds, seconds + 1} <= {r.data["剩余秒"] for r in rows}
    for row in rows:
        assert ("订单即将关闭，请尽快完成支付" in row.outcome) == (row.data["剩余秒"] < seconds)
    end = items(END)
    assert any("订单已关闭" in r.outcome and "不可点击" in r.outcome and r.data.get("剩余秒") == 0 for r in end)
    assert any("重新下单" in r.outcome and "再次" in "".join(r.steps) for r in end)


def test_single_fault_creation_validation_includes_zero_tolerance_in_both_directions():
    rows = items(VERIFY)
    bad = [r for r in rows if r.outcome and "不生成" in r.outcome]
    assert len(bad) >= 7
    assert all("错误码" in r.outcome and "回查" in "".join(r.steps) and "400" not in r.outcome for r in bad)
    assert {r.data["单一变化"] for r in bad} >= {"订单不存在", "其他用户", "订单状态", "已超时", "金额少一分", "金额多一分", "方式不可用"}
    assert {r.data["请求金额元"] for r in bad} == {"99.99", "100.00", "100.01"}
    assert any("表7" in r.question and r.exploratory for r in rows)


@pytest.mark.parametrize("letter,n", [("P", 6), ("R", 4), ("B", 9)])
def test_format_validation_uses_components_not_a_real_full_number(letter, n):
    rows = items(ID.replace(" P ", f" {letter} ").replace("6 位", f"{n} 位"))
    assert any(letter in r.outcome and f"{n} 位" in r.outcome and "14" in r.outcome for r in rows)
    assert any("唯一" in r.outcome and "去重" in "".join(r.steps) for r in rows)
    assert all("全局唯一已证明" not in r.outcome for r in rows)


@pytest.mark.parametrize(
    "raw",
    [
        MAX.replace("最多", "最少"),
        MAX.replace("6", "0"),
        DEFAULT.replace("成功", "失败"),
        DEFAULT.replace("最近", "最早"),
        ORDER.replace("权重相同", "权重不同"),
        DISABLED.replace("不可点击", "可点击"),
        FIELDS.replace("需展示", "不展示"),
        OFFER.replace("最大", "最小"),
        NONE.replace("全部", "部分"),
        MONEY.replace("整数", "浮点"),
        "下期" + ZERO,
        ZERO.replace("0 元", "1 元"),
        ZERO.replace("内部结算", "外部支付"),
        REMAIN.replace("少于", "不少于"),
        END.replace("不可点击", "可以点击"),
        VERIFY.replace("不生成", "生成"),
        VERIFY.replace("误差为 0", "误差为 1"),
        VERIFY.replace("当前用户", "其他用户"),
        ID.replace("14 位", "13 位"),
        ID.replace("yyyyMMddHHmmss", "MMddyyyyHHmmss"),
    ],
)
def test_changed_operator_or_partial_quote_does_not_reuse_checkout_expectations(raw):
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize("direct,limit,cut", [(3, 50, 12), (35, 140, 16), (20, 200, 20), (10, 100, 20)])
def test_offers_compare_actual_values_and_leave_ties_open(direct, limit, cut):
    raw = OFFER.replace("10 元", f"{direct} 元").replace("100 减 20", f"{limit} 减 {cut}")
    competitors = [r for r in items(raw) if r.data.get("可用优惠")]
    assert any(
        direct == r.data.get("立减元")
        and cut == r.data.get("满减元")
        and limit == r.data.get("门槛元")
        and float(r.data["订单金额元"]) >= max(direct, cut, limit)
        for r in competitors
    )
    if direct == cut:
        assert any(r.exploratory and "同" in r.question for r in competitors)
    else:
        assert any(("立减" if direct > cut else "满减") + f" {max(direct,cut)} 元" in r.outcome for r in competitors)


@pytest.mark.parametrize("days", [1, 30])
def test_default_history_is_in_the_past_even_for_one_day(days):
    rows = items(DEFAULT.replace("90", str(days)))
    for row in rows:
        if "距今自然日" in row.data:
            assert row.data["核对时刻"] == "今天 12:00" and "09:00" in row.data["较早成功"]
            success, failure = ("12:00", "13:00") if row.data["距今自然日"] == days else ("10:00", "11:00")
            assert success in row.data["成功方式"] and failure in row.data["随后失败"]
            assert ("同一时刻" in "".join(row.steps)) == (row.data["距今自然日"] == days)


@pytest.mark.parametrize(
    "raw", ["当前版本不支持该支付方式", "当前版本不支持该支付方式，请沿用旧规则", "之前" + REASONS, "暂定" + REASONS, REASONS + "，下期生效"]
)
def test_reason_enum_cannot_promote_status_or_tentative_values(raw):
    assert not review_source(raw + "。").eligible


@pytest.mark.parametrize(
    "first, second", [(ORDER, ORDER.replace("编码升序", "编码降序")), (REMAIN, REMAIN.replace("少于", "不超过"))]
)
def test_contradictory_secondary_order_and_inclusive_threshold_are_not_silently_chosen(first, second):
    assert not review_source(first + "。" + second + "。").eligible


@pytest.mark.parametrize(
    "suffix", ["，下期生效", "；下一期生效", "，后续版本才上线", "。下个版本启用。", "，本期不启用", "；暂不生效", "，下期再考虑", "，本次暂不实施", "；本期不予交付"]
)
def test_deferred_activation_qualifies_the_preceding_rule(suffix):
    from app.requirement.semantic_review import quote_preserves_scope

    raw = DISABLED + suffix
    assert not review_source(raw).eligible
    assert not quote_preserves_scope(raw, DISABLED)


def test_independent_future_work_does_not_hide_current_obligation_or_a_display_literal():
    assert review_source(DISABLED + "，下期新增优惠明细").eligible == [DISABLED]
    raw = NONE.replace("暂无可用的支付方式，请稍后重试", "该功能，下期生效")
    assert review_source(raw).eligible == [raw]
