"""126. 同一房型多池求和。原文决定能断言什么，隔离输入只用于复算。"""
import pytest

from app.casegen.scenario import JUDGEMENT, QUESTION
from app.models import TestCase, TestCaseVersion
from app.requirement.preparation import preview_text
from tests.test_cruise_preparation import CAPACITY, CHANGE
from tests.test_design_guidance import approve, prepare, progress
from tests.test_preparation import api, preview


LIMIT = "同一房型下各库存池的配额合计超过物理容量时，系统提示超配并阻止保存"
BLOCK = "若同一个房型所有库存池的间数总和大于该房型的物理房量，则不允许保存"


def pool_rows(panel):
    return [row for row in panel["rows"] if "甲池" in row["data"] and "乙池" in row["data"]]


@pytest.mark.parametrize("raw,warn,retry", [
    (CAPACITY, True, True),
    (LIMIT, True, False),
    (BLOCK, False, False),
    ("同一房型各库存池间数之和超过物理房量，提示超配无法保存，调减配额后重新保存", True, True),
    ("同一房型下各库存池的配额合计 > 物理容量时，系统提示“超配”并拒绝保存", True, False),
    ("同一房型分配到各库存池的间数之和超过物理房量时，无法保存并提示超配。调低其他房型价格后重新保存", True, False),
])
def test_room_pool_boundary_is_recomputable_and_only_follows_the_given_limit(raw, warn, retry):
    d = preview_text(raw, False, with_actions=True)
    panel = d["action_preview"]
    samples = pool_rows(panel)
    assert len(samples) == 3
    assert {row["data"]["合计"] for row in samples} == {9, 10, 11}
    assert len({r["data"]["甲池"] for r in samples}) == 1
    core = {s["label"]:s["expected"] for s in d["sheet"]["scenarios"]}
    for row in samples:
        data, outcome = row["data"], row["outcome"]
        total = data["合计"]
        assert 0 < data["甲池"] < 10 and 0 < data["乙池"] < 10
        assert data["乙池原值"] != data["乙池"]  # 必须真正改值，避免无变化时未触发保存校验。
        assert total == data["甲池"] + data["乙池"] and data["物理房量"] == 10
        assert not row["exploratory"] and not row["question"] and outcome
        assert str(total) in outcome and row["basis"] == raw.split("。")[0]
        steps = "".join(row["steps"])
        assert all(term in steps for term in ("重开", "其他房型", "航次", "原值", "乙池"))
        assert outcome in core[row["title"]] and "甲池" in core[row["title"]]
        assert f"{data['甲池']} + {data['乙池']} = {total}" in steps
        if total == 11:
            assert "保存" in outcome and any(w in outcome for w in ("不能", "不得", "阻止", "拒绝", "无法"))
            assert ("超配" in outcome and "提示" in outcome) == warn
            assert ("调低" in steps) == retry
            if retry:
                assert steps.index("超配") < steps.index("调低") < steps.rindex("保存") < steps.rindex("重开")
                assert "10 间" in steps.split("调低")[-1]
        else:
            assert "未超过" in outcome and "保存成功" not in outcome
            assert "调低" not in steps
    [race] = [r for r in panel["rows"] if "并发" in r["title"] and "甲池初值" in r["data"]]
    assert race["exploratory"] and race["question"] and not race["outcome"]
    assert sum(q["question"] == race["question"] for q in d["sheet"]["questions"]) == 1


