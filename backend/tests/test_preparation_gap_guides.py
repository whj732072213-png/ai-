"""未拆解的需求只给人工回查方法，不增加判定或覆盖。"""
import pytest

from app.casegen import preparation_preview
from app.casegen.preparation_cases import designs, structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation import preview_text
from app.requirement.review_guides import guide_for
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api, preview, read, save

# 130 的完整条款在 test_review_contracts.py 逐条验收。这里保留条件不全时的人工路径。
REVIEW = "每份合同需要两名法务人员复核"
IMPORT = "导入文件发现无效行时必须登记"
DISCOUNT = "新人券与满减券不得叠加使用"
RACE = "同一张票并发核销时须校验状态"
PAGE = "离职交接清单每页应显示记录"
ID = "报修单必须自动生成工单编号"
EXPIRY = "订单超时 45 分钟后须自动关闭"
CALC = "促销系统每季度计算结果需与财务手工复算一致"


@pytest.mark.parametrize(("raw", "markers"), [
    (REVIEW, ["同一人", "两人", "节点", "身份"]),
    (IMPORT, ["行号", "无效", "逐行", "写入"]),
    (DISCOUNT, ["单独", "叠加", "明细", "使用顺序"]),
    (RACE, ["并发", "标识", "实际生效", "先后"]),
    (PAGE, ["首尾", "翻页", "重复", "漏项"]),
    (ID, ["编号", "回查", "标识"]),
    (EXPIRY, ["时钟", "临界", "时间戳"]),
    (CALC, ["逐项", "期间", "手工", "取整"]),
])
def test_suggestions_help_compare_records_but_are_not_evidence(raw, markers):
    before = structured_plan(raw, raw)
    assert not before.items and before.unmapped == [raw]
    draft = preview_text(raw + "。", False, with_actions=True)
    view = draft["action_preview"]
    assert view["planned"] == view["exploratory"] == 0 and not view["rows"]
    gap, = view["gaps"]
    assert gap["quote"] == raw and gap["line"] == 1
    guide = gap["guide"]
    assert set(guide) == {"sample", "steps", "question"} and guide["question"].endswith("？")
    assert len(guide["steps"]) == 2 and all(word in str(guide) for word in markers)
    assert "本项判定" not in str(guide)
    sheet = next(s for s in draft["sheet"]["scenarios"] if s["label"] == "核对 · " + raw)
    assert all(s in sheet["expected"] for s in [guide["sample"], *guide["steps"], guide["question"]])
    assert structured_plan(raw, raw) == before
    assert guide["question"] in [row["question"] for row in draft["sheet"]["questions"]]


@pytest.mark.parametrize("raw", [
    "同时有12人审核时系统须记录每个人的意见",
    "复核人应从２２名员工中产生",
    "导入页面验证码无效时必须重新登录",
    "应按员工编号分配工单",
    "系统应显示手工计算结果",
    "页面包含“文件有无效行时整批禁止导入”提示",
    "同一张卡不能重复使用，必须保存并发控制开关的说明",
    "同一订单不能叠加优惠券，要求并发提交时仅一次生效",
    "报修单创建后应自动生成编号；普通员工不得导出",
    "说明" * 201 + REVIEW,
])
def test_do_not_guess_a_method_from_an_unrelated_digit_or_clause(raw):
    assert guide_for(raw) is None


def test_no_partial_evidence_in_a_long_title():
    raw = "报修范围包括" + "测试部、" * 29 + "售后部，报修单创建成功后需生成工单编号，仅外部工单适用"
    assert len(raw) > 125
    items = designs(raw, "工单")
    assert items
    for item in items:
        assert item["expected_result"] == raw
        assert raw[:125] not in item["title"] or raw in item["title"]


def test_optional_payload_cap_keeps_every_original_gap(monkeypatch):
    raw = REVIEW + "。\n" + IMPORT + "。"
    with_help = preview_text(raw, False, with_actions=True)["action_preview"]
    assert all(gap.pop("guide") for gap in with_help["gaps"])
    monkeypatch.setattr(preparation_preview, "_GUIDE_BYTES", 1)
    without_help = preview_text(raw, False, with_actions=True)
    assert without_help["action_preview"] == with_help
    assert "补写参考" not in str(without_help["sheet"])


def test_new_preview_does_not_replace_what_the_reviewer_saved(api):
    client, _ = api
    draft = preview(client, IMPORT, project_id=11)
    scenario, = draft["sheet"]["scenarios"]
    assert "补写参考" in scenario["expected"]
    scenario["expected"] = "按行号对照导入清单。验收口径待复核。"
    saved = save(client, draft)
    assert "补写参考" in str(preview(client, IMPORT, project_id=11)["sheet"])
    assert read(client, saved["id"]).json()["sheet"]["scenarios"] == [scenario]


@pytest.mark.parametrize("raw", [IMPORT, DISCOUNT, REVIEW, ID, PAGE])
def test_unmatched_case_uses_original_and_observations_without_manufacturing_an_outcome(raw):
    guide = preview_text(raw, False, with_actions=True)["action_preview"]["gaps"][0]["guide"]
    case, = designs(raw, "核对来源")
    assert case["expected_result"] == raw
    assert case["needs_confirmation"] and guide["question"] in case["confirmation_notes"]
    assert guide["sample"] in case["test_data"].values()
    assert case["steps"][:2] == guide["steps"]
    assert not any("本项判定" in step or "先明确本条" in step for step in case["steps"])


@pytest.mark.parametrize("prefix", ["例子：", "背景：", "待确认：", "暂不纳入本次验收："])
def test_guide_cannot_authorize_a_quoted_or_historical_line(prefix):
    raw = prefix + IMPORT + "。\n" + REVIEW + "。"
    panel = preview_text(raw, False, with_actions=True)["action_preview"]
    gap, = panel["gaps"]
    assert gap["line"] == 2 and "两人" in str(gap) and "行号" not in str(gap)


def test_only_a_method_is_copied_to_a_generic_draft_case(api):
    c, sessions = api
    raw = REVIEW + "。\n" + IMPORT + "。"
    draft = preview(c, raw, project_id=11)
    panel = draft["action_preview"]
    assert len(panel["gaps"]) == 2 and not panel["rows"]
    panel["gaps"][0]["guide"]["steps"][0] = "伪造审核结果"
    rid, points, ids = prepare(api, raw)
    assert len(points) == len(ids) == 2
    with sessions() as db:
        assert not db.query(Execution).count()
        for case in db.query(TestCase).filter_by(requirement_id=rid):
            assert case.status == "needs_review" and "伪造审核结果" not in str(case.steps)
            assert case.expected_result in raw and any("待确认" in note for note in case.quality_issues)
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert not checks["planned"] and not checks["covered"] and checks["unmapped"] == 2
