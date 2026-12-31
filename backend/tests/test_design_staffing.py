"""用编制键、真实状态集合与边界条件核对逻辑，未定审批路径只能作为问题。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

SCOPE = "编制按组织单元、职级两个维度设置，记录编制数与生效期间"
STATES = "编制占用数的统计口径为：状态为试用、正式、待离职的员工计入占用，状态为待入职的员工不计入"
LIVE = "占用数在员工入职、离职生效时实时更新"
CHECK = "当部门发起招聘或入职时，系统校验该组织单元对应职级的可用编制"
NUMBER = "可用编制 ＝ 编制数 － 已占用数"
SPECIAL = "可用编制小于等于 0 时，入职流程可提交但需部门负责人特批，特批记录在编制超编台账中"
TOTAL = "编制占用数在入职、离职、调动生效后实时更新，待入职员工不计入占用"
RULES = (SCOPE, STATES, LIVE, CHECK, NUMBER, SPECIAL, TOTAL)


@pytest.mark.parametrize("clauses", [(x,) for x in RULES] + [RULES])
def test_headcount_preview_approval_and_worksheet(api, clauses):
    titles = [r.title for q in clauses for r in items(q)]
    assert len(titles) == len(set(titles))
    assert_delivered(api, clauses)


@pytest.mark.parametrize("limit,op,role,process", [
    (0, "小于等于", "部门负责人", "入职"), (0, "≤", "人力资源负责人", "招聘"),
    (2, "不超过", "总经理", "入职"), (1, "小于", "部门主管", "招聘"),
    (0, "<", "部门负责人", "入职"),
])
def test_special_approval_only_inside_the_declared_boundary(limit, op, role, process):
    raw = (SPECIAL.replace("小于等于 0", f"{op} {limit}").replace("部门负责人", role)
           .replace("入职", process).replace("台账", "台帐"))
    cases = items(raw)
    values = {r.data["可用编制"] for r in cases}
    assert values == {limit - 1, limit, limit + 1}
    for value in values:
        group = [r for r in cases if r.data["可用编制"] == value]
        active = value < limit or value == limit and op not in {"小于", "<"}
        assert all(process in str(r.steps) and str(value) in str(r.steps) for r in group)
        if active:
            assert all(not r.exploratory for r in group)
            assert any("提交" in r.outcome and role in r.outcome and "特批" in r.outcome for r in group)
            assert any(("台账" in r.outcome or "台帐" in r.outcome) and "回查" in str(r.steps) for r in group)
            assert not any("自动通过" in r.outcome or "直接入职" in r.outcome for r in group)
        else:
            assert all(r.exploratory and not r.outcome and "特批" in r.question for r in group)


@pytest.mark.parametrize("raw,inside,outside", [
    (STATES, {"试用", "正式", "待离职"}, {"待入职"}),
    ("编制占用数统计口径为：状态为在职、试用的员工计入占用，状态为已离职、待入职的员工不计入占用",
     {"在职", "试用"}, {"已离职", "待入职"}),
])
def test_status_filter_is_recalculated_independently_without_assuming_other_statuses(raw, inside, outside):
    rows = items(raw)
    single = [r for r in rows if len(r.data["状态人数"]) == 1]
    assert set().union(*(r.data["状态人数"].keys() for r in single)) == inside | outside
    assert any(len(r.data["状态人数"]) > 1 for r in rows)
    for r in rows:
        entries = r.data["状态人数"]
        assert all(n > 0 for n in entries.values()) and set(entries) <= inside | outside
        total = sum(n for state, n in entries.items() if state in inside)
        assert r.data["应计占用"] == total and str(total) in r.outcome
        assert "回查" in str(r.steps) and "占用" in r.outcome
        if set(entries) & outside:
            assert "不计" in r.outcome


def test_headcount_checks_use_the_correct_unit_grade_and_effective_period():
    r = items(SCOPE)[0]
    lines = r.data["编制配置"]
    assert len({x["组织单元"] for x in lines}) > 1 and len({x["职级"] for x in lines}) > 1
    assert len({x["编制数"] for x in lines}) == len(lines)
    assert "生效期间" in r.outcome and "编制数" in r.outcome
    assert all("生效期间" in x for x in lines)
    rows = items(CHECK)
    assert any("不足" in e.question for e in rows)
    assert {r.data["动作"] for r in rows} == {"招聘", "入职"}
    for e in rows:
        samples = e.data["可用编制对照"]
        unit, grade = e.data["组织单元"], e.data["职级"]
        target = next(x["数量"] for x in samples if x["组织单元"] == unit and x["职级"] == grade)
        assert any(x["数量"] != target and x["组织单元"] == unit for x in samples)
        assert any(x["数量"] != target and x["职级"] == grade for x in samples)
        assert str(target) in e.outcome and "校验" in e.outcome
        assert "拦截" not in e.outcome and "特批" not in e.outcome


def test_updates_are_measured_at_effective_event_and_latency_is_not_implicitly_promised():
    for statement, changes in [(LIVE, {"入职", "离职"}), (TOTAL, {"入职", "离职", "调动"})]:
        entries = [r for r in items(statement) if "变动" in r.data]
        assert {r.data["变动"] for r in entries} == changes
        for r in entries:
            text = str(r.steps)
            assert "生效" in text and "回查" in text and "实时" in r.outcome
            assert "时延" in r.question and "秒" not in r.outcome
    assert any("待入职" in str(r.data) and "不计" in r.outcome for r in items(TOTAL))


@pytest.mark.parametrize("raw", [
    SPECIAL.replace("小于等于", "约为"), SPECIAL.replace("部门负责人", "待确认的负责人"),
    SPECIAL.replace("可提交", "不可提交"), SPECIAL.replace("需部门", "是否需部门"),
    SPECIAL.replace("记录在", "不记录在"), SPECIAL.replace(" 0 ", " 1.5 "),
    "例如：" + SPECIAL, "下期：" + SPECIAL, SPECIAL + "，实习生除外",
    STATES.replace("正式、", "试用、"), STATES.replace("待入职", "试用"),
    CHECK.replace("对应职级", "所有职级"), LIVE.replace("实时", "每天"),
    TOTAL.replace("不计入", "也要计入"), SCOPE.replace("两个", "三个"),
])
def test_missing_conditions_and_reversed_directions_cannot_get_the_original_examples(raw):
    assert not any("可用编制" in e.data or "变动" in e.data or "编制配置" in e.data
                   or "状态人数" in e.data or "可用编制对照" in e.data for e in structured_plan(raw, raw).items)


def test_reverse_direction_has_its_own_examples_and_cannot_verify_the_original_rule():
    reversed_rule = SPECIAL.replace("小于等于", "大于")
    rows = items(reversed_rule)
    assert [r.data["可用编制"] for r in rows if r.outcome] == [1, 1]
    assert {r.data["可用编制"] for r in rows if r.exploratory} == {-1, 0}
    assert any("台账" in r.outcome for r in rows) and any("需" in r.outcome and "特批" in r.outcome for r in rows)
    assert not assess_expectation(SPECIAL, SPECIAL, reversed_rule)["eligible"]


@pytest.mark.parametrize("other", [SPECIAL.replace("小于等于", "小于"), SPECIAL.replace(" 0 ", " 2 "),
                                   SPECIAL.replace("部门负责人", "部门主管")])
def test_same_process_different_role_or_boundary_is_stopped(other):
    r = review_source(SPECIAL + "。" + other)
    assert r.conflicts and not r.eligible and len(r.pending) == 2
    assert not assess_expectation(SPECIAL, SPECIAL, other)["eligible"]


def test_conflicting_counts_and_distinct_actions():
    r = review_source(STATES.replace("待离职", "待入职").replace("待入职的员工不计入", "待离职的员工不计入") + "。" + TOTAL)
    assert r.conflicts and not r.eligible
    raw = SPECIAL + "。" + SPECIAL.replace("入职流程", "招聘流程").replace(" 0 ", " 3 ")
    assert not review_source(raw).conflicts and len(review_source(raw).eligible) == 2


def test_same_status_cannot_be_both_counted_and_excluded():
    raw = STATES.replace("待入职", "试用")
    assert not review_source(raw).eligible and review_source(raw).pending == [raw]


def test_explicit_waiver_is_never_a_mandatory_approval_or_an_automatic_acceptance(api):
    raw = SPECIAL.replace("需部门", "无需部门")
    checks = items(raw)
    active = [r for r in checks if r.data["可用编制"] <= 0]
    assert {r.data["可用编制"] for r in active} == {-1, 0}
    assert all("不要求部门负责人特批" in r.outcome and "台账" in r.question for r in active)
    assert all("自动通过" not in r.outcome and "需部门负责人" not in r.outcome for r in checks)
    assert all(r.exploratory for r in checks if r.data["可用编制"] > 0)
    assert_delivered(api, (raw,))


def test_equivalent_whole_person_thresholds_have_no_conflict():
    equivalent = SPECIAL.replace("小于等于 0", "低于 1")
    r = review_source(SPECIAL + "。" + equivalent)
    assert not r.conflicts and r.eligible == [SPECIAL, equivalent]


@pytest.mark.parametrize("reverse", [
    "可用编制小于等于 0 时，入职流程不可提交",
    "可用编制低于 1 时，入职流程禁止提交",
    "可用编制不超过 0 时，入职流程可提交但无需部门负责人特批",
    SPECIAL.replace("需部门负责人", "无需部门负责人"),
])
def test_supervisor_exception_cannot_override_an_opposing_policy(reverse):
    r = review_source(reverse + "。" + SPECIAL + "。" + CHECK)
    assert r.conflicts and r.eligible == [CHECK]
    assert not assess_expectation(SPECIAL, SPECIAL, reverse)["eligible"]


def test_prohibition_does_not_assert_mandatory_override_and_only_blocks_named_process():
    keep = "可用编制小于等于 0 时，招聘流程不可提交"
    r = review_source(keep + "。" + SPECIAL)
    assert not r.conflicts and r.eligible == [keep, SPECIAL]
    assert all("特批" not in c.outcome and "入职" not in c.outcome for c in items(keep))
