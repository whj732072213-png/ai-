"""单独出现的名词、身份与枚举不构成执行动作。准备、判定、数据和清理都核对。"""
import pytest

from app.casegen.preparation_cases import designs
from app.models import Execution, TestCase
from app.requirement.preparation import design, preview_text
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import HR, api
from tests.test_preparation_generation import ARRIVAL


HEADCOUNT = "编制占用数的统计口径为：状态为试用、正式、待离职的员工计入占用，状态为待入职的员工不计入"
RECRUIT = "当部门发起招聘或入职时，系统校验该组织单元对应职级的可用编制"
OVERRUN = "可用编制小于等于 0 时，入职流程可提交但需部门负责人特批，特批记录在编制超编台账中"
CONTRIBUTION = "社保与公积金的缴费基数取员工上年度月平均工资，新入职员工取首月应发工资"
CHANGE = "4. 在职期间发生调动、晋升、调薪时，发起对应异动流程，审批通过后按生效日期更新档案并留存变更前快照"
MONTH = "调薪支持设置生效日期为当月 1 日或次月 1 日，不允许设置为月中日期"
ONCE = "同一员工同一月份只允许存在一条调薪记录，重复调薪时后一条必须晚于前一条生效"
RECONCILE = "核算按自然月进行，流程分为五步：考勤数据同步、应发计算、扣款计算、个税计算、实发计算"
REGISTER = ("重提同一候选人", "多项校验同时失败", "入职登记 · ", "重复建档", "试用状态、档案", "组织失效", "岗位与职级不匹配", "候选人状态", "移除测试档案")


def sheet(*rules):
    return str(design(dict(rules=rules, context=[], unclear=[]), []))


@pytest.mark.parametrize(
    "raw",
    [
        HEADCOUNT,
        RECRUIT,
        OVERRUN,
        CONTRIBUTION,
        "未入职员工不得开通账号",
        "入职材料仅可由本人下载",
        "入职满一年后每月增加一天额度",
        "允许查看新入职员工的工资",
        "入职日期早于本月的员工按整月核算",
        "列表仅展示入职登记状态",
        "入职办理中不得删除档案",
        "调动生效后核对原入职日期",
        "本月报表包含入职日期与证件类型",
        "员工入职、离职生效时更新占用数量",
    ],
)
def test_state_or_population_never_opens_unrequested_registration_steps(raw):
    for generated in (
        sheet(raw),
        str(preview_text(raw + "。", False, with_actions=True)["sheet"]),
        str(designs(raw, "人员范围")),
    ):
        assert not any(term in generated for term in REGISTER)


@pytest.mark.parametrize("raw", [CHANGE, MONTH, ONCE, "调薪发起人不得审核本人申请", "导出调薪名单，显示当前员工编号"])
def test_salary_change_not_treated_as_historical_payroll_recalculation(raw):
    for generated in (sheet(raw), str(designs(raw, "调薪操作"))):
        assert all(term not in generated for term in ("已核算月份", "同日多次调薪", "薪资标准、历史记录", "历史时点与当前时点"))


@pytest.mark.parametrize(
    "first,second,wrong",
    [
        ("每人选择一个险种", "员工可修改所在城市", "在两个城市分别配置"),
        ("允许导出班次列表", "会议时长可跨日", "分别设置当日与跨日班次"),
        ("员工仅可保存一份草稿", "管理员必须导出本月数据", "越权泄露"),
        ("审批过程中可以访问帮助中心", "员工更新头像", "按角色核对返回数据"),
        ("系统必须保留候选人的入职日期", "薪资方案须关联组织和证件", "岗位与职级不匹配"),
        ("在入职当日建立员工档案", "试用状态允许查看证件号码", "岗位与职级不匹配"),
    ],
)
def test_unrelated_lines_do_not_supply_each_others_guards(first, second, wrong):
    for text in (sheet(first, second), sheet(second, first)):
        assert wrong not in text
        if "入职" in first:
            assert not any(t in text for t in REGISTER)


@pytest.mark.parametrize(
    "raw",
    [
        RECONCILE,
        "流程包含资料同步、汇总、发布三个步骤",
        "成绩单须显示已同步和未同步两类状态",
        "用户可查看同步日志",
        "学校同步开展评审和报名",
        "按日期同步生效",
    ],
)
def test_internal_steps_and_labels_do_not_imply_remote_deliveries(raw):
    assert all(term not in sheet(raw) for term in ("外部模拟接收端", "可暂停的模拟接收端", "首次同步从何时起算"))


@pytest.mark.parametrize(
    "raw,expected",
    [
        (HR, ("组织失效", "岗位与职级不匹配", "证件重复", "薪资方案失效", "早于")),
        (ARRIVAL, ("入职日", "考勤账户", "试用", "到期提醒")),
        ("在入职当日建立员工档案。", ("入职", "档案")),
        ("各险种比例按城市配置。", ("在两个城市分别配置", "相邻险种")),
        ("调薪生效后，历史薪资记录保留，查询时按时间点返回当时的薪资标准。", ("生效前", "历史记录")),
        ("开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。", ("外部模拟接收端", "交界处")),
        ("管理员可查看其他员工的订单。", ("按角色核对", "范围内外")),
    ],
)
def test_direct_actions_still_receive_the_right_observations(raw, expected):
    text = str(preview_text(raw, False)["sheet"])
    assert all(word in text for word in expected)
    if raw.startswith("在入职当日"):
        assert "到期提醒" not in text and "考勤账户" not in text and not any(term in text for term in REGISTER)
    if "历史薪资" in raw:
        assert "已核算月份" not in text


def test_non_overlapping_hr_rules_can_be_reviewed_and_collected_together(api):
    c, sessions = api
    rules = (HEADCOUNT, RECRUIT, OVERRUN, CONTRIBUTION, CHANGE, MONTH, ONCE)
    rid, points, ids = prepare(api, "。\n".join(rules) + "。")
    assert len(points) == len(rules)
    with sessions() as db:
        assert not db.query(Execution).count()
        rows = db.query(TestCase).all()
        assert len({r.name for r in rows}) == len(ids)
        for r in rows:
            assert r.status == "needs_review" and r.expected_result in rules
            if r.expected_result in rules[:4]:
                assert not any(x in str((r.name, r.steps, r.preconditions, r.test_data)) for x in REGISTER)
            else:
                assert "已核算月份" not in str((r.name, r.steps, r.preconditions, r.test_data))
    approve_all(c, points, ids)
    result = progress(c, rid, collect=True, batch_no=1)
    assert result["bundle"]["total"] == len(ids) and result["step"] == "ready"
