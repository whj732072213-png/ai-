"""从原句取证的九类可验证要求。只接受写明的规则，不预设其他业务结果。"""
import pytest

from app.casegen.preparation_cases import designs
from app.models import Execution, TestCase
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api, preview

REVIEW = "每份合同需要两名不同的法务人员复核，两人都通过后才允许盖章"
IMPORT = "一旦导入文件包含无效行，整批数据都不能写入，并展示无效行号"
DISCOUNT = "新用户首次下单可使用一张新人券，同一订单不能再叠加满减券"
RACE = "同一张兑换券在有效期内仅可核销一次，并发核销时只能有一笔成功"
PAGE = "离职交接清单每页最多展示 25 条记录"
ID = "报修单创建成功后须自动生成工单编号"
EXPIRY = "订单创建后 45 分钟仍未完成支付时，系统自动关闭订单"

FIELDS = "外出申请需填写目的地、出发时间和返回时间"
QUEUE = "用户取消预约后，所有候补人员按报名时间顺序递补"
SPECS = [
    (ID, 2, ["创建", "工单编号", "原始标识", "自动", "未生成"], "唯一"),
    (DISCOUNT, 3, ["首次", "新人券", "满减券", "优惠明细", "余额", "使用顺序"], "保留"),
    (REVIEW, 4, ["法务", "同一人", "同名", "驳回", "盖章", "必要条件"], "标识"),
    (FIELDS, 4, ["只留空", "目的地", "出发时间", "返回时间", "完整性"], "草稿"),
    (RACE, 2, ["并发", "先后", "有效期", "兑换券", "请求号", "生效"], "回执"),
    (PAGE, 5, ["0 条", "24 条", "25 条", "26 条", "51 条", "首尾", "漏项"], "排序"),
    (QUEUE, 2, ["09:00", "09:05", "取消", "报名", "候补", "场次"], "相同"),
    (EXPIRY, 3, ["2699", "2700", "2701", "已支付", "未支付", "创建", "任务"], "延迟"),
    (IMPORT, 2, ["表头", "新增", "更新", "第 3 行", "原值", "行号"], "空行"),
]


@pytest.mark.parametrize("raw,count,markers,question", SPECS)
def test_clear_part_generates_observable_checks_and_preserves_open_questions(raw, count, markers, question):
    draft = preview_text(raw + "。", False, with_actions=True)
    panel = draft["action_preview"]
    assert panel["eligible"] == 1 and panel["pending"] == 0 and not panel["gaps"]
    assert panel["planned"] == count and not panel["exploratory"]
    rows = panel["rows"]
    assert len(rows) == len({r["title"] for r in rows}) == count
    assert all(r["outcome"] and r["data"] and len(r["steps"]) >= 2 and r["basis"] == raw for r in rows)
    assert all(word in str(rows) for word in markers)
    assert question in str(draft["sheet"]["questions"])
    assert len(draft["sheet"]["questions"]) == 1
    for r, case in zip(rows, designs(raw, "测试规则"), strict=True):
        assert case["expected_result"] == raw and "本项判定　" + r["outcome"] in case["steps"]
        assert r["question"] and r["question"] in str(case["steps"])
        assert r["outcome"] in str(draft["sheet"]["scenarios"])
        assert not any(s in r["outcome"] for s in ("一定成功", "自动通过", "立即关闭", "每页必须"))


@pytest.mark.parametrize("raw", [ID, DISCOUNT, REVIEW, FIELDS, RACE, PAGE, QUEUE, EXPIRY, IMPORT])
def test_assisted_preview_cannot_grant_approval_or_change_saved_source(api, raw):
    c, sessions = api
    before = preview(c, raw, project_id=11)["action_preview"]
    assert before["planned"] > 0
    rid, points, ids = prepare(api, raw)
    assert len(points) == 1 and len(ids) == before["planned"]
    with sessions() as db:
        assert not db.query(Execution).count()
        for obj in db.query(TestCase).filter_by(requirement_id=rid):
            assert obj.status != "approved" and obj.expected_result == raw
            assert "本项判定" in str(obj.steps) and "待确认" in str(obj.steps)
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert checks["planned"] == before["planned"] and checks["unmapped"] == 0


