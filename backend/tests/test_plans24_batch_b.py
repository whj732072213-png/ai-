"""docs/plans/24 B 批 + §2 后端契约测试：

- 文档列表 requirement_count 口径（排除软删、含 stale）
- 测试点批量审核跳过失效（通过/驳回均跳过，affected/skipped 实际数）
- 需求详情 split_into（未软删子需求含 stale 标记）
- Excel 导出附件流 + 计数响应头 + 筛选口径一致（skipped_stale 与主查询同筛）
- resplit reopen：受保护需求显式「重新开放并拆分」（预览放行/提交审计 resplit_reopen/受保护子需求阻止替换）
"""

import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import (
    Document,
    DocumentVersion,
    Evidence,
    Requirement,
    ReviewRecord,
    TestCase,
    TestPoint,
)
from app.requirement import service as requirement_service
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult

PRD = "# 员工管理\n\n员工提交入职申请，主管审批通过后创建账号。\n\n金额超过 5000 元需总监审批。\n"
QUOTE_1 = "员工提交入职申请"
QUOTE_2 = "主管审批通过后创建账号"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    # 隔离正式存储：本文件调用 /api/testcases/export-excel 的落盘根目录改到 pytest 临时目录。
    import app.casegen.exporter as exporter_module

    monkeypatch.setattr(exporter_module, "STORAGE_ROOT", (tmp_path / "storage").resolve())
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


def _seed_doc_requirement(env, *, locked: bool = False, stale: bool = False, deleted: bool = False):
    """在 doc+version 上建一条带证据的需求，返回 (client, doc_id, req_id)。"""
    client, session_factory = env
    with session_factory() as db:
        document, _ = ingest_document(db, "prd-plans24.md", PRD)
        version = (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.id.desc())
            .first()
        )
        requirement = Requirement(
            project_id=document.project_id,
            document_id=document.id,
            document_version_id=version.id,
            module_name="模块",
            title="员工入职审批",
            description="员工提交入职申请，主管审批通过后创建账号。",
            review_status="draft",
            reasoning_type="explicit",
            fingerprint=f"fp-{locked}-{stale}-{deleted}",
            locked=locked,
            stale=stale,
        )
        db.add(requirement)
        db.flush()
        db.add(
            Evidence(
                project_id=document.project_id,
                document_id=document.id,
                document_version_id=version.id,
                target_type="requirement",
                target_id=requirement.id,
                section="员工管理",
                quote=QUOTE_1,
            )
        )
        if deleted:
            requirement.deleted_at = None  # 占位，下面真正软删
            db.flush()
            from datetime import datetime

            requirement.deleted_at = datetime.utcnow()
        db.commit()
        return client, document.id, requirement.id


# ---------------------------------------------------------------- A3 文档计数

def test_list_project_documents_requirement_count_scope(env):
    client, session_factory = env
    with session_factory() as db:
        from app.models import Project

        project = Project(name="plans24-计数口径")
        db.add(project)
        db.flush()
        document, _ = ingest_document(db, "prd-count.md", PRD, project_id=project.id)
        req_live = Requirement(project_id=document.project_id, document_id=document.id, title="活需求")
        req_stale = Requirement(project_id=document.project_id, document_id=document.id, title="失效需求", stale=True)
        req_deleted = Requirement(project_id=document.project_id, document_id=document.id, title="软删需求")
        db.add_all([req_live, req_stale, req_deleted])
        db.flush()
        from datetime import datetime

        req_deleted.deleted_at = datetime.utcnow()
        db.commit()
        project_id = document.project_id

    response = client.get(f"/api/projects/{project_id}/documents")
    assert response.status_code == 200
    item = next(row for row in response.json() if row["id"] == document.id)
    # 口径：排除软删、包含 stale，与一致性分析输入一致
    assert item["requirement_count"] == 2


# ---------------------------------------------------------------- B2 批量审核跳过失效

@pytest.mark.parametrize("action", ["approve", "reject"])
def test_bulk_review_points_skips_stale(env, action):
    client, session_factory = env
    with session_factory() as db:
        point_active = TestPoint(title="有效测试点", requirement_id=None)
        point_stale = TestPoint(title="失效测试点", requirement_id=None, stale=True, review_status="draft")
        db.add_all([point_active, point_stale])
        db.commit()
        ids = [point_active.id, point_stale.id]

    response = client.post("/api/testpoints/bulk-review", json={"ids": ids, "action": action})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["affected"] == 1
    assert body["skipped"] == 1
    with session_factory() as db:
        stale_point = db.get(TestPoint, point_stale.id)
        assert stale_point.review_status == "draft", "失效条目不得被通过/驳回"
        active_point = db.get(TestPoint, point_active.id)
        expected = "approved" if action == "approve" else "rejected"
        assert active_point.review_status == expected


# ---------------------------------------------------------------- B1 split_into 详情

def test_requirement_detail_returns_split_children_with_stale(env):
    client, session_factory = env
    with session_factory() as db:
        document, _ = ingest_document(db, "prd-split.md", PRD)
        source = Requirement(project_id=document.project_id, document_id=document.id, title="源需求", meta={"split_into": [0]})
        db.add(source)
        db.flush()
        child_live = Requirement(
            project_id=document.project_id, document_id=document.id, title="子需求活",
            meta={"split_from": source.id}, review_status="needs_review",
        )
        child_stale = Requirement(
            project_id=document.project_id, document_id=document.id, title="子需求失效",
            meta={"split_from": source.id}, review_status="approved", stale=True,
        )
        child_deleted = Requirement(
            project_id=document.project_id, document_id=document.id, title="子需求已删",
            meta={"split_from": source.id},
        )
        db.add_all([child_live, child_stale, child_deleted])
        db.flush()
        from datetime import datetime

        child_deleted.deleted_at = datetime.utcnow()
        db.commit()
        source_id = source.id

    response = client.get(f"/api/requirements/{source_id}")
    assert response.status_code == 200, response.text
    split_into = response.json()["requirement"]["split_into"]
    titles = {item["title"]: item for item in split_into}
    assert set(titles) == {"子需求活", "子需求失效"}, "只返回未软删子需求"
    assert titles["子需求活"]["review_status"] == "needs_review"
    assert titles["子需求失效"]["stale"] is True


