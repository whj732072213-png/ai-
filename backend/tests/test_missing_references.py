"""缺少原文只要求补材料，不能拿推断的规则作通过条件。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_questions import question_for
from app.requirement.preparation_rules import review_source
from tests.test_preparation import api, preview, read, save


MISSING = "换货时价差按第 2.3 条规则另行补齐，未提供该条内容"
LOCK = "申请提交后必须锁定金额"
NUMBER = "提交成功后必须生成申请编号"


@pytest.mark.parametrize(("raw", "locator"), [
    (MISSING, "第 2.3 条"),
    ("退款计算规则见第 3.4.2 节，未提供该节内容", "第 3.4.2 节"),
    ("处理时限详见第十二条，具体条款暂缺", "第十二条"),
    ("适用币种以附录 A 为准，未提供该附录", "附录 A"),
    ("解除锁定的条件见未提供的表 3", "表 3"),
    ("审批口径见表 A-2，未提供表格内容", "表 A-2"),
    ("处理规则如附录 B 所列", "附录 B"),
    ("适用条件如表 3 所示", "表 3"),
])
def test_missing_reference_has_one_concrete_lead_and_no_simulated_product_steps(raw, locator):
    d = preview_text(raw + "。", False, with_actions=True)
    assert not d["action_preview"]["planned"] and not d["action_preview"]["eligible"]
    assert raw in d["analysis"]["unclear"]
    sheet = d["sheet"]
    prompts = [v["question"] for v in sheet["questions"]]
    assert locator in prompts[0]
    assert "版本" in prompts[0] and "补齐" in prompts[0]
    assert sum(locator in q for q in prompts) == 1
    assert not any("哪一项条件变化" in q or "目标行为待确认" in q for q in prompts)
    assert "再次操作" not in str(sheet["scenarios"]) and "材料" in str(sheet["scenarios"])
    assert "待确认" in sheet["checks"] and "暂不判定" in sheet["checks"]


@pytest.mark.parametrize("row", ["例如表 3 所示", "比如表 1 所列", "如表 2 在本地显示", "按钮名称为“如表 4 所示”"])
def test_examples_and_literal_labels_are_not_missing_materials(row):
    assert not question_for(row)


def test_missing_calculation_asks_for_its_operands_without_inventing_a_formula():
    question = preview_text(MISSING, False)["sheet"]["questions"][0]["question"]
    assert "价差" in question and "计算" in question and "示例" in question
    assert "元" not in question and "=" not in question


@pytest.mark.parametrize("raw", [
    "第五条记录的颜色是否改变？", "第 2 条申请是否允许保存待确认", "提示“第 9 条”是否保留待确认",
    "价格暂定 2.30 元，尚未确认", "版本号 2.3 拟调整", "第 3 章标题文案是否改为“表 A”待确认",
])
def test_ordinal_currency_version_or_quoted_label_is_not_a_missing_source(raw):
    sheet = preview_text(raw, False)["sheet"]
    assert not any("补齐" in q["question"] and "版本" in q["question"] for q in sheet["questions"])


def test_clear_action_and_open_decision_remain_separate():
    raw = NUMBER + "。是否发送短信待确认。"
    d = preview_text(raw, False, with_actions=True)
    assert [row["basis"] for row in d["action_preview"]["rows"]] == [NUMBER]
    assert "短信" not in str(d["action_preview"]["rows"])
    questions = d["sheet"]["questions"]
    assert len([q for q in questions if "是否发送短信" in q["question"]]) == 1
    assert all(not q["answer"] for q in questions)


def test_saved_answer_survives_roundtrip_without_becoming_a_source_or_filling_a_missing_rule(api):
    c, _ = api
    raw = LOCK + "。" + MISSING + "。"
    draft = preview(c, raw, project_id=11)
    key = next(q for q in draft["sheet"]["questions"] if "第 2.3 条" in q["question"])
    key["answer"] = "需要补齐结算条款的当前版本，暂不采用旧计算口径。"
    record = save(c, draft)
    restored = read(c, record["id"]).json()
    assert key in restored["sheet"]["questions"]
    assert restored["text"] == raw
    assert review_source(raw).eligible == [LOCK]
    assert review_source(raw).pending == [MISSING]
    assert all(not q["answer"] for q in preview(c, raw, project_id=11)["sheet"]["questions"])


@pytest.mark.parametrize("suffix", ["如表 1 所示", "如 表 A-2 所列", "如附录 B 所述"])
def test_as_shown_reference_keeps_the_permission_question_separate(suffix):
    scope = "权限与职责" + suffix
    d = preview_text(scope + "。\n" + NUMBER + "。", False, with_actions=True)
    questions = [item["question"] for item in d["sheet"]["questions"]]
    assert sum(scope in q and "版本" in q for q in questions) == 1
    assert [r["basis"] for r in d["action_preview"]["rows"]] == [NUMBER]


def test_quoted_as_shown_label_does_not_request_a_table():
    from app.requirement.preparation_questions import question_for
    assert not question_for("按钮文案“如表 1 所示”尚未确定")
