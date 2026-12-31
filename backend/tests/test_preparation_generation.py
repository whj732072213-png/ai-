"""115. 从普通粘贴进入原生测试点和功能用例。未审核、历史保护、语义和执行边界同时生效。"""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.casegen import functional
from app.models import (
    BusinessRule, Document, DocumentVersion, Evidence, Execution, GenerationBatch, Project,
    Requirement, ReviewRecord, TestCase, TestCaseVersion, TestPoint,
)
from app.testpoint import requirement_rules as points
from tests.test_preparation import HR, api, preview, read, save
from tests.test_review_acceptance import AMOUNT, CABIN, DECIDE, FARE, LIMIT, SCOPE

MAXIMUM, OWNER = LIMIT.removesuffix("。").split("；")
REFUND = "尾款不支持经销商主动退款"
PRECISION = "价格填 0 表示不收取全陪票费用，最多支持 4 位小数"
APPROVAL = "仅状态为 「待审批」 的申请单才显示操作列 「审批」 按钮（已通过/已驳回单据仅可查看详情）。"


def create(c, text=LIMIT, *, approve=True, **kwargs):
    draft = preview(c, text, project_id=11, **kwargs)
    saved = save(c, draft)
    if approve:
        result = c.post(f"/api/requirements/{saved['id']}/manual-review",
                        json={"action": "approve", "reason": "隔离样本原文复核", "reviewer": "验收演练"})
        assert result.status_code == 200, result.text
    return saved["id"]


def generate(c, rid, dry_run=False):
    result = c.post(f"/api/requirements/{rid}/testpoints/generate", json={"wait": True, "dry_run": dry_run})
    assert result.status_code == 200, result.text
    return result.json()["stats"]


def cases(c, ids, dry_run=False):
    result = c.post("/api/testpoints/generate-cases", json={"wait": True, "dry_run": dry_run, "test_point_ids": ids})
    assert result.status_code == 200, result.text
    return result.json()["stats"]


