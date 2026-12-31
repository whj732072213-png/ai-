"""从两种操作的关系、版本适用区间与数据归属构造独立对照。"""
from datetime import date
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_event_boundaries import REGULAR
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

DUAL = "权限变更需双人复核，变更前后权限快照留存"
PAIR = "晋升变更职级，调薪变更薪资方案的某几个薪级项，两者可同时发起也可分别发起"
LOG = "员工全生命周期六类异动均可完整走通，每类异动均生成不可删除的异动记录"
VERSION = "组织架构采用时间切片存储：每一次变更生成一个版本，版本包含生效日期与失效日期"
LOOKUP = "查询某一天的组织结构时，取该日期落在生效区间内的版本"
UNIQUE = "同一组织单元在同一时间点只允许存在一个有效版本，重叠时保存操作必须被拒绝"
CITY = "各险种比例按城市配置，同一员工在当月发生跨城市调动时，按社保缴纳地对应的比例计算，不做分段计算"


@pytest.mark.parametrize("raw", [DUAL, PAIR, LOG, VERSION, LOOKUP, UNIQUE, CITY])
def test_original_to_approval_no_losses(api, raw):
    c, sessions = api
    planned = matrix(raw)
    assert supported_quotes(raw + "。") == [raw]
    rid, pids, cids = prepare(api, raw + "。")
    assert len(pids) == 1 and len(cids) == len(planned)
    with sessions() as db:
        assert all(r.expected_result == raw and r.status == "needs_review" for r in db.query(TestCase))
    approve_all(c, pids, cids)
    report = progress(c, rid, collect=True)
    assert len(report["bundle"]["items"]) == len(cids)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] and not checks["unmatched_cases"]


@pytest.mark.parametrize("subject", ["权限", "配额", "额度"])
def test_two_distinct_people_and_pre_post_snapshots(subject):
    rows = matrix(DUAL.replace("权限", subject))
    pairs = {tuple(item.data["复核人"]):item for item in rows if "复核人" in item.data}
    assert len(pairs) >= 2
    assert any(len(set(pair)) == 1 and "不能" in row.outcome for pair, row in pairs.items())
    assert any(len(set(pair)) == 2 and "两" in row.outcome for pair, row in pairs.items())
    assert any(subject in item.outcome and all(s in item.outcome for s in ("变更前", "变更后", "快照")) for item in rows)


def test_synchronized_and_separate_actions_are_not_collapsed():
    for raw, first, second in [(PAIR, "晋升", "调薪"), ("调岗变更岗位，调级变更职级，两者可同时发起也可分别发起", "调岗", "调级")]:
        rows = matrix(raw)
        assert {tuple(item.data["发起动作"]) for item in rows} == {(first,), (second,), (first,second)}
        assert all("发起" in item.outcome and "必须审批通过" not in item.outcome for item in rows)
        if first != "晋升":
            assert "薪资" not in str(rows)


def test_missing_list_is_requested_never_invented():
    for number, count in [("六", 6), ("四", 4), ("3", 3)]:
        rows = matrix(LOG.replace("六类", number + "类"))
        assert all(item.data["类别数"] == count for item in rows)
        assert any("清单" in row.question for row in rows)
        assert not any(name in str(rows) for name in ("晋升", "调岗", "入职", "离职"))
        assert any("不可删除" in row.outcome for row in rows)


def test_version_at_a_day_uses_interior_points_and_does_not_assume_inclusive_endpoints():
    rows = matrix(LOOKUP)
    tested=set()
    for r in rows:
        if r.exploratory:
            assert "是否" in r.question and "边界" in r.question
            continue
        for ident in ("甲","乙"):
            when = date.fromisoformat(r.data["查询日"])
            low,high = [date.fromisoformat(s) for s in r.data["版本" + ident]]
            if low < when < high:
                assert ident == r.data["命中"]
                tested.add(ident)
                break
        else:
            pytest.fail("边界日的口径尚未明确，不应作为当然命中")
    assert tested == {"甲","乙"} and any(r.exploratory for r in rows)


def test_same_owner_one_overlap_and_controls():
    values = matrix(UNIQUE)
    assert any("重叠" in r.title and "拒绝" in r.outcome for r in values)
    assert any("相邻" in r.title and r.exploratory for r in values)
    assert any("不相交" in r.title for r in values)


def test_rate_to_apply_follows_the_declared_key_only():
    for name in ("社保缴纳地", "业务登记地"):
        rows = matrix(CITY.replace("社保缴纳地", name))
        assert {r.data[name] for r in rows} >= {"城市甲", "城市乙"}
        for row in rows:
            assert name in row.outcome and "不" in row.outcome and "分段" in row.outcome
            amount = Decimal(row.data["演练基数"]) * Decimal(row.data["配置"][row.data[name]])
            assert amount == Decimal(row.data["演练结果"])
        if name != "社保缴纳地":
            assert "社保缴纳地" not in str(rows)


def test_controlled_clock_procedure_actually_crosses_the_trigger():
    row = matrix(REGULAR)[0]
    assert "未完成" in str(row.steps)
    assert "时钟" in str(row.steps) and "到期" in str(row.steps)
    assert "正式" in row.outcome and "审批" in row.outcome


@pytest.mark.parametrize("bad", [
    DUAL.replace("需", "无需"), DUAL.replace("双人", "单人"),
    PAIR.replace("可同时发起", "不可同时发起"), LOG.replace("不可删除", "可删除"),
    LOOKUP.replace("区间内", "区间外"), CITY.replace("不做分段", "需要分段"),
    UNIQUE.replace("被拒绝", "允许保存"), "历史上" + PAIR, "旧版" + VERSION,
])
def test_reversed_or_obsolete_branches_cannot_be_reused(bad):
    assert not structured_plan(bad).items
