import os
import re
import signal
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.conflict import obj_has_unresolved
from app.models import Environment, Execution, ExecutionResult, TestCase

BACKEND_ROOT = Path(__file__).resolve().parents[2]

EXECUTION_TIMEOUT_SECONDS = 600

# docs/plans/24 C1：执行域进程/线程注册表——取消（终止 pytest 进程组）与僵尸判定（线程/进程存活）共用
# P1-3：并发闸在同一把锁内完成「僵尸修复→计数→建行」，故锁须可重入（fixup 内部复用 execution_alive）
_EXECUTION_LOCK = threading.RLock()
_EXECUTION_PROCESSES: dict[int, subprocess.Popen] = {}
_EXECUTION_THREADS: dict[int, threading.Thread] = {}

ERROR_SUMMARY_MAX_CHARS = 2000

# 常见凭据头/键值模式：失败摘要落库前先脱敏（先脱敏再截断，docs/plans/24 C1）
# 键值类按行整体掩码（值可能含空格，如 "Authorization: Bearer xxx"），Bearer 令牌单独兜底
_SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization|proxy-authorization|api[-_]?key|x-api-key|token|secret|password|cookie)\s*[:=][^\r\n]*"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+"),
]


def _execution_timeout(total_cases: int, case_timeout: float | None = None) -> int:
    """docs/plans/24 C1 动态超时：min(7200, max(600, N×(单用例超时+5)+120)) 秒。

    单用例超时取执行环境 timeout；未配置回退全局 request_timeout。
    固定 600s 会在慢用例批次误判整批失败；按用例数线性放大，上限 2 小时防失控。
    """
    per_case = float(case_timeout) if case_timeout else float(getattr(settings, "request_timeout", 30) or 30)
    return min(7200, max(600, int(total_cases * (per_case + 5)) + 120))


def scrub_execution_output(db: Session, text: str, *, execution_id: int | None = None) -> str:
    """失败摘要脱敏：替换常见凭据模式与环境静态 token 字面量；返回长度受限摘要。"""
    scrubbed = text or ""
    secrets: list[str] = []
    if execution_id is not None:
        execution = db.get(Execution, execution_id)
        if execution is not None and execution.environment_id is not None:
            env_row = db.get(Environment, execution.environment_id)
            if env_row is not None and env_row.static_token:
                secrets.append(env_row.static_token)
    for secret in secrets:
        if secret:
            scrubbed = scrubbed.replace(secret, "***")
    for pattern in _SECRET_PATTERNS:
        scrubbed = pattern.sub(lambda m: f"{m.group(1)}=***", scrubbed)
    return scrubbed[-ERROR_SUMMARY_MAX_CHARS:]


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
    case_timeout: float | None = None,
) -> tuple[Execution, int, int]:
    """筛选可执行用例并创建 running 状态的 Execution 记录。

    docs/reviews/2026-12-06 P1-2/P2-4：创建时把服务端动态超时（秒）与失效用例跳过数落库，
    前端轮询上限/启动提示直接使用服务端值。
    B2/D3 §4.2.4：存在未解决冲突的用例不参与执行，统计为 skipped_conflict。
    """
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
    candidates = query.order_by(TestCase.level, TestCase.id).all()
    skipped_conflict = 0
    cases = []
    for case in candidates:
        if obj_has_unresolved(case):
            skipped_conflict += 1
        else:
            cases.append(case)

    execution = Execution(
        environment_id=environment_id,
        name=f"run-{datetime.utcnow().isoformat(timespec='seconds')}",
        status="running",
        total=len(cases),
        case_ids=[case.id for case in cases],
        started_at=datetime.utcnow(),
        timeout_seconds=_execution_timeout(len(cases), case_timeout),
        skipped_stale=skipped_stale,
        skipped_conflict=skipped_conflict,
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)
    return execution, skipped_stale, skipped_conflict


