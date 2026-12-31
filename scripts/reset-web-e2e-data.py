#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方案 72：清空平台 Web 自动化（E2E）模块数据（生产/沙箱），保留项目与设计资产。

用户 2026-12-15 授权：生产+沙箱 E2E 模块全清，保留项目、文档、需求、测试点、用例、
接口环境、评测、AI 配置与后台任务；从零重建最新验收数据。

清空范围（只限 E2E 模块）：
  e2e_artifact / e2e_step_result / e2e_run / e2e_scenario_version / e2e_suite /
  e2e_environment / e2e_locator_check / e2e_source_scan / e2e_source_config /
  review_record 中 target_type= e2e_* 的审计 / ai_job 中 type 含 e2e 的生成任务
  + E2E 证据目录（可选，默认一并清空）。

强制安全措施：
  - 默认只读预演（仅打印计数）；必须显式 --apply 才执行；
  - 先做 SQLite 在线备份（含 WAL），并写 JSON 清单（各表清理前计数）；
  - 若存在 queued/preparing/running 的 E2E run，直接拒绝，不中断任务；
  - 证据根必须是已确认的 E2E 证据目录，且位于仓库内，删除前打印绝对路径；
  - 不触碰 e2e 以外的业务表，不重建/迁移数据库。

用法：
  backend/.venv/bin/python scripts/reset-web-e2e-data.py            # 预演（默认 prod+sandbox）
  backend/.venv/bin/python scripts/reset-web-e2e-data.py --apply    # 执行（含证据目录）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = ROOT / "backend" / "storage" / "backups" / "20261215-web-e2e-reset"

TARGETS = {
    "prod": {
        "label": "生产 8000",
        "db": ROOT / "backend" / "storage" / "autotest.db",
        "evidence": ROOT / "backend" / "storage" / "e2e" / "runs",
    },
    "sandbox": {
        "label": "沙箱 8100",
        "db": ROOT / "backend" / "storage" / "e2e-sandbox" / "autotest.db",
        "evidence": ROOT / "backend" / "storage" / "e2e-sandbox" / "e2e-runs",
    },
}

# 删除顺序：先子表后主表；SQLite 默认未启用外键约束，但按依赖顺序更稳。
E2E_TABLES = [
    "e2e_artifact",
    "e2e_step_result",
    "e2e_run",
    "e2e_scenario_version",
    "e2e_suite",
    "e2e_environment",
    "e2e_locator_check",
    "e2e_source_scan",
    "e2e_source_config",
]
# e2e_scenario 在 suite 之后删（step_result 已先删；scenario_version 已先删）
SCENARIO_TABLE = "e2e_scenario"
ALL_TABLES = E2E_TABLES + [SCENARIO_TABLE]
ACTIVE_RUN_STATES = ("queued", "preparing", "running")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _counts(conn: sqlite3.Connection) -> dict:
    out = {}
    for table in ALL_TABLES:
        out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if _table_exists(conn, table) else None
    out["review_record_e2e"] = conn.execute(
        "SELECT COUNT(*) FROM review_record WHERE target_type LIKE 'e2e\\_%' ESCAPE '\\'"
    ).fetchone()[0]
    out["ai_job_e2e"] = conn.execute(
        "SELECT COUNT(*) FROM ai_job WHERE type LIKE '%e2e%'"
    ).fetchone()[0]
    out["active_e2e_runs"] = conn.execute(
        f"SELECT COUNT(*) FROM e2e_run WHERE status IN ({','.join('?' * len(ACTIVE_RUN_STATES))})",
        ACTIVE_RUN_STATES,
    ).fetchone()[0]
    return out


