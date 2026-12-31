import json
import pathlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen import functional, generator
from app.core import crypto
from app.core.db import Base, get_db
from app.main import app
from app.requirement import extractor
from app.testpoint import llm_semantic, requirement_rules

PRD = """# 员工入职管理

## 需求说明
员工提交入职申请，填写姓名、工号、入职日期，提交后由 HR 审批。
审批通过后才能创建员工账号。审批驳回则流程结束。
每人只能提交一次有效申请，重复提交会被拒绝。
入职日期必须在一个月以内，超过范围不允许提交。
"""

REQUIREMENTS_JSON = json.dumps(
    {
        "requirements": [
            {
                "module_name": "员工入职",
                "title": "员工入职申请",
                "description": "员工填写姓名、工号、入职日期提交入职申请，HR 审批通过后创建员工账号。",
                "preconditions": ["员工账号已存在"],
                "postconditions": ["入职申请已提交"],
                "priority": "P1",
                "confidence": 0.9,
                "reasoning_type": "explicit",
                "rules": [
                    {
                        "name": "审批通过后才能创建账号",
                        "description": "只有 HR 审批通过的申请才能创建员工账号",
                        "rule_type": "state",
                        "is_explicit": True,
                        "needs_confirmation": False,
                        "reasoning_type": "explicit",
                        "evidence": [
                            {"quote": "审批通过后才能创建员工账号", "section": "需求说明", "page": None, "paragraph": None}
                        ],
                    },
                    {
                        "name": "每人只能提交一次有效申请",
                        "description": "重复提交不产生重复数据",
                        "rule_type": "business",
                        "is_explicit": True,
                        "needs_confirmation": False,
                        "reasoning_type": "explicit",
                        "evidence": [
                            {"quote": "重复提交会被拒绝", "section": "需求说明", "page": None, "paragraph": None}
                        ],
                    },
                ],
                "evidence": [
                    {"quote": "审批通过后才能创建员工账号", "section": "需求说明", "page": None, "paragraph": None}
                ],
                "clarifications": [],
            }
        ]
    },
    ensure_ascii=False,
)

POINTS_JSON = json.dumps(
    {
        "points": [
            {
                "title": "审批通过后创建员工账号",
                "description": "HR 审批通过后自动创建账号",
                "priority": "P1",
                "category": "state",
                "expected_behavior": "账号创建成功且可用",
            },
            {
                "title": "审批驳回后流程结束",
                "description": "驳回后不创建账号",
                "priority": "P2",
                "category": "state",
                "expected_behavior": "申请状态为已驳回",
            },
            {
                "title": "重复提交入职申请",
                "description": "同一员工重复提交被拦截",
                "priority": "P2",
                "category": "idempotent",
                "expected_behavior": "拒绝且不产生重复数据",
            },
        ]
    },
    ensure_ascii=False,
)

CASES_JSON = json.dumps(
    {
        "cases": [
            {
                "title": "入职申请正常提交",
                "preconditions": ["员工已登录系统"],
                "steps": ["进入入职申请页面", "填写姓名、工号、入职日期", "点击提交"],
                "test_data": {"name": "张三", "employee_no": "E001", "date": "2026-12-01"},
                "expected_result": "申请提交成功，状态变为待审批",
                "priority": "P1",
            }
        ]
    },
    ensure_ascii=False,
)


def _fake_call(system, user, schema, **kwargs):
    name = schema.__name__
    if name == "RequirementExtractionResult":
        content = REQUIREMENTS_JSON
    elif name == "RequirementPointList":
        content = POINTS_JSON
    elif name == "FunctionalCaseResult":
        # Generate positive controls with explicit business links and observable results.
        example = json.loads(CASES_JSON)
        case = example["cases"][0]
        if "每人只能提交一次有效申请" in user:
            case.update(title="同一员工重复提交入职申请", steps=["完成首次申请", "再次提交相同申请"],
                        covered_rules=["每人只能提交一次有效申请"], expected_result="重复提交会被拒绝")
        elif "审批通过后才能创建账号" in user:
            case.update(title="审批通过后创建员工账号", steps=["审核入职申请", "尝试创建员工账号"],
                        covered_rules=["审批通过后才能创建账号"], expected_result="审批通过后才能创建员工账号")
        content = json.dumps(example, ensure_ascii=False)
    else:
        content = '{"cases": [], "points": []}'
    return schema.model_validate_json(content), False


