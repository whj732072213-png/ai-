"""方案 60（F0 + 后端只读 API 扩展）契约测试。

覆盖：
- F0 stale 复核门禁：PATCH 需求/测试点含复核状态、PATCH 用例含 status → 409（非复核字段仍可改）；
  需求/用例 bulk-review 跳过 stale、affected/ids 仅实际处理项、新增 skipped、dry_run 同口径
- GET /api/requirements?clarification_kind=&clarification_status=
  （6 kind、默认 open、all/resolved/closed、与 project_id/review_status/stale 正交、非法值 400）
- 列表端点「全部视图」字面量：requirements `review_status=all` / testpoints `review_status=all` /
  testcases `status=all` 等同不筛选（空串同样不筛选；`all&clarification_kind=duplicate` 与仅 kind 筛选同口径）
- 需求行徽标 pending_clarification_count 纳入 general；/api/clarifications/summary 仍只 5 kind
- GET /api/review-records?lite=1 形状与 name 回退；默认响应保持原样
- GET /api/review-records 可选只读 offset（方案 63）：默认行为逐字节不变、分页不重不漏、
  越界 []、负数按 0、与 target_type/target_id/lite 组合、limit 上限仍 200、可翻完整个历史
- GET /api/documents?project_id=（None/0=全部）与扩展字段；文档详情/创建补 project_id
"""
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import (
    Clarification,
    Document,
    Project,
    Requirement,
    ReviewRecord,
    TestCase,
    TestCaseVersion,
    TestPoint,
)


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
        app.dependency_overrides.pop(get_db, None)


def _new_project(factory, *, name="项目", doc_name="prd.md"):
    with factory() as db:
        project = Project(name=name)
        db.add(project)
        db.flush()
        document = Document(
            project_id=project.id,
            name=doc_name,
            doc_type="markdown",
            content_hash=uuid.uuid4().hex,
            raw="",
        )
        db.add(document)
        db.commit()
        return project.id, document.id


def _add_requirement(factory, project_id, document_id, title, *, review_status="draft", stale=False):
    with factory() as db:
        requirement = Requirement(
            project_id=project_id,
            document_id=document_id,
            title=title,
            review_status=review_status,
            stale=stale,
            fingerprint=uuid.uuid4().hex,
        )
        db.add(requirement)
        db.commit()
        return requirement.id


def _add_clarification(factory, requirement_id, kind="general", status="open"):
    with factory() as db:
        db.add(
            Clarification(
                requirement_id=requirement_id,
                kind=kind,
                status=status,
                question=f"{kind}-{uuid.uuid4().hex[:8]}",
            )
        )
        db.commit()