def _finalize_if_running(db: Session, execution_id: int, **fields) -> bool:
    """原子条件终态更新：仅当执行仍为 running 时写入。

    取消端点与 worker 收敛存在竞争：worker 在 communicate 返回后先查一次状态，
    但取消提交可能发生在这之后。用单条条件 UPDATE（WHERE status='running'）兜底，
    确保已提交的 cancelled 不会被 failed/completed 覆盖（复核轮 P1 取消竞态）。
    """
    updates = dict(fields)
    updates.setdefault("finished_at", datetime.utcnow())
    updated = (
        db.query(Execution)
        .filter(Execution.id == execution_id, Execution.status == "running")
        .update(updates, synchronize_session=False)
    )
    db.commit()
    return bool(updated)


def _run_subprocess_and_finalize(db: Session, execution: Execution, case_timeout: float | None = None) -> int | None:
    """执行 pytest 子进程并收敛 Execution 状态（completed/failed）。

    docs/plans/24 C1：
    - 子进程以进程组启动并登记注册表，取消时 killpg 终止整个 pytest 进程树；
    - 超时/子进程异常收敛为 failed，并落 error_code/return_code/error_summary
      （摘要=stdout/stderr 尾部，先脱敏再截断 2000 字符，不存完整输出）；
    - 终态一律 `_finalize_if_running` 条件更新：已取消的执行不会被本函数覆盖。
    返回子进程 returncode（未跑子进程/超时/异常时返回 None）。
    """
    execution_id = execution.id
    if not (execution.case_ids or []):
        _finalize_if_running(db, execution_id, status="completed")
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
        process = subprocess.Popen(
            command,
            cwd=str(BACKEND_ROOT),
            env=_subprocess_env(execution.id),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,  # 独立进程组：取消时 killpg 覆盖 pytest 及其子进程
        )
        with _EXECUTION_LOCK:
            _EXECUTION_PROCESSES[execution_id] = process
        try:
            stdout, stderr = process.communicate(timeout=_execution_timeout(len(execution.case_ids or []), case_timeout))
        except subprocess.TimeoutExpired:
            _kill_process_group(process)
            try:
                process.communicate()
            except Exception:  # noqa: BLE001 第二次收割失败不阻塞状态收敛
                pass
            db.rollback()
            _finalize_if_running(
                db,
                execution_id,
                status="failed",
                error_code="timeout",
                error_summary=scrub_execution_output(
                    db, f"执行超时（动态上限 {_execution_timeout(len(execution.case_ids or []), case_timeout)}s）",
                    execution_id=execution_id,
                ),
            )
            return None
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _finalize_if_running(
            db,
            execution_id,
            status="failed",
            error_code="start_failed",
            error_summary=scrub_execution_output(db, f"子进程启动失败：{exc}", execution_id=execution_id),
        )
        return None
    finally:
        with _EXECUTION_LOCK:
            _EXECUTION_PROCESSES.pop(execution_id, None)

    # 已取消：取消端点已置状态并终止进程组，不再覆盖（条件更新兜底竞争窗口）
    db.rollback()
    results = db.query(ExecutionResult).filter(ExecutionResult.execution_id == execution_id).all()
    passed = sum(1 for result in results if result.status == "passed")
    # 非 0 退出且结果行数不足（收集错误/import 失败等）视为失败，避免「完成但数字对不上」
    if process.returncode != 0 and len(results) < len(execution.case_ids or []):
        _finalize_if_running(
            db,
            execution_id,
            status="failed",
            error_code="subprocess_failed",
            return_code=process.returncode,
            error_summary=scrub_execution_output(db, "\n".join((stderr or "", stdout or ""))[-4000:], execution_id=execution_id),
            passed=passed,
            failed=len(results) - passed,
        )
        return process.returncode
    _finalize_if_running(
        db,
        execution_id,
        status="completed",
        passed=passed,
        failed=len(results) - passed,
        allure_dir=allure_dir,
    )
    return process.returncode


def _kill_process_group(process: subprocess.Popen) -> None:
    """终止整个进程组（SIGTERM → 宽限 SIGKILL），只作用于本进程树。"""
    if process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        process.wait()


