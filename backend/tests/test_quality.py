"""P0 质量校验 · 需求/测试点/用例/关联 + API 回归测试。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import (
    BusinessRule,
    Evidence,
    Project,
    QualityCheck,
    Requirement,
    RequirementTestPoint,
    TestCase,
    TestPoint,
)
from app.quality import service as quality_service


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def _seed_full_chain(db, project_id=1):
    """完整需求链：2 需求 / 3 测试点 / 3 用例，含各类质量问题。"""
    db.add(Project(id=project_id, name="质量校验测试项目"))
    req_good = Requirement(
        project_id=project_id, document_id=1, title="员工请假申请", description="员工提交请假申请。",
        module_name="员工管理", reasoning_type="explicit", fingerprint="fp-q1",
    )
    req_bad = Requirement(
        project_id=project_id, document_id=1, title="", description="",
        module_name="", reasoning_type="unknown", fingerprint="fp-q2",
    )
    # 同标题不同模块 → 不判重复；同标题同模块 → 判重复
    req_cross_module_same_title = Requirement(
        project_id=project_id, document_id=1, title="员工请假申请", description="另一模块的同名需求。",
        module_name="考勤管理", reasoning_type="explicit", fingerprint="fp-q3",
    )
    req_same_module_dup = Requirement(
        project_id=project_id, document_id=1, title="员工请假申请", description="员工提交请假申请。",
        module_name="员工管理", reasoning_type="explicit", fingerprint="fp-q4",
    )
    db.add_all([req_good, req_bad, req_cross_module_same_title, req_same_module_dup])
    db.flush()
    db.add(Evidence(project_id=project_id, document_id=1, target_type="requirement", target_id=req_good.id, quote="原文"))
    db.add(BusinessRule(requirement_id=req_good.id, name="请假需提前一天", description="规则", is_explicit=True, fingerprint="fp-r1"))
    db.add(BusinessRule(requirement_id=req_good.id, name="待确认规则", description="规则", needs_confirmation=True, fingerprint="fp-r2"))
    db.flush()
    # 测试点：1 个正常、1 个重复、1 个关联不存在
    point_good = TestPoint(
        project_id=project_id, requirement_id=req_good.id, title="正常提交请假", description="提交请假申请",
        category="positive", priority="P1", source="requirement", fingerprint="fp-t1",
    )
    point_dup = TestPoint(
        project_id=project_id, requirement_id=req_good.id, title="正常提交请假", description="提交请假申请",
        category="positive", priority="P1", source="requirement", fingerprint="fp-t2",
    )
    point_orphan_req = TestPoint(
        project_id=project_id, requirement_id=9999, title="孤儿关联", description="关联不存在",
        category="negative", priority="P1", source="requirement", fingerprint="fp-t3",
    )
    db.add_all([point_good, point_dup, point_orphan_req])
    db.flush()
    db.add(RequirementTestPoint(requirement_id=req_good.id, test_point_id=point_good.id))
    # 用例：1 个合格、1 个与合格用例完全重复、1 个缺步骤且笼统预期
    case_good = TestCase(
        project_id=project_id, requirement_id=req_good.id, test_point_id=point_good.id,
        name="正常请假成功", case_type="functional", preconditions=["已登录"],
        steps=["打开页面", "提交申请"], expected_result="系统创建请假记录且状态为待审批", level="P1",
    )
    case_dup = TestCase(
        project_id=project_id, requirement_id=req_good.id, test_point_id=point_good.id,
        name="正常请假成功", case_type="functional", preconditions=["已登录"],
        steps=["打开页面", "提交申请"], expected_result="系统创建请假记录且状态为待审批", level="P1",
    )
    case_bad = TestCase(
        project_id=project_id, requirement_id=req_good.id, test_point_id=point_good.id,
        name="缺步骤用例", case_type="functional", steps=[], expected_result="操作成功", level="P1",
    )
    db.add_all([case_good, case_dup, case_bad])
    db.commit()
    return {
        "req_good": req_good.id, "req_bad": req_bad.id,
        "point_good": point_good.id, "point_dup": point_dup.id, "point_orphan": point_orphan_req.id,
        "case_good": case_good.id, "case_dup": case_dup.id, "case_bad": case_bad.id,
    }


# ---------------------------------------------------------------- 需求校验


def test_requirement_validation_blocks_and_traces(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        result = quality_service.run_quality_check(db, project_id=1, scope="requirement")
        check = db.get(QualityCheck, result["check_id"])
        issues = check.issues

    by_code = {item["code"] for item in issues}
    assert "REQ_TITLE_EMPTY" in by_code
    assert "REQ_DESCRIPTION_EMPTY" in by_code
    assert "REQ_NO_TESTPOINT" in by_code  # req_bad 无测试点
    assert "REQ_RULE_NOT_COVERED" in by_code  # req_good 有 1 条确认规则无测试点引用
    assert "REQ_SOURCE_MISSING" in by_code  # req_bad 无证据
    # 重复需求：同模块同标题判定，跨模块同名不判
    dup_requirements = [i for i in issues if i["code"] == "DUP_REQUIREMENT"]
    assert len(dup_requirements) == 1
    assert dup_requirements[0]["related_id"] == ids["req_good"]
    # 问题可追溯到具体需求
    title_empty = next(i for i in issues if i["code"] == "REQ_TITLE_EMPTY")
    assert title_empty["object_id"] == ids["req_bad"]
    assert check.sections["requirement"]["score"] is not None


# ---------------------------------------------------------------- 测试点校验


def test_testpoint_validation_duplicate_and_orphan(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        result = quality_service.run_quality_check(db, project_id=1, scope="test_point")
        check = db.get(QualityCheck, result["check_id"])
        issues = check.issues

    by_code = {item["code"] for item in issues}
    assert "DUP_TEST_POINT" in by_code
    assert "TP_REQUIREMENT_NOT_FOUND" in by_code
    assert "TP_NO_CASE" in by_code  # point_dup 无用例
    dup = next(i for i in issues if i["code"] == "DUP_TEST_POINT")
    assert dup["object_id"] == ids["point_dup"]
    assert dup["related_id"] == ids["point_good"]
    assert dup["requirement_id"] == ids["req_good"]


# ---------------------------------------------------------------- 用例校验


def test_testcase_validation_structure_and_reuse(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        result = quality_service.run_quality_check(db, project_id=1, scope="test_case")
        check = db.get(QualityCheck, result["check_id"])
        issues = check.issues

    by_code = {item["code"] for item in issues}
    assert "TC_STEPS_EMPTY" in by_code
    assert "TC_EXPECTED_RESULT_VAGUE" in by_code
    assert "DUP_TEST_CASE" in by_code  # 同测试点下标题/步骤/预期一致的重复（M04 同源算法）
    dup = next(i for i in issues if i["code"] == "DUP_TEST_CASE")
    assert dup["related_id"] == ids["case_good"]
    assert check.sections["test_case"]["failed"] >= 1


# ---------------------------------------------------------------- 关联一致性


def test_link_table_consistency_hint(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        # point_dup 有 requirement_id 但无 RequirementTestPoint 行 → 一致性提示
        result = quality_service.run_quality_check(db, project_id=1, scope="all")
        check = db.get(QualityCheck, result["check_id"])
        mismatch = [i for i in check.issues if i["code"] == "REL_LINK_TABLE_MISMATCH"]
        assert any(i["object_id"] == ids["point_dup"] for i in mismatch)
        assert check.link_stats["req_total"] == 4
        assert check.link_stats["api_chain_points_excluded"] == 0


# ---------------------------------------------------------------- API 与幂等


def test_quality_check_api_idempotent_per_job(env):
    client, session_factory = env
    with session_factory() as db:
        _seed_full_chain(db)

    first = client.post("/api/quality/check", json={"project_id": 1, "scope": "all", "job_id": 42, "trigger": "auto"})
    assert first.status_code == 200
    assert first.json()["reused"] is False
    second = client.post("/api/quality/check", json={"project_id": 1, "scope": "all", "job_id": 42, "trigger": "auto"})
    assert second.json()["reused"] is True
    assert second.json()["id"] == first.json()["id"]

    # 手动触发每次都新建历史记录
    manual = client.post("/api/quality/check", json={"project_id": 1, "scope": "all", "trigger": "manual"})
    assert manual.json()["reused"] is False
    assert manual.json()["id"] != first.json()["id"]

    listed = client.get("/api/quality/reports", params={"project_id": 1}).json()
    assert listed["total"] == 2
    detail = client.get(f"/api/quality/reports/{first.json()['id']}").json()
    assert detail["sections"]["requirement"]["total"] == 4


def test_quality_check_scope_validation(env):
    client, _ = env
    bad = client.post("/api/quality/check", json={"project_id": 1, "scope": "nope"})
    assert bad.status_code == 400
    missing_project = client.post("/api/quality/check", json={"project_id": 9999, "scope": "all"})
    assert missing_project.status_code == 404


# ---------------------------------------------------------------- A2 口径统一 / A3 证据支持度

def test_a2_name_only_rule_refs_fallback(env):
    """历史行 rule_refs 只有 name 无 rule_id 时，按需求范围兜底解析，不误报未覆盖。"""
    client, session_factory = env
    with session_factory() as db:
        db.add(Project(id=2, name="A2 口径测试"))
        requirement = Requirement(
            project_id=2, document_id=1, title="请假审批", description="请假需审批。",
            module_name="考勤", reasoning_type="explicit", fingerprint="fp-a2",
        )
        db.add(requirement)
        db.flush()
        rule = BusinessRule(
            requirement_id=requirement.id, name="请假需提前一天", description="规则",
            is_explicit=True, fingerprint="fp-a2-r1",
        )
        db.add(rule)
        db.flush()
        # 只有 name、无 rule_id 的历史行
        point = TestPoint(
            project_id=2, requirement_id=requirement.id, title="请假点",
            source="requirement", category="positive", priority="P1",
            rule_refs=[{"name": "请假需提前一天"}], fingerprint="fp-a2-t1",
        )
        db.add(point)
        db.commit()

        result = quality_service.run_quality_check(db, project_id=2, scope="requirement")
        check = db.get(QualityCheck, result["check_id"])

    codes = {item["code"] for item in check.issues}
    assert "REQ_RULE_NOT_COVERED" not in codes, "name 兜底映射应识别为已覆盖"


def test_a3_evidence_support_observation_only(env):
    """证据支持度为观测指标：进入 sections、不生成 issues、不改变状态与计数。"""
    client, session_factory = env
    with session_factory() as db:
        db.add(Project(id=3, name="A3 观测测试"))
        requirement = Requirement(
            project_id=3, document_id=1, title="请假提交", description="请假必须提前一天提交。",
            module_name="考勤", reasoning_type="explicit", fingerprint="fp-a3",
        )
        db.add(requirement)
        db.flush()
        db.add(Evidence(
            project_id=3, document_id=1, target_type="requirement", target_id=requirement.id,
            quote="请假必须提前一天提交，否则无法保存", section="考勤",
        ))
        db.add(BusinessRule(
            requirement_id=requirement.id, name="请假需提前一天提交", description="请假必须提前一天提交",
            is_explicit=True, fingerprint="fp-a3-r1",
        ))
        db.add(BusinessRule(
            requirement_id=requirement.id, name="加班需审批", description="加班必须经过审批",
            is_explicit=True, fingerprint="fp-a3-r2",
        ))
        db.commit()

        result = quality_service.run_quality_check(db, project_id=3, scope="requirement")
        check = db.get(QualityCheck, result["check_id"])

    support = check.sections["evidence_support"]
    assert support["rules_total"] == 2
    assert support["supported"] == 1 and support["unsupported"] == 1
    # 观测指标不产出 issues
    assert not any(item["code"] == "EVIDENCE_SUPPORT" for item in check.issues)
    # 不参与总数聚合：total_count 只来自三个校验分节
    assert check.total_count == check.sections["requirement"]["total"]


def test_report_keeps_object_identity_after_rename(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
    res = client.post("/api/quality/check", json={"project_id": 1, "scope": "all", "trigger": "manual"})
    assert res.status_code == 200
    report = res.json()
    issue = next(x for x in report["issues"] if x["object_type"] == "test_case" and x["object_id"] == ids["case_bad"])
    assert issue["object_project_id"] == 1 and issue["requirement_title"] == "员工请假申请"
    with session_factory() as db:
        case = db.get(TestCase, ids["case_bad"])
        assert issue["object_title"] == case.name
        case.name = "改名后不影响旧报告"
        db.commit()
    snapshot = client.get(f"/api/quality/reports/{report['id']}").json()
    assert snapshot["issues"] == report["issues"]
    updated = client.post("/api/quality/check", json={"project_id": 1, "scope": "all", "trigger": "manual"}).json()
    assert any(i["object_title"] == "改名后不影响旧报告" for i in updated["issues"])


def test_issue_names_are_scoped_even_in_a_combined_report(env):
    _, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        db.add(Project(id=2, name="另一项目"))
        db.flush()
        case = db.get(TestCase, ids["case_bad"])
        case.project_id = 2
        case.name = "只保留问题对象名称"
        db.commit()
        result = quality_service.run_quality_check(db, project_id=None)
        issues = db.get(QualityCheck, result["check_id"]).issues
        selected = [x for x in issues if x["object_type"] == "test_case" and x["object_id"] == case.id]
        assert selected and all(x["object_project_id"] == 2 and x["object_title"] == case.name for x in selected)
        assert not any(x["requirement_title"] for x in selected)
        assert any(i["object_title"] == "正常提交请假" for i in issues if i["object_type"] == "test_point")


def test_quality_counts_use_one_highest_severity_per_object_and_keep_every_finding(env):
    client, session_factory = env
    with session_factory() as db:
        _seed_full_chain(db)
    report = client.post("/api/quality/check", json={"scope": "all", "project_id": 1}).json()
    for key in ("requirement", "test_point", "test_case"):
        section = report["sections"][key]
        issues = [i for i in report["issues"] if i["object_type"] == key]
        errors = {i["object_id"] for i in issues if i["level"] == "error"}
        warnings = {i["object_id"] for i in issues if i["level"] == "warning"} - errors
        assert section["failed"] == len(errors)
        assert section["warning"] == len(warnings)
        assert section["passed"] == section["total"] - len(errors) - len(warnings)
    for key in ("passed", "warning", "failed", "total"):
        assert report[key + "_count"] == sum(report["sections"][k][key] for k in ("requirement", "test_point", "test_case"))
    assert report["sections"]["issue_summary"]["total"] == len(report["issues"])


def test_advice_only_is_counted_as_passed_and_empty_scope_has_no_objects(env):
    client, session_factory = env
    with session_factory() as db:
        ids = _seed_full_chain(db)
        db.query(Requirement).filter(Requirement.id != ids["req_good"]).delete()
        db.get(TestPoint, ids["point_good"]).rule_refs = [{"name": "请假需提前一天"}]
        db.commit()
    report = client.post("/api/quality/check", json={"scope": "requirement", "project_id": 1}).json()
    assert any(i["code"] == "REQ_DIMENSION_MISSING" for i in report["issues"])
    assert report["status"] == "passed"
    assert report["sections"]["requirement"]["passed"] == report["passed_count"] == 1
    assert report["sections"]["issue_summary"]["info"] == len(report["issues"])
    with session_factory() as db:
        db.add(Project(id=2, name="新项目"))
        db.commit()
    second = client.post("/api/quality/check", json={"scope": "requirement", "project_id": 2}).json()
    assert second["total_count"] == second["sections"]["issue_summary"]["total"] == 0


def test_capped_quality_history_keeps_severity_totals_without_inventing_old_counts(env, monkeypatch):
    client, session_factory = env
    with session_factory() as db:
        _seed_full_chain(db)
    full = client.post("/api/quality/check", json={"project_id": 1}).json()
    monkeypatch.setattr(quality_service, "ISSUE_CAP", 1)
    limited = client.post("/api/quality/check", json={"project_id": 1}).json()
    history = client.get(f"/api/quality/reports/{limited['id']}").json()
    assert history["truncated"] is limited["truncated"] is True
    assert len(history["issues"]) == 1
    assert history["issues"][0]["level"] == "error"
    summary = history["sections"]["issue_summary"]
    assert summary["total"] == len(full["issues"])
    for level in ("error", "warning", "info"):
        assert summary[level] == sum(i["level"] == level for i in full["issues"])
    assert limited["failed_count"] == full["failed_count"]
    with session_factory() as db:
        old = db.get(QualityCheck, limited["id"])
        old.sections = {k: v for k, v in old.sections.items() if k != "issue_summary"}
        db.commit()
    legacy = client.get(f"/api/quality/reports/{limited['id']}").json()
    assert legacy.get("truncated") is None
    assert "issue_summary" not in legacy["sections"]


def test_recheck_uses_original_scope_and_does_not_modify_original(env):
    client, factory = env
    with factory() as db:
        _seed_full_chain(db)
        db.add(Project(id=2, name="其他项目"))
        db.commit()
    url = "/api/quality/check"
    payload = {"project_id": 1, "scope": "requirement"}
    first = client.post(url, json=payload).json()
    retry = {**payload, "recheck_of": first["id"]}
    for extra in [{"project_id": 2}, {"project_id": None}, {"scope": "all"}, {"trigger": "auto"},
                  {"job_id": 15}, {"recheck_of": 9999}, {"recheck_of": 0}]:
        assert client.post(url, json={**retry, **extra}).status_code in (400, 404, 409, 422)
    with factory() as db:
        assert db.query(QualityCheck).count() == 1
        edited = db.query(Requirement).filter_by(fingerprint="fp-q2").one()
        edited.title = "请假后退回审批"
        other = db.query(Requirement).filter_by(fingerprint="fp-q1").one()
        other.description = ""
        db.commit()
    second = client.post(url, json=retry).json()
    delta = second["sections"]["recheck"]
    assert second["id"] > first["id"] and delta["source_id"] == first["id"]
    def change(state, code):
        return any(item["state"] == state and (
            first["issues"][item["before"] - 1] if item["before"] else second["issues"][item["after"] - 1]
        )["code"] == code for item in delta["items"])
    assert change("gone", "REQ_TITLE_EMPTY")
    assert change("persistent", "REQ_DESCRIPTION_EMPTY")
    assert change("new", "REQ_DESCRIPTION_EMPTY")
    assert [client.get(f"/api/quality/reports/{r['id']}").json()["sections"] for r in [first, second]] == [
        first["sections"], second["sections"]]
    assert client.get(f"/api/quality/reports/{first['id']}").json()["issues"] == first["issues"]


def test_recheck_stale_moved_or_unrecorded_assets_are_unknown(env):
    client, factory = env
    with factory() as db:
        _seed_full_chain(db)
        db.add(Project(id=2, name="其他项目"))
        db.commit()
    url = "/api/quality/check"
    payload = {"project_id": None, "scope": "requirement"}
    first = client.post(url, json=payload).json()
    with factory() as db:
        db.query(Requirement).filter_by(fingerprint="fp-q2").one().stale = True
        db.query(Requirement).filter_by(fingerprint="fp-q1").one().project_id = 2
        db.commit()
    after = client.post(url, json={**payload, "recheck_of": first["id"]}).json()
    delta = after["sections"]["recheck"]
    assert any(item["state"] == "unknown" and item["before"] for item in delta["items"])
    assert not any(item["state"] == "gone" and first["issues"][item["before"]-1]["code"] == "REQ_TITLE_EMPTY"
                   for item in delta["items"])
    assert all(first["issues"][item["before"]-1]["object_project_id"] == after["issues"][item["after"]-1]["object_project_id"]
               for item in delta["items"] if item["state"] == "persistent")


def test_recheck_preserves_occurrences_and_truncation_uncertainty(env, monkeypatch):
    client, factory = env
    with factory() as db:
        _seed_full_chain(db)
        db.commit()
    url = "/api/quality/check"
    payload = {"project_id": 1, "scope": "requirement"}
    first = client.post(url, json=payload).json()
    monkeypatch.setattr(quality_service, "ISSUE_CAP", 1)
    second = client.post(url, json={**payload, "recheck_of": first["id"]}).json()
    diff = second["sections"]["recheck"]
    assert not diff["after_complete"]
    assert {r["state"] for r in diff["items"]} == {"persistent", "unknown"}
    monkeypatch.setattr(quality_service, "ISSUE_CAP", 1000)
    latest = client.post(url, json={**payload, "recheck_of": second["id"]}).json()
    diff = latest["sections"]["recheck"]
    assert not diff["before_complete"]
    assert {r["state"] for r in diff["items"]} == {"persistent", "unknown"}
    with factory() as db:
        original = db.get(QualityCheck, first["id"])
        original.issues = [*original.issues, dict(original.issues[0])]
        original.sections = {k: v for k, v in original.sections.items() if k != "issue_summary"}
        db.commit()
    third = client.post(url, json={**payload, "recheck_of": first["id"]}).json()
    delta = third["sections"]["recheck"]
    assert not delta["before_complete"]
    assert len(delta["items"]) == len(first["issues"]) + 1
    assert any(item["state"] == "unknown" and item["before"] and not item["after"] for item in delta["items"])


def test_legacy_and_archived_quality_reports_cannot_claim_a_fix(env):
    client, factory = env
    with factory() as db:
        _seed_full_chain(db)
    url = "/api/quality/check"
    scope = {"project_id": 1, "scope": "all"}
    first = client.post(url, json=scope).json()
    follow = {**scope, "recheck_of": first["id"]}
    with factory() as db:
        report = db.get(QualityCheck, first["id"])
        report.sections = {**report.sections, "issue_summary": {"total": len(report.issues), "truncated": False}}
        report.issues = [{**item, "object_id": "invalid"} for item in report.issues]
        db.commit()
    diff = client.post(url, json=follow).json()["sections"]["recheck"]
    assert not diff["before_complete"] and {row["state"] for row in diff["items"]} == {"unknown"}
    with factory() as db:
        db.get(Project, 1).status = "archived"
        db.commit()
    assert client.post(url, json=follow).status_code == 400
    with factory() as db:
        assert db.query(QualityCheck).count() == 2


def test_history_filters_before_paging_and_does_not_read_detail_json(env):
    """“全部资产”是一种报告范围。“不限范围”才是所有历史记录。"""
    from sqlalchemy import event

    client, factory = env
    with factory() as db:
        _seed_full_chain(db)
        db.add(Project(id=2, name="同名材料另一项目"))
        db.add_all([QualityCheck(id=i, project_id=1, scope="test_case", status="passed")
                    for i in range(4, 28)])
        db.add_all([QualityCheck(id=1, project_id=1, scope="all", status="failed", issues=[{"code": "A"}]),
                    QualityCheck(id=2, project_id=2, scope="all", status="failed"),
                    QualityCheck(id=3, project_id=1, scope="requirement", status="warning")])
        db.commit()
        engine = db.get_bind()

    queries = []

    def capture(_conn, _cursor, statement, *_):
        if "quality_check" in statement:
            queries.append(statement.lower())

    event.listen(engine, "before_cursor_execute", capture)
    url = "/api/quality/reports"
    try:
        second = client.get(url, params=dict(project_id=1, page=2, size=20)).json()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert second["total"] == 26 and [r["id"] for r in second["items"]] == [7, 6, 5, 4, 3, 1]
    assert len(queries) == 2
    assert all(col not in sql for col in ("quality_check.issues", "quality_check.sections", "quality_check.link_stats")
               for sql in queries)
    for extra, expected in (({"scope": "all"}, [1]), ({"check_id": 3}, [3]),
                            ({"check_id": 2}, []), ({"scope": "test_point"}, []),
                            ({"check_id": 1, "scope": "requirement"}, [])):
        data = client.get(url, params={"project_id": 1, "size": 1, **extra}).json()
        assert data["total"] == len(expected)
        assert [row["id"] for row in data["items"]] == expected
    assert client.get(url, params={"scope": "all"}).json()["total"] == 2
    assert client.get(f"{url}/1").json()["issues"] == [{"code": "A"}]
    for params in ({"scope": "any"}, {"scope": ""}, {"check_id": 0}, {"check_id": 2**64}):
        assert client.get(url, params=params).status_code in (400, 422)


def test_archived_project_cannot_receive_new_quality_report_even_without_source(env):
    client, factory = env
    with factory() as db:
        db.add(Project(id=1, name="旧订单", status="archived"))
        db.add(QualityCheck(id=1, scope="all", project_id=1))
        db.commit()
    assert client.post("/api/quality/check", json={"project_id": 1}).status_code == 400
    assert client.get("/api/quality/reports", params={"project_id": 1}).json()["total"] == 1
    assert client.get("/api/quality/reports/1").status_code == 200
