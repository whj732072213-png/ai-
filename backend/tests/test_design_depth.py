"""124. 同一句的多个判断分别取证，计数须受人工复核和交付范围约束。"""
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import designs
from app.models import Execution, TestCase, TestCaseVersion
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_guidance import TICKET_TEXT, approve, prepare, progress
from tests.test_preparation import api
from tests.test_preparation_generation import cases as regenerate

ORDER = "用户下单后，系统生成订单，C端付全款、B端先付定金"
CHANGE = "订单可进行改签（补差价不退款）"
RETURN = "退款（区分定金与尾款，定金超时未完成下单扣除阶梯违约金，尾款不支持经销商主动退款）"
CONVERT = "特殊情况（航次被征用）需批量转换订单，取消旧订单、生成新订单"
SEND = "订单需同步游客实名制信息至外部系统，确保登船顺利"
SYNC = "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次"
PARAGRAPH = "；".join([ORDER, CHANGE + "、" + RETURN, CONVERT, SEND])
CRUISE = PARAGRAPH + "。\n" + TICKET_TEXT + "\n" + SYNC + "。"


def check_rows(quote):
    return designs(quote, quote, source=quote)


def approve_all(c, points, cases):
    for pid in points:
        approve(c, "testpoints", pid)
    for cid in cases:
        approve(c, "testcases", cid)


