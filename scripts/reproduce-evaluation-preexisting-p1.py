#!/usr/bin/env python3
"""A2-3A 既有 P1 复现（仅记录/复现/报告；本批不修复）。

在隔离临时目录中用 alembic 迁移到 head 的真实 schema + 临时 SQLite：
- P1-1：testpoint + source_type=document 创建任务 → 500（`_resolve_asset_targets` 对 TestPoint 访问
  `document_id`；UI「需求测试点 → 按文档」可达）。
- P1-2：样本列表 page=0 / size=0 / size>500 / issue 分页自相矛盾（total>0 但空页、回显非生效值等）。
- P1-3：历史迁移行 overall_status=NULL 时，报告 sample_counts 出现 "null" 键且质量结论仍可能显示
  no_issues/success（“跑完≠通过”失效）；本批只保证响应模型不因此 500，不修质量结论算法。

全程：不写正式 DB/storage、不调用真实 LLM、不启动后台线程（wait=true；且未开启 judge）。
输出：stdout（可由调用方重定向为证据日志）；退出码 0（复现完成；问题存在为预期）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _setup_env(db_path: Path, work: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "ATP_DATABASE_URL": f"sqlite:///{db_path}",
            "ATP_ALLURE_RESULTS_DIR": str(work / "allure"),
            "ATP_E2E_RUNS_ROOT": str(work / "e2e-runs"),
            "ATP_LLM_API_KEY": "",
            "ATP_LLM_BASE_URL": "http://127.0.0.1:9/v1",
            "ATP_ALLOW_PRIVATE_NETWORKS": "false",
            "ATP_SECRET_KEY": "synthetic-a2-3a-p1-repro",
            "PYTHONPATH": str(BACKEND),
        }
    )
    return env


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="a2-3a-p1-"))
    db_path = work / "preexisting.db"
    env = _setup_env(db_path, work)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(BACKEND), env=env, capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            print(proc.stdout, proc.stderr)
            return 1
        os.environ.update(env)
        os.chdir(BACKEND)
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))

        from fastapi.testclient import TestClient
        from sqlalchemy import text

        from app.core.db import Base, SessionLocal, engine
        from app.evaluation import service as evaluation_service
        from app.main import app
        from app.models import BusinessRule, Document, Project, Requirement, TestCase, TestPoint

        # 防真实 LLM/后台线程泄漏（本脚本只使用 wait=true 且 judge 关闭）
        def forbid(*_a, **_k):
            raise AssertionError("P1 复现脚本禁止真实 LLM/后台线程")

        evaluation_service.call_structured = forbid
        evaluation_service.llm_signature = lambda: {"model": "p1-repro", "prompt_version": "v1"}
        evaluation_service.run_evaluation = forbid

        client_strict = TestClient(app)  # 默认 raise_server_exceptions=True：捕获 500 栈
        client = TestClient(app, raise_server_exceptions=False)

        with SessionLocal() as db:
            project = Project(name="A2-3A P1 复现项目")
            db.add(project)
            db.flush()
            doc = Document(
                project_id=project.id, name="P1 依据.md", doc_type="markdown",
                raw="员工入职需主管审批。审批通过后才能创建员工账号。", content_hash="p1-doc", version=1,
            )
            db.add(doc)
            db.flush()
            req = Requirement(
                project_id=project.id, document_id=doc.id, title="员工入职审批",
                description="审批通过后创建账号。", reasoning_type="explicit", review_status="draft",
                priority="P1", fingerprint="p1-req",
            )
            db.add(req)
            db.flush()
            rule = BusinessRule(
                requirement_id=req.id, name="审批通过后才能创建账号", description="审批通过后创建账号",
                is_explicit=True, needs_confirmation=False, stale=False,
            )
            db.add(rule)
            db.flush()
            point = TestPoint(
                project_id=project.id, requirement_id=req.id, title="审批通过后创建账号",
                source="requirement", review_status="draft", priority="P1", expected_behavior="创建成功",
                rule_refs=[{"rule_id": rule.id, "name": rule.name, "explicit": True}], fingerprint="p1-tp",
            )
            db.add(point)
            db.flush()
            good = TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="正常用例",
                steps=["打开", "提交"], expected_result="审批状态变为已提交并生成员工账号记录",
                case_type="functional", status="approved",
            )
            bad = TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="缺预期",
                steps=[], expected_result="", case_type="functional", status="approved",
            )
            vague = TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="模糊预期",
                steps=["打开"], expected_result="成功", case_type="functional", status="approved",
            )
            db.add_all([good, bad, vague])
            db.commit()
            ids = {"project": project.id, "doc": doc.id, "point": point.id,
                   "good": good.id, "bad": bad.id, "vague": vague.id}

        print("== A2-3A 既有 P1 复现（隔离临时 DB；不修）==")
        print(f"临时 DB：{db_path}（alembic head；正式 DB/storage 未触碰）")

        # ---------------- P1-1：testpoint + document → 500 ----------------
        print("\n--- P1-1：testpoint + source_type=document 创建任务 500（UI 可达）---")
        body = {
            "project_id": ids["project"], "target_type": "testpoint",
            "source_type": "document", "source_ref": f"doc:{ids['doc']}", "name": "P1-1 document-testpoint",
        }
        try:
            client_strict.post("/api/evaluations/runs", json=body)
            print("结果：未抛出异常（与预期 500 不符）")
        except Exception as exc:  # noqa: BLE001
            print("结果：HTTP 500（服务端异常）")
            tb = traceback.format_exc()
            lines = [line for line in tb.splitlines() if "evaluation" in line or "routes.py" in line or "AttributeError" in line or "document_id" in line]
            print("关键栈：")
            for line in lines[-8:]:
                print("  " + line.strip())
        response = client.post("/api/evaluations/runs", json=body)
        print(f"HTTP 响应：status={response.status_code}, content-type={response.headers.get('content-type')}, body={response.text[:200]!r}")

        # ---------------- P1-2：样本分页/过滤自相矛盾 ----------------
        print("\n--- P1-2：样本列表分页/过滤自相矛盾 ---")

        def create_run(name: str, case_ids: list[int]) -> int:
            resp = client.post(
                "/api/evaluations/runs",
                json={"project_id": ids["project"], "source_type": "manual_selection", "case_ids": case_ids, "name": name},
            )
            assert resp.status_code == 200, resp.text
            run_id = resp.json()["id"]
            executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
            assert executed.status_code == 200, executed.text
            return run_id

        run_id = create_run("P1-2 样本分页", [ids["good"], ids["bad"], ids["vague"]])
        samples_all = client.get(f"/api/evaluations/runs/{run_id}/samples").json()
        issue = next(item["issue_codes"][0] for item in samples_all["items"] if item["overall_status"] == "failed")
        cases = [
            ("issue 过滤 + page=0", {"issue": issue, "page": 0, "size": 1}),
            ("review_filter=pending + page=0", {"review_filter": "pending", "page": 0, "size": 1}),
            ("无过滤 + page=0", {"page": 0, "size": 1}),
            ("size=0", {"page": 1, "size": 0}),
        ]
        for label, params in cases:
            resp = client.get(f"/api/evaluations/runs/{run_id}/samples", params=params)
            payload = resp.json()
            print(f"{label}: status={resp.status_code}, total={payload.get('total')}, page={payload.get('page')}, size={payload.get('size')}, items={len(payload.get('items', []))}")
        print("说明：issue/review_filter 走 Python 过滤后分页；page=0 导致负起始切片为空，但 total>0。")

        # 505 条样本验证 size=1000 回显 >500 且实际最多 500
        with SessionLocal() as db:
            from app.models import EvaluationRun, EvaluationSampleResult

            big = EvaluationRun(
                project_id=ids["project"], name="P1-2 大样本任务", target_type="functional_testcase",
                source_type="manual_selection", status="completed", total_samples=505,
                config_snapshot={}, metric_summary={}, error_message="",
                scope_total=505, scope_truncated=False, calibration_eligible=False,
                completed_samples=505, failed_samples=0, skipped_samples=0,
            )
            db.add(big)
            db.flush()
            db.add_all(
                [
                    EvaluationSampleResult(
                        run_id=big.id, target_ref="case:1", target_snapshot={}, rule_results={},
                        reference_results={}, judge_results={}, overall_status="passed", issue_codes=[],
                    )
                    for _ in range(505)
                ]
            )
            db.commit()
            big_id = big.id
        big_resp = client.get(f"/api/evaluations/runs/{big_id}/samples", params={"page": 1, "size": 1000}).json()
        print(f"size=1000: total={big_resp.get('total')}, 回显 size={big_resp.get('size')}, 实际 items={len(big_resp.get('items', []))}（内部上限 500）")

        # ---------------- P1-3：历史 NULL overall_status 报告误报 ----------------
        print("\n--- P1-3：历史 NULL overall_status → sample_counts 'null' 且质量结论 no_issues ---")
        with engine.begin() as conn:
            created = conn.execute(
                text(
                    "INSERT INTO evaluation_run (project_id, name, target_type, source_type, source_ref, status, "
                    "config_snapshot, target_snapshot, total_samples, completed_samples, failed_samples, skipped_samples, "
                    "metric_summary, error_message, scope_total, scope_truncated, calibration_eligible) "
                    "VALUES (:pid, :name, 'functional_testcase', 'manual_selection', NULL, 'completed', '{}', '[]', 1, 1, 0, 0, '{}', '', 1, 0, 0)"
                ),
                {"pid": ids["project"], "name": "P1-3 历史NULL样本状态"},
            )
            hist_run_id = created.lastrowid
            conn.execute(
                text(
                    "INSERT INTO evaluation_sample_result (run_id, target_ref, target_snapshot, rule_results, reference_results, "
                    "judge_results, overall_status, issue_codes, human_review_status, human_review_note) "
                    "VALUES (:rid, NULL, '{}', '{}', '{}', '{}', NULL, '[]', NULL, '')"
                ),
                {"rid": hist_run_id},
            )
        report_resp = client.get(f"/api/evaluations/runs/{hist_run_id}/report")
        print(f"GET report：status={report_resp.status_code}（本批通过 sample_counts 键归一避免 500）")
        if report_resp.status_code == 200:
            report = report_resp.json()
            print("sample_counts =", json.dumps(report.get("sample_counts"), ensure_ascii=False))
            print("quality_conclusion =", json.dumps(report.get("quality_conclusion"), ensure_ascii=False))
            print("scope =", json.dumps(report.get("scope"), ensure_ascii=False))
            print("说明：overall_status=NULL 未计入失败/待复核/跳过，质量结论仍为 no_issues/success；实际“未知状态”被当成无问题。")
        else:
            print(report_resp.text[:500])
        run_resp = client.get(f"/api/evaluations/runs/{hist_run_id}")
        samples_resp = client.get(f"/api/evaluations/runs/{hist_run_id}/samples")
        print(f"历史行读取：GET run={run_resp.status_code}，GET samples={samples_resp.status_code}（响应模型兼容 NULL 字段，不因此 500）")

        print("\n== 复现结束（P1-1/P1-2/P1-3 均按现状记录，不在本批修复；建议见 preexisting-issues.md）==")
        return 0
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
