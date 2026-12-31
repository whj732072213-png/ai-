"""按独立样本清单回查筛选与翻页，单页上限不能推出默认页长或排序。"""
from math import ceil

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


QUERY = "支持按支付单号、订单号、渠道交易号、用户标识、时间范围、状态组合查询，查询结果分页展示，单页最多 50 条"
LIST = "工单列表支持分页，每页最多显示 20 条记录"


@pytest.mark.parametrize("n", [1, 2, 7, 20, 100, 999])
def test_page_limit_is_a_lower_bound_on_page_count_only(n):
    rows = items(LIST.replace("20", str(n)))
    assert [r.data["命中条数"] for r in rows] == sorted({0, max(1, n-1), n, n+1})
    for r in rows:
        matched = r.data["命中条数"]
        assert r.data["单页上限"] == n
        assert "工单列表" in r.title
        assert "编号" in str(r.steps) and "独立" in str(r.steps)
        if matched:
            pages = ceil(matched / n)
            assert r.data["最少非空页数"] == pages
            assert f"至少 {pages} 个非空页" in r.outcome and f"不超过 {n} 条" in r.outcome
            assert "重复" in r.outcome and "遗漏" in r.outcome
        else:
            assert not r.data.get("最少非空页数") and "没有命中" in r.outcome
        assert not any(t in r.outcome for t in ("第一页", "恰好", "排序", "下一页置灰", "默认"))


def test_compound_filter_keeps_all_fields_and_never_assumes_their_boolean_logic():
    expected = ["支付单号", "订单号", "渠道交易号", "用户标识", "时间范围", "状态"]
    for r in items(QUERY):
        assert r.data["组合查询字段"] == expected
        assert "条件" in str(r.steps) and "对照" in str(r.steps)
        assert "同时满足" not in r.outcome and "任一满足" not in r.outcome
    assert items(QUERY.replace("50", "５０"))[-1].data["命中条数"] == 51


@pytest.mark.parametrize("raw", [
    "搜索结果分页显示，单页不超过15条", "查询结果分页展示，每页至多 10 条数据",
    "订单列表支持分页展示，每页最多 30 条", "结果列表按页展示，单页上限为1条",
])
def test_result_windows_with_variants(raw):
    assert "最少非空页数" in items(raw)[-1].data


@pytest.mark.parametrize("raw", [
    LIST.replace("20", value) for value in ("0", "02", "-1", "2 0", "10.5", "10至20", "不限")
] + [
    "暂不支持分页，每页最多显示 20 条记录", "下期" + LIST, "示例：" + LIST,
    LIST + "，内部用户除外", LIST.replace("最多显示", "默认显示"), LIST.replace("条记录", "个字符"),
    QUERY.replace("状态", "订单号"), QUERY.replace("状态", "暂不支持状态"),
    QUERY.replace("组合查询", "查询待定"), QUERY.replace("最多", "至少"), QUERY + "？",
])
def test_qualified_or_ambiguous_cap_is_not_enforced(raw):
    assert not any("单页上限" in r.data for r in structured_plan(raw, raw).items)


def test_competing_limits_stay_unresolved_but_different_lists_can_coexist():
    r = review_source(QUERY + "。\n" + QUERY.replace("50", "40").replace("支付单号、订单号", "订单号、支付单号") + "。")
    assert r.conflicts and not r.eligible
    other = LIST.replace("工单", "订单").replace("20", "30")
    assert review_source(LIST + "。\n" + other + "。").eligible == [LIST, other]


def test_real_preview_through_worksheet(api):
    assert_delivered(api, (QUERY, LIST))