def test_many_decisions_one_citation_no_truncation_and_no_duplicate_labels(api):
    c, sessions = api
    rid, points, cases = prepare(api, CRUISE)
    assert len(points) == 3
    with sessions() as db:
        rows = db.query(TestCase).order_by(TestCase.id).all()
        assert len({row.name for row in rows}) == len(rows) == len(cases)
        assert all(row.expected_result == row.evidence[0]["quote"] in CRUISE for row in rows)
        assert all(row.status == "needs_review" and len(row.steps) >= 3 for row in rows)
        cited = [r for r in rows if r.expected_result == PARAGRAPH]
        assert len(cited) >= 10 and len({row.test_point_id for row in cited}) == 1
        material = "\n".join(str(row.steps) for row in cited)
        for word in ("生成订单", "C端", "B端", "全款", "先付定金", "补差", "退款流水", "阶梯", "经销商",
                     "主动", "征用", "取消", "新订单", "批次", "实名"):
            assert word in material
        assert not db.query(Execution).count()
    before = progress(c, rid)["source_coverage"]
    assert before["checks"]["covered"] == 0 and before["checks"]["planned"] >= 12
    assert before["checks"]["exploratory"] >= 3
    assert all(item["basis"] in CRUISE and item["line"] in (1, 3, 4) for item in before["checks"]["rows"])
    assert not any(row["basis"] in CRUISE.splitlines()[1] for row in before["checks"]["rows"])
    first = [next(r.id for r in rows if r.test_point_id == pid) for pid in points]
    approve_all(c, points, first)
    some = progress(c, rid)["source_coverage"]
    assert some["eligible"] == some["covered"] == 3
    assert some["checks"]["covered"] == 3 < some["checks"]["planned"]
    approve_all(c, [], [i for i in cases if i not in first])
    state = progress(c, rid, collect=True)
    checks = state["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] and checks["unmapped"] == 0
    assert checks["exploratory_reviewed"] == checks["exploratory"]
    assert all(item["question"] for item in checks["rows"] if item["exploratory"])
    assert {i["case_id"] for i in checks["rows"]} == set(cases)
    assert len({r["label"] for r in state["bundle"]["items"]}) == len(rows)
    assert len({r["expected"] for r in state["bundle"]["items"]}) == len(rows)
    assert not regenerate(c, points)["inserted"]
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == len(rows)
        assert all(t.locked and t.status == "approved" for t in db.query(TestCase))


@pytest.mark.parametrize("left,right", [("付全款", "先付定金"), ("先付定金", "付全款")])
def test_payment_profiles_can_change_sides(left, right):
    for text in [f"C端{left}、B端{right}", f"B端{right}，C端{left}", f"C端下单时{left}，B端{right}"]:
        rows = check_rows(text)
        assert len(rows) == 2
        for actor, due in [("C端", left), ("B端", right)]:
            row = next(item for item in rows if item["test_data"].get("下单身份") == actor)
            assert due in "".join(row["steps"])
            assert row["test_data"]["订单金额"] == "100.00"


@pytest.mark.parametrize("text", ["C端付全款", "B端付全款"])
def test_complete_short_payment_instruction_is_supported(api, text):
    assert supported_quotes(text + "。") == [text]
    _, pts, ids = prepare(api, text)
    assert len(pts) == len(ids) == 1


def test_reschedule_examples_balance_to_the_cent():
    rows = check_rows(CHANGE)
    assert len(rows) == 3
    assert {r["test_data"]["新价"] for r in rows} == {"99.99", "100.00", "100.01"}
    for row in rows:
        data = row["test_data"]
        diff = Decimal(data["新价"]) - Decimal(data["原价"])
        assert row["scenario_type"] == "boundary"
        assert Decimal(data["应补"]) == max(0, diff)
        assert "流水" in "".join(row["steps"]) and "改签" in "".join(row["steps"])
        if diff < 0:
            assert "退款" in row["steps"][-1]
    assert not any("自动原路" in str(row) for row in rows)


def test_variable_schedule_keeps_the_actual_interval_and_no_invented_start():
    for interval, minutes in [("每小时", 60), ("每2小时", 120), ("每15分钟", 15)]:
        raw = SYNC.replace("每小时", interval)
        rows = check_rows(raw)
        assert len(rows) >= 3
        timed = next(r for r in rows if "间隔分钟" in r["test_data"])
        assert timed["test_data"]["间隔分钟"] == minutes
        assert "时区" in str(timed) and "起算" in str(timed)
        assert "覆盖" in str(rows) and "旧" in str(rows)
        assert all(row["expected_result"] == raw for row in rows)


@pytest.mark.parametrize("raw", [
    "订单不支持改签（补差价不退款）", "禁止批量转换订单，取消旧订单、生成新订单",
    "只改文案“用户下单后，系统生成订单，C端付全款、B端先付定金”",
    "页面展示「C端付全款、B端先付定金」", "期票兑换后不自动核销", "改签不收差价且不退款",
    "定金不扣除阶梯违约金", "订单需展示游客实名制信息同步结果", "开航当天手动同步游客信息，后续不自动同步",
    "若角色满足条件，C端付全款、B端先付定金", "B端先付定金、B端付全款",
])
def test_no_execution_recipe_from_forbidden_display_only_or_incomplete_text(raw):
    from app.casegen.preparation_cases import structured_plan
    assert not structured_plan(raw).items


def test_only_selected_and_still_matching_actions_count(api, tmp_path, monkeypatch):
    from app.casegen import exporter
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "exports")
    c, sessions = api
    rid, points, cases = prepare(api, CHANGE + "。")
    assert len(cases) == 3
    approve_all(c, points, cases)
    assert progress(c, rid)["source_coverage"]["checks"]["covered"] == 3
    preview = c.post("/api/testcases/export-excel?dry_run=true", json={"project_id": 11, "case_ids": cases[:1]})
    assert preview.status_code == 200
    coverage = preview.json()["source_coverage"]
    assert coverage["covered"] == 1
    checks = preview.json()["design_checks"]
    assert checks["covered"] == 1 and checks["planned"] == 3
    assert "rows" not in checks and "原价" not in str(preview.json())
    all_items = c.post("/api/testcases/export-excel?dry_run=true", json={"project_id": 11, "case_ids": cases}).json()
    assert all_items["source_coverage"] == coverage and all_items["design_checks"]["covered"] == 3
    assert preview.json()["preview_token"] != all_items["preview_token"]
    with sessions() as db:
        first, second, third = [db.get(TestCase, cid) for cid in cases]
        first.stale = True
        # 原文、标题和预期原封不动，执行输入却换成了同一份。
        second.steps, second.test_data = third.steps, third.test_data
        db.commit()
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert checks["covered"] == 1 and checks["uncovered"] == 2


