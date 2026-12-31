"""条件变化必须改变独立判定。正例、反例以及无依据的那一半分开检查。"""
from decimal import Decimal

import pytest

from app.models import Execution, TestCase
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_guidance import prepare
from tests.test_preparation import api


def plan(raw):
    return preview_text(raw, False, with_actions=True)["action_preview"]


def concrete(raw):
    return [r for r in plan(raw)["rows"] if not r["exploratory"]]


@pytest.mark.parametrize("amount", ["100.00", "57.32", "0.01", "1297.99"])
@pytest.mark.parametrize("waiver,charge,inclusive", [
    ("不超过", "超过", True), ("低于", "达到", False), ("小于等于", "大于", True),
    ("<", ">=", False), ("高于", "不高于", False), ("不少于", "低于", True),
])
def test_fee_boundaries_use_complementary_conditions_and_count_only_distinct_charges(amount, waiver, charge, inclusive):
    raw = f"实付金额{waiver} {amount} 元免服务费。{charge} {amount} 元才收费，每单只收一次。"
    rows = concrete(raw)
    assert len(rows) == 4 and not plan(raw)["unmapped"]
    cases = {r["data"]["实付金额"]: r for r in rows if "实付金额" in r["data"]}
    above = waiver in ("高于", "不少于")
    for cents, free in [(-1, not above), (0, inclusive), (1, above)]:
        value = str(Decimal(amount) + Decimal(cents) / 100)
        item = cases[value]
        assert item["data"]["服务费笔数"] == (0 if free else 1)
        assert value in item["outcome"] and ("免收" if free else "应收") in item["outcome"]
        assert "流水" in str(item["steps"]) and "订单" in str(item["steps"])
        assert "费率" not in item["outcome"]
    repeats = rows[-1]
    assert repeats["data"]["甲单提交次数"] == 2 and repeats["data"]["乙单提交次数"] == 1
    assert "各" in repeats["outcome"] and "1 笔" in repeats["outcome"]
    assert all(r["basis"] == raw[:-1] for r in rows)


def test_reverse_order_and_missing_complement_never_infer_a_fee_or_default_amount():
    raw = "订单金额达到 39.50 元免运费；低于 39.5 元收取运费。"
    rows = concrete(raw)
    assert len(rows) == 3 and ["应收" in x["outcome"] for x in rows] == [True, False, False]
    assert not any("服务费" in str(row) for row in rows)
    partial = plan("订单金额达到39.50元免运费。")
    assert len(partial["rows"]) == 3 and partial["exploratory"] == 1
    assert not partial["rows"][0]["outcome"]
    assert "39.49" in str(partial["rows"][0]["data"]) and "运费" in partial["rows"][0]["question"]


@pytest.mark.parametrize("bad", [
    "实付金额低于100元免服务费。超过100元才收费，每单只收一次。",
    "实付金额不超过100元免服务费。达到100元即收费，每单只收一次。",
    "实付金额不超过100元免服务费。超过200元才收费。",
    "实付金额低于100元免服务费。达到100元收取运费。",
    "旧版：实付金额低于100元免服务费。达到100元即收费，每单只收一次。",
    "实付金额不超过100元免服务费。仅限自营订单。",
    "实付金额低于100元免服务费。达到100元即收费，每单只收一次。但会员例外。",
    "暂定当 retryCount >= 3 且 state != PAID 时转人工。",
    "下期考虑库存为 0 时允许订阅到货通知，禁止下单。",
    "库存为 0 时允许订阅到货通知，禁止下单。库存为0时允许下单。",
    "库存为 1 时允许下单。但仅限会员或有邀请码的用户。",
    "配置文案“当 attempts > 3 且 status != DONE 时转人工”。",
])
def test_overlap_gaps_and_exceptions_do_not_create_false_certainty(bad):
    assert not concrete(bad)


@pytest.mark.parametrize("field,value,count,op,threshold", [
    ("state","PAID","retryCount",">=",3),
    ("status","SENT","attempts",">",7),
    ("resultCode","FINISHED","sendTimes","<=",5),
])
def test_logic_is_evaluated_as_two_variables_not_a_number_only(field,value,count,op,threshold):
    raw = f"当 {count} {op} {threshold} 且 {field} != {value} 时转人工。{field} = {value} 时不得转人工。"
    outcomes = plan(raw)["rows"]
    assert len(outcomes) == 6
    seen = set()
    for row in outcomes:
        n, state = row["data"][count], row["data"][field]
        seen.add((n,state == value))
        if state == value:
            assert "不得转人工" in row["outcome"] and not row["exploratory"]
        elif {">=": n >= threshold, ">": n > threshold, "<=": n <= threshold}[op]:
            assert "应转人工" in row["outcome"] and not row["exploratory"]
        else:
            assert row["exploratory"] and row["question"] and not row["outcome"]
        assert count in str(row["steps"]) and field in str(row["steps"]) and "任务" in str(row["steps"])
    assert seen == {(n,s) for n in range(threshold-1,threshold+2) for s in (True,False)}


def test_inventory_permissions_cover_each_action_and_no_other_stock_level():
    raw = "库存为 0 时允许订阅到货通知，禁止下单。库存为 1 时允许下单。"
    rows = concrete(raw)
    assert len(rows) == 3
    assert {(r["data"]["库存"],r["data"]["操作"]) for r in rows} == {(0,"下单"),(0,"订阅到货通知"),(1,"下单")}
    denied = next(r for r in rows if r["data"] == {"库存":0, "操作":"下单"})
    assert "订单" in denied["outcome"] and "旧" in str(denied["steps"]) and "占用" in str(denied["steps"])
    assert "通知已发出" not in str(rows)
    assert len(concrete("可售库存为 5 时禁止预订。")) == 1


@pytest.mark.parametrize("raw,n", [
    ("实付金额不超过 66.60 元免服务费。超过 66.60 元才收费，每单只收一次。",4),
    ("当 attempts >= 3 且 status != OK 时转人工。status = OK 时不得转人工。",6),
    ("库存为 0 时允许订阅到货通知，禁止下单。库存为 1 时允许下单。",3),
])
def test_preview_to_persisted_design_keeps_every_input_and_no_execution(api, raw, n):
    drafts = plan(raw)
    assert not drafts["pending"] and len(drafts["rows"]) == n
    rid, pts, ids = prepare(api,raw)
    assert len(ids) == n and len(pts) == len(supported_quotes(raw))
    with api[1]() as db:
        assert not db.query(Execution).count()
        rows = {db.get(TestCase,i).name: db.get(TestCase,i) for i in ids}
        for row in drafts["rows"]:
            saved = rows[row["title"]]
            assert saved.test_data == row["data"]
            assert saved.expected_result == row["basis"] and saved.expected_result in raw
            assert all(step in saved.steps for step in row["steps"])
            assert saved.status != "approved"
            if row["outcome"]:
                assert not saved.quality_issues, (saved.name, saved.quality_issues)
