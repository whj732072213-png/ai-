import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Environment, Execution, ExecutionResult, TestCase

BACKEND_ROOT = Path(__file__).resolve().parents[2]

EXECUTION_TIMEOUT_SECONDS = 600


def _execution_timeout(total_cases: int) -> int:
    """动态超时：串行执行 N 个用例，每用例最多 request_timeout 秒。

    固定 600s 会在约 20 个慢用例时误判整批失败；按用例数线性放大，
    上限 2 小时防失控。
    """
    per_case = float(getattr(settings, "request_timeout", 30) or 30)
    return min(7200, max(EXECUTION_TIMEOUT_SECONDS, int(total_cases * (per_case + 5)) + 120))


def _subprocess_env(execution_id: int) -> dict:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "ATP_RUN_EXECUTION_ID": str(execution_id),
        "ATP_DATABASE_URL": settings.database_url,
        "ATP_ALLURE_RESULTS_DIR": settings.allure_results_dir,
    }
    for key in ("HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "LANG", "PYTHONIOENCODING"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


def _execution_command(execution_id: int) -> list[str]:
    allure_dir = str((BACKEND_ROOT / settings.allure_results_dir / f"exec-{execution_id}").resolve())
    return [
        sys.executable,
        "-m",
        "pytest",
        "app/runner/test_engine.py",
        "-q",
        "--alluredir",
        allure_dir,
    ]


def _prepare_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> tuple[Execution, int]:
    """筛选可执行用例并创建 running 状态的 Execution 记录。"""
    base_filter = (
        TestCase.status.in_(statuses),
        TestCase.deleted_at.is_(None),
        or_(TestCase.case_type == "api", TestCase.case_type.is_(None)),
    )
    # 已失效（上游规则变更/需求被合并）的用例不参与执行，但仍统计出来告知用户
    skipped_stale = db.query(TestCase).filter(*base_filter, TestCase.stale.is_(True)).count()
    query = db.query(TestCase).filter(
        *base_filter,
        or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
    )
    if levels:
        query = query.filter(TestCase.level.in_(levels))
    cases = query.order_by(TestCase.level, TestCase.id).all()

    execution = Execution(
        environment_id=environment_id,
        name=f"run-{datetime.utcnow().isoformat(timespec='seconds')}",
        status="running",
        total=len(cases),
        case_ids=[case.id for case in cases],
        started_at=datetime.utcnow(),
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)
    return execution, skipped_stale


def _run_subprocess_and_finalize(db: Session, execution: Execution) -> int | None:
    """执行 pytest 子进程并收敛 Execution 状态（completed/failed）。

    超时与任意子进程异常都收敛为 failed，不让 running 悬挂（同步与后台路径共用）。
    返回子进程 returncode（未跑子进程/超时/异常时返回 None）。
    """
    if not (execution.case_ids or []):
        execution.status = "completed"
        execution.finished_at = datetime.utcnow()
        db.commit()
        return None

    allure_dir = str((BACKEND_ROOT / settings.allure_results_dir / f"exec-{execution.id}").resolve())
    command = [
        sys.executable,
        "-m",
        "pytest",
        "app/runner/test_engine.py",
        "-q",
        "--alluredir",
        allure_dir,
    ]
    try:
        process = subprocess.run(
            command,
            cwd=str(BACKEND_ROOT),
            env=_subprocess_env(execution.id),
            capture_output=True,
            text=True,
            timeout=_execution_timeout(len(execution.case_ids or [])),
        )
    except subprocess.TimeoutExpired:
        execution.status = "failed"
        execution.finished_at = datetime.utcnow()
        db.commit()
        return None
    except Exception:  # noqa: BLE001
        # 子进程启动失败等异常（如 pytest 不可用）：同样收敛 failed，避免 running 悬挂
        db.rollback()
        execution.status = "failed"
        execution.finished_at = datetime.utcnow()
        db.commit()
        return None

    results = db.query(ExecutionResult).filter(ExecutionResult.execution_id == execution.id).all()
    passed = sum(1 for result in results if result.status == "passed")
    # 非 0 退出且结果行数不足（收集错误/import 失败等）视为失败，避免「完成但数字对不上」
    if process.returncode != 0 and len(results) < len(execution.case_ids or []):
        execution.status = "failed"
        execution.passed = passed
        execution.failed = len(results) - passed
        execution.finished_at = datetime.utcnow()
        db.commit()
        return process.returncode
    execution.status = "completed"
    execution.passed = passed
    execution.failed = len(results) - passed
    execution.finished_at = datetime.utcnow()
    execution.allure_dir = allure_dir
    db.commit()
    return process.returncode


def run_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> dict:
    """同步执行（wait=true）：创建记录 → 请求内跑子进程 → 返回汇总。"""
    execution, skipped_stale = _prepare_execution(
        db, environment_id=environment_id, levels=levels, statuses=statuses
    )
    if not (execution.case_ids or []):
        _run_subprocess_and_finalize(db, execution)
        return {
            "execution_id": execution.id,
            "total": 0,
            "passed": 0,
            "failed": 0,
            "allure_dir": "",
            "returncode": 0,
            "stdout": "no cases matched",
            "skipped_stale": skipped_stale,
        }
    returncode = _run_subprocess_and_finalize(db, execution)
    db.refresh(execution)
    return {
        "execution_id": execution.id,
        "status": execution.status,
        "total": execution.total,
        "passed": execution.passed,
        "failed": execution.failed,
        "allure_dir": execution.allure_dir,
        "returncode": returncode if returncode is not None else 0,
        "stdout": f"status={execution.status}",
        "skipped_stale": skipped_stale,
    }


def run_execution_background(execution_id: int, session_factory=None) -> None:
    """后台线程执行（wait=false）：子进程跑用例，Execution 状态由 running 收敛为 completed/failed。"""
    if session_factory is None:
        from app.core.db import SessionLocal

        session_factory = SessionLocal
    db = session_factory()
    try:
        execution = db.get(Execution, execution_id)
        if execution is None:
            return
        _run_subprocess_and_finalize(db, execution)
    except Exception:  # noqa: BLE001
        db.rollback()
        execution = db.get(Execution, execution_id)
        if execution is not None:
            execution.status = "failed"
            execution.finished_at = datetime.utcnow()
            db.commit()
    finally:
        db.close()


def start_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> dict:
    """后台执行（wait=false）：创建记录并立即返回，前端轮询详情看进度。"""
    execution, skipped_stale = _prepare_execution(
        db, environment_id=environment_id, levels=levels, statuses=statuses
    )
    threading.Thread(
        target=run_execution_background,
        args=(execution.id,),
        daemon=True,
    ).start()
    return {
        "execution_id": execution.id,
        "status": "running",
        "total": execution.total,
        "skipped_stale": skipped_stale,
    }