@pytest.fixture(autouse=True)
def local(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("普通粘贴的本机设计不应上传原文")
    monkeypatch.setattr(points, "_llm_points", forbidden)
    monkeypatch.setattr(functional, "_llm_generate_for_point", forbidden)


@pytest.mark.parametrize("text", [
    LIMIT, LIMIT.replace("；", "。"), LIMIT.replace("；", "，"), LIMIT.replace("；", "\n"),
    MAXIMUM + "。", OWNER + "。", REFUND, PRECISION, APPROVAL,
])
def test_paste_native_chain_keeps_actual_source_and_cases(api, text):
    c, sessions = api
    rid = create(c, text, approve=False)
    assert c.post(f"/api/requirements/{rid}/testpoints/generate", json={"wait": True}).status_code == 400
    with sessions() as db:
        assert not db.query(TestPoint).count() and not db.query(TestCase).count()
        assert all(r.review_status == "draft" for r in db.query(BusinessRule))
    assert create(c, text) == rid
    before = generate(c, rid, dry_run=True)
    with sessions() as db:
        assert not db.query(TestPoint).count()
    stats = generate(c, rid)
    assert not stats["llm"]["called"] and stats["inserted"] == before["inserted"] > 0
    with sessions() as db:
        req = db.get(Requirement, rid)
        assert req.review_status == "approved" and req.locked and req.description == text
        targets = db.query(TestPoint).filter_by(requirement_id=rid).all()
        ids = [p.id for p in targets]
        assert len(targets) == db.query(BusinessRule).count() == stats["inserted"]
        for point in targets:
            assert point.expected_behavior in text and point.review_status == "draft"
            assert len(point.rule_refs) == len(point.evidence) == 1
            rule = db.get(BusinessRule, point.rule_refs[0]["rule_id"])
            assert rule.project_id == 11 and rule.description == point.expected_behavior
            ev = db.get(Evidence, point.evidence[0]["evidence_id"])
            assert ev.target_type == "business_rule" and ev.target_id == rule.id and ev.quote == rule.description
            assert ev.document_version_id == req.document_version_id and ev.project_id == req.project_id
            assert not points.semantic_approval_blocked(db, point)
            payload = dict(version=point.version, rule_id=rule.id, evidence_id=ev.id,
                           expected_behavior=ev.quote, reason="原文核对", dry_run=True)
            response = c.post(f"/api/testpoints/{point.id}/semantic-rebind", json=payload)
            assert response.status_code == 200, response.text
        assert all(s in "".join(p.expected_behavior for p in targets)
                   for s in ("间数之和", "默认保留在船方") if s in text)
    simulated = cases(c, ids, dry_run=True)
    with sessions() as db:
        assert db.query(TestCase).count() == db.query(GenerationBatch).count() == 0
    actual = cases(c, ids)
    assert actual["failed"] == actual["skipped_by_status"] == 0
    assert simulated["inserted"] == actual["inserted"] > 0
    with sessions() as db:
        rows = db.query(TestCase).filter_by(requirement_id=rid).all()
        assert len(rows) == db.query(TestCaseVersion).count() == actual["inserted"]
        for case in rows:
            assert case.case_type == "functional" and case.status == "needs_review" and case.version == 1
            assert case.project_id == 11 and case.test_point_id in ids and not case.locked
            assert len(case.rule_refs) == len(case.evidence) == 1
            assert case.evidence[0]["quote"] in text and case.expected_result == case.evidence[0]["quote"]
            assert case.preconditions and len(case.steps) >= 2 and case.test_data
            assert case.prompt_version == "preparation-v1" and not points.semantic_approval_blocked(db, case)
        content = "\n".join(row.name + str(row.steps) + str(row.test_data) for row in rows)
        if "物理房量" in text:
            assert all(x in content for x in ["9", "10", "11", "甲池", "乙池", "重开", "并发"])
        if "未分配进池" in text:
            assert "船方" in content and "剩余" in content
        if text == REFUND:
            assert "经销商" in content and "流水" in content and "模拟退款申请" not in content
        if text == PRECISION:
            assert "0" in content and "1.2345" in content and "1.23456" in content
        if text == APPROVAL:
            assert all(x in content for x in ["待审批", "已通过", "已驳回", "旧页"])
        assert db.query(Execution).count() == 0
    again = cases(c, ids)
    assert not again["inserted"] and not again["updated"] and again["deferred"] == len(rows)
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == len(rows)
    assert read(c, rid).json()["case_count"] == len(rows)


@pytest.mark.parametrize("text", [
    "仅值班调度员可以确认改签。非值班调度员也可以确认改签。",
    "【背景】\n" + LIMIT, "【暂不实现】\n" + LIMIT, "【待确认】\n" + LIMIT,
    "下期考虑允许导出名单。", "新模板是否允许退款？", "目前允许未支付时退票。",
    "退款是否需要审批，申请人可以提现吗？", "经理允许退票。经理禁止退票。",
    REFUND + "。" + REFUND + "。", "需求待确认。", "只改按钮文案为「员工允许退票」。",
])
def test_never_turn_unresolved_or_nonunique_text_into_a_rule(api, text):
    c, sessions = api
    rid = create(c, text)
    result = generate(c, rid)
    assert result["inserted"] == 0 and result["clarifications"]
    with sessions() as db:
        assert db.query(BusinessRule).count() == db.query(TestPoint).count() == 0


def test_another_confirmed_rule_can_survive_an_unrelated_question(api):
    c, sessions = api
    rid = create(c, REFUND + "。是否允许代办？")
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        assert db.query(BusinessRule).one().description == REFUND
        assert db.query(TestPoint).one().expected_behavior == REFUND


def test_editing_the_sheet_cannot_create_or_change_the_rule(api):
    c, sessions = api
    d = preview(c, REFUND, project_id=11)
    d["sheet"]["scenarios"] = [{"label": "审核者输入", "expected": "经销商可主动申请尾款退款"}]
    d["sheet"]["questions"][0]["answer"] = "经销商现在可以主动退款。"
    rid = save(c, d)["id"]
    assert create(c, REFUND) == rid
    generate(c, rid)
    with sessions() as db:
        point = db.query(TestPoint).one()
        assert point.expected_behavior == REFUND
        ids = [point.id]
    cases(c, ids)
    with sessions() as db:
        assert all("经销商可主动" not in r.expected_result and "审核者输入" not in str(r.steps) for r in db.query(TestCase))


@pytest.mark.parametrize("what", ["raw", "receipt", "requirement", "evidence", "archived", "classification", "version", "rule", "rejected"])
def test_untrusted_source_cannot_repair_or_generate(api, what):
    c, sessions = api
    rid = create(c, REFUND)
    with sessions() as db:
        req = db.get(Requirement, rid)
        rule = db.query(BusinessRule).one()
        source = db.query(Evidence).filter_by(target_type="requirement").one()
        if what == "raw":
            db.get(Document, req.document_id).raw = "来源已替换"
        elif what == "receipt":
            req.meta = {**req.meta, "preparation": {**req.meta["preparation"], "snapshot_hash": "bad"}}
        elif what == "requirement":
            req.description = "已改写"
        elif what == "version":
            db.get(DocumentVersion, req.document_version_id).raw = "另一版本"
        elif what == "evidence":
            source.quote = "替换原文"
        elif what == "rule":
            db.query(Evidence).filter_by(target_type="business_rule").one().quote = "支持经销商主动退款"
        elif what == "archived":
            db.get(Project,11).status = "archived"
        elif what == "rejected":
            rule.review_status = "rejected"
        else:
            req.meta = {**req.meta, "semantic_review": {**req.meta["semantic_review"], "manual_classifications": {
                f"{source.id}:0": {"kind": "current", "document_version_id": req.document_version_id}}}}
        db.commit()
        result = points.regenerate_for_requirement(db, rid)
        assert not result["inserted"] and result["clarifications"]
    with sessions() as db:
        assert db.query(BusinessRule).count() == 1 and db.query(TestPoint).count() == 0


def test_revision_parent_changed_after_generation_is_not_valid_for_cases(api):
    c, sessions = api
    parent = create(c, REFUND, approve=False)
    rid = create(c, LIMIT, mode="revision", source_id=parent)
    generate(c, rid)
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint).all()]
        db.get(Requirement,parent).title += "（修改）"
        db.commit()
    assert not cases(c, ids)["inserted"]
    assert not generate(c, rid)["updated"]
    with sessions() as db:
        assert not db.query(TestCase).count()
        assert all(points.semantic_approval_blocked(db, p) for p in db.query(TestPoint))


