"""116. Test a single design all the way from pasted text to reusable checks."""
import pytest

from app.models import BusinessRule, Execution, ReviewRecord, ReviewWorksheet, TestCase, TestPoint
from tests.test_design_reuse import WORK, design, find
from tests.test_preparation import RISK, TICKET, api, preview
from tests.test_preparation_generation import cases, create, generate

MUST = "退款金额大于100元时必须经过主管审批"
EXEMPT = "退款金额大于100元时无需主管审批"
TWO_RULES = MUST + "。" + EXEMPT + "。"
TICKET_TEXT = RISK + "。\n" + TICKET + "。"


def approve(c, kind, ident):
    result = c.post(f"/api/{kind}/{ident}/manual-review",
                    json={"action": "approve", "reason": "隔离测试", "reviewer": "测试人员"})
    assert result.status_code == 200, result.text


def prepare(api, text):
    c, sessions = api
    rid = create(c, text)
    generate(c, rid)
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint).filter_by(requirement_id=rid)]
    if ids:
        cases(c, ids)
    with sessions() as db:
        return rid, ids, [case.id for case in db.query(TestCase).filter_by(requirement_id=rid)]


@pytest.mark.parametrize("text", [
    TWO_RULES, EXEMPT + "。" + MUST,
    "退款超过 100 元，必须主管审批。退款超过100元无需主管审批。",
    "同一笔申请必须部门复核。 同一笔申请不需要部门复核。",
    "仅允许仓库管理员撤销出库单。仓库管理员不得撤销出库单。",
    "仅店长可导出订单。店长不允许导出订单。",
])
def test_opposite_conclusions_are_questions_not_both_targets(api, text):
    c, sessions = api
    draft = preview(c, text)
    assert not draft["analysis"]["rules"]
    assert "冲突" in str(draft["sheet"]["questions"])
    _, points, items = prepare(api, text)
    assert not points and not items
    with sessions() as db:
        assert db.query(BusinessRule).count() == 0


@pytest.mark.parametrize("text", [
    MUST + "。退款金额小于等于100元时无需主管审批。",
    "仅允许仓库管理员撤销出库单。仓库管理员不得撤销入库单。",
    "仅允许仓库管理员撤销出库单。普通员工不得撤销出库单。",
    "提交后必须经理审批。提交前无需经理审批。",
    "退款必须经过主管审批。退款无需经过财务审批。",
    "过去退款必须主管审批。新规则：退款无需主管审批。",
])
def test_distinct_scopes_do_not_collide(api, text):
    draft = preview(api[0], text)
    assert draft["analysis"]["rules"]
    assert "冲突" not in str(draft["sheet"]["questions"])


@pytest.mark.parametrize("base,exception", [
    ("订单取消后15分钟内自动释放库存", "但人工冻结的订单除外"),
    ("同一员工同一天只能提交一次加班申请", "已撤回的申请不计入次数"),
    ("同一房型在所有库存池中投放的间数之和不得超过该房型的物理房量", "VIP专用房型不受此限制"),
])
@pytest.mark.parametrize("stop", ["，", "。", "。\n"])
def test_attached_exception_survives_generation_and_reuse(api, base, exception, stop):
    c, sessions = api
    original = base + stop + exception
    assert preview(c, original + "。")["analysis"]["rules"] == [original]
    _, points, ids = prepare(api, original + "。")
    assert len(points) == 1 and ids
    with sessions() as db:
        assert db.query(BusinessRule).one().description == original
        assert {case.expected_result for case in db.query(TestCase)} == {original}
    approve(c, "testpoints", points[0])
    approve(c, "testcases", ids[0])
    assert original in find(c, "case")[0]["items"][0]["expected"]


def test_conflict_only_blocks_affected_statements(api):
    other = "订单完成后自动通知用户"
    doc = preview(api[0], TWO_RULES + other + "。")
    assert doc["analysis"]["rules"] == [other]
    assert set(doc["analysis"]["unclear"]) == {MUST, EXEMPT}