@pytest.fixture()
def client(monkeypatch):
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
    monkeypatch.setattr(crypto.settings, "secret_key", "e2e-test-secret")
    for module in (extractor, requirement_rules, functional, generator, llm_semantic):
        monkeypatch.setattr(module, "call_structured", _fake_call)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _project(client, name="E2E 项目"):
    return client.post("/api/projects", json={"name": name, "description": "e2e"}).json()


def _upload(client, project_id, name="prd.md", content=PRD):
    return client.post(
        "/api/documents/upload",
        files={"file": (name, content, "text/markdown")},
        data={"project_id": str(project_id)},
    ).json()


def _analyze(client, document_id):
    return client.post(f"/api/documents/{document_id}/analyze", json={"dry_run": False, "wait": True}).json()


def _requirements(client, project_id):
    return client.get("/api/requirements", params={"project_id": project_id, "page": 1, "size": 500}).json()


def _points(client, project_id, requirement_id=None):
    params = {"project_id": project_id, "page": 1, "size": 500}
    if requirement_id is not None:
        params["requirement_id"] = requirement_id
    return client.get("/api/testpoints", params=params).json()


def _cases(client, project_id, case_type="functional"):
    return client.get(
        "/api/testcases", params={"project_id": project_id, "case_type": case_type, "page": 1, "size": 500}
    ).json()