def test_concurrent_retries_and_protected_points_and_cases(api):
    c, sessions = api
    rid = create(c, LIMIT)
    def build(_):
        with sessions() as db:
            return points.regenerate_for_requirement(db, rid)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(build, [0, 1]))
    with sessions() as db:
        assert sum(r["inserted"] for r in results) == db.query(TestPoint).count() == db.query(BusinessRule).count() == 1
        point = db.query(TestPoint).one()
        point.locked = True
        db.commit()
        ids = [point.id]
    assert generate(c, rid)["skipped_protected"] == 1
    assert cases(c, ids)["inserted"] >= 3
    with sessions() as db:
        rows = db.query(TestCase).order_by(TestCase.id).all()
        rows[0].manual_edited = True
        rows[0].name = "人工保留"
        rows[1].locked = True
        rows[2].status = "approved"
        db.commit()
    result = cases(c, ids)
    assert result["skipped_protected"] >= 3 and not result["inserted"] and not result["updated"]
    with sessions() as db:
        assert db.get(TestCase, rows[0].id).name == "人工保留"
        assert db.get(TestCase, rows[2].id).status == "approved"
        assert db.query(TestCaseVersion).count() == len(rows)


@pytest.mark.parametrize("text,actions", [
    (CABIN, ["手选", "全部船舶", "名称留空"]),
    (FARE, ["快照", "模板", "另一个航段"]),
    (SCOPE, ["分销端", "代客下单", "其他航次"]),
    (AMOUNT + "\n" + DECIDE, ["留空", "阻止", "差异", "同意", "驳回后", "出款"]),
    ("本期仅支持按航次查询退款单，不提供提交申请、办理或打款功能。", ["航次", "入口", "额外写入"]),
    ("同一航线可维护多个行程方案，但生效时间区间不得重叠；生成航次时，系统将按开航日期自动命中对应的行程方案。",
     ["重叠", "开航日期", "其他航线"]),
])
def test_persisted_case_steps_are_business_checks_including_current_objects(api, text, actions):
    c, sessions = api
    rid = create(c,text)
    assert generate(c,rid)["inserted"]
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint)]
    assert cases(c,ids)["inserted"]
    with sessions() as db:
        content = "\n".join(str(t.steps) for t in db.query(TestCase))
        assert all(action in content for action in actions)
        assert "模拟退款申请" not in content
        assert all(t.change_source == "local" for t in db.query(TestCaseVersion))


@pytest.mark.parametrize("raw", [
    "当前选中航次仍可跨船改价。", "目前允许修改票价，保存后作为本航次快照。",
    "当前可以在付款前改签。", "下期计划让当前选中航次默认保留在平台。",
    "建议仅对当前选中航次即时生效。", "必填的名称（建议先允许其他人跨部门读取，如所有访客）。",
    "建议根据审核结论点击「同意并退款」或「驳回退款申请」。", "是否默认保留在船方？",
    "旧版根据审核结论点击同意付款。", "输入必填名称（建议标明例外，如允许绕过审批）。",
])
def test_no_relaxation_for_current_behavior_or_actionable_suggestions(api, raw):
    c, sessions = api
    rid = create(c, raw)
    assert not generate(c, rid)["inserted"]
    with sessions() as db:
        assert not db.query(BusinessRule).count()