def _filter_ids(client, **params):
    params.setdefault("size", 200)
    response = client.get("/api/requirements", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    ids = sorted(item["id"] for item in body["items"])
    assert body["total"] == len(ids), "total 应与筛选后条数一致（测试数据量 < size）"
    return set(ids)


# ---------------------------------------------------------------------------
# F0 · stale 复核门禁
# ---------------------------------------------------------------------------


def test_patch_requirement_review_status_stale_returns_409(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    stale_id = _add_requirement(factory, project_id, doc_id, "失效需求", review_status="needs_review", stale=True)
    active_id = _add_requirement(factory, project_id, doc_id, "正常需求", review_status="needs_review")

    # payload 含 review_status 且对象 stale → 409（approve/reject 均拦截），且不产生任何写入
    for status in ("approved", "rejected"):
        response = client.patch(
            f"/api/requirements/{stale_id}",
            json={"review_status": status, "title": "不应生效的标题"},
        )
        assert response.status_code == 409, response.text
        assert "失效" in response.json()["detail"]

    with factory() as db:
        requirement = db.get(Requirement, stale_id)
        assert requirement.review_status == "needs_review"
        assert requirement.title == "失效需求"
        assert requirement.locked is False
        assert db.query(ReviewRecord).count() == 0

    # 只改标题/优先级等非复核字段仍允许（stale 对象也允许）
    patched = client.patch(f"/api/requirements/{stale_id}", json={"title": "人工修正标题", "priority": "P0"})
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["title"] == "人工修正标题"
    assert body["priority"] == "P0"
    assert body["review_status"] == "needs_review"
    assert body["stale"] is True
    assert body["manual_edited"] is True

    # 未失效对象的单条复核兼容不变
    ok = client.patch(f"/api/requirements/{active_id}", json={"review_status": "approved"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["review_status"] == "approved"
    assert ok.json()["locked"] is True


def test_patch_testpoint_review_status_stale_returns_409(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    req_id = _add_requirement(factory, project_id, doc_id, "需求")
    with factory() as db:
        stale_point = TestPoint(
            project_id=project_id,
            requirement_id=req_id,
            title="失效测试点",
            source="requirement",
            review_status="needs_review",
            stale=True,
        )
        active_point = TestPoint(
            project_id=project_id,
            requirement_id=req_id,
            title="有效测试点",
            source="requirement",
            review_status="needs_review",
        )
        db.add_all([stale_point, active_point])
        db.commit()
        stale_id, active_id = stale_point.id, active_point.id

    # payload 含 review_status 且 stale → 409（approve/reject 均拦截），且不产生任何写入/审计
    for status in ("approved", "rejected"):
        response = client.patch(
            f"/api/testpoints/{stale_id}",
            json={"review_status": status, "expected_behavior": "不应生效的预期"},
        )
        assert response.status_code == 409, response.text
        assert "失效" in response.json()["detail"]
    with factory() as db:
        point = db.get(TestPoint, stale_id)
        assert point.review_status == "needs_review"
        assert not point.expected_behavior
        assert point.locked is False
        assert db.query(ReviewRecord).count() == 0

    # 只改 non-review 字段（priority/expected_behavior/title）仍允许
    patched = client.patch(
        f"/api/testpoints/{stale_id}",
        json={"priority": "P0", "expected_behavior": "人工修正的预期行为", "title": "人工修正标题"},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["priority"] == "P0"
    assert body["review_status"] == "needs_review"
    assert body["locked"] is False
    assert body["manual_edited"] is True
    with factory() as db:
        point = db.get(TestPoint, stale_id)
        assert point.title == "人工修正标题"
        assert point.expected_behavior == "人工修正的预期行为"
        assert point.review_status == "needs_review"
        assert point.stale is True
        assert point.locked is False

    # 未失效对象单条复核兼容不变
    ok = client.patch(f"/api/testpoints/{active_id}", json={"review_status": "approved"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["review_status"] == "approved"
    assert ok.json()["locked"] is True


def test_patch_testcase_status_stale_returns_409(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    req_id = _add_requirement(factory, project_id, doc_id, "需求")
    with factory() as db:
        point = TestPoint(project_id=project_id, requirement_id=req_id, title="测试点", source="requirement")
        db.add(point)
        db.flush()
        stale_case = TestCase(
            project_id=project_id,
            requirement_id=req_id,
            test_point_id=point.id,
            name="失效用例",
            status="needs_review",
            case_type="functional",
            stale=True,
        )
        active_case = TestCase(
            project_id=project_id,
            requirement_id=req_id,
            test_point_id=point.id,
            name="有效用例",
            status="needs_review",
            case_type="functional",
        )
        db.add_all([stale_case, active_case])
        db.commit()
        stale_id, active_id = stale_case.id, active_case.id
        initial_version = stale_case.version

    # payload 含 status 且 stale → 409（approve/reject 均拦截），且不产生写入/版本/审计
    for status in ("approved", "rejected"):
        response = client.patch(
            f"/api/testcases/{stale_id}",
            json={"status": status, "name": "不应生效的改名"},
        )
        assert response.status_code == 409, response.text
        assert "失效" in response.json()["detail"]
    with factory() as db:
        case = db.get(TestCase, stale_id)
        assert case.status == "needs_review"
        assert case.name == "失效用例"
        assert case.locked is False
        assert case.version == initial_version
        assert db.query(TestCaseVersion).count() == 0
        assert db.query(ReviewRecord).count() == 0

    # 只改内容字段仍允许（内容修改走版本 +1，但不得越过复核门禁改状态）
    patched = client.patch(
        f"/api/testcases/{stale_id}",
        json={"name": "人工修正用例名", "expected_result": "人工修正预期结果"},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "人工修正用例名"
    assert body["status"] == "needs_review"
    assert body["locked"] is False
    assert body["manual_edited"] is True
    assert body["version"] == initial_version + 1
    with factory() as db:
        case = db.get(TestCase, stale_id)
        assert case.name == "人工修正用例名"
        assert case.expected_result == "人工修正预期结果"
        assert case.status == "needs_review"
        assert case.stale is True
        assert case.locked is False
        assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == stale_id).count() == 1
        assert (
            db.query(ReviewRecord)
            .filter(
                ReviewRecord.target_type == "test_case",
                ReviewRecord.target_id == stale_id,
                ReviewRecord.action == "update",
            )
            .count()
            == 1
        )

    # 未失效对象单条复核兼容不变
    ok = client.patch(f"/api/testcases/{active_id}", json={"status": "approved"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"
    assert ok.json()["locked"] is True


def test_requirement_bulk_review_skips_stale_and_reports_skipped(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    active_a = _add_requirement(factory, project_id, doc_id, "待复核A", review_status="needs_review")
    stale_b = _add_requirement(factory, project_id, doc_id, "失效B", review_status="needs_review", stale=True)
    active_c = _add_requirement(factory, project_id, doc_id, "草稿C", review_status="draft")
    ids = [active_a, stale_b, active_c]

    # dry_run：跳过 stale、affected/ids 只含实际处理项、needs_review/stale 保持全选口径
    dry = client.post("/api/requirements/bulk-review", json={"ids": ids, "action": "approve", "dry_run": True})
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["dry_run"] is True
    assert body["affected"] == 2
    assert body["skipped"] == 1
    assert sorted(body["ids"]) == sorted([active_a, active_c])
    assert body["needs_review"] == 2  # 全选口径（含失效）
    assert body["stale"] == 1
    with factory() as db:
        assert db.get(Requirement, active_a).review_status == "needs_review"
        assert db.get(Requirement, stale_b).review_status == "needs_review"
        assert db.get(Requirement, active_c).review_status == "draft"
        assert db.query(ReviewRecord).count() == 0

    real = client.post("/api/requirements/bulk-review", json={"ids": ids, "action": "approve", "reviewer": "ui"})
    assert real.status_code == 200, real.text
    body = real.json()
    assert body["dry_run"] is False
    assert body["affected"] == 2
    assert body["skipped"] == 1
    assert sorted(body["ids"]) == sorted([active_a, active_c])
    assert body["needs_review"] == 2
    assert body["stale"] == 1
    with factory() as db:
        for rid in (active_a, active_c):
            requirement = db.get(Requirement, rid)
            assert requirement.review_status == "approved"
            assert requirement.locked is True
        stale = db.get(Requirement, stale_b)
        assert stale.review_status == "needs_review"  # 跳过而不是改状态
        assert stale.locked is False
        assert stale.stale is True
        recorded = sorted(
            record.target_id
            for record in db.query(ReviewRecord)
            .filter(ReviewRecord.target_type == "requirement", ReviewRecord.action == "approve")
            .all()
        )
        assert recorded == sorted([active_a, active_c]), "审计只写实际处理项"

    # 全选均为失效 → 全部跳过、零处理
    only_stale = client.post("/api/requirements/bulk-review", json={"ids": [stale_b], "action": "reject"})
    assert only_stale.status_code == 200, only_stale.text
    assert only_stale.json()["affected"] == 0
    assert only_stale.json()["skipped"] == 1
    assert only_stale.json()["ids"] == []


def test_testcase_bulk_review_skips_stale_and_reports_skipped(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    req_id = _add_requirement(factory, project_id, doc_id, "需求")
    with factory() as db:
        point = TestPoint(project_id=project_id, requirement_id=req_id, title="测试点", source="requirement")
        db.add(point)
        db.flush()
        active_case = TestCase(
            project_id=project_id,
            requirement_id=req_id,
            test_point_id=point.id,
            name="有效用例",
            status="needs_review",
            case_type="functional",
        )
        stale_case = TestCase(
            project_id=project_id,
            requirement_id=req_id,
            test_point_id=point.id,
            name="失效用例",
            status="needs_review",
            stale=True,
            case_type="functional",
        )
        db.add_all([active_case, stale_case])
        db.commit()
        active_id, stale_id = active_case.id, stale_case.id

    # dry_run：跳过 stale
    dry = client.post("/api/testcases/bulk-review", json={"ids": [active_id, stale_id], "action": "approve", "dry_run": True})
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["dry_run"] is True
    assert body["affected"] == 1
    assert body["skipped"] == 1
    assert body["ids"] == [active_id]
    assert body["needs_review"] == 2  # 全选口径
    assert body["stale"] == 1
    with factory() as db:
        assert db.get(TestCase, active_id).status == "needs_review"
        assert db.get(TestCase, stale_id).status == "needs_review"
        assert db.query(ReviewRecord).count() == 0

    real = client.post("/api/testcases/bulk-review", json={"ids": [active_id, stale_id], "action": "approve", "reviewer": "ui"})
    assert real.status_code == 200, real.text
    body = real.json()
    assert body["dry_run"] is False
    assert body["affected"] == 1
    assert body["skipped"] == 1
    assert body["ids"] == [active_id]
    assert body["needs_review"] == 2
    assert body["stale"] == 1
    with factory() as db:
        active = db.get(TestCase, active_id)
        assert active.status == "approved" and active.locked is True
        stale = db.get(TestCase, stale_id)
        assert stale.status == "needs_review"  # 跳过而不是改状态
        assert stale.locked is False and stale.stale is True
        recorded = [
            record.target_id
            for record in db.query(ReviewRecord)
            .filter(ReviewRecord.target_type == "test_case", ReviewRecord.action == "approve")
            .all()
        ]
        assert recorded == [active_id], "审计只写实际处理项"

    # 全选均为失效 → 全部跳过、零处理
    only_stale = client.post("/api/testcases/bulk-review", json={"ids": [stale_id], "action": "reject"})
    assert only_stale.status_code == 200, only_stale.text
    assert only_stale.json()["affected"] == 0
    assert only_stale.json()["skipped"] == 1
    assert only_stale.json()["ids"] == []


# ---------------------------------------------------------------------------
# GET /api/requirements · clarification_kind / clarification_status
# ---------------------------------------------------------------------------


def test_requirements_clarification_kind_filter(env):
    client, factory = env
    p1, doc1 = _new_project(factory, name="澄清项目一", doc_name="p1.md")
    p2, doc2 = _new_project(factory, name="澄清项目二", doc_name="p2.md")

    reqs = {
        "inc_needs_review": _add_requirement(factory, p1, doc1, "不一致-待复核", review_status="needs_review"),
        "dup_draft": _add_requirement(factory, p1, doc1, "重复-草稿", review_status="draft"),
        "amb_needs_review": _add_requirement(factory, p1, doc1, "歧义-待复核", review_status="needs_review"),
        "incomplete_stale": _add_requirement(factory, p1, doc1, "不完整-失效", review_status="draft", stale=True),
        "infeasible_draft": _add_requirement(factory, p1, doc1, "不可行-草稿", review_status="draft"),
        "general_needs_review": _add_requirement(factory, p1, doc1, "信息不足-待复核", review_status="needs_review"),
        "amb_resolved": _add_requirement(factory, p1, doc1, "歧义-已解决", review_status="draft"),
        "amb_closed": _add_requirement(factory, p1, doc1, "歧义-已关闭", review_status="draft"),
        "no_clarification": _add_requirement(factory, p1, doc1, "无质疑点", review_status="draft"),
        "inc_and_general_stale": _add_requirement(factory, p1, doc1, "不一致+信息不足-失效", review_status="needs_review", stale=True),
        "p2_inc": _add_requirement(factory, p2, doc2, "项目二-不一致", review_status="needs_review"),
    }
    _add_clarification(factory, reqs["inc_needs_review"], "inconsistency", "open")
    _add_clarification(factory, reqs["dup_draft"], "duplicate", "open")
    _add_clarification(factory, reqs["amb_needs_review"], "ambiguity", "open")
    _add_clarification(factory, reqs["incomplete_stale"], "incomplete", "open")
    _add_clarification(factory, reqs["infeasible_draft"], "infeasible", "open")
    _add_clarification(factory, reqs["general_needs_review"], "general", "open")
    _add_clarification(factory, reqs["amb_resolved"], "ambiguity", "resolved")
    _add_clarification(factory, reqs["amb_closed"], "ambiguity", "closed")
    _add_clarification(factory, reqs["inc_and_general_stale"], "inconsistency", "open")
    _add_clarification(factory, reqs["inc_and_general_stale"], "general", "open")
    _add_clarification(factory, reqs["p2_inc"], "inconsistency", "open")

    # 6 类 kind：默认只算 open（resolved/closed 不计）
    expected_by_kind = {
        "inconsistency": {"inc_needs_review", "inc_and_general_stale", "p2_inc"},
        "duplicate": {"dup_draft"},
        "ambiguity": {"amb_needs_review"},
        "incomplete": {"incomplete_stale"},
        "infeasible": {"infeasible_draft"},
        "general": {"general_needs_review", "inc_and_general_stale"},
    }
    for kind, names in expected_by_kind.items():
        got = _filter_ids(client, clarification_kind=kind)
        assert got == {reqs[name] for name in names}, f"clarification_kind={kind}"

    # 项目维度正交
    assert _filter_ids(client, clarification_kind="inconsistency", project_id=p1) == {
        reqs["inc_needs_review"],
        reqs["inc_and_general_stale"],
    }
    assert _filter_ids(client, clarification_kind="general", project_id=p2) == set()

    # 与 review_status / stale 正交（可叠加）
    assert _filter_ids(
        client,
        clarification_kind="inconsistency",
        review_status="needs_review",
        stale="false",
        project_id=p1,
    ) == {reqs["inc_needs_review"]}
    assert _filter_ids(client, clarification_kind="inconsistency", stale="true", project_id=p1) == {
        reqs["inc_and_general_stale"]
    }
    assert _filter_ids(client, clarification_kind="general", review_status="needs_review", stale="true") == {
        reqs["inc_and_general_stale"]
    }
    assert _filter_ids(client, clarification_kind="inconsistency", review_status="draft") == set()
    assert _filter_ids(client, clarification_kind="ambiguity", review_status="needs_review") == {
        reqs["amb_needs_review"]
    }

    # clarification_status：默认 open；all 放开；resolved/closed 精确
    assert _filter_ids(client, clarification_kind="ambiguity", clarification_status="all") == {
        reqs["amb_needs_review"],
        reqs["amb_resolved"],
        reqs["amb_closed"],
    }
    assert _filter_ids(client, clarification_kind="ambiguity", clarification_status="open") == {
        reqs["amb_needs_review"]
    }
    assert _filter_ids(client, clarification_kind="ambiguity", clarification_status="resolved") == {
        reqs["amb_resolved"]
    }
    assert _filter_ids(client, clarification_kind="ambiguity", clarification_status="closed") == {
        reqs["amb_closed"]
    }
    assert _filter_ids(client, clarification_kind="inconsistency", clarification_status="all") == {
        reqs["inc_needs_review"],
        reqs["inc_and_general_stale"],
        reqs["p2_inc"],
    }

    # 仅给 clarification_status（无 kind）：按「存在该 status 质疑点」筛选任意 kind，默认不改变无参行为
    assert _filter_ids(client, clarification_status="open", project_id=p1) == {
        reqs["inc_needs_review"],
        reqs["dup_draft"],
        reqs["amb_needs_review"],
        reqs["incomplete_stale"],
        reqs["infeasible_draft"],
        reqs["general_needs_review"],
        reqs["inc_and_general_stale"],
    }
    assert _filter_ids(client, clarification_status="all", project_id=p1) == {
        reqs["inc_needs_review"],
        reqs["dup_draft"],
        reqs["amb_needs_review"],
        reqs["incomplete_stale"],
        reqs["infeasible_draft"],
        reqs["general_needs_review"],
        reqs["amb_resolved"],
        reqs["amb_closed"],
        reqs["inc_and_general_stale"],
    }
    assert _filter_ids(client, project_id=p1) == {
        reqs["inc_needs_review"],
        reqs["dup_draft"],
        reqs["amb_needs_review"],
        reqs["incomplete_stale"],
        reqs["infeasible_draft"],
        reqs["general_needs_review"],
        reqs["amb_resolved"],
        reqs["amb_closed"],
        reqs["no_clarification"],
        reqs["inc_and_general_stale"],
    }

    # 非法值 → 400
    for params in (
        {"clarification_kind": "bogus"},
        {"clarification_kind": ""},
        {"clarification_kind": "inconsistency", "clarification_status": "bogus"},
        {"clarification_status": "bogus"},
    ):
        response = client.get("/api/requirements", params=params)
        assert response.status_code == 400, params


# ---------------------------------------------------------------------------
# 列表端点：字面 all = 不筛选（URL 全部视图约定；空串同样不筛选）
# ---------------------------------------------------------------------------


def test_list_endpoints_treat_all_filter_as_no_filter(env):
    client, factory = env
    p1, doc1 = _new_project(factory, name="all筛选项目", doc_name="all.md")

    # 需求：混合状态；duplicate open 质疑点分布在待复核/草稿/已通过/失效 4 条需求上
    r_needs = _add_requirement(factory, p1, doc1, "待复核-重复", review_status="needs_review")
    r_draft = _add_requirement(factory, p1, doc1, "草稿-重复", review_status="draft")
    r_approved = _add_requirement(factory, p1, doc1, "已通过-重复", review_status="approved")
    r_stale = _add_requirement(factory, p1, doc1, "失效-重复", review_status="needs_review", stale=True)
    r_other = _add_requirement(factory, p1, doc1, "歧义-不重复", review_status="draft")
    for rid in (r_needs, r_draft, r_approved, r_stale):
        _add_clarification(factory, rid, "duplicate", "open")
    _add_clarification(factory, r_other, "ambiguity", "open")

    # 测试点/用例：混合复核状态
    with factory() as db:
        point_a = TestPoint(
            project_id=p1, requirement_id=r_needs, title="点-待复核", source="requirement", review_status="needs_review"
        )
        point_b = TestPoint(
            project_id=p1, requirement_id=r_draft, title="点-草稿", source="requirement", review_status="draft"
        )
        point_c = TestPoint(
            project_id=p1, requirement_id=r_approved, title="点-已通过", source="requirement", review_status="approved"
        )
        db.add_all([point_a, point_b, point_c])
        db.flush()
        case_a = TestCase(
            project_id=p1, requirement_id=r_needs, test_point_id=point_a.id, name="用例-待复核", status="needs_review", case_type="functional"
        )
        case_b = TestCase(
            project_id=p1, requirement_id=r_draft, test_point_id=point_b.id, name="用例-草稿", status="draft", case_type="functional"
        )
        case_c = TestCase(
            project_id=p1, requirement_id=r_approved, test_point_id=point_c.id, name="用例-已通过", status="approved", case_type="functional"
        )
        db.add_all([case_a, case_b, case_c])
        db.commit()

    # ---- 需求：review_status=all / 空串 等同不传 ----
    base = client.get("/api/requirements", params={"project_id": p1, "size": 50}).json()
    assert base["total"] == 5
    for extra in ({"review_status": "all"}, {"review_status": ""}):
        response = client.get("/api/requirements", params={"project_id": p1, "size": 50, **extra})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == base["total"] == 5, extra
        assert {item["id"] for item in body["items"]} == {item["id"] for item in base["items"]}, extra
    # 非 all 仍按字面过滤；非法值行为保持现状（200，不新增 400）
    needs = client.get("/api/requirements", params={"project_id": p1, "review_status": "needs_review", "size": 50}).json()
    assert needs["total"] == 2 and {item["id"] for item in needs["items"]} == {r_needs, r_stale}
    bogus = client.get("/api/requirements", params={"project_id": p1, "review_status": "not-a-status", "size": 50})
    assert bogus.status_code == 200 and bogus.json()["total"] == 0

    # 「全部视图 + 质疑点类型」口径：review_status=all&clarification_kind=duplicate == 仅 kind 筛选（造数 4 条）
    dup_only = client.get("/api/requirements", params={"project_id": p1, "clarification_kind": "duplicate", "size": 50}).json()
    dup_all = client.get(
        "/api/requirements",
        params={"project_id": p1, "review_status": "all", "clarification_kind": "duplicate", "size": 50},
    ).json()
    assert dup_only["total"] == dup_all["total"] == 4
    assert {item["id"] for item in dup_only["items"]} == {r_needs, r_draft, r_approved, r_stale}
    assert {item["id"] for item in dup_all["items"]} == {r_needs, r_draft, r_approved, r_stale}
    # 对照：needs_review + duplicate 只命中待复核的 2 条（含失效 1 条），证明 all 未偷偷过滤状态
    dup_needs = client.get(
        "/api/requirements",
        params={"project_id": p1, "review_status": "needs_review", "clarification_kind": "duplicate", "size": 50},
    ).json()
    assert dup_needs["total"] == 2 and {item["id"] for item in dup_needs["items"]} == {r_needs, r_stale}
    # clarification_kind=all 视作不筛选
    kind_all = client.get(
        "/api/requirements",
        params={"project_id": p1, "review_status": "all", "clarification_kind": "all", "size": 50},
    )
    assert kind_all.status_code == 200, kind_all.text
    assert kind_all.json()["total"] == base["total"] == 5

    # ---- 测试点：review_status=all / 空串 等同不传 ----
    p_base = client.get("/api/testpoints", params={"project_id": p1, "size": 50}).json()
    assert p_base["total"] == 3
    for extra in ({"review_status": "all"}, {"review_status": ""}):
        response = client.get("/api/testpoints", params={"project_id": p1, "size": 50, **extra})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == p_base["total"] == 3, extra
        assert {item["id"] for item in body["items"]} == {item["id"] for item in p_base["items"]}, extra
    p_needs = client.get("/api/testpoints", params={"project_id": p1, "review_status": "needs_review", "size": 50}).json()
    assert p_needs["total"] == 1 and p_needs["items"][0]["review_status"] == "needs_review"

    # ---- 用例：status=all / 空串 等同不传 ----
    c_base = client.get("/api/testcases", params={"project_id": p1, "size": 50}).json()
    assert c_base["total"] == 3
    for extra in ({"status": "all"}, {"status": ""}):
        response = client.get("/api/testcases", params={"project_id": p1, "size": 50, **extra})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == c_base["total"] == 3, extra
        assert {item["id"] for item in body["items"]} == {item["id"] for item in c_base["items"]}, extra
    c_needs = client.get("/api/testcases", params={"project_id": p1, "status": "needs_review", "size": 50}).json()
    assert c_needs["total"] == 1 and c_needs["items"][0]["status"] == "needs_review"


# ---------------------------------------------------------------------------
# 行徽标 pending_clarification_count 纳入 general；summary 仍只 5 kind
# ---------------------------------------------------------------------------


def test_requirement_badge_counts_general_but_summary_keeps_five_kinds(env):
    client, factory = env
    project_id, doc_id = _new_project(factory)
    r1 = _add_requirement(factory, project_id, doc_id, "混合质疑点", review_status="needs_review")
    r2 = _add_requirement(factory, project_id, doc_id, "仅通用澄清", review_status="draft")
    with factory() as db:
        db.add_all(
            [
                Clarification(requirement_id=r1, kind="general", question="通用1", reason=""),
                Clarification(requirement_id=r1, kind="general", question="通用2", reason=""),
                Clarification(requirement_id=r1, kind="incomplete", question="不完整", reason=""),
                Clarification(requirement_id=r1, kind="ambiguity", question="已解决", reason="", status="resolved"),
                Clarification(requirement_id=r1, kind="duplicate", question="已关闭", reason="", status="closed"),
                Clarification(requirement_id=r2, kind="general", question="仅通用", reason=""),
            ]
        )
        db.commit()

    listed = client.get("/api/requirements", params={"project_id": project_id, "size": 50})
    assert listed.status_code == 200, listed.text
    counts = {item["id"]: item["pending_clarification_count"] for item in listed.json()["items"]}
    assert counts[r1] == 3, "徽标 = 6 类 open（2 general + 1 incomplete），排除 resolved/closed"
    assert counts[r2] == 1, "仅 general 也计入徽标"

    detail = client.get(f"/api/requirements/{r1}")
    assert detail.status_code == 200
    assert detail.json()["requirement"]["pending_clarification_count"] == 3

    # /api/clarifications/summary 保持只 5 kind：general 不进 pending/by_kind
    summary = client.get("/api/clarifications/summary", params={"project_id": project_id})
    assert summary.status_code == 200
    body = summary.json()
    assert body["pending"] == 1, "summary 仍只统计 5 kind：仅 incomplete 1 条"
    assert body["by_kind"] == {"incomplete": 1}
    assert body["by_kind"].get("general", 0) == 0


# ---------------------------------------------------------------------------
# GET /api/review-records?lite=1
# ---------------------------------------------------------------------------


def _review_record(target_type, target_id, action, *, before, after, reviewer="ui", reason=""):
    return ReviewRecord(
        target_type=target_type,
        target_id=target_id,
        action=action,
        before=before,
        after=after,
        reviewer=reviewer,
        reason=reason,
    )


def test_review_records_lite_shape_and_name_fallback(env):
    client, factory = env
    with factory() as db:
        db.add_all(
            [
                # after 只有其它字段（无 name/title）→ 回退 before.title
                _review_record("requirement", 101, "approve", before={"title": "需求标题回退"}, after={"review_status": "approved"}, reason="通过"),
                # after.name 优先
                _review_record("e2e_scenario", 102, "update", before={"name": "旧场景名"}, after={"name": "新场景名"}, reason="改名"),
                # after.title 优先
                _review_record("test_point", 103, "update", before={"title": "旧点标题"}, after={"title": "新点标题"}, reason="改标题"),
                # 两边都没有名称 → 空串（不编造）
                _review_record("test_case", 104, "restore", before={}, after={"stale": False}, reason="恢复"),
                # after.name 为空串视作无名称 → 回退 before.name
                _review_record("e2e_scenario", 105, "approve", before={"name": "回退名"}, after={"name": "", "status": "approved"}),
            ]
        )
        db.commit()

    lite = client.get("/api/review-records", params={"lite": "1", "limit": 10})
    assert lite.status_code == 200, lite.text
    rows = lite.json()
    assert len(rows) == 5
    lite_keys = {"id", "target_type", "target_id", "action", "reason", "created_at", "name"}
    for row in rows:
        assert set(row.keys()) == lite_keys
        assert "before" not in row and "after" not in row
        assert "reviewer" not in row, "lite 不返回 reviewer（减少载荷）"
    by_target = {row["target_id"]: row for row in rows}
    assert by_target[101]["name"] == "需求标题回退"
    assert by_target[102]["name"] == "新场景名"
    assert by_target[103]["name"] == "新点标题"
    assert by_target[104]["name"] == ""
    assert by_target[105]["name"] == "回退名"
    assert by_target[101]["reason"] == "通过"
    assert rows[0]["target_id"] == 105, "按 id 倒序（最新在前）"

    # target_type / target_id / limit 与 lite 兼容
    filtered = client.get(
        "/api/review-records", params={"target_type": "e2e_scenario", "target_id": 102, "lite": "true"}
    )
    assert filtered.status_code == 200
    filtered_rows = filtered.json()
    assert [row["target_id"] for row in filtered_rows] == [102]
    assert set(filtered_rows[0].keys()) == lite_keys

    # 非 lite（默认）响应保持原样：字段集合不变，不额外加 name
    default = client.get("/api/review-records", params={"limit": 10})
    assert default.status_code == 200
    default_rows = default.json()
    assert len(default_rows) == 5
    original_keys = {"id", "target_type", "target_id", "action", "before", "after", "reviewer", "reason", "created_at"}
    for row in default_rows:
        assert set(row.keys()) == original_keys
        assert "name" not in row
    assert default_rows[0]["target_id"] == 105


# ---------------------------------------------------------------------------
# GET /api/review-records?offset= 可选只读分页（方案 63）
# ---------------------------------------------------------------------------


def _seed_review_records(factory):
    """造 5 条审计记录（3 条 e2e_scenario + 2 条 requirement），返回按创建顺序的 [id...]。"""
    with factory() as db:
        records = [
            _review_record("e2e_scenario", 201, "create", before={"name": "场景一"}, after={"name": "场景一"}),
            _review_record("requirement", 301, "approve", before={}, after={"review_status": "approved"}, reason="通过"),
            _review_record("e2e_scenario", 202, "update", before={"name": "场景二旧"}, after={"name": "场景二新"}, reason="改名"),
            _review_record("e2e_scenario", 203, "edit", before={"name": "场景三"}, after={"name": "场景三"}),
            _review_record("requirement", 302, "update", before={"title": "需求旧"}, after={"title": "需求新"}, reason="改标题"),
        ]
        db.add_all(records)
        db.commit()
        return [record.id for record in records]


def test_review_records_offset_pagination_and_default_unchanged(env):
    client, factory = env
    ids = _seed_review_records(factory)
    desc_ids = list(reversed(ids))
    original_keys = {"id", "target_type", "target_id", "action", "before", "after", "reviewer", "reason", "created_at"}
    lite_keys = {"id", "target_type", "target_id", "action", "reason", "created_at", "name"}

    # ---- 默认行为不变：不传 offset / limit 与旧版一致（5 条、id 倒序、字段不变） ----
    default = client.get("/api/review-records", params={"limit": 10})
    assert default.status_code == 200, default.text
    default_rows = default.json()
    assert [row["id"] for row in default_rows] == desc_ids, "按 id 倒序（最新在前）"
    for row in default_rows:
        assert set(row.keys()) == original_keys
        assert "name" not in row
    no_params = client.get("/api/review-records")
    assert no_params.status_code == 200, no_params.text
    assert no_params.json() == default_rows, "默认 limit=50 返回全部 5 条，与显式 limit=10 结果一致"
    assert [row["id"] for row in no_params.json()] == desc_ids

    # offset=0 显式传参与不传完全等价（响应逐字段一致）
    explicit_zero = client.get("/api/review-records", params={"limit": 10, "offset": 0})
    assert explicit_zero.status_code == 200, explicit_zero.text
    assert explicit_zero.json() == default_rows

    # 负数/越界下限：offset 按 0 处理（不报错、不跳过记录）
    for bad in (-1, -5, -999):
        negative = client.get("/api/review-records", params={"limit": 10, "offset": bad})
        assert negative.status_code == 200, negative.text
        assert negative.json() == default_rows, f"offset={bad} 应按 0 处理"
    negative_page = client.get("/api/review-records", params={"limit": 2, "offset": -10})
    assert [row["id"] for row in negative_page.json()] == desc_ids[:2]

    # ---- offset + limit 分页：offset=2&limit=2 返回下两页，不重不漏 ----
    page1 = client.get("/api/review-records", params={"limit": 2, "offset": 0})
    page2 = client.get("/api/review-records", params={"limit": 2, "offset": 2})
    page3 = client.get("/api/review-records", params={"limit": 2, "offset": 4})
    page4 = client.get("/api/review-records", params={"limit": 2, "offset": 6})
    for page in (page1, page2, page3, page4):
        assert page.status_code == 200, page.text
    assert [row["id"] for row in page1.json()] == desc_ids[0:2]
    assert [row["id"] for row in page2.json()] == desc_ids[2:4], "offset=2&limit=2 应恰好返回第 3、4 条（倒序）"
    assert [row["id"] for row in page3.json()] == desc_ids[4:5]
    assert page4.json() == [], "offset 越界（=总数）返回 []"
    traversed = [row["id"] for page in (page1, page2, page3) for row in page.json()]
    assert traversed == desc_ids, "逐页拼接应等于全量倒序"
    assert len(set(traversed)) == len(ids), "分页不重不漏"
    for page in (page1, page2, page3):
        for row in page.json():
            assert set(row.keys()) == original_keys, "带 offset 的非 lite 响应字段不变"

    # offset 单独使用（不传 limit，默认 50）同样生效
    tail = client.get("/api/review-records", params={"offset": 3})
    assert tail.status_code == 200, tail.text
    assert [row["id"] for row in tail.json()] == desc_ids[3:]

    # 越界 offset → []（非 lite / lite 均如此）
    for offset in (len(ids), len(ids) + 1, 10**6):
        for extra in ({}, {"lite": "1"}):
            empty = client.get("/api/review-records", params={"limit": 200, "offset": offset, **extra})
            assert empty.status_code == 200, empty.text
            assert empty.json() == [], f"offset={offset} extra={extra}"

    # ---- 与 target_type / target_id 过滤组合：先过滤再 offset 再 limit ----
    scenario_rows = client.get("/api/review-records", params={"target_type": "e2e_scenario"}).json()
    assert [row["target_id"] for row in scenario_rows] == [203, 202, 201]
    scenario_page = client.get(
        "/api/review-records", params={"target_type": "e2e_scenario", "limit": 2, "offset": 1}
    )
    assert scenario_page.status_code == 200, scenario_page.text
    scenario_page_rows = scenario_page.json()
    assert [row["target_id"] for row in scenario_page_rows] == [202, 201], "target_type 过滤后按第 2 页取"
    assert all(row["target_type"] == "e2e_scenario" for row in scenario_page_rows)
    assert set(scenario_page_rows[0].keys()) == original_keys

    single = client.get(
        "/api/review-records", params={"target_type": "e2e_scenario", "target_id": 203, "offset": 0}
    ).json()
    assert [row["target_id"] for row in single] == [203]
    single_tail = client.get(
        "/api/review-records", params={"target_type": "e2e_scenario", "target_id": 203, "offset": 1}
    )
    assert single_tail.status_code == 200, single_tail.text
    assert single_tail.json() == []

    # ---- 与 lite 组合：字段集合/name 回退不变，offset 生效 ----
    lite_default = client.get("/api/review-records", params={"lite": "1", "limit": 10})
    assert lite_default.status_code == 200, lite_default.text
    lite_zero = client.get("/api/review-records", params={"lite": "1", "limit": 10, "offset": 0})
    assert lite_zero.json() == lite_default.json(), "lite 下 offset=0 与不传等价"
    lite_rows = lite_default.json()
    assert [row["id"] for row in lite_rows] == desc_ids
    assert [row["name"] for row in lite_rows] == ["需求新", "场景三", "场景二新", "", "场景一"]
    for row in lite_rows:
        assert set(row.keys()) == lite_keys
        assert "before" not in row and "after" not in row and "reviewer" not in row

    lite_page = client.get("/api/review-records", params={"lite": "1", "limit": 2, "offset": 2})
    assert lite_page.status_code == 200, lite_page.text
    lite_page_rows = lite_page.json()
    assert [row["id"] for row in lite_page_rows] == desc_ids[2:4]
    assert [row["name"] for row in lite_page_rows] == ["场景二新", ""], "lite + offset 的 name 提取与排序不变"
    for row in lite_page_rows:
        assert set(row.keys()) == lite_keys

    lite_filtered = client.get(
        "/api/review-records",
        params={"target_type": "e2e_scenario", "lite": "true", "limit": 1, "offset": 2},
    )
    assert lite_filtered.status_code == 200, lite_filtered.text
    lite_filtered_rows = lite_filtered.json()
    assert [row["target_id"] for row in lite_filtered_rows] == [201]
    assert set(lite_filtered_rows[0].keys()) == lite_keys


def test_review_records_limit_cap_stays_200_and_full_history_reachable(env):
    client, factory = env
    total = 205
    with factory() as db:
        db.add_all(
            [
                _review_record(
                    "e2e_scenario",
                    1000 + index,
                    "edit",
                    before={"name": f"场景{index}"},
                    after={"name": f"场景{index}"},
                )
                for index in range(total)
            ]
        )
        db.commit()
        all_ids_desc = [row.id for row in db.query(ReviewRecord).order_by(ReviewRecord.id.desc()).all()]
    assert len(all_ids_desc) == total

    # limit 上限仍为 200：即使传 limit=500 也最多 200 条
    first = client.get("/api/review-records", params={"limit": 500})
    assert first.status_code == 200, first.text
    first_rows = first.json()
    assert len(first_rows) == 200, "limit 上限仍 200"
    assert [row["id"] for row in first_rows] == all_ids_desc[:200]

    # 默认不传 limit → 仍为 50（默认行为不变）
    default = client.get("/api/review-records")
    assert default.status_code == 200, default.text
    assert len(default.json()) == 50
    assert [row["id"] for row in default.json()] == all_ids_desc[:50]

    # 完整历史可翻完（场景：347 条、limit≤200、无 offset 时只能取前 200）：200 + 5，不重不漏
    pages = []
    for offset in (0, 200):
        page = client.get("/api/review-records", params={"limit": 500, "offset": offset})
        assert page.status_code == 200, page.text
        rows = page.json()
        assert [row["id"] for row in rows] == all_ids_desc[offset : offset + 200], f"offset={offset}"
        pages.extend(row["id"] for row in rows)
    assert pages == all_ids_desc, "两页拼接覆盖全部 205 条且顺序为 id 倒序"
    assert len(set(pages)) == total, "不重不漏"

    # 越界 offset（=总数 / 超过总数）→ []
    for offset in (total, total + 1, 10**6):
        edge = client.get("/api/review-records", params={"limit": 200, "offset": offset})
        assert edge.status_code == 200, edge.text
        assert edge.json() == [], f"offset={offset}"

    # lite + offset 同样可读尾部 5 条，字段与 lite 契约不变
    lite_tail = client.get("/api/review-records", params={"limit": 500, "lite": "1", "offset": 200})
    assert lite_tail.status_code == 200, lite_tail.text
    lite_rows = lite_tail.json()
    assert len(lite_rows) == 5
    assert [row["id"] for row in lite_rows] == all_ids_desc[200:]
    for row in lite_rows:
        assert set(row.keys()) == {"id", "target_type", "target_id", "action", "reason", "created_at", "name"}

    # 过滤 + offset：205 条均为 e2e_scenario，offset=203 返回最后 2 条
    filtered_tail = client.get(
        "/api/review-records", params={"target_type": "e2e_scenario", "limit": 10, "offset": 203}
    )
    assert filtered_tail.status_code == 200, filtered_tail.text
    assert [row["id"] for row in filtered_tail.json()] == all_ids_desc[203:]


# ---------------------------------------------------------------------------
# 文档接口：GET /documents 扩展 + 文档详情 project_id
# ---------------------------------------------------------------------------


def test_documents_list_filter_and_extended_fields(env):
    client, factory = env
    with factory() as db:
        p1 = Project(name="文档项目甲")
        p2 = Project(name="文档项目乙")
        db.add_all([p1, p2])
        db.flush()
        created = datetime(2026, 12, 14, 10, 0, 0)
        d1 = Document(
            project_id=p1.id,
            name="甲-prd.md",
            doc_type="markdown",
            content_hash=uuid.uuid4().hex,
            raw="",
            size_bytes=1234,
            created_at=created,
            version=2,
        )
        d2 = Document(
            project_id=p2.id,
            name="乙-oa.yaml",
            doc_type="openapi",
            content_hash=uuid.uuid4().hex,
            raw="",
            size_bytes=2048,
        )
        d3 = Document(
            project_id=None,
            name="未归属.md",
            doc_type="markdown",
            content_hash=uuid.uuid4().hex,
            raw="",
            size_bytes=10,
        )
        d4 = Document(
            project_id=p1.id,
            name="已删.md",
            doc_type="markdown",
            content_hash=uuid.uuid4().hex,
            raw="",
            size_bytes=99,
            deleted_at=datetime.utcnow(),
        )
        db.add_all([d1, d2, d3, d4])
        db.flush()
        db.add_all(
            [
                Requirement(document_id=d1.id, project_id=p1.id, title="d1-保留"),
                Requirement(document_id=d1.id, project_id=p1.id, title="d1-已删", deleted_at=datetime.utcnow()),
                Requirement(document_id=d2.id, project_id=p2.id, title="d2-保留"),
            ]
        )
        db.commit()
        p1_id, p2_id = p1.id, p2.id
        d1_id, d2_id, d3_id, d4_id = d1.id, d2.id, d3.id, d4.id

    all_rows = client.get("/api/documents")
    assert all_rows.status_code == 200, all_rows.text
    rows = all_rows.json()
    ids = [row["id"] for row in rows]
    assert ids == [d3_id, d2_id, d1_id], "按 id 倒序且排除软删文档"
    assert d4_id not in ids

    by_id = {row["id"]: row for row in rows}
    d1_row = by_id[d1_id]
    # 原字段保留
    for key in ("id", "name", "doc_type", "version", "specs", "diagnosis"):
        assert key in d1_row
    # 扩展字段
    assert d1_row["size_bytes"] == 1234
    assert d1_row["created_at"].startswith("2026-12-14T10:00:00")
    assert d1_row["project_id"] == p1_id
    assert d1_row["project_name"] == "文档项目甲"
    assert d1_row["specs"] == 0
    assert d1_row["version"] == 2
    assert d1_row["requirement_count"] == 1, "需求计数排除软删需求"

    assert by_id[d2_id]["project_id"] == p2_id
    assert by_id[d2_id]["project_name"] == "文档项目乙"
    assert by_id[d2_id]["size_bytes"] == 2048
    assert by_id[d2_id]["requirement_count"] == 1

    assert by_id[d3_id]["project_id"] is None
    assert by_id[d3_id]["project_name"] == ""
    assert by_id[d3_id]["requirement_count"] == 0

    # project_id=0 / None = 全部项目
    assert [row["id"] for row in client.get("/api/documents", params={"project_id": 0}).json()] == ids
    # >0 = 该项目
    p1_rows = client.get("/api/documents", params={"project_id": p1_id}).json()
    assert [row["id"] for row in p1_rows] == [d1_id]
    assert all(row["project_id"] == p1_id for row in p1_rows)
    p2_rows = client.get("/api/documents", params={"project_id": p2_id}).json()
    assert [row["id"] for row in p2_rows] == [d2_id]
    # 不存在/已删项目 → 空列表
    assert client.get("/api/documents", params={"project_id": 999999}).json() == []


def test_document_brief_and_create_include_project_id(env):
    client, factory = env
    project_id, doc_id = _new_project(factory, name="详情项目", doc_name="详情.md")

    detail = client.get(f"/api/documents/{doc_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["project_id"] == project_id
    # 原有字段保留
    for key in ("document_id", "cache_hit", "name", "doc_type", "version", "size_bytes", "specs", "diagnosis", "meta"):
        assert key in body

    # 创建/上传路径同样返回 project_id（供任务项目解析）
    created = client.post(
        "/api/documents/raw",
        json={"name": "新文档.md", "raw": "# 员工管理\n- 新增员工\n", "project_id": project_id},
    )
    assert created.status_code == 200, created.text
    assert created.json()["project_id"] == project_id
    created_id = created.json()["document_id"]
    assert client.get(f"/api/documents/{created_id}").json()["project_id"] == project_id

    unowned = client.post("/api/documents/raw", json={"name": "无归属.md", "raw": "# 采购管理\n- 提交申请\n"})
    assert unowned.status_code == 200, unowned.text
    assert unowned.json()["project_id"] is None
    assert client.get(f"/api/documents/{unowned.json()['document_id']}").json()["project_id"] is None
