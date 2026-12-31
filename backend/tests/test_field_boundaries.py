"""文字长度不能用小数试填。超出上传上限只拒绝新增项时，逐一比对先前选择。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

USERNAME = "用户名长度必须为2至15之间的整数，含首尾，否则禁止提交"
NICKNAME = "昵称长度必须是 3 到 8 之间的整数（含两端）；否则不得保存"
ATTACH = "单次最多上传 4 张附件，第 5 张应被拒绝，保留已选的前 4 张"
IMAGE = "每次至多上传两张图片，第三张必须拒绝，保留之前选择的两张"


@pytest.mark.parametrize(("raw", "field", "lo", "hi", "action"), [
    (USERNAME, "用户名", 2, 15, "提交"), (NICKNAME, "昵称", 3, 8, "保存"),
    (USERNAME.replace("用户名长度必须为2至15", "标题长度必须为0至1"), "标题", 0, 1, "提交"),
])
def test_length_data_are_pasteable_and_bounds_only_prove_the_length_rule(raw, field, lo, hi, action):
    rows = items(raw)
    sizes = {len(row.data["输入"]) for row in rows if row.outcome}
    assert sizes >= {n for n in [lo-1, lo, hi, hi+1] if n >= 0}
    for row in rows:
        if not row.outcome:
            continue
        length = row.data["长度"]
        assert row.data["字段"] == field and row.data["输入"] == "a" * length
        assert str(length) in row.outcome and "回查" in str(row.steps)
        if lo <= length <= hi:
            assert "长度" in row.outcome and not any(s in row.outcome for s in ("成功", "允许提交", "允许保存", "禁止"))
        else:
            assert "禁止" + action in row.outcome
    assert any("字节" in r.question and "字符" in r.question for r in rows)
    sheet = preview_text(raw, False, with_actions=True)["sheet"]
    assert all(invalid not in str(sheet) for invalid in (f"{lo}.5", "长度 -1", "输入 -1"))


@pytest.mark.parametrize(("raw", "amount"), [
    (ATTACH, 4), (IMAGE, 2),
    ("单次最多上传1个文件，第2个不得选入，保留已选的前1个", 1),
    ("单次最多上传9份材料，第10份应被拒绝，保留已选的前9份", 9),
])
def test_upload_uses_distinct_ids_and_compares_selected_files_not_just_count(raw, amount):
    rows = items(raw)
    assert {r.data["尝试数量"] for r in rows} == {n for n in (amount - 1, amount, amount + 1) if n}
    for r in rows:
        n = r.data["尝试数量"]
        assert len(set(r.data["样本标记"])) == n
        if n <= amount:
            assert "数量" in r.outcome and "成功" not in r.outcome and "拒绝" not in r.outcome
        else:
            assert r.data["样本标记"][-1] in r.outcome
            assert "拒绝" in r.outcome and "保留" in r.outcome and str(amount) in r.outcome
            assert "逐一" in str(r.steps) and "内容" in str(r.steps)
            assert "删除" not in r.outcome and "重新上传" not in r.outcome


@pytest.mark.parametrize("raw", [
    USERNAME.replace("含首尾", "不含首尾"), USERNAME.replace("2至15", "5至2"),
    USERNAME.replace("15", "1000000000"), USERNAME.replace("用户名", "工时"),
    USERNAME.replace("用户名", "文件"), USERNAME.replace("用户名", "示例用户名"),
    USERNAME + "，数字按两个字符算", USERNAME.replace("整数", "整数或小数"),
    ATTACH.replace("5", "6"), ATTACH.replace("前 4", "前 2"),
    ATTACH.replace("第 5 张", "第 5 份"), ATTACH.replace("4 张附件", "4 0 张附件"),
    ATTACH.replace("保留", "不保留"), ATTACH.replace("应被拒绝", "可以替换"),
    ATTACH.replace("保留已选的前 4 张", "保留已选的最后 4 张"),
    "本期不做：" + ATTACH, "仅针对管理员，" + ATTACH, IMAGE + "，但管理员例外",
])
def test_length_or_file_checks_cannot_be_guessed(raw):
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize(("before", "after"), [
    (USERNAME, USERNAME.replace("15", "9")),
    (ATTACH, ATTACH.replace("4", "6").replace("5", "7")),
])
def test_conflicting_limits_require_resolution(before, after):
    state = review_source(before + "。\n" + after + "。")
    assert state.conflicts and not state.eligible
    assert set(state.pending) == {before, after}


def test_lengths_and_upload_limits_survive_human_review(api):
    assert_delivered(api, [USERNAME, ATTACH, IMAGE])
