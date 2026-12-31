"""表格粘贴的可见换行不应遮蔽冲突、例外及新旧范围。证据仍须出自未经替换的输入。"""
import pytest

from app.requirement.preparation import analyze, preview_text
from app.requirement.preparation_rules import review_source, verified_original
from app.requirement.semantic_review import quote_preserves_scope
from app.models import Requirement, Evidence
from tests.test_preparation import api, preview, read, save

CAP1 = "每次最多上传 2 个附件，超出时禁止上传"
CAP2 = CAP1.replace("2", "4")
MONEY = "报销金额超过 3600 元时需财务审批，否则无需财务审批"


@pytest.mark.parametrize("between", [r"\n", r"\r\n", "  \\n  ", r"\n\n", "\n", "\r\n"])
@pytest.mark.parametrize("first,second", [(CAP1, CAP2), ("最多可领 3 份资料", "最多可领 4 份资料")])
def test_whole_conflict_one_question_no_guess(between, first, second):
    src = first + "。" + between + second + "。"
    result = preview_text(src, False, with_actions=True)
    assert result["analysis"]["unclear"] == [first, second]
    assert not result["analysis"]["rules"]
    panel = result["action_preview"]
    assert panel["pending"] == 2 and not panel["planned"] and not panel["gaps"]
    assert all(r["reason"] == "conflict" for r in panel["pending_sources"])
    prompts = [q["question"] for q in result["sheet"]["questions"] if "冲突" in q["question"]]
    assert len(prompts) == 1 and first in prompts[0] and second in prompts[0]


@pytest.mark.parametrize("sep", [r"\r\n", r"\n"])
def test_original_bytes_and_real_line_numbers_do_not_change_in_design_or_storage(api, sep):
    src = "背景：此前报销未设额度。" + sep + "本次要求：" + MONEY + "。"
    c, sessions = api
    d = preview(c, src, project_id=11)
    v = d["action_preview"]
    assert (
        d["text"] == src and d["analysis"]["rules"] == [MONEY] and d["analysis"]["context"] == ["此前报销未设额度"]
    )
    assert v["planned"] == 3 and not v["pending"]
    assert all(row["basis"] == MONEY and row["line"] == 1 for row in v["rows"])
    r = save(c, d)
    assert r["text"] == src and read(c, r["id"]).json()["text"] == src
    with sessions() as db:
        req = db.get(Requirement, r["id"])
        assert req.description == src and verified_original(db, req)
        assert db.query(Evidence).filter_by(target_type="requirement", target_id=req.id).one().quote == src


@pytest.mark.parametrize("tail", ["但特殊情况除外。", "仅限正式客户。", "待确认：但会员例外。", "是否包含跨月订单？"])
def test_break_cannot_remove_a_restriction(tail):
    raw = MONEY + "。" + r"\n" + tail
    real = MONEY + "。\n" + tail
    assert (MONEY in review_source(raw).eligible) == (MONEY in review_source(real).eligible)
    if not quote_preserves_scope(real, MONEY):
        assert not quote_preserves_scope(raw, MONEY)


@pytest.mark.parametrize("prefix", ["背景：", "历史版本：", "本期不做：", "待确认："])
def test_preserve_previous_section_restrictions(prefix):
    raw = prefix + r"\n" + CAP1 + "。" + r"\n" + CAP2
    assert not review_source(raw).eligible


@pytest.mark.parametrize(
    "raw",
    [
        r"页面提示必须显示“已记录。\n本次要求：重新填写”。",
        r'示例字符串为"失败。\n本次要求：禁止导出"。',
        r"路径为 C:\notes\new\list。",
        r"输入文字 `提示。\n本次要求：禁止提交` 后应保留原样。",
        r"版本 v1.2.3\n文案不变。",
        r"背景：提示文字：\n本次要求：先核对。",
        r"字面量字符为「。\n请选择」。",
        "~~~json\n" + r"提交。\n本次要求：先核对。" + "\n~~~",
        r"提交。\\n本次要求：先核对。",
    ],
)
def test_code_paths_and_quoted_literals_are_not_changed(raw):
    from app.requirement.source_scope import paragraph_layout

    assert paragraph_layout(raw) == raw
    assert all(q in raw for group in analyze(raw)[0].values() for q in group)


def test_unrelated_conflicts_still_appear_separately():
    text = CAP1 + "。" + CAP2 + "。\n最多可领 3 份资料。最多可领 4 份资料。"
    review = review_source(text)
    assert not review.eligible and len(review.pending) == 4
    assert len(review.conflicts) == 2
    assert "附件" in "".join(review.conflicts) and "资料" in "".join(review.conflicts)
