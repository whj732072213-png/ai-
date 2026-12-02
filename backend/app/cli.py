import argparse
import json
import shutil
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from app.casegen.exporter import export_pytest
from app.casegen.service import generate_cases_and_store
from app.core.backfill import backfill
from app.core.config import settings
from app.core.db import SessionLocal, init_db
from app.models import Document, Environment, LlmCallLog, TestCase, TestPoint
from app.parsers.openapi import parse_document
from app.requirement.service import recover_stalled_jobs
from app.runner.service import run_execution
from app.testpoint.service import generate_and_store


def _get_document(db, doc_id: int) -> Document:
    document = db.get(Document, doc_id)
    if document is None:
        raise SystemExit(f"document {doc_id} not found")
    return document


def cmd_parse(args) -> None:
    db = SessionLocal()
    raw = Path(args.file).read_text(encoding="utf-8")
    document, hit = parse_document(db, args.name or Path(args.file).name, raw)
    print(json.dumps({"document_id": document.id, "cache_hit": hit, "specs": len(document.specs), "diagnosis": document.diagnosis_report}, ensure_ascii=False, indent=2))


def cmd_gen(args) -> None:
    db = SessionLocal()
    document = _get_document(db, args.doc_id)
    point_stats = generate_and_store(
        db, document, use_schemathesis=not args.skip_schemathesis, use_llm=not args.skip_llm
    )
    case_stats = generate_cases_and_store(db, document, use_llm=not args.skip_llm)
    print(json.dumps({"points": point_stats, "cases": case_stats}, ensure_ascii=False, indent=2))


def cmd_approve(args) -> None:
    db = SessionLocal()
    document = _get_document(db, args.doc_id)
    spec_ids = [api.id for api in document.specs]
    point_ids = [
        point.id
        for point in db.query(TestPoint)
        .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None))
        .all()
    ]
    result = {}
    if args.what in ("points", "both"):
        result["points"] = (
            db.query(TestPoint)
            .filter(
                TestPoint.api_spec_id.in_(spec_ids),
                TestPoint.deleted_at.is_(None),
                TestPoint.review_status != "rejected",
            )
            .update({TestPoint.review_status: args.status}, synchronize_session=False)
        )
    if args.what in ("cases", "both"):
        result["cases"] = (
            db.query(TestCase)
            .filter(
                TestCase.test_point_id.in_(point_ids),
                TestCase.deleted_at.is_(None),
                TestCase.status != "rejected",
            )
            .update({TestCase.status: args.status}, synchronize_session=False)
        )
    db.commit()
    print(json.dumps(result, ensure_ascii=False))


def cmd_env(args) -> None:
    db = SessionLocal()
    environment = db.query(Environment).filter(Environment.name == args.name).first()
    if environment is None:
        environment = Environment(name=args.name, base_url=args.base_url, static_token=args.token or "")
        db.add(environment)
    else:
        environment.base_url = args.base_url
        environment.static_token = args.token or env_default(environment.static_token)
    db.commit()
    db.refresh(environment)
    print(json.dumps({"environment_id": environment.id, "name": environment.name, "base_url": environment.base_url}))


def env_default(value: str) -> str:
    return value or ""


def cmd_run(args) -> None:
    db = SessionLocal()
    levels = args.level.split(",") if args.level else None
    statuses = tuple(args.status.split(","))
    summary = run_execution(db, environment_id=args.env_id, levels=levels, statuses=statuses)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_export(args) -> None:
    db = SessionLocal()
    statuses = tuple(args.status.split(","))
    result = export_pytest(db, output=args.output, environment_id=args.env_id, statuses=statuses)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_stats(args) -> None:
    db = SessionLocal()
    document = _get_document(db, args.doc_id)
    spec_ids = [api.id for api in document.specs]
    points = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None))
        .all()
    )
    point_ids = [point.id for point in points]
    cases = (
        db.query(TestCase)
        .filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None))
        .all()
        if point_ids
        else []
    )
    print(json.dumps({
        "points_total": len(points),
        "points_by_source": dict(Counter(point.source for point in points)),
        "points_by_priority": dict(Counter(point.priority for point in points)),
        "points_by_review": dict(Counter(point.review_status for point in points)),
        "points_multi_source": sum(1 for point in points if len(point.sources or []) > 1),
        "cases_total": len(cases),
        "cases_by_status": dict(Counter(case.status for case in cases)),
        "cases_by_level": dict(Counter(case.level for case in cases)),
    }, ensure_ascii=False, indent=2))