def test_worksheet_keeps_observations_separate_from_quoted_rule(api):
    c, sessions = api
    _, points, ids = prepare(api, TICKET_TEXT)
    assert len(points) == 1 and len(ids) == 4
    for cid in ids:
        approve(c, "testcases", cid)
    assert not find(c, "case")
    approve(c, "testpoints", points[0])
    items = [g["items"][0] for g in find(c, "case")]
    assert len(set(i["expected"] for i in items)) == 4
    assert all(TICKET in i["expected"] for i in items)
    assert "去重口径待确认" in next(i["expected"] for i in items if "重放" in i["label"])
    assert "独立测试账本" in next(i["expected"] for i in items if "退款申请" in i["label"])
    saved = c.post(WORK, json=design(items=items))
    assert saved.status_code == 200, saved.text
    assert [i["expected"] for i in saved.json()["items"]] == [i["expected"] for i in items]
    assert all(not i["origin"]["edited"] for i in saved.json()["items"])
    with sessions() as db:
        assert all(row.expected_result == TICKET for row in db.query(TestCase))
        assert db.query(ReviewWorksheet).one().events == []
        assert db.query(Execution).count() == 0


def progress(c, rid, expected=200, **params):
    r = c.get(f"/api/reports/requirements/{rid}/design-progress",
              params={"project_id": 11, **params})
    assert r.status_code == expected, r.text
    return r.json()


def test_single_requirement_progress_matches_real_review_and_worksheet(api):
    c, sessions = api
    rid = create(c, TICKET_TEXT, approve=False)
    assert progress(c, rid)["step"] == "review_requirement"
    approve(c, "requirements", rid)
    assert progress(c, rid)["step"] == "make_points"
    generate(c, rid)
    state = progress(c, rid)
    assert state["step"] == "review_point"
    pid = state["target_id"]
    cases(c, [pid])
    with sessions() as db:
        cid = db.query(TestCase).order_by(TestCase.id.desc()).first().id
    approve(c, "testcases", cid)
    state = progress(c, rid, case_id=cid)
    assert state["step"] == "review_point" and state["target_id"] == pid
    assert state["cases"] == {"total": 4, "approved": 1} and not state.get("item")
    approve(c, "testpoints", pid)
    with sessions() as db:
        reviews = db.query(ReviewRecord).count()
    state = progress(c, rid, case_id=cid, point_id=pid)
    assert state["step"] == "ready" and state["target_id"] == cid
    assert state["item"] == find(c, "case")[0]["items"][0]
    assert state["points"] == {"total": 1, "approved": 1}
    next_case = progress(c, rid)
    assert next_case["step"] == "review_case" and next_case["target_id"] != cid
    assert "item" not in next_case
    with sessions() as db:
        assert db.query(ReviewRecord).count() == reviews
        assert db.query(ReviewWorksheet).count() == db.query(Execution).count() == 0
        db.get(TestPoint, pid).stale = True
        db.commit()
    blocked = progress(c, rid, case_id=cid)
    assert blocked["step"] == "fix_point" and not blocked.get("item")
    assert c.post(WORK, json=design(items=[state["item"]])).status_code == 409


def test_guide_before_generation_and_after_rejection(api):
    c, _ = api
    rid = create(c, TWO_RULES, approve=False)
    assert progress(c, rid)["step"] == "clarify"
    approve(c, "requirements", rid)
    assert progress(c, rid)["step"] == "clarify"
    rid = create(c, "申请通过后系统自动发送确认通知。")
    generate(c, rid)
    pid = progress(c, rid)["target_id"]
    approve(c, "testpoints", pid)
    assert progress(c, rid, point_id=pid)["step"] == "make_cases"
    cases(c, [pid])
    state = progress(c, rid)
    assert state["step"] == "review_case"
    cid = state["target_id"]
    result = c.post(f"/api/testcases/{cid}/manual-review",
                    json={"action": "reject", "reason": "需要修改预期", "reviewer": "测试人员"})
    assert result.status_code == 200
    assert progress(c, rid, case_id=cid)["step"] == "fix_case"


