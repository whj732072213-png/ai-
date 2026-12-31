"""只读盘点项目发布证据。退出 0 表示查询成功，绝不表示可以发布。"""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "backend/storage/autotest.db"

# 只看有效、同项目的当前资产。已有报告按历史事实展示，不能直接充当版本证据。
INVENTORY = """
WITH critical AS (
    SELECT r.id, r.review_status
      FROM requirement r JOIN document d ON d.id = r.document_id AND d.project_id = r.project_id
     WHERE r.project_id = :pid AND r.priority IN ('P0','P1')
       AND r.deleted_at IS NULL AND d.deleted_at IS NULL AND r.stale = 0
), cases AS (
    SELECT c.id, c.case_type, c.requirement_id, p.requirement_id AS point_requirement
      FROM test_case c JOIN test_point p ON p.id = c.test_point_id AND p.project_id = c.project_id
     WHERE c.project_id = :pid AND c.status = 'approved' AND c.deleted_at IS NULL AND c.stale = 0
       AND p.deleted_at IS NULL AND p.stale = 0
), scenarios AS (
    SELECT requirement_id FROM e2e_scenario WHERE project_id = :pid AND deleted_at IS NULL
       AND review_status = 'approved' AND enabled = 1
), constraints AS (
    SELECT last_check_status FROM regression_constraint WHERE project_id = :pid AND status = 'confirmed'
)
SELECT
    (SELECT count(*) FROM critical) AS critical,
    (SELECT count(*) FROM critical WHERE review_status = 'approved') AS reviewed,
    (SELECT count(*) FROM critical r WHERE r.review_status = 'approved' AND (
        EXISTS (SELECT 1 FROM cases c WHERE c.requirement_id = r.id AND c.point_requirement = r.id)
        OR EXISTS (SELECT 1 FROM scenarios s WHERE s.requirement_id = r.id)
    )) AS linked,
    (SELECT count(*) FROM cases WHERE case_type = 'api') AS approved_api,
    (SELECT count(*) FROM scenarios) AS approved_web,
    (SELECT count(*) FROM execution WHERE project_id = :pid) AS api_runs,
    (SELECT count(*) FROM e2e_run WHERE project_id = :pid) AS web_runs,
    (SELECT count(*) FROM constraints) AS confirmed_constraints,
    (SELECT count(*) FROM constraints WHERE last_check_status IS NOT 'passed') AS unresolved_constraints
"""

ACTIONS = {
    "CRITICAL_SCOPE": "确认本次关键需求范围，或记录不适用理由",
    "REVIEW": "复核关键需求，处理草稿、驳回或待审核项",
    "CRITICAL_LINK": "为已审核的关键需求补齐同项目已审核用例或启用的 Web 场景",
    "API_ASSETS": "审核接口用例，检查测试点是否有效",
    "API_EVIDENCE": "在目标项目内执行接口回归并保留明细",
    "WEB_ASSETS": "审核并启用 Web 场景",
    "WEB_EVIDENCE": "在目标项目的隔离环境内执行 Web 回归并保留明细",
    "CONSTRAINT_SCOPE": "核对适用的历史缺陷，确认应防止复发的规则",
    "CONSTRAINT_RESULT": "复核失败、跳过、未检查或证据不全的规则",
    "RELEASE_BINDING": "建立候选版本、环境、必测清单和对应执行证据的关联",
}


def inventory(db: sqlite3.Connection, pid: int, profile: str) -> dict:
    counts = dict(db.execute(INVENTORY, {"pid": pid}).fetchone())
    gaps = []
    if not counts["critical"]:
        gaps.append("CRITICAL_SCOPE")
    if counts["reviewed"] < counts["critical"]:
        gaps.append("REVIEW")
    if counts["linked"] < counts["critical"]:
        gaps.append("CRITICAL_LINK")
    for domain in ("api", "web"):
        if profile in (domain, "both"):
            if not counts[f"approved_{domain}"]:
                gaps.append(domain.upper() + "_ASSETS")
            if not counts[f"{domain}_runs"]:
                gaps.append(domain.upper() + "_EVIDENCE")
    if not counts["confirmed_constraints"]:
        gaps.append("CONSTRAINT_SCOPE")
    if counts["unresolved_constraints"]:
        gaps.append("CONSTRAINT_RESULT")
    # 当前数据没有候选构建标识，任何历史通过记录均不足以放行。
    gaps.append("RELEASE_BINDING")
    return {"project_id": pid, **counts, "gaps": gaps}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="项目 SQLite 文件或备份")
    parser.add_argument("--project-id", type=int, help="一个活跃项目编号，省略时分项目列出")
    parser.add_argument("--profile", choices=("api", "web", "both"), default="both",
                        help="仅选择要盘点的执行域，不改变放行条件")
    args = parser.parse_args()
    if args.project_id is not None and not 0 < args.project_id < 2**63:
        parser.error("项目编号无效")
    try:
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            ids = [r[0] for r in db.execute("SELECT id FROM project WHERE status='active' ORDER BY id")]
            if args.project_id is not None:
                if args.project_id not in ids:
                    parser.error("项目不存在或已归档")
                ids = [args.project_id]
            projects = [inventory(db, pid, args.profile) for pid in ids]
    except (sqlite3.Error, OSError) as exc:
        parser.error(f"数据库只读盘点失败，未生成结论（{type(exc).__name__}）")
    print(json.dumps({
        "mode": "inventory", "release_authorized": False, "profile": args.profile,
        "note": "运行数为历史记录数，关联数为资产关联，不代表本版本已验证。无活跃项目时不作判断。",
        "projects": projects,
        "actions": {key: action for key, action in ACTIONS.items() if any(key in p["gaps"] for p in projects)},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
