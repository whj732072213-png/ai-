#!/usr/bin/env python3
"""在隔离 DB 中验证指定文档只包含对应样本，通用入口拒绝系统来源。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
_TMP = Path(tempfile.mkdtemp(prefix="atp-n1-range-audit-"))
os.environ["ATP_DATABASE_URL"] = f"sqlite:///{_TMP / 'audit.db'}"
os.environ["ATP_LLM_API_KEY"] = ""
os.environ["ATP_LLM_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["ATP_SECRET_KEY"] = "synthetic-n1-range-audit"
os.environ["ATP_ALLURE_RESULTS_DIR"] = str(_TMP / "allure")
os.environ["ATP_E2E_RUNS_ROOT"] = str(_TMP / "e2e")
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: F401,E402
from app.core.db import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ApiSpec, Document, EvaluationRun, Project, Requirement, TestCase, TestPoint,
)


def _seed(factory):
    with factory() as db:
        project = Project(name="N1 范围旁路核查项目")
        db.add(project)
        db.flush()
        doc1 = Document(project_id=project.id, name="doc1", doc_type="markdown", raw="doc1", content_hash="audit-doc1", version=1)
        doc2 = Document(project_id=project.id, name="doc2", doc_type="markdown", raw="doc2", content_hash="audit-doc2", version=1)
        db.add_all([doc1, doc2])
        db.flush()
        req1 = Requirement(project_id=project.id, document_id=doc1.id, title="需求一", description="d1", reasoning_type="explicit", review_status="draft", priority="P1", fingerprint="audit-req1")
        req2 = Requirement(project_id=project.id, document_id=doc2.id, title="需求二", description="d2", reasoning_type="explicit", review_status="draft", priority="P1", fingerprint="audit-req2")
        db.add_all([req1, req2])
        db.flush()
        tp1 = TestPoint(project_id=project.id, requirement_id=req1.id, title="测试点一", source="requirement", fingerprint="audit-tp1")
        tp2 = TestPoint(project_id=project.id, requirement_id=req2.id, title="测试点二", source="requirement", fingerprint="audit-tp2")
        db.add_all([tp1, tp2])
        db.flush()
        spec = ApiSpec(document_id=doc1.id, method="get", path="/audit", operation_id="audit-op", spec_hash="audit-spec", params_schema={}, request_body_schema={}, response_schema={}, responses={}, security={})
        db.add(spec)
        db.flush()
        api_pt = TestPoint(project_id=project.id, api_spec_id=spec.id, title="接口点", source="rule", fingerprint="audit-api-tp")
        spec2 = ApiSpec(document_id=doc2.id, method="get", path="/audit2", operation_id="audit-op2", spec_hash="audit-spec2", params_schema={}, request_body_schema={}, response_schema={}, responses={}, security={})
        db.add(spec2)
        db.flush()
        api_pt2 = TestPoint(project_id=project.id, api_spec_id=spec2.id, title="接口点二", source="rule", fingerprint="audit-api-tp2")
        db.add_all([api_pt, api_pt2])
        db.flush()
        fn_cases = [
            TestCase(project_id=project.id, requirement_id=req1.id, test_point_id=tp1.id, name="功能用例一", steps=["s"], expected_result="页面显示审批成功", case_type="functional", status="approved"),
            TestCase(project_id=project.id, requirement_id=req2.id, test_point_id=tp2.id, name="功能用例二", steps=["s"], expected_result="页面显示审批成功", case_type="functional", status="approved"),
        ]
        api_cases = [
            TestCase(project_id=project.id, test_point_id=api_pt.id, name="接口用例一", case_type="api", request={"method": "GET", "path": "/audit", "path_params": {}, "query": {}, "headers": {}, "body": None}, assertions=[{"type": "status_code", "expect": 200, "path": None}], status="approved"),
            TestCase(project_id=project.id, test_point_id=api_pt2.id, name="接口用例二", case_type="api", request={"method": "GET", "path": "/audit", "path_params": {}, "query": {}, "headers": {"X": "1"}, "body": None}, assertions=[{"type": "status_code", "expect": 200, "path": None}], status="approved"),
        ]
        db.add_all(fn_cases + api_cases)
        db.commit()
        return {
            "project": project.id, "doc1": doc1.id, "doc2": doc2.id, "req1": req1.id, "req2": req2.id,
            "tp1": tp1.id, "tp2": tp2.id,
            "fn1": fn_cases[0].id, "fn2": fn_cases[1].id, "api1": api_cases[0].id, "api2": api_cases[1].id,
        }


def main() -> int:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    ids = _seed(factory)
    rows = []

    def probe(label, target_type, source_type, source_ref, expected):
        body = {"project_id": ids["project"], "target_type": target_type, "source_type": source_type, "name": f"audit-{label}"}
        if source_ref:
            body["source_ref"] = source_ref
        response = client.post("/api/evaluations/runs", json=body)
        if response.status_code != 200:
            rows.append({"label": label, "target_type": target_type, "source_type": source_type, "expected": expected, "status": response.status_code, "detail": response.json().get("detail")})
            return
        run_id = response.json()["id"]
        with factory() as db:
            run = db.get(EvaluationRun, run_id)
            refs = [item.get("target_ref") or item.get("case_id") or item.get("test_point_id") or item.get("requirement_id") for item in (run.target_snapshot or [])]
        actual = response.json()["scope_total"]
        rows.append({
            "label": label, "target_type": target_type, "source_type": source_type,
            "expected": expected, "scope_total": actual, "targets": refs,
            "expanded": actual > expected if isinstance(expected, int) else None,
        })

    # 任一范围扩大、错误状态码或错选同数量样本都必须使脚本失败。
    probe("fn-document", "functional_testcase", "document", f"doc:{ids['doc1']}", 1)
    probe("fn-auto", "functional_testcase", "auto", None, "HTTP 400")
    probe("fn-sampling", "functional_testcase", "sampling", None, "HTTP 400")
    probe("api-document", "api_testcase", "document", f"doc:{ids['doc1']}", 1)
    probe("api-auto", "api_testcase", "auto", None, "HTTP 400")
    probe("api-sampling", "api_testcase", "sampling", None, "HTTP 400")

    probe("req-auto", "requirement", "auto", None, "HTTP 400")
    probe("req-sampling", "requirement", "sampling", None, "HTTP 400")
    probe("tp-auto", "testpoint", "auto", None, "HTTP 400")
    probe("tp-sampling", "testpoint", "sampling", None, "HTTP 400")
    app.dependency_overrides.clear()
    for row in rows:
        if row["source_type"] == "document":
            case_id = ids["fn1" if row["label"] == "fn-document" else "api1"]
            row["passed"] = row.get("scope_total") == 1 and row.get("targets") == [case_id]
        else:
            row["passed"] = row.get("status") == 400
    print(json.dumps({"rows": rows}, ensure_ascii=False, indent=2))
    return int(not all(row["passed"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
