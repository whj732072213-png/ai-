"""只动外观的说明、独立动作与冲突追问必须分别核实。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source


COLOR = "本期只调整报表按钮颜色，不改变结算金额和审批规则"
APPROVAL = "报销金额超过500元时需经理审批，否则无需经理审批"


@pytest.mark.parametrize("verb", ["仅替换", "只替换", "仅更换"])
@pytest.mark.parametrize("scope", ["不变更用户的审批权限", "用户的审批权限不变"])
def test_replace_icon_does_not_change_the_named_permission(verb, scope):
    source = f"本轮{verb}查询按钮的图标，{scope}"
    out = preview_text(source + "。", False, with_actions=True)
    assert out["analysis"]["unclear"] == [source]
    questions = out["sheet"]["questions"]
    assert len(questions) == 1 and "目标图标" in questions[0]["question"]
    assert not any(word in str(out["sheet"]) for word in ("旧页", "哪些角色", "已处理单据"))
    assert out["action_preview"]["pending"] == 1 and not out["action_preview"]["rows"]


@pytest.mark.parametrize("text", [
    "本轮仅替换查询按钮的图标，同时变更用户的审批权限",
    "本轮仅替换查询按钮的图标，替换审批角色且退款时限不变",
    "本轮不替换查询按钮的图标为箭头", "本轮仅替换审批人，查询按钮的图标不变",
])
def test_replacing_an_approver_and_a_negated_replacement_are_not_visual_only(text):
    from app.requirement.appearance_scope import appearance_only

    assert appearance_only(text) is None


@pytest.mark.parametrize("scope", [
    "退款时限和审批权限保持原样", "退款时限和审批权限未改变", "未变更审批条件和退款时限",
    "审批权限维持原样", "退款时限、审批权限照旧", "退款时限未调整，审批权限保持原状",
])
def test_unchanged_scope_does_not_generate_approval_or_refund_work(scope):
    text = f"本轮只调整导出按钮的图标，{scope}"
    out = preview_text(text + "。", False, with_actions=True)
    assert out["analysis"]["unclear"] == [text]
    questions = out["sheet"]["questions"]
    assert len(questions) == 1 and "目标图标" in questions[0]["question"]
    assert not any(term in str(out["sheet"]) for term in ("哪些角色", "旧页", "放款", "待办"))
    assert not out["action_preview"]["rows"]


@pytest.mark.parametrize("change", [
    "同时修改审批条件", "退款时限保持原样，但审批权限调整为财务复核",
    "修改审批条件且退款时限保持原样", "新增审批角色而退款时限照旧",
])
def test_changed_approval_is_still_reviewed_with_an_icon_update(change):
    text = f"本轮只调整导出按钮的图标，{change}"
    out = preview_text(text + "。", False, with_actions=True)
    assert text in out["analysis"]["rules"]
    assert "目标图标" not in str(out["sheet"])
    assert any("审批" in q["question"] or "角色" in q["question"] for q in out["sheet"]["questions"])


@pytest.mark.parametrize("text", [
    COLOR,
    "本次仅修改审批按钮的背景色，不涉及审批规则",
    "不改变结算金额和审批规则，本次仅调整报表按钮颜色",
    "报表页面只修改颜色，不变更审批角色和结算规则",
    "本次仅调整报表按钮颜色；不修改原有的退款和审批流程",
    "本期只调整「退款」按钮颜色，审批权限保持不变",
    "这次只改报表按钮的颜色，结算规则不变",
])
def test_missing_visual_target_asks_for_the_visual_evidence(text):
    for actions in (True, False):
        out = preview_text(text + "。", False, with_actions=actions)
        assert out["analysis"]["unclear"] == [text]
        sheet = out["sheet"]
        assert len(sheet["questions"]) == 1
        prompt = sheet["questions"][0]["question"]
        assert f"「{text}」" in prompt and "色值" in prompt and "设计稿" in prompt
        assert not any(term in str(sheet) for term in ("哪些角色", "旧页", "待办", "模拟退款", "重复处理"))
        if actions:
            panel = out["action_preview"]
            assert panel["planned"] == panel["eligible"] == 0 and panel["pending"] == 1
        assert not review_source(text).eligible


@pytest.mark.parametrize("text", [
    "本轮只调整导出按钮的图标，同时修改审批条件",
    "本期调整导出按钮图标为箭头，并变更审批规则",
    "修改审批条件，本次只调整下载按钮颜色",
])
def test_missing_approval_change_asks_for_the_difference_instead_of_old_pages(text):
    for with_actions in (False, True):
        out = preview_text(text + "。", False, with_actions=with_actions)
        assert text in out["analysis"]["rules"]
        sheet = out["sheet"]
        assert any(f"「{text}」" in row["question"] and "改动前后" in row["question"] and
                   "审批" in row["question"] for row in sheet["questions"])
        assert not any(word in str(sheet) for word in ("旧页", "已处理单据", "已办结", "待办"))
        assert "界面" in str(sheet["scenarios"])
        if with_actions:
            assert not out["action_preview"]["rows"]


def test_visual_and_unspecified_approval_do_not_steal_a_separate_threshold_or_a_caption():
    bare = "本轮只调整导出按钮的图标，同时修改审批条件"
    out = preview_text(bare + "。" + APPROVAL + "。", False, with_actions=True)
    assert len(out["action_preview"]["rows"]) == 3
    assert {row["basis"] for row in out["action_preview"]["rows"]} == {APPROVAL}
    for text in ("只把按钮文案改成「同时修改审批条件」", "本轮只改图标，审批条件保持原样",
                 "本轮只改下载按钮颜色，同时修改审批条件为满500元需经理审批"):
        sheet = preview_text(text + "。", False)["sheet"]
        assert all("改动前后" not in row["question"] for row in sheet["questions"])


@pytest.mark.parametrize("text", [
    "本次只把导出按钮的颜色改为蓝色，不改变退款和审批规则",
    "只把报表按钮文字改为「确认」，结算和审批规则保持不变",
    "本次只把按钮文案改为“退款，审批通过后出款”，不改变审批流程",
    "报表按钮的背景色改为 #336699，审批流程沿用原规则",
])
def test_specified_appearance_has_its_own_comparison(text):
    out = preview_text(text, False, with_actions=True)
    assert out["analysis"]["rules"] == [text]
    sheet = out["sheet"]
    assert "界面" in str(sheet["scenarios"]) and "设计稿" in str(sheet)
    assert not any(t in str(sheet) for t in ("旧页", "哪些角色", "待办", "模拟退款", "放款次数", "账本"))
    assert not any("审批" in row["outcome"] for row in out["action_preview"]["rows"])


def test_comparison_names_the_requested_visual_details_once_in_source_order():
    text = "只改导出按钮图标为箭头。只把修改按钮文案改为「保存」。只改返回按钮图标为圆形。"
    out = preview_text(text, False)
    labels = [item["label"] for item in out["sheet"]["scenarios"] if "设计稿" in item["label"]]
    assert len(labels) == 1
    assert "图标、文案" in labels[0] and labels[0].count("图标") == 1


@pytest.mark.parametrize("join", ["。", "。\n", "\n"])
def test_excluded_nouns_do_not_cancel_a_separate_rule(join):
    result = preview_text(COLOR + join + APPROVAL, False, with_actions=True)
    assert result["analysis"]["unclear"] == [COLOR]
    assert result["analysis"]["rules"] == [APPROVAL]
    assert len(result["action_preview"]["rows"]) == 3
    assert {row["basis"] for row in result["action_preview"]["rows"]} == {APPROVAL}
    assert "旧页" not in str(result["sheet"])


@pytest.mark.parametrize("text", [
    "本期只调整报表按钮颜色，审批人仍须为项目经理",
    "本期只调整报表按钮颜色，不改变审批规则，但财务仍需复核金额",
    "用户取消提交后，不改变结算金额和审批状态",
    "本期只修改按钮颜色，点击后必须发起审批",
    "仅审核通过的申请可以点击退款按钮，点击后需生成退款单",
    "本次只调整「付款」按钮颜色，不影响审批通过后必须发送通知",
    "本期只调整报表按钮颜色，若审批金额超过500元必须由财务复核",
])
def test_other_duties_are_not_treated_as_label_only(text):
    out = preview_text(text, False, with_actions=True)
    assert out["analysis"]["rules"], out["analysis"]
    assert "请提供目标色值" not in str(out["sheet"])
    assert "只核对界面" not in str(out["sheet"])


@pytest.mark.parametrize("template,amounts", [
    ("上传附件最多{}个", [4, 6]),
    ("每次最多上传 {} 个附件，超出时禁止上传", [2, 4]),
    ("最多可领 {} 份资料", [3, 5, 8]),
])
def test_one_question_per_limit_keeps_each_exact_quote(template, amounts):
    quotes = [template.format(n) for n in amounts]
    text = "。\n".join(quotes) + "。"
    out = preview_text(text, False, with_actions=True)
    assert out["analysis"]["unclear"] == quotes
    assert out["analysis"]["rules"] == []
    questions = out["sheet"]["questions"]
    assert len(questions) == 1
    assert all(f"「{q}」" in questions[0]["question"] for q in quotes)
    assert out["action_preview"]["pending"] == len(quotes)
    assert not out["action_preview"]["rows"]


def test_two_limits_and_a_separate_rule_are_preserved():
    a = ["上传附件最多4个", "上传附件最多6个"]
    b = ["最多可领2份资料", "最多可领5份资料"]
    result = preview_text("。".join([*a, APPROVAL, *b]), False, with_actions=True)
    questions = [x["question"] for x in result["sheet"]["questions"] if "冲突" in x["question"]]
    assert len(questions) == 2
    for pair in [a, b]:
        assert sum(all(q in message for q in pair) for message in questions) == 1
    assert result["analysis"]["rules"] == [APPROVAL]
    assert result["action_preview"]["planned"] == 3


def test_different_subjects_and_same_limits_are_not_disputes():
    for original in ("教师最多可领3份资料。学生最多可领2份资料。", "上传附件最多4个。上传附件最多4个。"):
        assert not review_source(original).conflicts


@pytest.mark.parametrize("source", [
    "本次不修改提交按钮颜色", "旧版只调整报表按钮颜色", "目前报表按钮颜色改为蓝色",
    "建议修改付款按钮文案", "本期暂不调整提交按钮颜色", "背景：报表按钮的颜色为蓝色",
    "本次只调整按钮颜色，不影响审批通过时自动退款", "报表按钮颜色",
    "本次只调整报表按钮颜色，不改变金额且应同步待办",
])
def test_history_labels_and_independent_actions_are_not_an_appearance_change(source):
    from app.requirement.appearance_scope import appearance_only

    assert appearance_only(source) is None