def test_no_confidence_by_default_for_a_generic_outline(api):
    c, _ = api
    rid, points, cases = prepare(api, "库管员必须复核特殊物料清单。")
    assert points and cases
    approve_all(c, points, cases)
    report = progress(c, rid)["source_coverage"]
    assert report["covered"] == 1
    assert report["checks"]["unmapped"] == 1
    assert report["checks"]["covered"] == report["checks"]["planned"] == 0


@pytest.mark.parametrize("raw", [
    "C端付全款。C端先付定金。", "B端先支付定金；B端支付全款。", "C端下单时付全款、C端先付定金。",
    "用户下单后，系统生成订单，C端付全款、B端先付定金。B端下单时付全款。",
    "企业用户支付全款，企业用户先付定金。",
])
def test_incompatible_first_payments_with_same_scope_are_questions(raw):
    from app.requirement.preparation_rules import review_source
    other = "订单取消后不得发货"
    report = review_source(raw + other + "。")
    assert report.eligible == [other] and report.pending and report.conflicts


@pytest.mark.parametrize("raw", [
    "C端付全款。B端先付定金。", "旧版C端付全款。C端先付定金。",
    "预售时C端先付定金。现货时C端付全款。", "企业用户支付全款，个人用户先付定金。",
])
def test_complementary_or_different_payment_contexts_do_not_collide(raw):
    from app.requirement.preparation_rules import review_source
    assert not review_source(raw).conflicts


@pytest.mark.parametrize("separator", ["；", ";"])
def test_single_specialized_recipe_cannot_swallow_an_independent_clause(separator):
    from app.casegen.preparation_cases import structured_plan
    for first, second in [("C端付全款", "尾款不支持经销商主动退款"), ("尾款不支持经销商主动退款", "C端付全款")]:
        plan = structured_plan(first + separator + second)
        assert not plan.unmapped and len(plan.items) == 2
        assert {row.basis for row in plan.items} == {first, second}
    plan = structured_plan("C端付全款" + separator + "订单取消后不得发货")
    assert len(plan.items) == 1 and plan.unmapped == ["订单取消后不得发货"]


@pytest.mark.parametrize("raw", [
    "若身份审核通过才能改签；尾款不支持经销商主动退款", "仅限会员且尾款不支持经销商主动退款",
    "请展示「示例；C端付全款；B端先付定金；演练」", "示例（支付；C端付全款；B端先付定金；演练）",
    "不支持以下交易：订单可进行改签（补差价不退款）；B端先付定金",
])
def test_role_conditions_and_semicolons_in_quotes_are_not_operations(raw):
    from app.casegen.preparation_cases import structured_plan
    assert not structured_plan(raw).items


@pytest.mark.parametrize("interval, minutes", [("每小时",60), ("每2小时",120), ("每17分钟",17)])
def test_each_finalized_delivery_is_checked_before_catchup_can_hide_the_first(interval,minutes):
    quote=SYNC.replace("每小时",interval)
    check=next(r for r in check_rows(quote) if "间隔分钟" in r["test_data"])
    data=check["test_data"]
    assert data["间隔分钟"]==minutes and data["连续观察周期"]==2
    assert data["游客甲"]==["版本1","版本2","版本2"] and data["游客乙"]==["版本1"]*3
    actions, verdict="\n".join(check["steps"]).split("本项判定　")
    assert actions.index("手动同步")<actions.index("更新")<actions.index("推进")
    assert "任务" in actions and "接收" in actions and "执行次数" in actions and "首轮" in actions
    assert "版本2" in verdict and "游客乙" in verdict and "补" in verdict
    assert "处理中" in str(check) and "超时" not in verdict.split("待确认")[0]
    assert check["expected_result"]==quote