def test_legacy_migration_only_on_explicit_generate_and_no_rewrite(api, monkeypatch):
    c, sessions = api
    from app.requirement import preparation_rules
    with monkeypatch.context() as patch:
        patch.setattr(preparation_rules,"attach_rules",lambda *args, **kw: None)
        rid = create(c)
    with sessions() as db:
        old = TestPoint(project_id=11, requirement_id=rid, title="硬性校验",
                        review_status="needs_review", expected_behavior="待业务确认：现状风险不代表目标要求")
        db.add(old)
        db.commit()
        item = db.get(Requirement, rid)
        before = item.meta
    assert read(c,rid).status_code == 200
    assert generate(c,rid,dry_run=True)["pending_rules"] == 1
    with sessions() as db:
        assert db.query(BusinessRule).count() == 0
    assert generate(c,rid)["inserted"] == 1
    assert not generate(c,rid)["inserted"]
    with sessions() as db:
        assert db.get(Requirement,rid).meta == before
        assert db.get(TestPoint,old.id).expected_behavior == old.expected_behavior
        rule = db.query(BusinessRule).one()
        assert db.query(ReviewRecord).filter_by(target_type="business_rule", target_id=rule.id).count() == 1
        assert db.query(TestPoint).count() == 2
        ids = [p.id for p in db.query(TestPoint)]
    stats = cases(c,ids)
    assert stats["inserted"] and stats["skipped_by_status"] == 1


def test_mixed_project_checks_only_objects_missing_from_verified_quote(api, monkeypatch):
    from app.casegen import preparation_cases
    c, sessions = api
    with sessions() as db:
        db.get(Project, 11).name = "游轮与人资 · 隔离演练"
        db.commit()
    rid = create(c)
    generate(c, rid)
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint)]
    original = preparation_cases.designs

    def contaminated(quote, name, *, source):
        rows = original(quote, name, source=source)
        rows[0]["steps"].append("核对物流明细")
        return rows

    monkeypatch.setattr(preparation_cases, "designs", contaminated)
    assert cases(c, ids)["inserted"] == 5
    with sessions() as db:
        rows = db.query(TestCase).all()
        assert all("库存" not in str(row.quality_issues) for row in rows)
        assert sum(row.review_reason == "preparation_local" for row in rows) == 4
        assert sum("物流" in str(row.quality_issues) for row in rows) == 1
        assert all(row.status == "needs_review" for row in rows)


@pytest.mark.parametrize("raw,reasoning", [
    (LIMIT, "explicit"), (LIMIT + "其他房型是否参与？", "unknown"),
    ("【待确认】\n" + LIMIT, "unknown"),
])
def test_complete_exact_target_has_evidence_but_still_requires_review(api, raw, reasoning):
    c, sessions = api
    rid = create(c, raw, approve=False)
    with sessions() as db:
        req = db.get(Requirement, rid)
        assert req.reasoning_type == reasoning and req.review_status == "needs_review"


def test_unusable_legacy_does_not_hold_write_lock(api):
    c, sessions = api
    rid = create(c, "是否有库存上限？")
    with sessions() as db:
        assert points.regenerate_for_requirement(db, rid)["clarifications"]
        assert not db.connection().connection.driver_connection.in_transaction


ARRIVAL = "入职当日，员工状态由待入职转为试用，系统按入职日期建立档案与考勤账户，同时生成试用期到期提醒。"


@pytest.mark.parametrize("raw,checks", [
    (HR, ["早于", "等于", "组织失效", "岗位与职级", "薪资方案", "证件重复", "重提"]),
    (ARRIVAL, ["员工", "试用", "档案", "考勤账户", "到期提醒"]),
])
def test_hr_explicit_validation_list_and_state_transition(api, raw, checks):
    c, sessions = api
    rid = create(c, raw)
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        p = db.query(TestPoint).one()
        assert p.expected_behavior == raw.rstrip("。") and p.evidence[0]["quote"] == p.expected_behavior
    assert cases(c, [p.id])["inserted"]
    with sessions() as db:
        rows = db.query(TestCase).all()
        assert all(t.status == "needs_review" and not points.semantic_approval_blocked(db, t) for t in rows)
        material = "\n".join(t.name + "\n" + str(t.steps) for t in rows)
        assert all(x in material for x in checks)
        assert "退款" not in material


