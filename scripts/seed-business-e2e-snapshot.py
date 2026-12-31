# -*- coding: utf-8 -*-
"""核心业务链路 A–E 真实 E2E：只读快照脚本（不写库、不发写请求）。

用途：在链路操作前后记录「API 视图 + 沙箱 SQLite 只读视图」快照，作为 business-e2e.md 的证据。
- API：dashboard/summary、projects、需求/测试点/用例计数、review-records、e2e runs/stats、
  quality reports、evaluation runs、jobs 等（全部 GET）。
- DB：以 `mode=ro` 只读打开 `backend/storage/e2e-sandbox/autotest.db`，统计各表计数与自有项目明细。

用法：
  backend/.venv/bin/python scripts/seed-business-e2e-snapshot.py \
    --label 01-baseline --project-id 15 \
    --out docs/test-reports/review/20261215-homepage-audit/business/snapshots
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "backend" / "storage" / "e2e-sandbox" / "autotest.db"
DEFAULT_OUT = ROOT / "docs" / "test-reports" / "review" / "20261215-homepage-audit" / "business" / "snapshots"


def fetch(base: str, path: str, timeout: float = 30.0):
    url = base.rstrip("/") + path
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read()
            return {"ok": True, "status": resp.status, "data": json.loads(body) if body else None}
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = body[:400]
        return {"ok": False, "status": error.code, "error": parsed}
    except Exception as error:  # noqa: BLE001 - 快照尽力而为
        return {"ok": False, "status": None, "error": str(error)}


def read_db(db_path: Path, project_id: int | None, targets: dict) -> dict:
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row

    def one(sql: str, params=()):
        row = conn.execute(sql, params).fetchone()
        return {k: row[k] for k in row.keys()} if row else None

    def rows(sql: str, params=()):
        return [{k: r[k] for k in r.keys()} for r in conn.execute(sql, params).fetchall()]

    out: dict = {
        "db_path": str(db_path),
        "db_size_bytes": db_path.stat().st_size if db_path.exists() else None,
        "db_mtime": datetime.fromtimestamp(db_path.stat().st_mtime).isoformat() if db_path.exists() else None,
        "counts": {
            "projects": one("select count(*) as n, sum(case when status='active' then 1 else 0 end) as active from project"),
            "documents_active": one("select count(*) as n from document where deleted_at is null"),
            "requirements_active": one(
                "select count(*) as n, sum(case when stale=1 then 1 else 0 end) as stale from requirement where deleted_at is null"
            ),
            "requirements_by_status": rows(
                "select review_status, count(*) as n from requirement where deleted_at is null group by review_status order by n desc"
            ),
            "testpoints_active": one(
                "select count(*) as n, sum(case when stale=1 then 1 else 0 end) as stale from test_point where deleted_at is null"
            ),
            "testpoints_by_status": rows(
                "select review_status, count(*) as n from test_point where deleted_at is null group by review_status order by n desc"
            ),
            "testcases_active": one(
                "select count(*) as n, sum(case when stale=1 then 1 else 0 end) as stale from test_case where deleted_at is null"
            ),
            "testcases_by_status": rows(
                "select status, count(*) as n from test_case where deleted_at is null group by status order by n desc"
            ),
            "review_records": one("select count(*) as n, max(id) as max_id from review_record"),
            "e2e_scenarios_active": one("select count(*) as n from e2e_scenario where deleted_at is null"),
            "e2e_suites_active": one("select count(*) as n from e2e_suite where deleted_at is null"),
            "e2e_environments_active": one("select count(*) as n from e2e_environment where deleted_at is null"),
            "e2e_runs": one("select count(*) as n, max(id) as max_id from e2e_run"),
            "e2e_runs_by_status": rows("select status, count(*) as n from e2e_run group by status order by n desc"),
            "quality_checks": one("select count(*) as n, max(id) as max_id from quality_check"),
            "evaluation_runs": one("select count(*) as n, max(id) as max_id from evaluation_run"),
            "ai_jobs": one("select count(*) as n, max(id) as max_id from ai_job"),
        },
        "latest_review_records": rows(
            "select id,target_type,target_id,action,reviewer,reason,created_at from review_record order by id desc limit 12"
        ),
        "latest_e2e_runs": rows(
            "select id,project_id,suite_id,environment_id,status,total_count,passed_count,failed_count,"
            "error_count,blocked_count,skipped_count,started_at,finished_at,analysis is not null as has_analysis "
            "from e2e_run order by id desc limit 12"
        ),
        "latest_quality_checks": rows(
            "select id,project_id,scope,trigger,status,total_count,passed_count,warning_count,failed_count,"
            "scores,created_at from quality_check order by id desc limit 8"
        ),
        "latest_evaluation_runs": rows(
            "select id,project_id,name,target_type,source_type,status,total_samples,created_at "
            "from evaluation_run order by id desc limit 8"
        ),
        "latest_ai_jobs": rows(
            "select id,type,status,resource_type,resource_id,progress,created_at,finished_at,error "
            "from ai_job order by id desc limit 10"
        ),
        "latest_scenarios": rows(
            "select id,project_id,name,code,review_status,requires_write,deleted_at,updated_at "
            "from e2e_scenario order by id desc limit 10"
        ),
        "latest_suites": rows(
            "select id,project_id,name,enabled,deleted_at,created_at from e2e_suite order by id desc limit 8"
        ),
        "latest_environments": rows(
            "select id,project_id,name,code,base_url,isolated,enabled,deleted_at from e2e_environment order by id desc limit 8"
        ),
    }

    if project_id:
        pid = int(project_id)
        out["project"] = {
            "row": one("select * from project where id=?", (pid,)),
            "documents": rows(
                "select id,name,fmt,doc_type,size_bytes,version,created_at from document where project_id=? and deleted_at is null order by id",
                (pid,),
            ),
            "requirements": rows(
                "select id,document_id,module_name,title,priority,reasoning_type,confidence,review_status,"
                "locked,manual_edited,stale,created_at,updated_at from requirement where project_id=? and deleted_at is null order by id",
                (pid,),
            ),
            "testpoints": rows(
                "select id,requirement_id,title,source,review_status,reasoning_type,stale,locked,manual_edited,created_at "
                "from test_point where project_id=? and deleted_at is null order by id",
                (pid,),
            ),
            "testcases": rows(
                "select id,test_point_id,requirement_id,name,case_type,status,reasoning_type,scenario_type,"
                "quality_issues,stale,locked,manual_edited,created_at from test_case where project_id=? and deleted_at is null order by id",
                (pid,),
            ),
            "e2e_scenarios": rows(
                "select id,name,code,review_status,requires_write,enabled,current_version,deleted_at,updated_at "
                "from e2e_scenario where project_id=? order by id",
                (pid,),
            ),
            "e2e_environments": rows(
                "select id,name,code,base_url,isolated,enabled,deleted_at from e2e_environment where project_id=? order by id",
                (pid,),
            ),
            "e2e_suites": rows(
                "select id,name,scenario_refs,setup_refs,teardown_refs,enabled,deleted_at,created_at from e2e_suite where project_id=? order by id",
                (pid,),
            ),
            "e2e_runs": rows(
                "select id,suite_id,environment_id,status,execution_mode,total_count,passed_count,failed_count,"
                "error_count,blocked_count,skipped_count,error_summary,started_at,finished_at,duration_ms,"
                "analysis is not null as has_analysis from e2e_run where project_id=? order by id",
                (pid,),
            ),
            "quality_checks": rows(
                "select id,scope,trigger,status,total_count,passed_count,warning_count,failed_count,scores,created_at "
                "from quality_check where project_id=? order by id",
                (pid,),
            ),
            "evaluation_runs": rows(
                "select id,name,target_type,source_type,status,total_samples,created_at from evaluation_run where project_id=? order by id",
                (pid,),
            ),
        }

    if targets:
        out["targets"] = {}
        for label, spec in targets.items():
            table = spec["table"]
            column = spec.get("column", "id")
            ids = spec["ids"]
            placeholders = ",".join("?" for _ in ids)
            out["targets"][label] = rows(f"select * from {table} where {column} in ({placeholders}) order by id", tuple(ids))

    conn.close()
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8100")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--project-id", type=int, default=0)
    args = parser.parse_args()

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    base = args.base.rstrip("/")

    api_paths = {
        "dashboard_summary": "/api/dashboard/summary",
        "projects": "/api/projects?size=100",
        "documents": "/api/documents?project_id=0&size=100",
        "requirements_pending": "/api/requirements?review_status=needs_review&size=5",
        "requirements_all_counts": "/api/requirements?review_status=all&size=1",
        "testpoints_all_counts": "/api/testpoints?review_status=all&size=1",
        "testcases_all_counts": "/api/testcases?status=all&size=1",
        "review_records": "/api/review-records?limit=20",
        "e2e_runs_feed": "/api/e2e/runs?limit=50",
        "e2e_runs_stats": "/api/e2e/runs/stats",
        "e2e_scenarios": "/api/e2e/scenarios?size=5",
        "e2e_suites": "/api/e2e/suites?size=5",
        "e2e_environments": "/api/e2e/environments?size=5",
        "quality_reports": "/api/quality/reports?size=5",
        "evaluation_runs": "/api/evaluations/runs?size=5",
        "jobs": "/api/jobs?limit=10",
    }
    api = {}
    for key, path in api_paths.items():
        api[key] = fetch(base, path)
    project_id = args.project_id or None
    if project_id:
        api["project_requirements"] = fetch(base, f"/api/requirements?review_status=all&project_id={project_id}&size=200")
        api["project_testpoints"] = fetch(base, f"/api/testpoints?review_status=all&project_id={project_id}&size=200")
        api["project_testcases"] = fetch(base, f"/api/testcases?status=all&project_id={project_id}&size=200")
        api["project_e2e_runs"] = fetch(base, f"/api/e2e/runs?project_id={project_id}&limit=50")

    targets = {}
    snapshot = {
        "label": args.label,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "base": base,
        "project_id": project_id,
        "api": api,
        "db": read_db(Path(args.db), project_id, targets),
    }
    path = out_dir / f"{args.label}.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"snapshot written: {path}")
    # 控制台摘要（便于人工核对）
    summary = api.get("dashboard_summary", {}).get("data") or {}
    assets = summary.get("assets") or {}
    if assets:
        print(
            "dashboard.assets:",
            {
                "requirements": {k: (assets.get("requirements") or {}).get(k) for k in ("needs_review", "approved", "draft", "stale_total")},
                "testpoints": {k: (assets.get("testpoints") or {}).get(k) for k in ("needs_review", "approved", "draft", "stale_total")},
                "testcases": {k: (assets.get("testcases") or {}).get(k) for k in ("needs_review", "approved", "draft", "stale_total")},
            },
        )
        print("dashboard.e2e:", summary.get("e2e"))
    print("db.counts.review_records:", snapshot["db"]["counts"]["review_records"])
    print("db.counts.e2e_runs:", snapshot["db"]["counts"]["e2e_runs"])


if __name__ == "__main__":
    main()
