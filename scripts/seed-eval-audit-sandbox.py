"""docs/plans/52 浏览器验收种子：向 E2E 沙箱库写入确定性评测验收数据（幂等）。

用法（沙箱库，与生产库隔离；**必须显式设置 ATP_DATABASE_URL，且不得指向正式库**）：
    cd backend && ATP_DATABASE_URL="sqlite:////<仓库绝对路径>/backend/storage/e2e-sandbox/autotest.db" \
      ./.venv/bin/python ../scripts/seed-eval-audit-sandbox.py

写入内容（只写本脚本专属项目，不影响沙箱既有数据）：
- 项目「评测可信度验收」（按天命名，重复执行复用同一天的项目并先软删旧验收数据）
- 需求 + 测试点 + 3 条功能用例：通过型（完整）、待复核型（预期模糊「正常」）、失败型（预期为空）
- 一条「模拟中断评测」任务（status=running、started_at 两小时前）——由平台的僵尸恢复机制翻转为 failed，
  用于浏览器验收「执行失败不得显示为质量良好」的真实 UI 状态
输出：项目 ID（供 e2e-runner/scripts/evaluation-truth-audit.mjs 使用）。
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# N0 夜间隔离保护：必须在 import app / 创建数据库连接之前确认目标是隔离沙箱库。
_RAW_DB_URL = os.environ.get("ATP_DATABASE_URL", "").strip()
if not _RAW_DB_URL:
    sys.stderr.write(
        "拒绝运行：必须显式设置 ATP_DATABASE_URL 指向隔离沙箱库（不能依赖 .env 或默认正式库）。\n"
        "示例：ATP_DATABASE_URL=\"sqlite:////<repo>/backend/storage/e2e-sandbox/autotest.db\"\n"
    )
    raise SystemExit(2)
if not _RAW_DB_URL.startswith("sqlite:///"):
    sys.stderr.write(f"拒绝运行：仅支持 SQLite 隔离库，当前 ATP_DATABASE_URL={_RAW_DB_URL!r}\n")
    raise SystemExit(2)
_REL_OR_ABS = _RAW_DB_URL[len("sqlite:///"):]
_TARGET_DB = (Path(_REL_OR_ABS) if Path(_REL_OR_ABS).is_absolute() else (Path.cwd() / _REL_OR_ABS)).resolve()
_FORMAL_DB = (ROOT / "backend" / "storage" / "autotest.db").resolve()
if _TARGET_DB == _FORMAL_DB:
    sys.stderr.write(f"拒绝运行：目标库是正式库 {_FORMAL_DB}；本脚本只允许写入隔离沙箱库。\n")
    raise SystemExit(2)
if _TARGET_DB.exists() and _TARGET_DB.is_dir():
    sys.stderr.write(f"拒绝运行：目标路径是目录：{_TARGET_DB}\n")
    raise SystemExit(2)
print(f"[isolation] seed 目标隔离库：{_TARGET_DB}（正式库 {_FORMAL_DB} 不会写入）")

sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Document,
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

PROJECT_PREFIX = "评测可信度验收"
PROJECT_B_SUFFIX = "空"


def _iso_week_key() -> str:
    year, week, _ = datetime.now().isocalendar()
    return f"{year}-W{week:02d}"


def main() -> None:
    db = SessionLocal()
    try:
        today = datetime.now().strftime("%Y%m%d")
        name = f"{PROJECT_PREFIX}-{today}"

        # 清理同一天的历史验收数据（软删，不物理删）
        for old in db.query(Project).filter(Project.name.like(f"{PROJECT_PREFIX}-%")).all():
            for case in db.query(TestCase).filter(TestCase.project_id == old.id, TestCase.deleted_at.is_(None)).all():
                case.deleted_at = datetime.utcnow()
            for point in db.query(TestPoint).filter(TestPoint.project_id == old.id, TestPoint.deleted_at.is_(None)).all():
                point.deleted_at = datetime.utcnow()
            for req in db.query(Requirement).filter(Requirement.project_id == old.id, Requirement.deleted_at.is_(None)).all():
                req.deleted_at = datetime.utcnow()
        db.commit()

        project = db.query(Project).filter(Project.name == name).first()
        if project is None:
            project = Project(name=name)
            db.add(project)
            db.flush()
        document = Document(
            name="prd-eval-audit.md", project_id=project.id, doc_type="markdown",
            raw="员工入职需主管审批。审批通过后才能创建员工账号。",
            content_hash=f"eval-audit-doc-{today}", version=1,
        )
        db.add(document)
        db.flush()
        req = Requirement(
            document_id=document.id,
            project_id=project.id,
            title="员工入职审批",
            description="员工入职需主管审批，审批通过后才能创建员工账号。",
            reasoning_type="explicit",
            review_status="approved",
            priority="P1",
            fingerprint=f"eval-audit-req-{today}",
        )
        db.add(req)
        db.flush()
        point = TestPoint(
            project_id=project.id,
            requirement_id=req.id,
            title="审批通过后创建账号",
            source="requirement",
            review_status="approved",
            priority="P1",
            expected_behavior="审批通过后创建员工账号并发送通知",
            fingerprint=f"eval-audit-tp-{today}",
        )
        db.add(point)
        db.flush()
        cases = [
            TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id,
                name="正常入职用例", steps=["提交入职申请", "主管审批通过", "创建账号"],
                expected_result="账号创建成功并收到通知", case_type="functional", status="approved",
            ),
            TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id,
                name="预期模糊用例", steps=["提交入职申请", "主管审批"],
                expected_result="正常", case_type="functional", status="approved",
            ),
            TestCase(
                project_id=project.id, requirement_id=req.id, test_point_id=point.id,
                name="预期缺失用例", steps=["提交入职申请"],
                expected_result="", case_type="functional", status="approved",
            ),
        ]
        db.add_all(cases)
        db.flush()

        # 模拟中断评测：由平台 _restore_stale_running 翻转 failed（浏览器验收真实失败态 UI）
        stale_run = EvaluationRun(
            project_id=project.id,
            name="模拟中断评测（浏览器验收用）",
            target_type="functional_testcase",
            source_type="manual_selection",
            source_ref="",
            status="running",
            config_snapshot={"metrics": {"structure_completeness": True}, "judge": {"enabled": False}, "sample_limit": 200},
            target_snapshot=[],
            total_samples=3,
            started_at=datetime.utcnow() - timedelta(hours=2),
        )
        db.add(stale_run)

        # docs/plans/53 修复 3 验收：项目 A 预置一条已完成的抽样任务（直接落库，不触发 LLM），
        # 项目 B 无任何抽样数据——用于验证跨项目切换的抽样状态清空/自动选中。
        week_key = _iso_week_key()
        existing_sampling = (
            db.query(EvaluationRun)
            .filter(
                EvaluationRun.source_type == "sampling",
                EvaluationRun.project_id == project.id,
                EvaluationRun.source_ref == f"sampling:{project.id}:{week_key}",
            )
            .first()
        )
        if existing_sampling is None:
            sampling_run = EvaluationRun(
                project_id=project.id,
                name=f"抽样复核-{week_key}",
                target_type="mixed",
                source_type="sampling",
                source_ref=f"sampling:{project.id}:{week_key}",
                status="completed",
                config_snapshot={"metrics": {"structure": True}, "judge": {"enabled": True}, "sample_limit": 200},
                target_snapshot=[
                    {"chain": "requirement", "requirement_id": req.id, "title": "员工入职审批（抽样样本）"},
                    {"chain": "testpoint", "test_point_id": point.id, "title": "审批通过后创建账号（抽样样本）"},
                ],
                total_samples=2,
                scope_total=2,
                scope_truncated=False,
                completed_samples=2,
                finished_at=datetime.utcnow(),
            )
            db.add(sampling_run)
            db.flush()
            for idx, ref in enumerate(("requirement", "testpoint")):
                db.add(
                    EvaluationSampleResult(
                        run_id=sampling_run.id,
                        target_ref=f"{ref}:{req.id if ref == 'requirement' else point.id}",
                        target_snapshot=(
                            {"chain": "requirement", "requirement_id": req.id, "title": "员工入职审批（抽样样本）"}
                            if ref == "requirement"
                            else {"chain": "testpoint", "test_point_id": point.id, "title": "审批通过后创建账号（抽样样本）"}
                        ),
                        rule_results={},
                        judge_results={"status": "unavailable", "findings": []},
                        overall_status="passed",
                        issue_codes=[],
                    )
                )
        db.commit()

        # 项目 B：无抽样数据（跨项目切换验收）
        name_b = f"{PROJECT_PREFIX}{PROJECT_B_SUFFIX}-{today}"
        project_b = db.query(Project).filter(Project.name == name_b).first()
        if project_b is None:
            project_b = Project(name=name_b)
            db.add(project_b)
            db.flush()
        db.commit()
        print(f"PROJECT_ID={project.id}")
        print(f"PROJECT_NAME={name}")
        print(f"PROJECT_B_ID={project_b.id}")
        print(f"PROJECT_B_NAME={name_b}")
        print(f"CASE_IDS={[case.id for case in cases]}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