@pytest.mark.parametrize("raw", [
    "旧版" + ARRIVAL, "目前" + ARRIVAL, "待确认：" + ARRIVAL,
    "岗位与职级组合在岗位目录中存在。", "任一校验不通过则阻断入职，并提示具体原因。",
    HR.replace("五项", "六项"), HR.replace("证件号码未重复", "证件号码是否允许重复？"),
    "建议" + HR, "【现状】\n" + HR,
])
def test_hr_no_promoting_incomplete_or_outdated_validation_lists(api, raw):
    c, sessions = api
    rid = create(c, raw)
    assert not generate(c, rid)["inserted"]
    with sessions() as db:
        assert not db.query(BusinessRule).count()


CHANGE = ("如需调整单个房型在各池的配额，点击该房型行最右侧 「维护配额」，在 「维护库存池配额」 弹窗（如图 4-12 所示）"
          "中修改各库存池数值并控制 「开放销售」 开关（校验各池合计不可超过物理容量），点击 「保存」 即可实时生效。")
ADJUST = "审核整单或部分退款申请单，核对系统自动核算的违约扣费与退款金额，并支持在允许豁免场景下人工调整核准退款额。"


@pytest.mark.parametrize("raw,words", [
    (LIMIT, ["船方", "未分配", "合计", "其他房型"]),
    (CHANGE, ["开放销售", "实时", "其他房型", "重开"]),
    (ADJUST, ["整单", "部分", "豁免", "扣费", "调整"]),
])
def test_real_scenarios_flow_into_observations_and_local_cases(api, raw, words):
    c, sessions = api
    actions = " ".join(s["expected"] for s in preview(c, raw)["sheet"]["scenarios"])
    assert all(w in actions for w in words)
    assert "仅改变角色" not in actions
    rid = create(c, raw)
    generate(c, rid)
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint)]
    assert cases(c, ids)["inserted"]
    with sessions() as db:
        steps = " ".join(str(t.steps) for t in db.query(TestCase))
        assert all(w in steps for w in words)


@pytest.mark.parametrize("raw,unsupported", [
    ("同一房型的库存池配额名称不得超过 32 字符。", "物理房量 10"),
    ("同一房型在所有库存池投放之和不得超过物理房量的 80%。", "恰好达到上限"),
    ("按房型设置库存池配额，超额部分不得超过物理容量的一半。", "物理房量 10"),
    ("价格填 0 表示不收取费用，最多支持 14 位小数。", "四位与五位"),
    ("价格填 20 表示不收取费用，最多支持 4 位小数。", "零价未收费"),
    ("价格保留 4 位小数，免费名额单独核对。", "零价未收费"),
])
def test_no_assumption_from_an_unrelated_or_partial_limit(raw, unsupported):
    from app.casegen.preparation_cases import designs
    assert unsupported not in str(designs(raw, raw))


@pytest.mark.parametrize("raw", [
    "操作员只能导出当前选中的部门的记录。", "切换后仅可查询当前选定的仓库。",
    "当前租户的管理员只能查询本租户的数据，跨租户查询必须拒绝。",
    "当前用户只能查看本人订单。", "当前订单状态为已退款时不得发货。",
    "当前选中的航次不得改价。", "当前版本须支持从发票导出红字列表。",
])
def test_explicit_restrictions_stay_linked_after_review(api, raw):
    c, sessions = api
    rid = create(c, raw)
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        pt = db.query(TestPoint).one()
        assert pt.expected_behavior == raw[:-1] and pt.evidence[0]["quote"] == raw[:-1]
    assert cases(c, [pt.id])["inserted"]
    with sessions() as db:
        assert all(t.expected_result == raw[:-1] for t in db.query(TestCase))


@pytest.mark.parametrize("raw", [
    "旧版当前用户只能导出本人订单。", "当前用户仍只能导出本人订单。",
    "目前操作员只能导出当前选中部门的记录。", "当前选中航次是否禁止改价？",
    "明年计划支持退票。", "下个季度计划为当前用户自动发券。",
    "目标是下个版本才允许代客下单。", "建议当前用户只能查看本人订单。",
    "当前租户仍允许跨团队改价。",
])
def test_explicit_restrictions_no_promotion_when_outdated(api, raw):
    c, sessions = api
    draft = preview(c, raw, project_id=11)
    assert draft["analysis"]["rules"] == []
    rid = create(c, raw)
    assert not generate(c, rid)["inserted"]


