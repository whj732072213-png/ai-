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
from app.models import BusinessRule, Clarification, Document, Environment, Evidence, LlmCallLog, Requirement, TestCase, TestPoint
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


def cmd_golden_export(args) -> None:
    """金标基准预标注导出（docs/plans/25）：AI 预标注关键样本工作簿，供业务负责人确认、测试人员复核口径。

    抽样优先级：未解决冲突/歧义 > 信息不足(unknown) > 推断(inferred) > 明确(explicit，分层补齐)；
    每桶内按文档轮转抽样保证文档覆盖均衡，总数受 --limit 约束。
    """
    from collections import defaultdict

    from openpyxl import Workbook

    from app.casegen.exporter import _safe_output

    db = SessionLocal()
    doc_ids = [int(part) for part in (args.doc_ids or "").split(",") if part.strip()] if args.doc_ids else None
    base = db.query(Requirement).filter(Requirement.deleted_at.is_(None))
    if doc_ids:
        base = base.filter(Requirement.document_id.in_(doc_ids))
    requirements = base.order_by(Requirement.id).all()

    clar_by_req: dict[int, list] = defaultdict(list)
    for row in db.query(Clarification).filter(Clarification.requirement_id.in_([r.id for r in requirements])).all():
        clar_by_req[row.requirement_id].append(row)
    open_conflict = [r for r in requirements if any(c.kind in ("inconsistency", "conflict") and (c.status or "open") == "open" for c in clar_by_req.get(r.id, []))]
    unknown = [r for r in requirements if r.reasoning_type == "unknown" and r.id not in {x.id for x in open_conflict}]
    inferred = [r for r in requirements if r.reasoning_type == "inferred" and r.id not in {x.id for x in open_conflict + unknown}]
    explicit = [r for r in requirements if r.reasoning_type == "explicit" and r.id not in {x.id for x in open_conflict + unknown + inferred}]

    def balanced(bucket: list, quota: int) -> list:
        """按文档轮转抽样，保证文档覆盖均衡；文档缺失时按 id 顺序。"""
        by_doc: dict[int, list] = defaultdict(list)
        for item in bucket:
            by_doc[item.document_id].append(item)
        picked: list = []
        while len(picked) < quota and by_doc:
            for doc_id in list(by_doc):
                if len(picked) >= quota:
                    break
                if by_doc[doc_id]:
                    picked.append(by_doc[doc_id].pop(0))
                else:
                    by_doc.pop(doc_id)
        return picked

    limit = max(1, int(args.limit or 100))
    selected = []
    for bucket in (open_conflict, unknown, inferred, explicit):
        if len(selected) >= limit:
            break
        selected.extend(balanced(bucket, limit - len(selected)))
    selected = selected[:limit]

    evidence_by_req: dict[int, list] = defaultdict(list)
    for row in db.query(Evidence).filter(Evidence.target_id.in_([r.id for r in selected]), Evidence.target_type == "requirement").all():
        evidence_by_req[row.target_id].append(row.quote or "")
    rules_by_req: dict[int, list] = defaultdict(list)
    for row in db.query(BusinessRule).filter(BusinessRule.requirement_id.in_([r.id for r in selected]), BusinessRule.stale.is_(False)).all():
        rules_by_req[row.requirement_id].append(row)
    rule_evidence: dict[int, list] = defaultdict(list)
    rule_ids = [rule.id for rows in rules_by_req.values() for rule in rows]
    if rule_ids:
        for row in db.query(Evidence).filter(Evidence.target_id.in_(rule_ids), Evidence.target_type == "business_rule").all():
            rule_evidence[row.target_id].append(row.quote or "")
    points_by_req: dict[int, list] = defaultdict(list)
    for row in db.query(TestPoint).filter(TestPoint.requirement_id.in_([r.id for r in selected]), TestPoint.deleted_at.is_(None)).all():
        points_by_req[row.requirement_id].append(row)

    doc_names = {item.id: item.name for item in db.query(Document).filter(Document.id.in_({r.document_id for r in selected})).all()}

    workbook = Workbook()

    readme = workbook.active
    readme.title = "标注说明"
    readme.append(["金标基准预标注工作簿（AI 预标注初稿）"])
    readme.append(["流程", "AI 预标注（本表已填列）→ 业务负责人确认关键需求/规则与歧义真伪 → 测试人员复核「应有测试场景/预期可判定」口径 → 争议项由第二人仲裁"])
    readme.append(["人工投入", "首轮上限 1 人日（约 8 小时）；优先覆盖约 100 条关键需求/规则，包含已知冲突和歧义；超出上限再按实际收益扩样"])
    readme.append(["抽样", f"本次导出 {len(selected)} 条需求 + 关联规则/澄清/测试点抽样；优先级：未解决冲突/歧义 > 信息不足 > 推断 > 明确"])
    readme.append(["文档范围", ", ".join(f"#{doc_id} {doc_names.get(doc_id, '')}" for doc_id in sorted({r.document_id for r in selected}))])

    sheet = workbook.create_sheet("需求预标注")
    sheet.append([
        "文档ID", "文档名", "需求ID", "模块", "标题", "描述", "依据类型", "审核状态", "证据引文(AI预标注)", "规则数",
        "澄清问题(AI预标注)", "人工:是否关键需求(是/否/争议)", "人工:需求表述是否正确(是/否/需改)", "人工:备注", "仲裁:备注",
    ])
    for r in selected:
        sheet.append([
            r.document_id, doc_names.get(r.document_id, ""), r.id, r.module_name or "", r.title, (r.description or "")[:300],
            r.reasoning_type, r.review_status, " | ".join(evidence_by_req.get(r.id, [])[:3])[:400],
            len(rules_by_req.get(r.id, [])),
            " | ".join((c.question or "")[:120] for c in clar_by_req.get(r.id, [])[:5]),
            "", "", "", "",
        ])

    rules_sheet = workbook.create_sheet("规则预标注")
    rules_sheet.append([
        "需求ID", "规则ID", "规则名", "规则描述", "是否明确", "证据引文(AI预标注)",
        "人工:是否关键规则(是/否/争议)", "人工:规则是否正确(是/否/需改)", "人工:应有测试场景", "仲裁:备注",
    ])
    for r in selected:
        for rule in rules_by_req.get(r.id, []):
            rules_sheet.append([
                r.id, rule.id, rule.name or "", (rule.description or "")[:300],
                "是" if (rule.is_explicit and not rule.needs_confirmation) else "否",
                " | ".join(rule_evidence.get(rule.id, [])[:3])[:400], "", "", "", "",
            ])

    conflict_sheet = workbook.create_sheet("冲突与歧义预标注")
    conflict_sheet.append([
        "需求ID", "澄清ID", "类型", "问题", "原因", "状态",
        "人工:是否真冲突/歧义(是/否/误报)", "人工:歧义类型(矛盾/边界口径/接口数量/其他)", "人工:备注", "仲裁:备注",
    ])
    for r in selected:
        for c in clar_by_req.get(r.id, []):
            conflict_sheet.append([
                r.id, c.id, c.kind, (c.question or "")[:300], (c.reason or "")[:200], c.status or "open",
                "", "", "", "",
            ])

    points_sheet = workbook.create_sheet("测试点抽样预标注")
    points_sheet.append([
        "需求ID", "测试点ID", "标题", "预期", "关联规则(AI预标注)",
        "人工:是否关键测试场景(是/否/争议)", "人工:预期是否可判定(是/否/需改)", "人工:备注",
    ])
    for r in selected:
        for p in points_by_req.get(r.id, [])[:5]:
            points_sheet.append([
                r.id, p.id, p.title, (p.expected_behavior or "")[:200],
                " | ".join(str(ref.get("rule_id")) for ref in (p.rule_refs or [])),
                "", "", "",
            ])

    output = _safe_output(args.output) if args.output else "storage/pilot/golden-prestudy.xlsx"
    workbook.save(output)
    db.close()
    print(f"金标预标注工作簿已导出：{output}（需求 {len(selected)} 条）")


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

    p = sub.add_parser("golden-export")
    p.add_argument("--doc-ids", default=None, help="逗号分隔的文档 ID；不传=全部文档")
    p.add_argument("--limit", type=int, default=100, help="需求抽样上限（默认 100，对应约 1 人日标注量）")
    p.add_argument("--output", default=None, help="输出 xlsx 路径（默认 storage/pilot/golden-prestudy.xlsx）")
    p.set_defaults(func=cmd_golden_export)

    return parser


def main() -> None:
    init_db()
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