def test_full_golden_flow(client, tmp_path):
    project = _project(client)
    pid = project["id"]

    document = _upload(client, pid)
    assert document["cache_hit"] is False
    did = document["document_id"]

    analyzed = _analyze(client, did)
    assert analyzed["stats"]["errors"] == []
    assert analyzed["stats"]["requirements_inserted"] == 1

    job_id = analyzed["stats"].get("job_id")
    assert job_id is not None
    job = client.get(f"/api/jobs/{job_id}").json()
    result = job["result"]
    assert "elapsed_ms" in result and isinstance(result["elapsed_ms"], int)
    assert "avg_chunk_ms" in result
    assert result["eta_ms"] == 0
    assert result["stage"] == "done"

    requirements = _requirements(client, pid)
    assert requirements["total"] == 1
    rid = requirements["items"][0]["id"]
    assert requirements["items"][0]["reasoning_type"] == "explicit"
    assert requirements["items"][0]["document_name"] == "prd.md"
    assert requirements["items"][0]["testpoint_count"] == 0
    assert requirements["items"][0]["case_count"] == 0

    edited = client.patch(
        f"/api/requirements/{rid}",
        json={"title": "员工入职申请（修订）", "priority": "P0", "reviewer": "e2e", "reason": "e2e"},
    )
    assert edited.json()["title"] == "员工入职申请（修订）"
    assert edited.json()["manual_edited"] is True

    approved = client.post("/api/requirements/bulk-review", json={"ids": [rid], "action": "approve"})
    assert approved.json()["affected"] == 1

    generated = client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    assert generated.status_code == 200
    stats = generated.json()["stats"]
    assert stats["inserted"] >= 6
    assert stats["llm"]["status"] == "ok"
    assert stats["rules_total"] >= 2
    assert stats["rules_covered"] >= 1

    points = _points(client, pid, rid)
    assert points["total"] == stats["inserted"]
    # 需求页「下游」计数：生成后应能立即反映，供跳转测试点列表使用
    assert _requirements(client, pid)["items"][0]["testpoint_count"] == stats["inserted"]
    point_ids = [item["id"] for item in points["items"]]
    sources = {item["source"] for item in points["items"]}
    assert sources == {"requirement", "llm"}, sources
    titles = {item["title"] for item in points["items"]}
    assert "审批通过后创建员工账号" in titles
    assert any("员工入职申请" in title for title in titles)

    # Plan 102: a title-only model draft without evidence must not
    # become eligible merely because bulk review changed its status.
    # Pick a real template point to continue the approved golden path.
    good = next(item for item in points["items"] if item["source"]=="requirement" and item["review_status"]=="draft")
    target = good["id"]
    old_title = good["title"]
    client.patch(f"/api/testpoints/{target}", json={"title": "自定义测试点标题", "reviewer": "e2e", "reason": "e2e"})
    after = _points(client, pid, rid)
    updated = next(item for item in after["items"] if item["id"] == target)
    assert updated["title"] == "自定义测试点标题"
    assert updated["title"] != old_title

    bulk = client.post("/api/testpoints/bulk-review", json={"ids": point_ids, "action": "approve"})
    # Two exact rule templates. The generic main flow and unbound model drafts must stay out.
    expected_approvals = 2
    assert stats["semantic_coverage"]["verified_design"] == 2
    assert bulk.json()["affected"]==expected_approvals
    assert bulk.json().get("skipped_semantic",0)==len(point_ids)-expected_approvals

    single = client.post("/api/testpoints/generate-cases", json={"test_point_ids": [target], "use_llm": True, "wait": True})
    assert single.json()["stats"]["inserted"] >= 1
    batch = client.post(
        "/api/testpoints/generate-cases", json={"test_point_ids": point_ids, "use_llm": True, "wait": True}
    )
    validated_ids = [item["id"] for item in points["items"] if item["source"]=="requirement" and item["review_status"]=="draft"]
    assert len(validated_ids) == 2
    assert batch.json()["stats"]["inserted"] >= len(validated_ids) - 1
    # Explicitly require that legacy title-only model suggestions cannot be
    # turned into formal test cases simply by bulk approval.
    for item in points["items"]:
        if item["source"]=="llm":
            preview = client.post("/api/testpoints/generate-cases", json={
                "test_point_ids":[item["id"]], "use_llm":True, "wait":True, "dry_run":True})
            assert preview.status_code==200 and preview.json()["stats"]["inserted"]==0
    cases = _cases(client, pid)
    assert cases["total"] >= len(validated_ids)
    assert _requirements(client, pid)["items"][0]["case_count"] >= len(validated_ids)
    case = cases["items"][0]
    assert case["steps"] or case["expected_result"]

    patched = client.patch(
        f"/api/testcases/{case['id']}",
        json={
            "name": "入职申请正常提交（已编辑）",
            "steps": ["进入页面", "填写信息", "提交"],
            "expected_result": "提交成功",
            "reviewer": "e2e",
            "reason": "e2e",
        },
    )
    assert patched.json()["version"] == 2

    case_ids = [item["id"] for item in cases["items"]]
    # A previously verified case was edited above to a vague "提交成功".
    reviewed = client.post("/api/testcases/bulk-review", json={"ids": case_ids, "action": "approve"})
    assert reviewed.json()["affected"] == 1
    assert reviewed.json()["skipped_semantic"] == 1
    assert client.get(f"/api/testcases/{case['id']}").json()["status"] != "approved"

    export_path = tmp_path / "exports"
    export_path.mkdir()
    import app.casegen.exporter as exporter_module

    original_root = exporter_module.STORAGE_ROOT
    exporter_module.STORAGE_ROOT = export_path.resolve()
    try:
        # docs/plans/24 B4：导出接口改为附件流（服务端安全文件名），不再接受客户端路径、不再返回 JSON
        exported = client.post(
            "/api/testcases/export-excel",
            json={
                "project_id": pid,
                "statuses": ["approved"],
                "case_type": "functional",
            },
        )
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("application/vnd.openxmlformats")
        assert exported.headers["x-export-count"] == "1"
        from io import BytesIO
        from openpyxl import load_workbook
        exported_rows = list(load_workbook(BytesIO(exported.content)).active.values)
        assert len(exported_rows) == 2
        assert exported_rows[1][0] == f"TC-{next(i for i in case_ids if i != case['id'])}"
        assert exported.content[:2] == b"PK"
        files = list(export_path.glob("testcases_*.xlsx"))
        assert files, "附件文件应落在导出根目录内"
        assert files[0].stat().st_size > 0
    finally:
        exporter_module.STORAGE_ROOT = original_root

    stats = client.get(f"/api/projects/{pid}/stats").json()
    assert stats["documents"] == 1
    assert stats["requirements"] == 1
    assert stats["testpoints"] == len(point_ids)
    assert stats["testcases"] == len(case_ids)