def cmd_logs(args) -> None:
    db = SessionLocal()
    logs = db.query(LlmCallLog).order_by(LlmCallLog.id.desc()).limit(args.limit).all()
    for log in logs:
        print(json.dumps({
            "id": log.id,
            "status": log.status,
            "cache_hit": log.cache_hit,
            "model": log.model,
            "prompt_version": log.prompt_version,
            "tokens_in": log.tokens_in,
            "tokens_out": log.tokens_out,
            "cost": log.cost,
            "latency_ms": log.latency_ms,
        }, ensure_ascii=False))


def cmd_backfill(args) -> None:
    db = SessionLocal()
    print(json.dumps(backfill(db, dry_run=args.dry_run), ensure_ascii=False))


def cmd_recover_jobs(args) -> None:
    db = SessionLocal()
    try:
        print(json.dumps(recover_stalled_jobs(db, document_id=args.doc_id), ensure_ascii=False))
    finally:
        db.close()


def _database_path() -> Path:
    url = settings.database_url
    if url.startswith("sqlite:///"):
        return Path(url[len("sqlite:///") :])
    raise SystemExit(f"不支持的数据库地址（仅支持本地 SQLite）：{url}")


def cmd_backup(args) -> None:
    """用 SQLite 在线备份 API 生成一致性快照（含 WAL 合并），不依赖停机。"""
    source_path = _database_path()
    if not source_path.exists():
        raise SystemExit(f"数据库不存在：{source_path}")
    target = Path(args.output) if args.output else source_path.parent / "backups" / f"autotest-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(source_path))
    dest = sqlite3.connect(str(target))
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    print(f"备份完成：{target}")


def cmd_restore(args) -> None:
    """从备份文件恢复数据库（会先自动备份当前库到 backups/）。请先停止平台服务。"""
    source = Path(args.source)
    if not source.exists():
        raise SystemExit(f"备份文件不存在：{source}")
    db_path = _database_path()
    if db_path.exists():
        pre = db_path.parent / "backups" / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        pre.parent.mkdir(parents=True, exist_ok=True)
        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(pre))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        print(f"恢复前已备份当前库：{pre}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, db_path)
    print(f"恢复完成：{db_path} ← {source}（请重启平台生效）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autotest")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("initdb")
    p.set_defaults(func=lambda args: (init_db(), print("db ready")))

    p = sub.add_parser("backup")
    p.add_argument("--output", default=None, help="备份文件路径（默认 storage/backups/autotest-时间戳.db）")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("restore")
    p.add_argument("--source", required=True, help="备份文件路径")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("parse")
    p.add_argument("--file", required=True)
    p.add_argument("--name", default=None)
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("gen")
    p.add_argument("--doc-id", type=int, required=True)
    p.add_argument("--skip-schemathesis", action="store_true")
    p.add_argument("--skip-llm", action="store_true")
    p.set_defaults(func=cmd_gen)

    p = sub.add_parser("approve")
    p.add_argument("--doc-id", type=int, required=True)
    p.add_argument("--what", choices=["points", "cases", "both"], default="both")
    p.add_argument("--status", default="approved")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("env")
    p.add_argument("--name", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--token", default="")
    p.set_defaults(func=cmd_env)

    p = sub.add_parser("run")
    p.add_argument("--env-id", type=int, required=True)
    p.add_argument("--level", default=None)
    p.add_argument("--status", default="approved")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("export")
    p.add_argument("--output", required=True)
    p.add_argument("--env-id", type=int, default=None)
    p.add_argument("--status", default="approved")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("stats")
    p.add_argument("--doc-id", type=int, required=True)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("logs")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("backfill")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_backfill)

    p = sub.add_parser("recover-jobs")
    p.add_argument("--doc-id", type=int, default=None)
    p.set_defaults(func=cmd_recover_jobs)

    return parser


def main() -> None:
    init_db()
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