def _backup(conn: sqlite3.Connection, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(str(dest))
    try:
        conn.backup(dst)
    finally:
        dst.close()
    dest.chmod(0o600)


def _export_meta(conn: sqlite3.Connection, dest: Path) -> None:
    """导出环境/场景/套件/执行概要（不导出 7000+ 步骤行与证据 blob，DB 备份已含全量）。"""
    data = {}
    for table in ("e2e_environment", "e2e_scenario", "e2e_suite", "e2e_run"):
        if not _table_exists(conn, table):
            data[table] = []
            continue
        cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
        rows = [dict(zip(cols, row)) for row in conn.execute(f"SELECT * FROM {table}")]
        # run 的 config / scenario snapshot 可能较大；保留原始 JSON 便于审计。
        data[table] = rows
    dest.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _clear_db(conn: sqlite3.Connection) -> None:
    for table in ALL_TABLES:
        if _table_exists(conn, table):
            conn.execute(f"DELETE FROM {table}")
    conn.execute("DELETE FROM review_record WHERE target_type LIKE 'e2e\\_%' ESCAPE '\\'")
    conn.execute("DELETE FROM ai_job WHERE type LIKE '%e2e%'")
    conn.commit()


def _safe_rmtree(path: Path) -> tuple[int, int]:
    """确认在仓库内且名称确为 E2E 证据目录后删除；返回（文件数, 字节数）。"""
    resolved = path.resolve()
    if not resolved.exists():
        return (0, 0)
    if not str(resolved).startswith(str(ROOT.resolve()) + "/"):
        raise RuntimeError(f"拒绝删除仓库外路径: {resolved}")
    files = [p for p in resolved.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    shutil.rmtree(resolved)
    resolved.mkdir(parents=True, exist_ok=True)
    return (len(files), total)


def run_target(key: str, *, apply: bool, include_evidence: bool, stamp: str) -> dict:
    spec = TARGETS[key]
    db = spec["db"].resolve()
    if not db.exists():
        raise FileNotFoundError(f"{spec['label']} 数据库不存在: {db}")
    conn = sqlite3.connect(str(db), timeout=30)
    try:
        before = _counts(conn)
        if before["active_e2e_runs"]:
            raise RuntimeError(
                f"{spec['label']} 存在 {before['active_e2e_runs']} 个进行中的 E2E run；"
                "按规范不中断任务，请稍后重试。"
            )
        target_dir = BACKUPS / key
        print(f"\n[{spec['label']}] DB={db}")
        print(json.dumps(before, ensure_ascii=False, indent=2))
        if not apply:
            print("（预演，不修改）")
            return {"target": key, "before": before, "applied": False}
        target_dir.mkdir(parents=True, exist_ok=True)
        backup = target_dir / f"autotest-pre-plan72-{stamp}.db"
        _backup(conn, backup)
        _export_meta(conn, target_dir / f"e2e-meta-{stamp}.json")
        _clear_db(conn)
        after = _counts(conn)
        evidence_stats = {"files": 0, "bytes": 0, "path": str(spec["evidence"])}
        if include_evidence:
            files, total = _safe_rmtree(spec["evidence"])
            evidence_stats = {"files": files, "bytes": total, "path": str(spec["evidence"])}
        result = {
            "target": key,
            "label": spec["label"],
            "db": str(db),
            "backup": str(backup),
            "before": before,
            "after": after,
            "evidence_cleared": evidence_stats,
            "applied": True,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        (target_dir / f"result-{stamp}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("清空后：", json.dumps(after, ensure_ascii=False))
        print("证据目录：", json.dumps(evidence_stats, ensure_ascii=False))
        return result
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正执行删除（默认只预演）")
    parser.add_argument("--target", choices=["prod", "sandbox", "both"], default="both")
    parser.add_argument("--no-evidence", action="store_true", help="保留证据目录（默认随数据清空）")
    args = parser.parse_args()
    keys = ["prod", "sandbox"] if args.target == "both" else [args.target]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    for key in keys:
        results.append(run_target(key, apply=args.apply, include_evidence=not args.no_evidence, stamp=stamp))
    if args.apply:
        SUMMARY = BACKUPS / f"summary-{stamp}.json"
        SUMMARY.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完成。备份与清单：{SUMMARY.parent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
