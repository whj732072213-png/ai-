"""数目明确的选项、结果和来源。在封闭取值范围之外不推断默认值或错误码。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

SCOPE = "数据范围取值限定为五种：本人、本部门、本部门及下级、指定组织单元集合、全公司"
RESULTS = "转正审批有三种结果：通过、延期、不通过"
FEEDS = "打卡数据来自考勤机、移动端定位打卡与补卡三种来源"
ROLES = "审批人支持五种指定方式：直属主管、部门负责人、指定角色、指定人员、表单字段指定人员"
MOVE = "调动申请需填写调出单元、调入单元、调出岗位、调入岗位与生效日期"
OVERTIME = "加班类型分为工作日加班、休息日加班、法定节假日加班三类，不同类型对应不同的补偿方式与计算倍数"
LEAVING = "离职分为主动离职、协商解除、合同到期不续签、辞退四类，不同类型对应不同的补偿计算与流程节点"


@pytest.mark.parametrize(("raw", "names"), [
    (SCOPE, ["本人", "本部门", "本部门及下级", "指定组织单元集合", "全公司"]),
    ("送货方式取值限定为3种：自取、配送、邮寄", ["自取", "配送", "邮寄"]),
    ("服务等级的取值限定为两类：标准、加急", ["标准", "加急"]),
])
def test_exclusive_catalog_requires_actual_set_comparison(raw, names):
    rows = items(raw)
    assert len(rows) == 2
    listed, other = rows
    assert listed.data["原文取值"] == names
    assert all(n in listed.outcome for n in names)
    assert "集合" in listed.outcome and "顺序" not in listed.outcome
    assert "列表外" in other.outcome and "合法" in other.outcome
    assert not any(s in other.outcome for s in ("文案", "默认", "禁止提交", "400", "报错"))


@pytest.mark.parametrize(("raw", "names"), [
    (RESULTS, ["通过", "延期", "不通过"]),
    ("退货审核有两种结果：通过、驳回", ["通过", "驳回"]),
    (FEEDS, ["考勤机", "移动端定位打卡", "补卡"]),
    ("库存数据来自收货单、盘点单和调拨单三种来源", ["收货单", "盘点单", "调拨单"]),
    (ROLES, ["直属主管", "部门负责人", "指定角色", "指定人员", "表单字段指定人员"]),
])
def test_named_outcome_source_or_mode_gets_an_independent_trace(raw, names):
    rows = items(raw)
    assert [r.data["核对项"] for r in rows] == names
    assert len({r.data["样本标记"] for r in rows}) == len(names)
    for r in rows:
        assert r.data["核对项"] in r.outcome and "回查" in str(r.steps)
        assert not any(s in r.outcome for s in ("发送", "通知", "默认", "自动转正", "禁止", "驳回章"))
    if "来源" in raw:
        assert all("来源" in r.outcome for r in rows)


@pytest.mark.parametrize(("raw", "fields"), [
    (MOVE, ["调出单元", "调入单元", "调出岗位", "调入岗位", "生效日期"]),
    ("报销申请必须填写申请人、部门及申请金额", ["申请人", "部门", "申请金额"]),
])
def test_required_fields_are_exercised_one_at_a_time_without_invented_block(raw, fields):
    rows = items(raw)
    assert [r.data["仅留空"] for r in rows] == fields
    for row in rows:
        assert row.data["其他已填"] == [f for f in fields if f != row.data["仅留空"]]
        assert row.data["仅留空"] in row.outcome and "填写要求" in row.outcome
        assert not any(s in row.outcome for s in ("禁止", "拦截", "必须报错", "不能保存"))
        assert "留空" in str(row.steps) and "补填" in str(row.steps)


@pytest.mark.parametrize(("raw", "names", "missing"), [
    (OVERTIME, ["工作日加班", "休息日加班", "法定节假日加班"], "计算倍数"),
    (LEAVING, ["主动离职", "协商解除", "合同到期不续签", "辞退"], "流程节点"),
])
def test_known_categories_do_not_supply_missing_compensation_policy(raw, names, missing):
    rows = items(raw)
    assert [r.data["核对项"] for r in rows if r.outcome] == names
    assert any(missing in r.question for r in rows)
    assert not any("元" in r.outcome or "倍" in r.outcome for r in rows)


@pytest.mark.parametrize("raw", [
    SCOPE.replace("五种", "四种"), SCOPE.replace("本部门及下级", "本部门"),
    SCOPE.replace("全公司", "其他等"), SCOPE.replace("全公司", "也许全公司"),
    SCOPE.replace("全公司", "可选全公司"), SCOPE.replace("全公司", "全公司或特批"),
    RESULTS.replace("不通过", "是否通过"), FEEDS.replace("补卡", "待定"), FEEDS.replace("三种", "四种"),
    ROLES.replace("指定人员、", ""), "原先" + SCOPE, "下期才支持：" + SCOPE,
    "例如" + RESULTS, "若客户同意" + MOVE, "用户反馈" + RESULTS,
    MOVE.replace("岗位与", "岗位或"), MOVE.replace("岗位与", "岗位、是否需要"),
    "待确认：" + FEEDS, OVERTIME.replace("三类", "四类"), RESULTS + "，具体结论待确认",
    RESULTS.replace("延期", "延期和退回"), RESULTS.replace("延期", "延期与退回"),
    "示范" + MOVE, "现有" + FEEDS, "如果" + SCOPE, "旧系统" + RESULTS,
    SCOPE.replace("全公司", "本人及所在部门和下级"), "数据范围取值限定为三种：本人、本部门及下级",
])
def test_no_partial_list_for_mismatched_count_duplicate_proposal_exception_or_unknown(raw):
    assert not any("核对项" in r.data or "原文取值" in r.data or "仅留空" in r.data for r in structured_plan(raw, raw).items)
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]


def test_set_order_is_irrelevant_while_membership_is_not():
    a = SCOPE.replace("本人、本部门、", "本部门、本人、")
    b = SCOPE.replace("全公司", "本门店")
    assert not review_source(SCOPE + "。\n" + a + "。").conflicts
    report = review_source(SCOPE + "。\n" + b + "。")
    assert report.conflicts and not report.eligible


@pytest.mark.parametrize("clauses", [(SCOPE, RESULTS, FEEDS), (MOVE, OVERTIME, LEAVING), (ROLES, RESULTS)])
def test_review_is_bound_to_the_complete_original_list(api, clauses):
    assert_delivered(api, clauses)