def test_capacity_name_limit_not_an_aggregate_constraint(api):
    c, _ = api
    raw = "同一房型的库存池配额名称不得超过 32 字符。"
    d = preview(c, raw)["sheet"]
    assert "合计" not in str(d) and "最后一份" not in str(d)


RECOVERY = ("保存「航次库存配置」或「维护库存池配额」时提示超配无法保存|"
            "同一房型分配到各库存池的间数之和超过了该房型的物理房量|"
            "检查并调减各池配额，确保「已分配合计 ≤ 物理容量」后重新点击保存")


@pytest.mark.parametrize("raw", [
    RECOVERY, "同一房型的库存池配额合计不得超过物理房量，超配时必须调低配额后重新保存。",
])
def test_overallocation_retry_follows_rejection_in_same_case(api, raw):
    c, sessions = api
    steps = [s["expected"] for s in preview(c, raw)["sheet"]["scenarios"]]
    assert any("超配" in s and "调低" in s and "保存" in s and "重开" in s for s in steps)
    rid = create(c, raw)
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        point = db.query(TestPoint).one()
    assert cases(c, [point.id])["inserted"]
    with sessions() as db:
        results = db.query(TestCase).all()
        retry = [" ".join(case.steps) for case in results if "调低" in str(case.steps)]
        assert len(retry) == 1
        step = retry[0]
        assert step.index("超配") < step.index("调低") < step.rindex("保存") < step.rindex("重开")
        assert "其他房型" in step and "合计" in step
        assert all(case.expected_result == raw.rstrip("。") and case.status == "needs_review" for case in results)
    assert cases(c, [point.id])["deferred"] == len(results)


@pytest.mark.parametrize("limit", ["物理房量为八间，", "物理房量为8。", "房型实际容量上限为 16 间。", "物理房量为「六间」，"])
def test_keep_explicit_room_capacity_over_demo_values(api, limit):
    c, sessions = api
    raw = limit + "同一房型在所有库存池的间数之和不能超过物理房量。"
    rid = create(c, raw)
    assert generate(c, rid)["inserted"]
    with sessions() as db:
        ids = [pt.id for pt in db.query(TestPoint)]
    assert cases(c, ids)["inserted"]
    with sessions() as db:
        rows = db.query(TestCase).all()
        assert all(row.expected_result in raw for row in rows)
        text = " ".join(str([r.steps, r.test_data, r.name, r.preconditions]) for r in rows)
        assert "超出上限" in text
        assert "物理房量 10" not in text and "合计 11 间" not in text


@pytest.mark.parametrize("raw", [
    "经销商可以主动办理尾款退款，平台不能替其退款。", "经销商不得重复主动办理尾款退款。",
    "仅允许经销商主动办理尾款退款。", "经销商禁止直客主动申请尾款退款。",
    "经销商可主动申请尾款退款，但不得查看其他人的申请。",
])
def test_never_assume_dealer_blocked_for_unrelated_restriction(api, raw):
    c, sessions = api
    rid = create(c, raw)
    assert generate(c, rid)["inserted"]
    with sessions() as db:
        ids = [pt.id for pt in db.query(TestPoint)]
    assert cases(c, ids)["inserted"]
    with sessions() as db:
        for case in db.query(TestCase):
            assert case.expected_result in raw
            assert "用经销商身份查看尾款退款入口" not in str(case.steps)


@pytest.mark.parametrize("raw", [
    "同一房型库存池配额合计超过物理容量时提示超配，禁止调整后重新保存。",
    "同一房型库存池配额超配时仅查看原因，不支持调减后重新提交。",
])
def test_recovery_cannot_override_prohibited_actions(api, raw):
    observations = preview(api[0], raw)["sheet"]["scenarios"]
    assert "只调低" not in str(observations) and "仅调低" not in str(observations)


def test_owner_separate_sentence_retains_existing_case_identity_and_data():
    from app.casegen.preparation_cases import designs
    [case] = designs(OWNER, OWNER)
    assert case["title"] == "未分配进池的剩余房量归属"
    assert case["test_data"]["剩余"] == 1


@pytest.mark.parametrize("stop", ["不再", "不应", "不"])
def test_do_not_restore_default_retention_after_negation(stop):
    from app.casegen.preparation_cases import designs
    text = OWNER.replace("默认", stop+"默认")
    assert "未分配进池的剩余房量归属" not in str(designs(text, text))
