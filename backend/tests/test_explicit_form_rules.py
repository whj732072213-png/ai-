"""缺字段、可选字段和同范围重复。明确拒绝、提示与一般的数据约束分开核实。"""
import pytest

from app.requirement.enumerated_contracts import list_rule
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


BOOKING = "提交预约时，联系电话、预约日期和场地名称均为必填项，任一项为空时禁止提交并提示缺失字段"
FIELD = "使用部门不能为空，留空时禁止提交"
KEY = "同一仓库内货位编码必须唯一，重复编码时拒绝保存"


@pytest.mark.parametrize(("raw", "fields", "action", "prompt"), [
    (BOOKING, ["联系电话", "预约日期", "场地名称"], "提交", True),
    ("保存申请单时，收货地址和收件人均为必填，任一项未填则拒绝保存", ["收货地址", "收件人"], "保存", False),
    ("会议名称、负责人及会议地点都是必填项，任一为空时不得提交并提示缺失字段",
     ["会议名称", "负责人", "会议地点"], "提交", True),
    (FIELD, ["使用部门"], "提交", False),
    ("交付日期不得为空，未填时拒绝保存", ["交付日期"], "保存", False),
])
def test_observe_each_required_field_separately(raw, fields, action, prompt):
    rows = items(raw)
    assert [r.data["仅留空"] for r in rows] == fields
    for r in rows:
        field = r.data["仅留空"]
        assert r.data["其他已填"] == [f for f in fields if f != field]
        assert field in r.outcome and "禁止" + action in r.outcome
        assert ("提示" in r.outcome) == prompt
        assert action in str(r.steps) and "补填" in str(r.steps) and "回查" in str(r.steps)
        assert "提交成功" not in r.outcome and "保存成功" not in r.outcome


def test_requirement_for_a_value_does_not_mean_submit_is_blocked():
    for raw in ["采购申请需填写使用部门、交付日期", "使用部门、交付日期均为必填项"]:
        rows = items(raw)
        assert [r.data["仅留空"] for r in rows] == ["使用部门", "交付日期"]
        assert all("填写要求" in r.outcome and "禁止" not in r.outcome for r in rows)
    assert not review_source(FIELD + "。使用部门允许留空。").eligible


def test_optional_and_required_have_distinct_form_stages():
    fields = "提交预约时，预约日期和负责人均为必填项"
    clash = "提交预约时，预约日期允许留空"
    draft = "保存预约时，预约日期允许留空"
    assert review_source(fields + "。" + clash + "。").conflicts
    assert review_source(fields + "。" + draft + "。").eligible == [fields, draft]
    row, = items(draft)
    assert "保存" in str(row.steps) and "可以留空" in row.outcome and "成功" not in row.outcome
    assert all("提交" in str(r.steps) and "禁止" not in r.outcome for r in items(fields))
    assert list_rule("采购申请需填写使用部门、交付日期").setting()[1] == ("required",)


@pytest.mark.parametrize(("scope", "field", "action", "raw"), [
    ("仓库", "货位编码", "保存", KEY),
    ("公司", "员工编号", "提交", "同一公司内员工编号不得重复，重复编号时禁止提交"),
    ("项目", "设备代码", "保存", "同一项目内设备代码必须唯一，重复设备代码时拒绝保存"),
])
def test_scoped_identifier_same_key_requires_rejection_but_cross_scope_is_a_question(scope, field, action, raw):
    sequential, simultaneous = items(raw)
    assert "同一" + scope in sequential.outcome and "拒绝" + action in sequential.outcome
    assert "其他" + scope in sequential.question
    assert field in sequential.data and field in simultaneous.data
    assert simultaneous.data["独立会话"] == 2 and "最多" in simultaneous.outcome
    assert all("全局" not in row.outcome for row in [sequential, simultaneous])


@pytest.mark.parametrize("raw", [
    BOOKING.replace("和", "或"), BOOKING.replace("任一项", "全部"), BOOKING.replace("任一项", "第二项"),
    BOOKING.replace("场地名称", "联系电话"), BOOKING.replace("禁止提交", "禁止保存"),
    BOOKING.replace("均为必填项", "均为可选项"), BOOKING.replace("预约日期", "可选的日期"),
    "旧版" + FIELD, "例如" + FIELD, "若申请加急，" + FIELD, "下期" + FIELD, "假设" + FIELD,
    "无需" + FIELD, FIELD + "，管理员除外", FIELD.replace("禁止提交", "可以提交"),
    "旧流程使用部门允许留空", "必填字段使用部门可以留空", "草稿中使用部门允许留空",
    "特殊情形下使用部门允许留空", "用户未授权时使用部门允许留空",
    "旧版" + KEY, "本期不做：" + KEY, "未确定" + KEY, "目前" + KEY, KEY + "，盘点期间除外",
    KEY.replace("必须唯一", "允许重复"), KEY.replace("重复编码", "重复名称"),
    KEY.replace("拒绝保存", "仍然保存"), KEY.replace("仓库内", "仓库外"),
])
def test_no_action_or_rejection_when_fields_scope_or_polarity_do_not_match(raw):
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("仅留空" in r["data"] or "提交方式" in r["data"] for r in rows)


def test_clashing_scope_spellings_do_not_release_either_side():
    state = review_source(KEY + "。\n货位编码在同一仓库内可以重复。")
    assert state.conflicts and not state.eligible
    assert set(state.pending) == {KEY, "货位编码在同一仓库内可以重复"}


def test_form_evidence_follows_preview_review_case_and_collection(api):
    assert_delivered(api, [BOOKING, FIELD, KEY])