def execution_alive(execution_id: int) -> bool:
    """僵尸判定依据：后台线程或 pytest 子进程任一存活即视为仍在执行。"""
    with _EXECUTION_LOCK:
        thread = _EXECUTION_THREADS.get(execution_id)
        process = _EXECUTION_PROCESSES.get(execution_id)
    if thread is not None and thread.is_alive():
        return True
    if process is not None and process.poll() is None:
        return True
    return False


def cancel_execution(db: Session, execution_id: int) -> dict:
    """docs/plans/24 C1：批次取消——终止 pytest 进程组（进程仍存活时）。

    已结束的执行不可取消；取消后状态置 cancelled（含 error_code=cancelled），
    后台线程收敛时不得覆盖该状态。
    P1 竞态修复：先提交 cancelled（条件更新，仅 running 行），再 killpg——
    这样 worker 在 killpg 等待期间完成的终态条件更新必然竞态失败，不会覆盖取消。
    """
    execution = db.get(Execution, execution_id)
    if execution is None:
        return {"cancelled": False, "error": "execution not found"}
    if execution.status != "running":
        return {"cancelled": False, "error": f"执行已结束（{execution.status}），无需取消"}
    # 先落库 cancelled（仅对 running 行生效），再终止进程组
    updated = (
        db.query(Execution)
        .filter(Execution.id == execution_id, Execution.status == "running")
        .update(
            {
                "status": "cancelled",
                "error_code": "cancelled",
                "error_summary": "用户取消执行",
                "finished_at": datetime.utcnow(),
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if not updated:
        return {"cancelled": False, "error": "执行状态已变化（可能已结束），无需取消"}
    with _EXECUTION_LOCK:
        process = _EXECUTION_PROCESSES.get(execution_id)
    if process is not None and process.poll() is None:
        _kill_process_group(process)
    return {"cancelled": True, "execution_id": execution_id, "status": "cancelled"}


class ExecutionConcurrencyError(RuntimeError):
    """docs/reviews/2026-12-06 P1-3：执行并发闸已满，由 API 层转为 429。"""


def _fixup_stale_executions(db: Session) -> int:
    """僵尸执行兜底（docs/plans/24 C1）：后台线程与 pytest 子进程均不存活 → 落 failed(stalled)。

    由列表/详情读取与并发闸计数前调用；返回修复条数。
    """
    running = db.query(Execution).filter(Execution.status == "running").all()
    fixed = 0
    for execution in running:
        if execution_alive(execution.id):
            continue
        execution.status = "failed"
        execution.error_code = "stalled"
        execution.error_summary = "任务可能已中断（平台重启或任务进程异常退出）"
        execution.finished_at = execution.finished_at or datetime.utcnow()
        fixed += 1
    if fixed:
        db.commit()
    return fixed


def _environment_case_timeout(db: Session, environment_id: int | None) -> float | None:
    """docs/plans/24 C1：单用例超时取执行环境 timeout；未配置回退全局 request_timeout。"""
    if environment_id is None:
        return None
    row = db.get(Environment, environment_id)
    return float(row.timeout) if row is not None and row.timeout else None


def run_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> dict:
    """同步执行（wait=true）：创建记录 → 请求内跑子进程 → 返回汇总。

    P1-3：与后台执行共用并发闸（计数 + 建行在同一把锁内，SQLite 单进程约束）。
    """
    case_timeout = _environment_case_timeout(db, environment_id)
    with _EXECUTION_LOCK:
        _fixup_stale_executions(db)
        active = db.query(Execution).filter(Execution.status == "running").count()
        if active >= settings.execution_max_concurrency:
            raise ExecutionConcurrencyError(
                f"执行并发已达上限（{settings.execution_max_concurrency}），请等待当前执行结束后再发起"
            )
        execution, skipped_stale, skipped_conflict = _prepare_execution(
            db, environment_id=environment_id, levels=levels, statuses=statuses, case_timeout=case_timeout
        )
    if not (execution.case_ids or []):
        _run_subprocess_and_finalize(db, execution, case_timeout=case_timeout)
        return {
            "execution_id": execution.id,
            "total": 0,
            "passed": 0,
            "failed": 0,
            "allure_dir": "",
            "returncode": 0,
            "stdout": "no cases matched",
            "skipped_stale": skipped_stale,
            "skipped_conflict": skipped_conflict,
            "timeout_seconds": execution.timeout_seconds,
        }
    returncode = _run_subprocess_and_finalize(db, execution, case_timeout=case_timeout)
    db.refresh(execution)
    return {
        "execution_id": execution.id,
        "status": execution.status,
        "total": execution.total,
        "passed": execution.passed,
        "failed": execution.failed,
        "allure_dir": execution.allure_dir,
        "error_code": execution.error_code,
        "returncode": returncode if returncode is not None else 0,
        "stdout": f"status={execution.status}",
        "skipped_stale": skipped_stale,
        "skipped_conflict": skipped_conflict,
        "timeout_seconds": execution.timeout_seconds,
    }


def run_execution_background(execution_id: int, session_factory=None, case_timeout: float | None = None) -> None:
    """后台线程执行（wait=false）：子进程跑用例，Execution 状态由 running 收敛为 completed/failed。"""
    if session_factory is None:
        from app.core.db import SessionLocal

        session_factory = SessionLocal
    with _EXECUTION_LOCK:
        _EXECUTION_THREADS[execution_id] = threading.current_thread()
    db = session_factory()
    try:
        execution = db.get(Execution, execution_id)
        if execution is None:
            return
        _run_subprocess_and_finalize(db, execution, case_timeout=case_timeout)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _finalize_if_running(
            db,
            execution_id,
            status="failed",
            error_code="worker_crashed",
            error_summary=scrub_execution_output(db, f"执行线程异常：{exc}", execution_id=execution_id),
        )
    finally:
        db.close()
        with _EXECUTION_LOCK:
            _EXECUTION_THREADS.pop(execution_id, None)
            _EXECUTION_PROCESSES.pop(execution_id, None)


def start_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> dict:
    """后台执行（wait=false）：创建记录并立即返回，前端轮询详情看进度。

    docs/reviews/2026-12-06 P1-3：进程内执行并发闸——僵尸修复、计数与建行在同一把锁内完成
    （SQLite 单进程约束，无先查后插竞争窗口）；超限抛 ExecutionConcurrencyError（API 层转 429），
    不创建空转执行。线程启动失败/异常/取消/完成路径均会释放 running 行占用。
    """
    case_timeout = _environment_case_timeout(db, environment_id)
    with _EXECUTION_LOCK:
        _fixup_stale_executions(db)
        active = db.query(Execution).filter(Execution.status == "running").count()
        if active >= settings.execution_max_concurrency:
            raise ExecutionConcurrencyError(
                f"执行并发已达上限（{settings.execution_max_concurrency}），请等待当前执行结束后再发起"
            )
        execution, skipped_stale, skipped_conflict = _prepare_execution(
            db, environment_id=environment_id, levels=levels, statuses=statuses, case_timeout=case_timeout
        )
        thread = threading.Thread(
            target=run_execution_background,
            args=(execution.id, None, case_timeout),
            daemon=True,
        )
        _EXECUTION_THREADS[execution.id] = thread
    try:
        thread.start()
    except Exception:
        # 线程启动失败必须落失败状态，避免 running 行空占并发额度
        with _EXECUTION_LOCK:
            _EXECUTION_THREADS.pop(execution.id, None)
        execution = db.get(Execution, execution.id)
        if execution is not None and execution.status == "running":
            execution.status = "failed"
            execution.error_code = "start_failed"
            execution.error_summary = "执行线程启动失败"
            execution.finished_at = datetime.utcnow()
            db.commit()
        raise
    return {
        "execution_id": execution.id,
        "status": "running",
        "total": execution.total,
        "skipped_stale": skipped_stale,
        "skipped_conflict": skipped_conflict,
        "timeout_seconds": execution.timeout_seconds,
    }
