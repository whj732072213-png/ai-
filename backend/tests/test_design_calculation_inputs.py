"""Independent test vectors, exact arithmetic, no inferred decimal/rounding policy."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase, Execution
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api


DUE = "收银台展示的应付金额按下式计算：应付金额 ＝ 订单金额 － 优惠金额 － 余额抵扣金额"
REFUND = "可退金额按下式计算：可退金额 ＝ 实付金额 － 已退款成功金额 － 退款中金额"
CAPACITY = "可用编制 ＝ 编制数 － 已占用数"
LEAVE = "折算年假天数 ＝ （当年度在本单位剩余日历天数 ÷ 365）× 全年应享受天数；计算结果不足 1 整天的部分不享受，即向下取整到整天"
DAILY = "日工资按固定项合计除以月计薪天数计算，公式为：日工资 ＝ 固定项合计 ÷ 21.75，结果四舍五入保留两位小数"
EXTRA = "工作日加班费 ＝ 基数 ÷ 21.75 ÷ 8 × 加班时数 × 1.5"
HOLIDAY = EXTRA.replace("工作日", "法定节假日").replace("1.5", "3")
OVERTIME = "；".join([EXTRA, EXTRA.replace("工作日", "休息日").replace("1.5", "2"), HOLIDAY])
HOURS = "小时工资 ＝ 日工资 ÷ 8"
PAY = "应发金额按下式计算：应发合计 ＝ 固定项合计 ＋ 浮动项合计 － 缺勤扣款"


def vectors(text):
    assert review_source(text+"。").eligible == [text]
    plan = structured_plan(text, text)
    assert not plan.unmapped and len(plan.items) >= 2
    assert len({item.title for item in plan.items}) == len(plan.items)
    for item in plan.items:
        assert item.basis in text and item.basis and item.outcome and item.data["算式"]
        assert item.data["独立复算"] in item.outcome and len(item.steps) >= 2
        assert "回查" in "".join(item.steps)
        assert item.outcome != text
    return plan.items


@pytest.mark.parametrize("text,formula", [
    (DUE, lambda x: x["订单金额"]-x["优惠金额"]-x["余额抵扣金额"]),
    (REFUND, lambda x: x["实付金额"]-x["已退款成功金额"]-x["退款中金额"]),
    (CAPACITY, lambda x: x["编制数"]-x["已占用数"]),
    (PAY, lambda x: x["固定项合计"]+x["浮动项合计"]-x["缺勤扣款"]),
    (HOURS, lambda x: x["日工资"]/8),
    (EXTRA, lambda x: x["基数"]/Decimal("21.75")/8*x["加班时数"]*Decimal("1.5")),
    (HOLIDAY, lambda x: x["基数"]/Decimal("21.75")/8*x["加班时数"]*3),
    ("商品应收金额 = 商品单价 * 购买数量 - 优惠金额", lambda x: x["商品单价"]*x["购买数量"]-x["优惠金额"]),
    ("剩余库存=(初始库存+入库数量)-出库数量", lambda x: x["初始库存"]+x["入库数量"]-x["出库数量"]),
    ("应付金额 = (单价 - 折扣金额) × 订购数量", lambda x: (x["单价"]-x["折扣金额"])*x["订购数量"]),
    ("应计金额=总金额÷7，结果四舍五入保留3位小数",
        lambda x: (x["总金额"]/7).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)),
    (DAILY, lambda x: (x["固定项合计"]/Decimal("21.75")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
    (LEAVE, lambda x: (x["当年度在本单位剩余日历天数"]*x["全年应享受天数"]/365).to_integral_value(rounding=ROUND_FLOOR)),
])
def test_examples_recompute_independently_no_binary_rounding_or_copied_output(text, formula):
    examples = vectors(text)
    values = []
    for item in examples:
        data = {k:Decimal(v) for k,v in item.data["输入值"].items()}
        actual = formula(data)
        assert Decimal(item.data["独立复算"]) == actual and actual >= 0
        if text == DAILY:
            assert len(item.data["独立复算"].split(".")[-1]) == 2
        if text == LEAVE:
            assert 0 < data["当年度在本单位剩余日历天数"] <= 365
        values.append(actual)
    assert len(set(values)) >= 2


@pytest.mark.parametrize("text", [DUE, REFUND, PAY, CAPACITY])
def test_change_one_independent_input_including_each_subtracted_amount(text):
    examples = vectors(text)
    first = examples[0].data["输入值"]
    for field in first:
        assert any({k for k in first if row.data["输入值"][k] != first[k]} == {field} for row in examples)
    if text == CAPACITY:
        assert Decimal("0") in {Decimal(item.data["独立复算"]) for item in examples}


def test_explicit_rounding_exercises_both_sides_and_exact_half():
    rows = vectors("均摊金额=实付金额÷8，四舍五入保留两位小数")
    remainders = set()
    for row in rows:
        raw = Decimal(row.data["输入值"]["实付金额"])/8
        assert Decimal(row.data["独立复算"]) == raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        remainders.add((raw*100)%1)
    assert min(remainders) < Decimal("0.5") < max(remainders) and Decimal("0.5") in remainders


@pytest.mark.parametrize("text", [
    "应付金额=订单金额-优惠金额，四舍五入方式待定", "目前应付金额=订单金额-优惠金额",
    "应付金额=订单金额-优惠金额吗？", "预计应付金额=订单金额-优惠金额",
    "若会员等级为金卡，应付金额=订单金额-优惠金额", "不再按下式计算：日工资=固定项合计/30",
    "应付金额=订单金额-优惠金额，仅限特殊合同", "应付金额=金额/0", "应付金额=金额÷0.000",
    "应付金额=订单金额/优惠金额", "日工资=日工资+奖金", "应付金额=－1×订单金额",
    "应付金额=订单金额+100元", "实付金额=()×2", "实付金额=订单金额+1e6", "总计=__import__('os')",
    "应付金额=(订单金额-优惠金额", "应付金额=订单金额+1.2.3", "金额=1+2",
    "页面提示“应付金额=订单金额-优惠金额”", "待确认：可用额度=授信额度-已用额度",
    "金额=订单金额×0.00", "实际金额=订单金额/100000000000000000000000000000000000",
])
def test_do_not_compute_a_partial_or_unsupported_expression(text):
    assert not any("算式" in i.data for i in structured_plan(text, text).items)


def test_conflicting_declarations_are_not_both_asserted():
    one = "可用库存=实际库存-冻结数量"
    other = "可用库存=实际库存+冻结数量"
    state = review_source(one+"。\n"+other+"。")
    assert not state.eligible and len(state.pending)==2 and state.conflicts
    assert not assess_expectation(one,one,other)["eligible"]
    assert not review_source(DAILY+"。"+DAILY.replace("21.75","30")+"。").eligible
    assert len(review_source(one+"。\n"+other.replace("可用库存","账面库存")+"。").eligible)==2


@pytest.mark.parametrize("text", [REFUND, OVERTIME, LEAVE, DAILY, PAY])
def test_whole_formula_and_its_examples_survive_review_and_collection(api,text):
    c,sessions = api
    rid,points,ids = prepare(api,text+"。")
    assert len(points)==1 and len(ids)==len(vectors(text))
    with sessions() as db:
        rows = db.query(TestCase).all()
        assert all(r.expected_result==text==r.evidence[0]["quote"] and r.status=="needs_review" for r in rows)
        if text==OVERTIME:
            assert {"工作日","休息日","法定节假日"} <= {r.name.split("加班费")[0] for r in rows}
        assert not db.query(Execution).count()
    approve_all(c,points,ids)
    report = progress(c,rid,collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"]==checks["planned"]==len(ids)
    assert not checks["unmapped"] and len(report["bundle"]["items"])==len(ids)


@pytest.mark.parametrize("divisor", [3, 7, 11, 13, 17, 31])
def test_unstated_rounding_only_uses_exactly_payable_values(divisor):
    raw = f"分摊金额=实付金额÷{divisor}"
    for row in vectors(raw):
        expected = Decimal(row.data["独立复算"])
        assert expected * divisor == Decimal(row.data["输入值"]["实付金额"])
        assert expected == expected.quantize(Decimal("0.01"))
        assert "四舍五入" not in row.outcome


@pytest.mark.parametrize("raw", [
    "应发合计按下式计算：缺勤扣款=日工资×天数",
    "会员专用：应付金额=订单金额-优惠金额",
    "旧系统应付金额=订单金额-优惠金额",
    "演示应付金额=订单金额-优惠金额",
    "如果发生退款，可退金额=实付金额-已退款成功金额",
    "应付金额=订单金额-优惠金额；仅供示例",
    "应付金额=订单金额-优惠金额；仅限金卡会员",
    "禁止修改原公式：应付金额=订单金额-折扣金额",
    "可用额度=日额度+月额度（尚待确认）",
    "金额=总金额÷0.05÷0.000001",
    "价格=原价+1，结果不按四舍五入保留两位小数",
    "一旦超限应付金额=订单金额-优惠金额",
])
def test_mismatched_header_examples_conditions_and_unbound_exceptions_never_compute(raw):
    assert not any("算式" in x.data for x in structured_plan(raw, raw).items)


@pytest.mark.parametrize("subject,price,ceiling", [
    ("迟到早退扣款",20,200), ("补录费用",15,100), ("预约服务费",7,21), ("停车费用",25,80),
])
def test_monthly_cap_uses_below_first_capped_next_then_new_period(subject, price, ceiling):
    raw = f"{subject}按次计算，每次扣 {price} 元，单月上限 {ceiling} 元"
    assert review_source(raw).eligible == [raw]
    rows = structured_plan(raw,raw).items
    first = (ceiling+price-1)//price
    assert {x.data["本月次数"] for x in rows} >= {first-1, first, first+1}
    assert len({r.title for r in rows}) == len(rows) >= 4
    for row in rows:
        expected = min(ceiling,row.data["本月次数"]*price)
        assert row.data["本月合计"] == expected and str(expected) in row.outcome and row.basis==raw
        assert "回查" in "".join(row.steps)
    assert any(i.data.get("上月合计")==ceiling and i.data["本月合计"]==price for i in rows)


def test_two_formulas_and_a_monthly_cap_keep_three_independent_bases_on_one_case_group(api):
    c,_ = api
    raw = "事假扣款 ＝ 日工资 × 事假天数；旷工扣款 ＝ 日工资 × 旷工天数 × 3；迟到早退扣款按次计算，每次扣 20 元，单月上限 200 元"
    rid,pids,ids = prepare(api,raw)
    assert len(pids)==1 and len(ids)>=10
    approve_all(c,pids,ids)
    report = progress(c,rid,collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(ids)
    assert not checks["unmapped"] and {r["basis"] for r in checks["rows"]} == set(raw.split("；"))
    assert len(report["bundle"]["items"]) == len(ids)


def test_day_and_multiplier_are_usable_inputs_instead_of_title_only():
    rows = vectors(OVERTIME)
    rates = {"工作日":"1.5", "休息日":"2", "法定节假日":"3"}
    assert {r.data["日别"] for r in rows} == set(rates)
    controls = set()
    for x in rows:
        kind = x.data["日别"]
        assert kind in x.steps[0] and kind in x.outcome
        assert x.data["倍数"] == rates[kind] and x.data["算式"].endswith("×"+rates[kind])
        base = Decimal(x.data["输入值"]["基数"])
        hours = Decimal(x.data["输入值"]["加班时数"])
        assert base / Decimal("21.75") / 8 * hours * Decimal(rates[kind]) == Decimal(x.data["独立复算"])
        if "基准" in x.title:
            controls.add((base,hours))
    assert len(controls)==1


@pytest.mark.parametrize("line", [
    "可退金额按下式计算：收入金额 ＝ 实付金额－已退款金额",
    "本期不使用应发金额=基本工资+奖金",
    "若免税应付金额=订单金额-优惠金额",
    "计算示例：应付金额=订单金额-优惠金额",
    "可用库存=实际库存-冻结数量；仅供演练",
])
def test_incomplete_or_deprecated_calculations_do_not_claim_eligibility(line):
    assert not review_source(line).eligible