def test_progress_never_substitutes_objects_or_project(api):
    c, sessions = api
    rid, pts, cs = prepare(api, TICKET_TEXT)
    other, pts2, cs2 = prepare(api, "申请通过后系统自动发送确认通知。")
    for args in [{"project_id": 12}, {"point_id": pts2[0]}, {"case_id": cs2[0]},
                 {"case_id": cs[0], "point_id": pts2[0]}, {"case_id": 9129292}]:
        error = progress(c, rid, 404, **args)
        assert TICKET not in str(error)
    progress(c, rid, 422, project_id=0)
    progress(c, rid, 422, point_id=-1)
    with sessions() as db:
        db.get(TestCase, cs[0]).deleted_at = db.get(TestCase, cs[0]).created_at
        db.get(TestPoint, pts[0]).project_id = 12
        db.commit()
    progress(c, rid, 404, case_id=cs[0])
    progress(c, rid, 404, point_id=pts[0])
    assert progress(c, rid)["points"]["total"] == 0
    assert progress(c, other)["points"]["total"] == 1


@pytest.mark.parametrize("text", [
    "同一笔退款金额超过100元时，必须经主管审批。同一笔退款金额超过100元时，无需主管审批。",
    "退款超过１００元必须经过主管审批。退款超过 100 元无需主管审批。",
    "仅允许值班经理撤回申请。值班经理不能撤回申请。",
    "退款金额大于等于100元必须审批。退款金额小于等于100元无需审批。",
    "退款金额满100元需主管审批。退款金额100元及以下无需主管审批。",
    "退款金额达到100.00元必须审批。退款金额不超过100元不用审批。",
    "金额大于50元需经理复核。金额低于100元无需经理复核。",
    "金额满100元必须审批。金额100元及以下免审。",
    "同一人每天只允许提交一次申请。已撤回的申请不计入次数。已撤回的申请计入次数。",
])
def test_adversarial_scope_overlap(api, text):
    sheet = preview(api[0], text)
    assert sheet["analysis"]["rules"] == []
    assert "冲突" in str(sheet["sheet"]["questions"])
    assert not prepare(api, text)[2]


@pytest.mark.parametrize("text", [
    "退款金额超过100元必须审批。退款金额100元及以下免审。",
    "退款金额满100元必须审批。退款金额低于100元无需审批。",
    "交易金额大于等于100元必须审批。退款金额小于等于100元无需审批。",
    "金额大于100元且为首次申请时必须审批。金额小于等于100元且为再次申请时无需审批。",
    "金额大于等于100元必须财务审批。金额小于等于100元无需主管审批。",
    "金额大于等于100元必须审批。金额小于等于100美元无需审批。",
    "金额大于100元必须审批。金额小于80元无需审批。",
    "仅允许值班经理撤回申请。值班经理不能撤回订单。",
    "同一人每天只允许提交一次申请。已撤回的申请不计入次数。已拒绝的申请仍计入次数。",
])
def test_distinct_ranges_objects_and_conditions(api, text):
    sheet = preview(api[0], text)
    assert sheet["analysis"]["rules"]
    assert "冲突" not in str(sheet["sheet"]["questions"])


@pytest.mark.parametrize("text,needle", [
    ("订单取消后15分钟内自动释放库存。\n例外：人工冻结的订单除外。", "人工冻结"),
    ("本期需求\n- 每人每天最多领取2张优惠券。\n- 新用户不受此限制。", "新用户"),
    ("同一员工同一天只能提交一次加班申请。已撤回的申请仍计入次数。", "仍计入次数"),
    ("同一员工同一天只能提交一次加班申请。已撤回的申请不计入次数。", "不计入次数"),
])
def test_keep_numbered_exceptions_and_counting_policy(api, text, needle):
    from app.requirement.preparation_rules import supported_quotes
    from app.requirement.semantic_review import quote_preserves_scope
    quotes = supported_quotes(text)
    assert len(quotes)==1 and needle in quotes[0] and quotes[0] in text
    assert not quote_preserves_scope(text,quotes[0].split("。")[0])
    rid, points, items = prepare(api, text)
    assert len(points)==1 and items
    with api[1]() as db:
        assert all(needle in row.expected_result for row in db.query(TestCase))


@pytest.mark.parametrize("text", [
    "订单取消后15分钟内自动释放库存。但人工冻结的订单是否除外？",
    "本期：订单取消后15分钟内自动释放库存。\n待确认：人工冻结的订单除外。",
    "每天最多领取2张优惠券。但会员可能不受此限制。",
])
def test_tentative_exception_never_becomes_unconditional(api, text):
    from app.requirement.preparation_rules import supported_quotes
    assert not supported_quotes(text)
    assert not prepare(api, text)[2]


