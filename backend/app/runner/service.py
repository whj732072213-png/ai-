import os
import hashlib
import secrets
import json
import re
import signal
import subprocess
import sys
import threading
from collections import namedtuple
from datetime import datetime
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session, load_only

from app.testpoint.requirement_rules import ApprovalSources, semantic_approval_blocked
from app.core.config import settings
from app.core.conflict import obj_has_unresolved
from app.models import Environment, Execution, ExecutionResult, Project, TestCase, TestPoint
from app.runner import input_contract
from app.runner.assertions import json_equal
from app.runner.outcomes import MESSAGES, outcome_gaps
from app.reports import candidate

BACKEND_ROOT = Path(__file__).resolve().parents[2]

EXECUTION_TIMEOUT_SECONDS = 600
MAX_SELECTED_CASES = 200
_PREVIEW_KEY = secrets.token_hex(32)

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
        "ATP_ASSERTION_DIAGNOSTICS_SAFE_FIELDS": json.dumps(settings.assertion_diagnostics_safe_fields),
        "ATP_ALLURE_RESULTS_DIR": settings.allure_results_dir,
    }
    for key in ("HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "LANG", "PYTHONIOENCODING"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.update(input_contract.subprocess_fields(execution_id))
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


class ExecutionPolicyError(ValueError):
    """The requested scope cannot be executed under the API run policy."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


class ExecutionSelectionChangedError(ValueError):
    """A confirmed read-only preview no longer matches the current selection."""


# 预演与确认都从数据库重新读取输入。普通行只需要字段值，无需创建可写对象和逐列延迟加载器。
_CaseInput = namedtuple("_CaseInput", (
    "id", "project_id", "requirement_id", "test_point_id", "name", "version", "level", "request",
    "assertions", "status", "stale", "deleted_at", "case_type", "meta", "batch_id", "source_ref", "rule_refs",
))
_PointInput = namedtuple("_PointInput", (
    "id", "project_id", "api_spec_id", "requirement_id", "review_status", "stale", "deleted_at",
    "extra", "batch_id", "rule_refs",
))


def _read_selection_rows(query, model):
    """只读行保留原列类型与选择顺序。需语义复核的记录再成组加载原模型及依据。"""
    if model is TestCase:
        projection = _CaseInput
        semantic = (TestCase.preconditions, TestCase.steps, TestCase.test_data, TestCase.expected_result)
        attr = "meta"
    else:
        projection = _PointInput
        semantic = (TestPoint.description, TestPoint.preconditions, TestPoint.expected_behavior)
        attr = "extra"
    columns = tuple(getattr(model, name) for name in projection._fields)
    rows = [projection(*values) for values in query.with_entities(*columns).yield_per(512)]
    ids = [row.id for row in rows if "semantic_review" in (getattr(row, attr) or {})]
    if not ids:
        return rows
    detailed = query.session.query(model).filter(model.id.in_(ids)).options(load_only(*columns, *semantic))
    by_id = {row.id: row for row in detailed.populate_existing()}
    # 筛选依据和补读的原文必须属于同一份记录。两次读取之间换版时整批停止，不拼接。
    for i, row in enumerate(rows):
        if "semantic_review" not in (getattr(row, attr) or {}):
            continue
        source = by_id.get(row.id)
        if source is None or not json_equal(row._asdict(), {k: getattr(source, k) for k in row._fields}):
            raise ExecutionSelectionChangedError("执行依据已变化，请重新核对清单")
        rows[i] = source
    return rows


class _SelectionSources(ApprovalSources):
    """复用审核模块的来源追溯规则。仅收窄执行所需的测试点列。"""

    case_types = (TestCase, _CaseInput)

    def load(self, model, ids):
        if model is not TestPoint:
            return super().load(model, ids)
        ids.discard(None)
        if not ids:
            return {}
        rows = _read_selection_rows(self.db.query(TestPoint).filter(TestPoint.id.in_(ids)), TestPoint)
        return {row.id: row for row in rows}


def _upstream_exclusions(db: Session, cases) -> tuple[set[int], set[int]]:
    """两种选例均在预演和提交时重查上游，避免只看已审核用例的本地状态。"""
    sources = _SelectionSources(db, cases)
    points, requirements = sources.points, sources.requirements
    stale, conflicts = set(), set()
    for case in cases:
        point = points.get(case.test_point_id)
        # 历史独立接口允许只有占位点编号。仅对实际存在的测试点或显式关联的需求追溯。
        upstream = [point] if point is not None else []
        ids = {case.requirement_id, point.requirement_id if point else None} - {None}
        upstream.extend(requirements.get(i) for i in ids)
        if any(o is None or o.deleted_at is not None or o.stale for o in upstream):
            stale.add(case.id)
        elif (any(obj_has_unresolved(o) for o in upstream)
              or semantic_approval_blocked(db, case, sources=sources)
              or (point is not None and semantic_approval_blocked(db, point, sources=sources))):
            conflicts.add(case.id)
    return stale, conflicts


def selection_problems(case, project_id, stale, conflicts) -> list[str]:
    """精确选例、保存组合与复测共用。环境写入权限和依赖仍由预演最终判定。"""
    ident = case.id if case is not None else None
    reasons = []
    if case is None or case.deleted_at is not None:
        reasons.append("不存在或已删除")
    else:
        if case.project_id != project_id:
            reasons.append("与执行环境不属于同一项目")
        if case.case_type not in ("api", None):
            reasons.append("不是接口用例")
        if case.status != "approved":
            reasons.append("尚未审核通过")
        if case.stale:
            reasons.append("已失效")
        if ident in stale:
            reasons.append("上游需求或测试点已失效或不存在")
        if ident in conflicts:
            reasons.append("上游需求或测试点存在未解决冲突，或当前语义依据未核验")
        if obj_has_unresolved(case):
            reasons.append("存在未解决冲突")
    return reasons


def _selection(db: Session, *, environment_id=None, levels=None, statuses=("approved",), case_ids=None, execution_mode="independent", launch: candidate.Launch | None = None):
    if launch is not None:
        candidate.validate_launch(db, launch, environment_id, case_ids)
    if execution_mode not in ("independent", "sequence"):
        raise ExecutionPolicyError("执行模式无效")
    if execution_mode == "sequence" and (case_ids is None or environment_id is None):
        raise ExecutionPolicyError("顺序业务链需明确选择步骤及执行环境")
    if not statuses or set(statuses) != {"approved"}:
        raise ExecutionPolicyError("接口执行仅支持已通过（approved）用例，请先完成审核")
    environment = db.get(Environment, environment_id, populate_existing=True) if environment_id is not None else None
    if environment_id is not None and (environment is None or environment.deleted_at is not None):
        raise ExecutionPolicyError("执行环境不存在或已删除，请重新选择环境")
    project_id = environment.project_id if environment is not None else None
    if project_id is not None:
        project = db.get(Project, project_id, populate_existing=True)
        if project is None or project.status != "active":
            raise ExecutionPolicyError("执行环境所属项目不存在或已归档，请重新选择环境")
    if case_ids is not None:
        if (not isinstance(case_ids, list) or not 1 <= len(case_ids) <= MAX_SELECTED_CASES
                or any(type(value) is not int or value <= 0 for value in case_ids)):
            raise ExecutionPolicyError("精确选例需包含1至200个正整数ID")
        if levels:
            raise ExecutionPolicyError("精确选例不能同时使用优先级筛选，请明确选择用例")
        selected_ids = list(case_ids) if execution_mode == "sequence" else sorted(set(case_ids))
        query = db.query(TestCase).filter(TestCase.id.in_(selected_ids))
        found = {case.id: case for case in _read_selection_rows(query, TestCase)}
        stale, conflicts = _upstream_exclusions(db, found.values())
        errors = []
        cases = []
        for ident in selected_ids:
            case = found.get(ident)
            reasons = selection_problems(case, project_id, stale, conflicts)
            if reasons:
                errors.append(f"用例 #{ident}：{'、'.join(reasons)}")
            else:
                cases.append(case)
        if errors:
            raise ExecutionPolicyError("选定用例不可执行，整批未启动，请修改选择后重新预演", errors)
        skipped_stale = skipped_conflict = 0
    else:
        filters = [
            TestCase.status == "approved",
            TestCase.deleted_at.is_(None),
            or_(TestCase.case_type == "api", TestCase.case_type.is_(None)),
            TestCase.project_id == project_id if project_id is not None else TestCase.project_id.is_(None),
        ]
        if levels:
            filters.append(TestCase.level.in_(levels))
        skipped_stale = db.query(TestCase.id).filter(*filters, TestCase.stale.is_(True)).count()
        query = db.query(TestCase).filter(
            *filters, or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
        ).order_by(TestCase.level, TestCase.id)
        candidates = _read_selection_rows(query, TestCase)
        stale, conflicts = _upstream_exclusions(db, candidates)
        skipped_stale += len(stale)
        cases = [case for case in candidates if case.id not in stale and case.id not in conflicts
                 and not obj_has_unresolved(case)]
        skipped_conflict = len(candidates) - len(stale) - len(cases)
    denied = [case.id for case in cases if input_contract.write_denied(case, environment)]
    if denied:
        raise ExecutionPolicyError(
            f"含 {len(denied)} 条写操作，整批未启动。请在接口环境中确认目标为可写隔离环境，或只选择只读用例",
            [f"用例 #{ident} 需要可写隔离环境" for ident in denied[:20]],
        )
    from app.runner.sequence import validate_dependencies, VariableError
    try:
        validate_dependencies(cases, environment.static_token if environment else "", sequence=execution_mode == "sequence")
    except VariableError as exc:
        raise ExecutionPolicyError(str(exc)) from exc
    selection = {
        "execution_mode": execution_mode,
        "project_id": project_id,
        "selection_mode": "explicit" if case_ids is not None else "filtered",
        "levels": sorted(set(levels or [])),
        "cases": [{"id": case.id, "version": case.version, "digest": input_contract.case_digest(case, _PREVIEW_KEY)} for case in cases],
        "environment": None if environment is None else {
            field: getattr(environment, field) for field in (
                "id", "project_id", "base_url", "allow_hosts", "timeout", "max_response_bytes",
            )
        },
        "environment_input": input_contract.environment_digest(environment, _PREVIEW_KEY),
        "skipped_stale": skipped_stale,
        "skipped_conflict": skipped_conflict,
    }
    if launch is not None:
        selection["candidate"] = launch.plan.seal
    digest = hashlib.sha256(json.dumps(selection, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return environment, project_id, cases, skipped_stale, skipped_conflict, digest


def _assertion_error(assertions) -> str:
    """预演仅报告确定无效的配置。引用已由依赖检查验证，实际值需待本轮执行时渲染。"""
    from app.runner.assertions import check_schema_refs, validate_assertions
    from app.runner.sequence import TEMPLATE, referenced_names

    def possible_code(value):
        # 仅整值变量能在运行时渲染成整数。占位值只用于验证其余静态项，不落库、不参与执行。
        return 200 if isinstance(value, str) and TEMPLATE.fullmatch(value) else value

    if not isinstance(assertions, list) or not assertions:
        return "用例无断言，需人工补充后可执行"
    for index, item in enumerate(assertions, 1):
        try:
            if isinstance(item, dict) and "expect" in item:
                kind, value = item.get("type"), item["expect"]
                if isinstance(kind, str) and referenced_names(kind):
                    continue
                if kind in ("status_code", "status_not_in"):
                    codes = [possible_code(v) for v in value] if isinstance(value, list) else possible_code(value)
                    item = {**item, "expect": codes}
                elif kind in ("schema", "json_schema") and isinstance(value, dict) and referenced_names(value):
                    # 动态 Schema 的类型约束要等渲染后才能判断，文档外引用仍然不允许。
                    check_schema_refs(value, pending=TEMPLATE.match)
                    continue
            validate_assertions([item])
        except ValueError as exc:
            return f"第 {index} 条断言配置无效，{exc}"
    return ""


def environment_revision(environment: Environment) -> str:
    """令牌、授权或显示名称变化均使旧编辑窗口失效，不向客户端返回凭据内容。"""
    source = input_contract.environment_digest(environment, _PREVIEW_KEY)
    return hashlib.sha256(f"{source}:{environment.name}".encode()).hexdigest()


def preview_execution(db: Session, *, environment_id=None, levels=None, statuses=("approved",), case_ids=None, execution_mode="independent", launch: candidate.Launch | None = None, include_diagnostics: bool = False) -> dict:
    """Read-only selection; its digest lets a caller confirm exactly this set."""
    environment, project_id, cases, skipped_stale, skipped_conflict, digest = _selection(
        db, environment_id=environment_id, levels=levels, statuses=statuses, case_ids=case_ids, execution_mode=execution_mode, launch=launch,
    )
    problems = {}
    if include_diagnostics:
        # 重复出现的用例只校验一次，返回时仍保留每次调用的位置。
        problems = {c.id: issue for c in {row.id: row for row in cases}.values()
                    if (issue := _assertion_error(c.assertions))}
    gaps = outcome_gaps(cases, sequence=execution_mode == "sequence") if include_diagnostics and not problems else {}
    if problems and execution_mode != "sequence":
        gaps = outcome_gaps([row for row in cases if row.id not in problems], sequence=False)
    target = {}
    if include_diagnostics:
        target = {
            "environment_id": environment.id if environment else None,
            "allow_writes": bool(environment and environment.isolation_tag == "isolated"),
            # 使用实际位置。顺序链中同一条用例可能多次修改数据。
            "write_positions": [i for i, c in enumerate(cases, 1) if input_contract.requires_write(c.request or {})],
        }
    return {**target, **({"candidate_plan_id": launch.plan.plan_id} if launch else {}),
            "execution_mode": execution_mode, "project_id": project_id, "total": len(cases), "skipped_stale": skipped_stale,
            "skipped_conflict": skipped_conflict, "selection_digest": digest,
            "selection_mode": "explicit" if case_ids is not None else "filtered",
            "case_ids": [case.id for case in cases],
            "cases": [{"id": case.id, "version": case.version, "name": case.name, "level": case.level,
                       **({"assertion_error": problems[case.id]} if case.id in problems else {}),
                       **({"outcome_warning": MESSAGES[gaps[case.id]]} if case.id in gaps else {})} for case in cases]}


def _prepare_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
    case_timeout: float | None = None,
    project_id: int | None = None,
    expected_selection_digest: str | None = None,
    case_ids: list[int] | None = None,
    execution_mode: str = "independent",
    launch: candidate.Launch | None = None,
) -> tuple[Execution, int, int]:
    """筛选可执行用例并创建 running 状态的 Execution 记录。

    docs/reviews/2026-12-06 P1-2/P2-4：创建时把服务端动态超时（秒）与失效用例跳过数落库，
    前端轮询上限/启动提示直接使用服务端值。
    B2/D3 §4.2.4：存在未解决冲突的用例不参与执行，统计为 skipped_conflict。
    """
    # The environment is authoritative; the legacy project_id parameter is
    # retained for callers but cannot widen or spoof the selection scope.
    environment, project_id, cases, skipped_stale, skipped_conflict, digest = _selection(
        db, environment_id=environment_id, levels=levels, statuses=statuses, case_ids=case_ids, execution_mode=execution_mode, launch=launch,
    )
    if launch is not None and not expected_selection_digest:
        raise ExecutionSelectionChangedError("版本清单必须先预演，再按原范围提交")
    if expected_selection_digest is not None and expected_selection_digest != digest:
        raise ExecutionSelectionChangedError("执行范围已变化，请重新预览并确认后再执行")

    probe = None
    if launch and launch.plan.probe_case_id:
        probe = db.get(TestCase, launch.plan.probe_case_id)
        if probe is None:
            raise ExecutionSelectionChangedError("版本来源已变化，请重新冻结")
    timeout = _execution_timeout(len(cases), environment.timeout if environment is not None else case_timeout)
    if probe is not None:
        timeout = min(7200, timeout + len(cases) * 6)
    execution = Execution(
        environment_id=environment_id,
        execution_mode=execution_mode,
        name=f"run-{datetime.utcnow().isoformat(timespec='seconds')}",
        status="running",
        total=len(cases),
        case_ids=[case.id for case in cases],
        started_at=datetime.utcnow(),
        timeout_seconds=timeout,
        skipped_stale=skipped_stale,
        skipped_conflict=skipped_conflict,
        project_id=project_id,
    )
    db.add(execution)
    try:
        db.flush()
        if launch:
            execution.candidate_binding = candidate.bind(execution, launch.plan)
        if cases:
            directory = (BACKEND_ROOT / settings.allure_results_dir / f"exec-{execution.id}").resolve()
            # Capture before commit can expire/reload the selected objects.
            input_contract.create_contract(execution, cases, environment, directory,
                                           launch.plan.inputs if launch else None, probe=probe)
        db.commit()
    except Exception:
        input_contract.forget(execution.id)
        db.rollback()
        raise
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
    timeout_seconds = execution.timeout_seconds or _execution_timeout(len(execution.case_ids or []), case_timeout)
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
            stdout, stderr = process.communicate(timeout=timeout_seconds)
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
                    db, f"执行超时（动态上限 {timeout_seconds}s）",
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
        input_contract.forget(execution_id)

    # 已取消：取消端点已置状态并终止进程组，不再覆盖（条件更新兜底竞争窗口）
    db.rollback()
    results = db.query(ExecutionResult).filter(ExecutionResult.execution_id == execution_id).all()
    passed = sum(1 for result in results if result.status == "passed")
    # Even exit 0 cannot certify an empty/partial/duplicated result set.
    incomplete = sorted(result.case_id or 0 for result in results) != sorted(execution.case_ids or [])
    # pytest 1 requires an observed case failure. A teardown error can follow
    # successful writes, so neither the exit code nor the rows alone suffice.
    mismatch = (any(r.status not in ("passed", "failed", "error") for r in results)
                or process.returncode != int(passed != len(results)))
    if incomplete or mismatch:
        code, message = "subprocess_failed", "执行器异常退出，请检查执行日志"
        if incomplete and process.returncode == 0:
            code, message = "incomplete_results", "执行结果不完整，请检查输入校验或执行日志"
        elif not incomplete and process.returncode in (0, 1):
            code, message = "result_exit_mismatch", "执行器退出码与用例结果不一致，不能确认本次结果，请检查执行日志"
        _finalize_if_running(
            db,
            execution_id,
            status="failed",
            error_code=code,
            return_code=process.returncode,
            error_summary=scrub_execution_output(db, "\n".join((
                message,
                stderr or "", stdout or "",
            ))[-4000:], execution_id=execution_id),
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
        # A worker/cancel request may have committed after the running query.
        # Reuse the same conditional transition as worker finalization so an
        # old read can never overwrite an already committed terminal state.
        changed = _finalize_if_running(
            db, execution.id, status="failed", error_code="stalled",
            error_summary="任务可能已中断（平台重启或任务进程异常退出）",
        )
        fixed += int(changed)
        db.expire(execution)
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
    project_id: int | None = None,
    expected_selection_digest: str | None = None,
    case_ids: list[int] | None = None,
    execution_mode: str = "independent",
    launch: candidate.Launch | None = None,
) -> dict:
    """同步执行（wait=true）：创建记录 → 请求内跑子进程 → 返回汇总。

    P1-3：与后台执行共用并发闸（计数 + 建行在同一把锁内，SQLite 单进程约束）。
    0031：project_id 为执行归属快照（取自环境），写入 Execution 行。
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
            db,
            environment_id=environment_id,
            levels=levels,
            statuses=statuses,
            case_timeout=case_timeout,
            project_id=project_id,
            expected_selection_digest=expected_selection_digest,
            launch=launch,
            case_ids=case_ids,
            execution_mode=execution_mode,
        )
        # Keep an owner from the moment the row becomes visible, including
        # the interval before Popen can register its child process.
        owner = threading.current_thread()
        _EXECUTION_THREADS[execution.id] = owner
    try:
        returncode = _run_subprocess_and_finalize(db, execution, case_timeout=case_timeout)
    finally:
        with _EXECUTION_LOCK:
            if _EXECUTION_THREADS.get(execution.id) is owner:
                _EXECUTION_THREADS.pop(execution.id, None)
    if not (execution.case_ids or []):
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
        input_contract.forget(execution_id)
        with _EXECUTION_LOCK:
            _EXECUTION_THREADS.pop(execution_id, None)
            _EXECUTION_PROCESSES.pop(execution_id, None)


