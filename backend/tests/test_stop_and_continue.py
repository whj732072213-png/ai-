"""停止整批不等于撤销已校验部分。停止新办也不能决定存量单据的处理。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

STOP = "导入商品目录时，出现重复的商品编码就停止整批导入"
REVERT = STOP + "，已经校验通过的记录也不保存"
RETAIN = STOP + "，已经校验通过的记录仍保存"
WINDOW = "维护期间不能发起新借阅，已经借出的图书仍可归还"
CLOSED = WINDOW.replace("仍可", "也不得")


def view(text):
    return preview_text(text, False, with_actions=True)["action_preview"]


def rows(text):
    v = view(text + "。")
    assert v["eligible"] == 1 and v["planned"] == 2
    assert not v["unmapped"] and not v["exploratory"] and not v["pending"]
    assert all(r["basis"] == text and r["line"] == 1 for r in v["rows"])
    assert not quote_preserves_scope(text, text.split("，")[-1])
    assert not quote_preserves_scope(text, text.rsplit("，", 1)[0])
    assert quote_preserves_scope(text, text)
    return v["rows"]


@pytest.mark.parametrize("raw, key, keep", [
    (REVERT, "商品编码", False),
    (RETAIN, "商品编码", True),
    ("导入供应商清单时，发现重复的税号即终止整批导入，已验证通过的数据也不入库", "税号", False),
    ("批量导入设备台账时，遇到重复资产编号时中止整批导入，已校验通过的行继续写入", "资产编号", True),
])
def test_stop_outcome_depends_on_the_explicit_effect(raw, key, keep):
    cases = rows(raw)
    for index, r in zip([2, 4], cases, strict=True):
        data = r["data"]
        assert data["判重字段"] == key and data["重复数据行"] == [index]
        assert data["先通过校验的数据行"] == list(range(1, index))
        assert data["保留先通过记录"] is keep
        assert "全有效" in r["steps"][0] and "标记逐行" in r["steps"][1]
        assert "停止整批" in r["outcome"] and "行号" not in r["outcome"]
        assert ("零新增" in r["outcome"]) is not keep
        assert ("仍须各保存一次" in r["outcome"]) is keep
    assert key in cases[0]["question"] and "存量" in cases[0]["question"]


def test_unknown_effect_gives_two_comparisons_and_an_open_question():
    doc = preview_text(STOP, False, with_actions=True)
    v = doc["action_preview"]
    assert not v["rows"] and not v["eligible"] and v["pending"] == 1
    hint, = v["pending_guides"]
    guide = hint["guide"]
    assert "第三行" in guide["sample"] and "前两行" in guide["steps"][1]
    assert "保留还是一起撤销" in guide["question"] and guide["question"] in str(doc["sheet"]["questions"])


@pytest.mark.parametrize("raw, subject, action, allowed", [
    (WINDOW, "图书", "归还", True), (CLOSED, "图书", "归还", False),
    ("盘点期间不得办理新借用，已借出的设备仍可归还", "设备", "归还", True),
    ("检修期间不允许发起新租借，已租出的器材仍可退还", "器材", "退还", True),
    ("升级时禁止提交新领用，但已领出的工装也禁止交回", "工装", "交回", False),
])
def test_new_and_existing_are_distinct(raw, subject, action, allowed):
    new, old = rows(raw)
    assert not new["data"]["允许新办"] and new["data"]["目标"] == "丙"
    assert "不能产生" in new["outcome"] and "回查" in new["steps"][1]
    assert subject in old["setup"] and old["data"]["允许" + action] is allowed
    assert "原单" in old["steps"][0] and "甲、乙" in old["steps"][1]
    assert "乙保持原状" in old["outcome"]
    assert ("可正常" + action in old["outcome"]) is allowed
    assert ("也不得" + action in old["outcome"]) is not allowed


@pytest.mark.parametrize("raw", [
    REVERT.replace("就停止", "不停止"), REVERT.replace("重复的", "不重复的"),
    REVERT.replace("出现", "是否出现") + "？", REVERT + "，特殊客户除外",
    REVERT.replace("商品编码", "商品编码或条码"), REVERT.replace("记录也不保存", "记录是否保存"),
    REVERT.replace("商品编码就", "商品编码超过三次时"), REVERT.replace("商品编码就", "商品编码达到两条就"),
    WINDOW.replace("图书", "图书在服务台"), WINDOW.replace("图书", "图书逾期后"),
    WINDOW.replace("归还", "申请延期"), WINDOW + "，珍本除外", WINDOW.replace("图书", "图书仅周末"),
    WINDOW.replace("借出的图书", "租出的设备"), WINDOW.replace("不能", "是否不能") + "？",
    "历史上" + WINDOW, "示例：" + REVERT, "下期计划" + WINDOW,
])
def test_qualifiers_and_unrelated_states_must_not_turn_into_the_pair(raw):
    v = view(raw)
    assert not v["planned"] and not v["rows"]


@pytest.mark.parametrize("first, second", [
    (REVERT, RETAIN), (WINDOW, CLOSED),
    (RETAIN, "导入商品目录时，商品编码重复的记录跳过，其余有效记录写入"),
])
def test_same_scope_opposite_action_requires_clarification(first, second):
    doc = first + "。" + second
    review = review_source(doc)
    assert review.conflicts and not review.eligible
    assert not view(doc)["rows"]


def test_stopped_import_and_existing_loan_survive_review_and_export(api):
    text = REVERT + "。\n" + WINDOW + "。"
    v = view(text)
    assert [row["line"] for row in v["rows"]] == [1, 1, 2, 2]
    rid, pids, cids = prepare(api, text)
    assert len(pids) == 2 and len(cids) == 4
    approve_all(api[0], pids, cids)
    report = progress(api[0], rid, collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(cids)
    assert len(report["bundle"]["items"]) == len(cids)