@pytest.mark.parametrize("raw", [row[0] for row in SPECS])
def test_scope_and_adjacent_exceptions_are_preserved(raw):
    for text in ("示例：" + raw, "下期计划：" + raw, "待确认：" + raw, "是否" + raw + "？",
                 "不在本期范围内：" + raw, raw + "。\n" + raw, raw + "。仅限灰度商家。"):
        assert raw not in review_source(text).eligible, text
        assert not preview_text(text, False, with_actions=True)["action_preview"]["planned"], text


@pytest.mark.parametrize("text,words", [
    ("退货申请提交成功后应自动生成退货单号", ["退货单号", "提交"]),
    ("新会员首单可使用1张餐饮券，同单不得叠加折扣券", ["餐饮券", "折扣券"]),
    ("每笔付款需要两名不同的财务人员复核，两人都通过后才允许支付", ["财务", "支付"]),
    ("出差登记需要填写出发城市、抵达城市及出发日期", ["出发城市", "抵达城市", "出发日期"]),
    ("同一张入场券在有效期内仅可验票一次，并发验票时只能有一笔成功", ["入场券", "验票"]),
    ("调休清单每页最多显示 12 条记录", ["11 条", "12 条", "13 条", "25 条"]),
    ("会员取消报名后，候补成员按登记时间先后依次补位", ["补位", "登记时间"]),
    ("预订建立后2小时仍未支付，系统自动取消预订", ["7199", "7200", "7201", "取消"]),
    ("若导入数据含有非法行，整批均不得写入并显示非法行号", ["整批", "行号"]),
])
def test_variant_uses_original_actor_action_and_numeric_value(text, words):
    panel = preview_text(text, False, with_actions=True)["action_preview"]
    assert panel["planned"] > 0 and all(word in str(panel["rows"]) for word in words)


@pytest.mark.parametrize("raw", [
    "报修单创建失败后可以手动生成工单编号", "报修单创建成功后无需自动生成工单编号",
    "新用户首次下单可以使用两张新人券，同单可叠加满减券", "每份合同需要两名不同的法务人员复核，一人通过就允许盖章",
    "外出申请需填写目的地、出发时间或返回时间", "外出申请需填写目的地、出发时间和目的地",
    "同一张兑换券在有效期内可多次核销，并发核销时允许两笔成功", "离职清单每页默认展示25条记录",
    "调休清单每页最多展示1 5条记录", "调休清单每页最多展示1.5条记录", "调休清单每页最多展示0条记录",
    "取消预约后，所有候补人员按优先级倒序递补", "订单支付后45分钟仍未发货时，系统自动关闭订单",
    "订单创建后4 5分钟仍未完成支付时，系统自动关闭订单", "导入文件包含无效行，只跳过无效行，其他行写入",
    "报修单创建成功后须自动生成工单编号，除外部部门外", "原先报修单创建成功后须自动生成工单编号",
])
def test_reference_or_imprecise_requirement_does_not_activate_new_design(raw):
    from app.requirement.review_trials import review_policy
    assert review_policy(raw) is None


@pytest.mark.parametrize("a,b", [
    (PAGE, PAGE.replace("25", "12")),
    (EXPIRY, EXPIRY.replace("45 分钟", "2 小时")),
    (EXPIRY, EXPIRY.replace("关闭", "取消")),
    (PAGE, "离职交接清单单页不超过20条记录"),
])
def test_contradictory_limits_have_no_automatic_verdict(a,b):
    view = preview_text(a + "。\n" + b + "。", False, with_actions=True)
    assert not view["action_preview"]["planned"] and "冲突" in str(view["sheet"]["questions"])


def test_equivalent_times_and_different_lists_are_not_conflicts():
    rows = [PAGE, "调休清单每页最多展示 10 条记录", EXPIRY, EXPIRY.replace("45 分钟", "2700 秒")]
    view = preview_text("。\n".join(rows), False, with_actions=True)
    assert not view["action_preview"]["pending"] and view["action_preview"]["planned"] == 16