TRACE_PRD = """# 员工入职管理

## 需求说明
员工提交入职申请，填写姓名、工号、入职日期，提交后由 HR 审批。
审批通过后才能创建员工账号。审批驳回则流程结束。

## 业务规则清单
| 编号 | 规则内容 | 关联章节 |
| --- | --- | --- |
| R-01 | 审批通过后才能创建员工账号 | 第2章 2.4 |
| E-03 | 审批超时自动驳回 | 2.4 |
"""


def test_traceability_codes_flow(client):
    """A1：编号/章节确定性提取 → Requirement.meta → API trace 字段全链路。"""
    pid = _project(client)["id"]
    document = _upload(client, pid, name="trace-prd.md", content=TRACE_PRD)
    did = document["document_id"]

    analyzed = _analyze(client, did)
    assert analyzed["stats"]["errors"] == []
    assert analyzed["stats"]["requirements_inserted"] == 1

    requirements = _requirements(client, pid)
    assert requirements["total"] == 1
    item = requirements["items"][0]
    trace = item["trace"]
    assert "R-01" in trace["rule_codes"], trace
    assert "E-03" in trace["rule_codes"], trace
    assert any("第2章" in section for section in trace["sections"]), trace
    assert any("2.4" in section for section in trace["sections"]), trace
    rule_trace = {entry["name"]: entry for entry in trace["rule_trace"]}
    assert rule_trace["审批通过后才能创建账号"]["code"] == "R-01"
    assert "第2章" in rule_trace["审批通过后才能创建账号"]["section_ref"]

    detail = client.get(f"/api/requirements/{item['id']}").json()
    assert detail["requirement"]["trace"]["rule_codes"] == trace["rule_codes"]


def test_upload_delete_reupload(client):
    pid = _project(client)["id"]

    first = _upload(client, pid)
    first_id = first["document_id"]

    duplicate = _upload(client, pid)
    assert duplicate["cache_hit"] is True
    assert duplicate["document_id"] == first_id

    removed = client.delete(f"/api/documents/{first_id}", params={"confirm": "true"})
    assert removed.json()["deleted"] is True
    assert client.get(f"/api/projects/{pid}/documents").json() == []

    reuploaded = _upload(client, pid)
    assert reuploaded["cache_hit"] is False
    assert reuploaded["document_id"] != first_id

    documents = client.get(f"/api/projects/{pid}/documents").json()
    assert len(documents) == 1
    assert documents[0]["id"] == reuploaded["document_id"]

    changed = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", PRD + "\n新增一条内容\n", "text/markdown")},
        data={"project_id": str(pid)},
    ).json()
    assert changed["cache_hit"] is False
    assert changed["document_id"] == reuploaded["document_id"]
    assert changed["version"] == 2

    versions = client.get(f"/api/documents/{reuploaded['document_id']}/versions").json()
    assert [item["version"] for item in versions] == [1, 2]

    detail = client.get(f"/api/documents/{reuploaded['document_id']}/versions/1").json()
    assert detail["raw"] == PRD

    reparsed = client.post(f"/api/documents/{reuploaded['document_id']}/reparse").json()
    assert reparsed["ok"] is True


def test_regeneration_protection(client):
    pid = _project(client)["id"]
    did = _upload(client, pid)["document_id"]
    _analyze(client, did)
    rid = _requirements(client, pid)["items"][0]["id"]

    client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    points = _points(client, pid, rid)["items"]
    point_ids = [item["id"] for item in points]

    protected_id = next(item["id"] for item in points if item["source"]=="requirement" and item["review_status"]=="draft")
    approval=client.patch(f"/api/testpoints/{protected_id}", json={"review_status": "approved", "reviewer": "e2e"})
    assert approval.status_code==200
    before = {item["id"]: item["title"] for item in points}

    regenerated = client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    stats = regenerated.json()["stats"]
    assert stats["skipped_protected"] >= 1

    after = _points(client, pid, rid)["items"]
    assert {item["id"] for item in after} == set(point_ids)
    protected = next(item for item in after if item["id"] == protected_id)
    assert protected["title"] == before[protected_id]
    assert protected["locked"] is True

    manual_id = next(item for item in point_ids if item!=protected_id)
    client.patch(f"/api/testpoints/{manual_id}", json={"title": "人工改过标题", "reviewer": "e2e"})
    client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    final = {item["id"]: item["title"] for item in _points(client, pid, rid)["items"]}
    assert final[manual_id] == "人工改过标题"


