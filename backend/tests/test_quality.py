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