def start_execution(
    db: Session,
    *,
    environment_id: int | None = None,
    levels: list[str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
    project_id: int | None = None,
    expected_selection_digest: str | None = None,
    case_ids: list[int] | None = None,
    execution_mode: str = "independent",
    launch: candidate.Launch | None = None,
) -> dict:
    """后台执行（wait=false）：创建记录并立即返回，前端轮询详情看进度。

    docs/reviews/2026-12-06 P1-3：进程内执行并发闸——僵尸修复、计数与建行在同一把锁内完成
    （SQLite 单进程约束，无先查后插竞争窗口）；超限抛 ExecutionConcurrencyError（API 层转 429），
    不创建空转执行。线程启动失败/异常/取消/完成路径均会释放 running 行占用。
    0031：project_id 为执行归属快照（取自环境）。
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
            db,
            environment_id=environment_id,
            levels=levels,
            statuses=statuses,
            case_timeout=case_timeout,
            project_id=project_id,
            expected_selection_digest=expected_selection_digest,
            launch=launch,
            case_ids=case_ids,
            execution_mode=execution_mode,
        )
        thread = threading.Thread(
            target=run_execution_background,
            args=(execution.id, None, case_timeout),
            daemon=True,
        )
        # The submitting thread owns startup until the worker has started.
        # An unstarted Thread.is_alive() is false and must not be mistaken
        # for a stalled execution by a concurrent list/detail read.
        owner = threading.current_thread()
        _EXECUTION_THREADS[execution.id] = owner
    try:
        thread.start()
    except Exception:
        # 线程启动失败必须落失败状态，避免 running 行空占并发额度
        with _EXECUTION_LOCK:
            _EXECUTION_THREADS.pop(execution.id, None)
        input_contract.forget(execution.id)
        execution = db.get(Execution, execution.id)
        if execution is not None and execution.status == "running":
            execution.status = "failed"
            execution.error_code = "start_failed"
            execution.error_summary = "执行线程启动失败"
            execution.finished_at = datetime.utcnow()
            db.commit()
        raise
    with _EXECUTION_LOCK:
        if _EXECUTION_THREADS.get(execution.id) is owner:
            _EXECUTION_THREADS[execution.id] = thread
    return {
        "execution_id": execution.id,
        "status": "running",
        "total": execution.total,
        "skipped_stale": skipped_stale,
        "skipped_conflict": skipped_conflict,
        "timeout_seconds": execution.timeout_seconds,
    }