def test_unrelated_pending_question_does_not_absorb_the_active_rule(api):
    text = "订单取消后15分钟内自动释放库存。\n待确认：是否需要发送通知？"
    assert len(prepare(api, text)[1]) == 1


@pytest.mark.parametrize("ending,consequence", [
    ("已撤回的申请不占次数", "不再占用"),
    ("已撤回的申请不计入次数", "不再占用"),
    ("已撤回的申请仍计入次数", "仍占用"),
])
def test_daily_limit_exercises_resume_cancel_and_repeat(api, ending, consequence):
    text = "同一员工同一天只能提交一次加班申请。" + ending
    req, points, cases = prepare(api, text+"。")
    assert len(points)==1 and len(cases)==3
    with api[1]() as db:
        rows=db.query(TestCase).filter_by(requirement_id=req).all()
        assert {row.expected_result for row in rows}=={text}
        assert len({row.name for row in rows})==3
        by_name={row.name:str(row.steps) for row in rows}
        assert any("撤回" in name and consequence in steps for name,steps in by_name.items())
        assert any("第二次" in steps and "编号" in steps for steps in by_name.values())
        assert any("员工乙" in steps and "次日" in steps for steps in by_name.values())
        assert all(row.status!="approved" and not row.locked for row in rows)


def test_specific_examples_do_not_guess_counting_policy_or_a_different_scope():
    from app.casegen.preparation_cases import designs
    for quote in ["同一员工同一天只能提交一次加班申请", "同一员工每月只能提交一次申请",
                  "同一部门同一天只能提交一次申请。撤回后不计入次数"]:
        result=designs(quote,"次数")
        assert not any("不再占用" in str(item) or "仍占用" in str(item) for item in result)


def test_one_remaining_slot_uses_a_joint_start_and_an_independent_check(api):
    text="同一场次只剩1个名额时，两人同时提交最多1人成功。失败者不得扣款。取消成功后应释放名额。"
    req, _, ids=prepare(api,text)
    with api[1]() as db:
        rows=db.query(TestCase).filter_by(requirement_id=req).all()
        assert {row.expected_result for row in rows}==set(text[:-1].split("。"))
        assert any("同时" in str(row.steps) and "独立" in str(row.steps) for row in rows)
        assert any("模拟账本" in str(row.steps) and row.expected_result=="失败者不得扣款" for row in rows)
        assert any("名额" in str(row.steps) and "回查" in str(row.steps) and "取消" in row.expected_result for row in rows)
        assert all(row.status!="approved" for row in rows)


@pytest.mark.parametrize("text",[
    "财务专员只能查看本部门的账单，不得下载。财务专员可以下载本部门的账单。",
    "财务专员可导出本部门对账单。财务专员仅能查看本部门对账单，不允许导出。",
    "订单支付后10分钟内可撤销。订单支付5分钟后不可撤销。",
    "付款成功后2小时内可以退款。付款成功1小时后禁止退款。",
])
def test_ambiguous_approval_window_and_copied_object_are_sent_to_questions(api,text):
    c,_=api
    sheet=preview(c,text)
    assert not sheet["analysis"]["rules"]
    assert "冲突" in str(sheet["sheet"]["questions"])
    assert not prepare(api,text)[2]


@pytest.mark.parametrize("text",[
    "财务专员只能查看本部门的账单，不得下载。财务主管可以下载本部门的账单。",
    "财务专员只能查看本部门的账单，不得下载。财务专员可以下载本部门的发票。",
    "订单支付后5分钟内可撤销。订单支付10分钟后不可撤销。",
    "订单支付后10分钟内可撤销。订单发货5分钟后不可撤销。",
    "付款成功后2小时内可以退款。付款成功1小时后禁止修改地址。",
])
def test_do_not_conflate_actors_objects_verbs_or_separate_windows(api,text):
    sheet=preview(api[0],text)
    assert "冲突" not in str(sheet["sheet"]["questions"])
    assert sheet["analysis"]["rules"]