# ---------------------------------------------------------------- B4 Excel 附件流

def _seed_export_cases(db, *, stale: bool = False, project_id: int = 1, requirement_id: int | None = None):
    point = TestPoint(title=f"点-{stale}", requirement_id=requirement_id)
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id,
        requirement_id=requirement_id,
        project_id=project_id,
        name=f"用例-{stale}",
        case_type="functional",
        status="approved",
        stale=stale,
    )
    db.add(case)
    db.commit()
    return case


def test_export_excel_attachment_with_count_headers(env):
    client, session_factory = env
    with session_factory() as db:
        _seed_export_cases(db, stale=False, project_id=7)
        _seed_export_cases(db, stale=True, project_id=7)
        _seed_export_cases(db, stale=False, project_id=8)

    response = client.post("/api/testcases/export-excel", json={"project_id": 7, "case_type": "functional"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "attachment" in response.headers.get("content-disposition", "")
    assert ".xlsx" in response.headers["content-disposition"]
    assert response.headers["x-export-count"] == "1", "只导出非失效用例"
    assert response.headers["x-export-skipped"] == "1", "跳过数必须与项目筛选同口径"
    assert response.content[:2] == b"PK", "应返回 xlsx 附件流"


def test_export_excel_requirement_filter_applies_to_skipped(env):
    client, session_factory = env
    with session_factory() as db:
        _seed_export_cases(db, stale=False, project_id=9, requirement_id=101)
        _seed_export_cases(db, stale=True, project_id=9, requirement_id=101)
        _seed_export_cases(db, stale=True, project_id=9, requirement_id=102)

    response = client.post(
        "/api/testcases/export-excel", json={"project_id": 9, "case_type": "functional", "requirement_id": 101}
    )
    assert response.status_code == 200, response.text
    assert response.headers["x-export-count"] == "1"
    assert response.headers["x-export-skipped"] == "1", "需求筛选必须同时作用于跳过统计"


def test_export_excel_ignores_client_output_path(env):
    """B4：不接受客户端任意路径——schema 无 output 字段，传了也被忽略，文件名由服务端生成。"""
    client, session_factory = env
    with session_factory() as db:
        _seed_export_cases(db, stale=False, project_id=10)
    response = client.post("/api/testcases/export-excel", json={"project_id": 10, "output": "/etc/passwd"})
    assert response.status_code == 200, response.text
    disposition = response.headers["content-disposition"]
    assert "testcases_" in disposition, "文件名必须由服务端生成"


# ---------------------------------------------------------------- §2 重新开放并拆分

def _candidates():
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="模块", title="子需求A", description="A", reasoning_type="explicit",
                confidence=0.9, evidence=[ExtractedEvidence(quote=QUOTE_1)],
            ),
            ExtractedRequirement(
                module_name="模块", title="子需求B", description="B", reasoning_type="explicit",
                confidence=0.9, evidence=[ExtractedEvidence(quote=QUOTE_2)],
            ),
        ]
    )


def test_resplit_refuses_protected_without_reopen(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed_doc_requirement(env, locked=True)
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.json()["ok"] is False and "重新开放并拆分" in response.json()["error"]


def test_resplit_reopen_preview_and_commit(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed_doc_requirement(env, locked=True, stale=False)

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates(), None))
    preview = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True, "reopen": True})
    assert preview.json()["ok"] is True, "reopen 预览必须放行受保护需求"

    commit = client.post(
        f"/api/requirements/{requirement_id}/resplit?wait=true",
        json={"dry_run": False, "reopen": True, "note": "人工确认重新开放"},
    )
    assert commit.json()["ok"] is True
    with session_factory() as db:
        source = db.get(Requirement, requirement_id)
        assert source.stale is True
        record = (
            db.query(ReviewRecord)
            .filter(ReviewRecord.target_type == "requirement", ReviewRecord.target_id == requirement_id)
            .order_by(ReviewRecord.id.desc())
            .first()
        )
        assert record.action == "resplit_reopen", "受保护需求重新开放拆分必须走专用审计动作"
        children = [
            row
            for row in db.query(Requirement)
            .filter(Requirement.document_id == document_id, Requirement.deleted_at.is_(None))
            .all()
            if (row.meta or {}).get("split_from") == requirement_id
        ]
        assert len(children) == 2
        assert all(child.review_status == "needs_review" for child in children), "新子需求必须待复核"


def test_resplit_reopen_blocked_by_protected_children(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed_doc_requirement(env, locked=True)
    with session_factory() as db:
        protected_child = Requirement(
            project_id=1, document_id=document_id, title="受保护子需求",
            meta={"split_from": requirement_id}, locked=True,
        )
        db.add(protected_child)
        db.commit()

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates(), None))
    commit = client.post(
        f"/api/requirements/{requirement_id}/resplit?wait=true", json={"dry_run": False, "reopen": True}
    )
    assert commit.json()["ok"] is False
    assert "历史拆分结果" in commit.json()["error"], "历史子需求含受保护资产必须阻止替换"