@pytest.mark.parametrize("raw", [
    LIMIT.replace("超过", "未超过"), LIMIT.replace("超过", "达到或超过"),
    LIMIT.replace("超过", "超过或等于"), LIMIT.replace("超过", "低于"),
    LIMIT.replace("超过", "≥"), LIMIT.replace("超过", "不大于"),
    LIMIT.replace("同一房型", "不同房型"), LIMIT.replace("各库存池", "单个库存池"),
    LIMIT.replace("物理容量", "物理容量的一半"), LIMIT.replace("物理容量", "物理容量的 80%"),
    LIMIT.replace("配额合计", "配额名称"), LIMIT + "，但套房除外",
    "同一房型的库存池配额合计在保存时显示，未填写经办人时提示超配无法保存",
    "仅修改文案「" + LIMIT + "」", "【背景】\n" + CAPACITY,
    "物理房量为 8 间。"+CAPACITY, "是否" + LIMIT + "？",
    "调低同一房型的各库存池配额后再次保存",
    CAPACITY.replace("调减各池配额", "禁止调减各池配额"),
    CAPACITY.replace("超过了", "未超过"),
])
def test_other_limits_exceptions_and_another_blocker_do_not_create_room_boundaries(raw):
    panel = preview_text(raw, False, with_actions=True)["action_preview"]
    assert not pool_rows(panel)
    assert not any("甲池初值" in row["data"] for row in panel["rows"])


@pytest.mark.parametrize("action", [
    "只提示超配，仍允许保存，可调低配额后重新保存",
    "提示超配并允许保存，可调低配额后重新保存",
    "仅提示超配，不阻止保存，调低配额后可重新保存",
    "只提示超配，不支持调减后重新保存",
])
def test_overallocation_warning_which_allows_saving_is_not_a_rejection(action):
    raw = LIMIT.replace("提示超配并阻止保存", action)
    d = preview_text(raw, False, with_actions=True)
    assert not pool_rows(d["action_preview"])
    assert "超配被拒" not in str(d["sheet"]["scenarios"])


def test_r6_from_source_to_approved_checks_keeps_the_joint_and_race_open(api):
    c, sessions = api
    raw = CAPACITY + "\n" + CHANGE
    sheet = preview(c, raw, project_id=11)
    panel = sheet["action_preview"]
    assert panel["planned"] == 3 and panel["exploratory"] == 2
    assert [gap["quote"] for gap in panel["gaps"]] == [CHANGE.rstrip("。")]
    rid, points, ids = prepare(api, raw)
    with sessions() as db:
        records = db.query(TestCase).filter_by(requirement_id=rid).order_by(TestCase.id).all()
        assert len(records) == len(ids) == db.query(TestCaseVersion).count()
        assert all(r.status == "needs_review" and not r.locked and r.version == 1 for r in records)
        current = {r.name:r for r in records if r.expected_result == CAPACITY}
        assert len(current) == 5
        confirmed, pending = [], []
        for row in panel["rows"]:
            obj = current[row["title"]]
            assert obj.evidence[0]["quote"] == row["basis"] == CAPACITY
            assert obj.test_data == row["data"]
            if row["exploratory"]:
                assert obj.reasoning_type == "unknown" and QUESTION + row["question"] in obj.steps
                pending.append(obj.id)
            else:
                assert obj.reasoning_type != "unknown" and JUDGEMENT + row["outcome"] in obj.steps
                confirmed.append(obj.id)
    assert progress(c, rid)["source_coverage"]["checks"]["covered"] == 0
    for ident in points:
        approve(c, "testpoints", ident)
    for ident in pending:
        approve(c, "testcases", ident)
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert checks["covered"] == 0 and checks["exploratory_reviewed"] == 2
    for ident in set(ids) - set(pending):
        approve(c, "testcases", ident)
    result = progress(c, rid, collect=True)
    checks = result["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == 3
    assert {r["case_id"] for r in checks["rows"]} == set(pending + confirmed)
    assert all(row["line"] == 1 and row["basis"] == CAPACITY for row in checks["rows"])
    assert {v["case_id"] for v in checks["unmatched"]} == set(ids) - set(pending + confirmed)
    assert all(v["line"] == 2 for v in checks["unmatched"])
    items = {it["label"]:it["expected"] for it in result["bundle"]["items"]}
    for row in panel["rows"]:
        expected = items[row["title"]]
        assert CAPACITY in expected and (row["outcome"] or row["question"]) in expected
        assert all(step in expected for step in row["steps"])