def test_case_regeneration_protection(client):
    pid = _project(client)["id"]
    did = _upload(client, pid)["document_id"]
    _analyze(client, did)
    rid = _requirements(client, pid)["items"][0]["id"]
    client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    point_ids = [item["id"] for item in _points(client, pid, rid)["items"]]

    client.post("/api/testpoints/generate-cases", json={"test_point_ids": point_ids, "use_llm": True, "wait": True})
    cases = _cases(client, pid)["items"]
    protected_case = cases[0]["id"]

    client.post("/api/testcases/bulk-review", json={"ids": [protected_case], "action": "approve"})
    client.post(
        "/api/testpoints/generate-cases", json={"test_point_ids": point_ids, "use_llm": True, "wait": True}
    )

    after = _cases(client, pid)
    assert after["total"] == len(cases)
    approved_case = next(item for item in after["items"] if item["id"] == protected_case)
    assert approved_case["status"] == "approved"
    assert approved_case["locked"] is True


def test_project_isolation_and_archive(client):
    project_a = _project(client, "项目 A")
    project_b = _project(client, "项目 B")

    document_a = _upload(client, project_a["id"], "a.md", PRD)
    document_b = _upload(client, project_b["id"], "b.md", PRD)
    assert document_a["document_id"] != document_b["document_id"]

    _analyze(client, document_a["document_id"])
    assert _requirements(client, project_a["id"])["total"] == 1
    assert _requirements(client, project_b["id"])["total"] == 0

    rid = _requirements(client, project_a["id"])["items"][0]["id"]
    client.post("/api/requirements/bulk-review", json={"ids": [rid], "action": "approve"})
    client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    point_ids = [item["id"] for item in _points(client, project_a["id"], rid)["items"]]
    client.post("/api/testpoints/bulk-review", json={"ids": point_ids, "action": "approve"})
    client.post("/api/testpoints/generate-cases", json={"test_point_ids": point_ids, "use_llm": True, "wait": True})
    case_ids = [item["id"] for item in _cases(client, project_a["id"])["items"]]
    approved = client.post("/api/testcases/bulk-review", json={"ids": case_ids, "action": "approve"})
    assert approved.json()["affected"] == len(case_ids) == 2

    dry = client.delete(f"/api/projects/{project_a['id']}")
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"]["documents"] == 1

    removed = client.delete(f"/api/projects/{project_a['id']}", params={"confirm": "true"})
    assert removed.json()["deleted"] is True

    assert client.get("/api/projects", params={"keyword": "项目 A"}).json()["items"] == []
    assert client.get(f"/api/projects/{project_a['id']}/documents").json() == []
    assert _requirements(client, project_a["id"])["total"] == 0
    assert _points(client, project_a["id"])["total"] == 0
    assert _cases(client, project_a["id"])["total"] == 0
    assert _requirements(client, project_b["id"])["total"] == 0


def test_delete_document_cascade(client):
    pid = _project(client)["id"]
    did = _upload(client, pid)["document_id"]
    _analyze(client, did)
    rid = _requirements(client, pid)["items"][0]["id"]
    client.post(f"/api/requirements/{rid}/testpoints/generate", json={"dry_run": False})
    point_ids = [item["id"] for item in _points(client, pid, rid)["items"]]
    client.post("/api/testpoints/generate-cases", json={"test_point_ids": point_ids, "use_llm": True, "wait": True})
    client.post("/api/testpoints/bulk-review", json={"ids": [point_ids[0]], "action": "approve"})

    dry = client.delete(f"/api/documents/{did}")
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"]["requirements"] == 1

    removed = client.delete(f"/api/documents/{did}", params={"confirm": "true"})
    assert removed.json()["deleted"] is True

    assert _requirements(client, pid)["total"] == 0
    assert _points(client, pid)["total"] == 0
    assert _cases(client, pid)["total"] == 0

    assert client.get(f"/api/documents/{did}/versions").status_code == 404
    assert client.get(f"/api/documents/{did}").status_code == 404