def test_complete_mixed_review_lists_and_exports_the_same_checks(api):
    """九条合并后，质量检查、批量勾选和导出预览均需与逐条原文一致。"""
    from tests.test_design_guidance import approve
    c, sessions = api
    raw = "。\n".join(row[0] for row in SPECS) + "。"
    expected = preview_text(raw, False, with_actions=True)["action_preview"]
    assert expected["eligible"] == 9 and expected["planned"] == 27
    rid, points, ids = prepare(api, raw)
    assert len(points) == 9 and len(ids) == 27
    for point in points:
        approve(c, "testpoints", point)
    with sessions() as db:
        assert not [(v.name, v.quality_issues) for v in db.query(TestCase) if v.quality_issues]
    listing = c.get("/api/testcases", params={
        "requirement_id": rid, "size": 50, "include_reviewability": True,
    }).json()
    assert listing["total"] == len(listing["items"]) == 27
    by_title = {v["title"]: v for v in expected["rows"]}
    for row in listing["items"]:
        check = row["local_check"]
        match = by_title[row["name"]]
        assert not check["exploratory"] and check["outcome"] == match["outcome"]
        assert check["question"] == match["question"] and row["expected_result"] == match["basis"]
        approve(c, "testcases", row["id"])
    plan = c.post("/api/testcases/export-excel?dry_run=true", json={"project_id": 11, "case_ids": ids}).json()
    assert plan["count"] == plan["design_checks"]["covered"] == 27
    assert plan["design_checks"]["unmatched_cases"] == plan["design_checks"]["uncovered"] == 0
    assert plan["source_coverage"]["covered"] == plan["source_coverage"]["unanswered_questions"] == 9
    with sessions() as db:
        assert not db.query(Execution).count()


@pytest.mark.parametrize("source,observations", [
    (ID, ("列表", "回执", "未完成")),
    (DISCOUNT, ("次单", "单独", "冻结")),
    (REVIEW, ("操作人", "时间")),
    (FIELDS, ("合成", "重新填齐", "空格", "原值")),
    (RACE, ("不同标识", "余额")),
    (PAGE, ("只汇总", "空结果")),
    (QUEUE, ("重放", "相同", "第二次")),
    (EXPIRY, ("同刻", "通知", "重复")),
    (IMPORT, ("有效文件", "还原", "任务号")),
])
def test_controls_stay_in_setup_or_steps_without_becoming_unsupported_verdicts(source, observations):
    rows = preview_text(source, False, with_actions=True)["action_preview"]["rows"]
    for row in rows:
        trial = row["setup"] + "".join(row["steps"])
        assert all(word in trial for word in observations)
        assert row["basis"] == source


def test_handoff_list_with_explicit_pagination_keeps_its_original_limit():
    same = "离职交接清单支持分页，单页最多 25 条"
    small = same.replace("25", "12")
    assert preview_text(same, False, with_actions=True)["action_preview"]["planned"] == 5
    assert review_source(PAGE + "。\n" + small).conflicts


def test_multi_clause_quality_warning_keeps_attention_on_original_and_answers():
    from types import SimpleNamespace
    from app.quality.requirement_validator import validate_requirements

    req = SimpleNamespace(id=9, title="办理规则", description=ID + "。\n" + EXPIRY,
                          module_name="需求评审", reasoning_type="unknown", meta={"preparation": {}})
    issues, stats = validate_requirements(
        [req], evidence_requirement_ids={9}, rule_ids_by_requirement={9: {1, 2}},
        covered_rule_ids_by_requirement={9: {1, 2}}, point_count_by_requirement={9: 2},
        category_by_requirement={9: set()}, req_title_by_id={9: req.title},
    )
    warning, = [i for i in issues if i["code"] == "REQ_UNCONFIRMED"]
    assert "已存准备单" in warning["message"] and "待澄清问题与答复" in warning["message"]
    assert "unknown" not in warning["message"] and stats["score"] == 85
