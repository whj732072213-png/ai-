"""同行人数只用于这批合成样本，不能改动旧批或引入用户资料。"""
import pytest

from app.fixtures.recipes import CATALOG, recommend
from tests.test_fixture_batches import BASE, PART, act, dataset, get, payload, result, source, start
from tests.test_preparation import api


@pytest.mark.parametrize("text,count", [
    (PART, 4),
    ("同单四张船票，退订其中一张后释放库存。", 4),
    ("同行五人中一人退订，审核后释放库存。", 5),
    ("同一订单共 6 张票，退订 1 张时，释放该票的库存。", 6),
    ("三人同行，仅一人退订时释放原占用。", 3),
    ("同行十人，其中一人退订后释放库存。", 10),
    ("同单两张船票，退订一张后释放库存。", 2),
])
def test_one_cancellation_per_group(api, text, count):
    c, _ = api
    draft = source(c, text)
    plan = result(c.get(f"{BASE}/plans/{draft['id']}", params={"project_id": 11}))
    expected = f"partial_{count}" if count != 2 else "partial"
    assert plan["recipe"] == expected
    # 列表保留通用旧模板，仅多给一个符合该人数的新选择。
    assert [o["key"] for o in plan["options"] if o["key"].startswith("partial_")] == ([expected] if count != 2 else [])
    option = next(o for o in plan["options"] if o["key"] == expected)
    assert option["count"] == count + 1
    first = start(c, draft)
    assert first["recipe"] == expected
    rows = first["rows"]
    assert len(rows) == count + 1 and result(dataset(c, first))["rows"] == rows
    values = [r["fields"] for r in rows]
    assert len({r["ticket_ref"] for r in values}) == count + 1
    assert {r["order_ref"] for r in values[:-1]} == {values[0]["order_ref"]}
    assert values[-1]["order_ref"] != values[0]["order_ref"] and values[-1]["pool"] != values[0]["pool"]
    assert all(r["inventory"] == "已占用" and not r["change_count"] for r in values)
    failed = result(act(c, first, "interrupt"))
    assert failed["rows"][1:] == rows[1:]
    restored = result(act(c, get(c, failed), "restore"))
    assert restored["rows"] == rows
    changed = result(act(c, restored, "exercise"))
    assert changed["rows"][0]["fields"]["change_count"] == 1
    assert changed["rows"][0]["fields"]["inventory"] == "已释放"
    assert changed["rows"][1:] == rows[1:]
    again = result(act(c, changed, "exercise"))
    assert again["rows"] == changed["rows"]
    assert result(act(c, again, "cleanup"))["count"] == 0
    assert get(c, first)["rows"] == [] and dataset(c, changed).status_code == 409


@pytest.mark.parametrize("text", [
    "同行 4 人中 2 人退订，释放相应库存。",
    "同单四张票全部退订后释放库存。",
    "同单有 4 张船票，退订时释放库存。",
    "同行 4 人或 5 人，一人退订，释放库存。",
    "同行 4 人，另有同单 3 张票，一人退订后释放库存。",
    "同行十一人，一人退订释放库存。",
    "同行 14 人退订 1 人，释放库存。",
    "同单 0 张船票，退订一张后释放库存。",
    "同行 4 人，按比例退订后释放库存。",
    "同单 4 张票，退订其中一到两张后释放库存。",
    "同行 4 人，至少 1 人退订时释放原票库存。",
    "退订后释放库存（例如同行四人，取消两人）。",
    "单张船票退订后释放库存。同单共4人，同单共6人。",
    "订单内单张船票退订后释放库存。同单共有 4 名游客。",
    "四人同行，两人取消，退订完成后释放库存。",
])
def test_dont_invent_party_size_or_single_ticket(api, text):
    c, _ = api
    d = source(c, text)
    assert result(c.get(f"{BASE}/plans/{d['id']}", params={"project_id": 11}))["recipe"] is None
    assert c.post(BASE, json=payload(d)).status_code == 422
    assert result(c.get(BASE, params={"project_id": 11}))["total"] == 0


def test_legacy_partial_batch_stays_exact_even_for_four_people(api):
    # 交付前的三行模板摘要，连同渲染和清理能力一起固定。
    assert CATALOG["partial"].digest() == "9512399e029c365490dc69731121c6e3f443cbd2e567de945a657a5c7c38089f"
    c, _ = api
    d = source(c)
    old = start(c, d, recipe="partial")
    assert old["count"] == 3 and old["can_use"]
    assert start(c, d)["id"] == old["id"]
    assert c.post(BASE, json=payload(d, recipe="partial_4")).status_code == 409
    old = result(act(c, old, "exercise"))
    assert result(act(c, old, "restore"))["rows"] == CATALOG["partial"].render(old["id"], "ready")
    assert result(act(c, get(c, old), "cleanup"))["count"] == 0
    new = start(c, d)
    assert new["id"] != old["id"] and new["count"] == 5
    assert act(c, old, "cleanup").status_code == 409
    assert get(c, new)["rows"] == new["rows"]
    assert result(act(c, new, "cleanup"))["count"] == 0


def test_examples_cannot_activate_an_unrelated_recipe():
    assert recommend(["只查询退订记录，不释放库存（如同行 4 人中 1 人取消）"]) is None
    assert recommend(["每 4 小时释放已退订船票的库存。"]) == "partial"
    assert recommend(["批量转换订单，取消旧订单并生成新订单。"]) == "transfer"

@pytest.mark.parametrize("text", [
    "同行 4 位旅客中 2 位申请退订，释放原库存。",
    "同行 3 至 4 人中 1 人退订时释放库存。",
    "同单十几张票退订其中一张后释放库存。",
    "同行 10000000 人时退订 1 人释放库存。",
    "同单共 4 张船票退订一张或整单退订时释放库存。",
    "同单 4 人，其中 1 人仅负责登记，退订完成后批量释放库存。",
    "同单4张，取消2张，其余不变，待退订审核通过后释放库存。",
])
def test_non_single_party_is_not_auto_selected(text):
    assert recommend([text]) is None


def test_party_must_match_the_current_selection(api):
    c, _ = api
    d = source(c)
    response = c.post(BASE, json=payload(d, recipe="partial_5"))
    assert response.status_code == 409 and "人数" in response.text
    assert result(c.get(BASE, params={"project_id": 11}))["total"] == 0