def _upload_openapi(client, project_id):
    raw = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
    return client.post(
        "/api/documents/upload",
        files={"file": ("sample_openapi.yaml", raw, "application/yaml")},
        data={"project_id": str(project_id)},
    ).json()


def test_delete_openapi_document_cascade(client):
    pid = _project(client)["id"]
    document = _upload_openapi(client, pid)
    assert document["doc_type"] == "openapi"
    did = document["document_id"]

    generated = client.post(
        f"/api/documents/{did}/points", json={"use_schemathesis": False, "use_llm": False, "dry_run": False}
    ).json()
    assert generated["to_insert"] >= 1
    point_total = _points(client, pid)["total"]
    assert point_total >= 1

    client.post(f"/api/documents/{did}/cases", json={"use_llm": False, "dry_run": False, "limit": 20})
    case_total = _cases(client, pid, case_type="api")["total"]
    assert case_total >= 1

    dry = client.delete(f"/api/documents/{did}")
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"]["testpoints"] >= 1
    assert dry.json()["affected"]["testcases"] >= 1

    removed = client.delete(f"/api/documents/{did}", params={"confirm": "true"})
    assert removed.json()["deleted"] is True
    assert removed.json()["affected"]["testpoints"] >= 1
    assert removed.json()["affected"]["testcases"] >= 1

    assert _points(client, pid)["total"] == 0
    assert _cases(client, pid, case_type="api")["total"] == 0

    stats = client.get(f"/api/projects/{pid}/stats").json()
    assert stats["testpoints"] == 0
    assert stats["testcases"] == 0


def test_unsupported_format_rejected(client):
    pid = _project(client)["id"]
    response = client.post(
        "/api/documents/upload",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
        data={"project_id": str(pid)},
    )
    assert response.status_code == 400
    assert "不支持的文件格式" in response.json()["detail"]


def test_docx_upload_and_analyze(client):
    import io

    import docx

    pid = _project(client)["id"]
    buffer = io.BytesIO()
    document = docx.Document()
    document.add_paragraph("员工提交入职申请，由 HR 审批。")
    document.add_paragraph("审批通过后才能创建员工账号。")
    document.save(buffer)
    raw = buffer.getvalue()

    uploaded = client.post(
        "/api/documents/upload",
        files={"file": ("prd.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"project_id": str(pid)},
    )
    assert uploaded.status_code == 200
    body = uploaded.json()
    assert body["doc_type"] == "docx"
    assert body["size_bytes"] == len(raw)

    analyzed = _analyze(client, body["document_id"])
    assert analyzed["stats"]["errors"] == []

    reparsed = client.post(f"/api/documents/{body['document_id']}/reparse")
    assert reparsed.status_code == 400


def test_ai_config_and_prompt_crud(client):
    saved = client.put(
        "/api/ai/config",
        json={"provider": "deepseek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "sk-secret", "temperature": 0.2},
    )
    assert saved.status_code == 200
    assert saved.json()["has_key"] is True
    assert "sk-secret" not in json.dumps(saved.json())

    config = client.get("/api/ai/config").json()
    assert config["has_key"] is True
    assert "api_key" not in config or config.get("api_key") == ""

    created = client.post(
        "/api/ai/prompts",
        json={"name": "e2e-prompt", "task_type": "e2e", "version": "v1", "content": "hello", "is_active": True},
    ).json()
    prompt_id = created["id"]

    updated = client.patch(f"/api/ai/prompts/{prompt_id}", json={"content": "hello2"}).json()
    assert updated["content"] == "hello2"

    missing = client.patch("/api/ai/prompts/999999", json={"content": "x"})
    assert missing.status_code == 404

    logs = client.get("/api/ai/call-logs", params={"page": 1, "size": 500}).json()
    assert logs["total"] >= 0
