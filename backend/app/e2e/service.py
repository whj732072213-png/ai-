"""E2E 执行编排服务（34 §9.6 · 35 轮次 4/WP2b）。

- 并发闸 = 1（进程内锁 + DB 活跃任务双重判定）；
- 隔离门槛：写操作/主动交互/未知动作只能在 isolated 环境执行（创建任务时拦截）；
- 状态机：queued → preparing → running → passed/failed/error/cancelled/interrupted；
- Runner 子进程编排 + 进度落心跳 + 结果/步骤/证据落库（Runner 不写 SQLite）；
- 取消：取消文件 + watchdog 强杀；重启恢复：启动时活跃任务 → interrupted + 孤儿清理；
- 证据保留策略：ATP_E2E_ARTIFACT_RETENTION_DAYS（默认 30），清理跳过 active run。
"""
import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.crypto import decrypt
from app.core.db import SessionLocal
from app.core.fingerprint import build as fingerprint
from app.e2e import case_draft as case_draft_service
from app.e2e import paths, process_owner
from app.e2e.evidence import count_matches, validate_success
from app.e2e.runner_manager import build_task_file, get_process, kill_tree, launch_runner
from app.e2e.source_links import coerce_scenario_ref_id
from app.e2e.validation import (
    compute_requires_isolation, compute_requires_write, missing_login_settings, scenario_has_assertion,
    validate_scenario_structure,
)
from app.models import E2EArtifact, E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, E2ESuite

ACTIVE_RUN_STATUSES = ("queued", "preparing", "running")
TERMINAL_RUN_STATUSES = ("passed", "failed", "error", "cancelled", "interrupted")
INIT_TIMEOUT_SECONDS = 60
# 执行统计窗口（方案 60 §5.1）：/api/e2e/runs/stats 与 /api/dashboard/summary 共用
RUN_STATS_WINDOW_DAYS = 30

logger = logging.getLogger(__name__)

# 测试可替换会话工厂（测试库用内存引擎，不碰生产 storage）
_session_factory = SessionLocal
_gate_lock = threading.Lock()
_worker_threads: set[threading.Thread] = set()
_worker_lock = threading.Lock()
# 同一个场景可在多个阶段出现。按执行计划中的位置去重，仅用于运行中进度。
_live_scenarios: dict[int, set[int]] = {}


def live_completed(run_id: int) -> int:
    with _worker_lock:
        return len(_live_scenarios.get(run_id, ()))


def _unregister_worker(run_id: int) -> None:
    with _worker_lock:
        _live_scenarios.pop(run_id, None)
        _worker_threads.discard(threading.current_thread())


def join_workers(timeout: float = 8.0) -> None:
    """等待所有 worker 线程结束（测试收尾用，避免 monkeypatch 还原后线程误触生产会话/路径）。"""
    with _worker_lock:
        threads = list(_worker_threads)
    for thread in threads:
        thread.join(timeout)


def _new_session() -> Session:
    return _session_factory()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _active_run(db: Session) -> E2ERun | None:
    return db.query(E2ERun).filter(E2ERun.status.in_(ACTIVE_RUN_STATUSES)).first()


FLOW_DEFAULTS = {
    "continue_on_failure": True,
    "flow_overall_timeout_ms": 1_800_000,  # 30 分钟链级 deadline；0 = 不限
    "reuse_session": False,
}


def _resolve_config(config: dict | None, suite: E2ESuite | None) -> tuple[dict, dict]:
    """执行配置归一化（38 号 F2）：请求 config > 链策略（suite.config.flow）> 默认值。

    「前端显示 = 后端实际使用」：把最终生效值写进 config_snapshot，worker 只读该值。
    """
    request = dict(config or {})
    suite_flow = ((suite.config or {}).get("flow") or {}) if suite is not None else {}
    if not isinstance(suite_flow, dict):
        raise HTTPException(status_code=400, detail="套件执行策略格式无效，请先核对套件")
    sources = {}
    merged = {}
    for key, default in FLOW_DEFAULTS.items():
        if request.get(key) is not None:
            merged[key], sources[key] = request[key], "original"
        elif suite_flow.get(key) is not None:
            merged[key], sources[key] = suite_flow[key], "suite"
        else:
            merged[key], sources[key] = default, "default"
    normalized = {
        "headless": bool(request.get("headless", True)),
        "continue_on_failure": bool(merged["continue_on_failure"]),
        "flow_overall_timeout_ms": merged["flow_overall_timeout_ms"],
        "reuse_session": bool(merged["reuse_session"]),
        "timeout_ms": request.get("timeout_ms"),
        "navigation_timeout_ms": request.get("navigation_timeout_ms"),
        "overall_timeout_ms": request.get("overall_timeout_ms"),
    }
    for key in normalized.keys() - sources.keys():
        sources[key] = "original" if request.get(key) is not None else "default"
    return normalized, sources


def _merge_config(config: dict | None, suite: E2ESuite | None) -> dict:
    return _resolve_config(config, suite)[0]


def _executable_snapshot(
    db: Session, scenarios: list[E2EScenario], env: E2EEnvironment, *, strict: bool, phase: str = "main"
) -> tuple[list[dict], list[dict]]:
    """把场景序列化为执行快照。strict=True（setup/teardown/单场景）时未审核/停用直接 400，
    静默跳过只用于主体（沿用旧套件语义）。"""
    executable: list[dict] = []
    skipped: list[dict] = []
    for scenario in scenarios:
        if scenario.review_status != "approved" or not scenario.enabled:
            if strict:
                raise HTTPException(status_code=400, detail=f"场景「{scenario.name}」未通过审核或已停用，不能执行")
            skipped.append(
                {
                    "scenario_id": scenario.id,
                    "version": scenario.current_version,
                    "name": scenario.name,
                    "reason": "未审核或已停用",
                    "phase": phase,
                }
            )
            continue
        structure = validate_scenario_structure(scenario.steps, scenario.cleanup_steps)
        if structure:
            raise HTTPException(status_code=400, detail=f"场景「{scenario.name}」{structure[0]}，请先修正并重新审核")
        # R1 P1-02 A 方案：执行前重新跑服务端启发式；与落库口径不一致则拒绝，要求重新审核。
        heuristic = compute_requires_write(scenario.steps or []) or compute_requires_write(scenario.cleanup_steps or [])
        if heuristic and not scenario.requires_write:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"场景「{scenario.name}」按当前规则包含写操作，但记录为只读；"
                    "请重新保存并审核后再执行（服务端不会按客户端参数降低风险等级）"
                ),
            )
        effective_requires_write = bool(scenario.requires_write or heuristic)
        source_errors = case_draft_service.execution_source_errors(db, scenario)
        if source_errors:
            raise HTTPException(status_code=400, detail="；".join(source_errors))
        # 隔离门槛（硬性，不跳过）：写操作场景只能在 isolated 沙箱环境执行
        if effective_requires_write and not env.isolated:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"场景「{scenario.name}」包含写操作，只能在隔离（isolated）沙箱环境执行；"
                    "当前环境未标记 isolated，为保护真实数据已拒绝执行"
                ),
            )
        requires_isolation = bool(
            effective_requires_write
            or compute_requires_isolation(scenario.steps or [])
            or compute_requires_isolation(scenario.cleanup_steps or [])
        )
        if requires_isolation and not env.isolated:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"场景「{scenario.name}」包含主动交互或无法确认的操作，只能在隔离（isolated）沙箱环境执行；"
                    "当前环境未标记 isolated，已拒绝执行"
                ),
            )
        executable.append(
            {
                "scenario_id": scenario.id,
                "version": scenario.current_version,
                "name": scenario.name,
                "phase": phase,
                "steps": scenario.steps or [],
                "cleanup_steps": scenario.cleanup_steps or [],
                "requires_write": effective_requires_write,
                "requires_isolation": requires_isolation,
                # 0033（49 号 1a）：DSL 版本随执行快照冻结——历史 Run 可追溯当时步骤结构
                "schema_version": scenario.schema_version or "1.0",
                "source": case_draft_service.source_snapshot_for_run(db, scenario),
                "verification": case_draft_service.verification_map(scenario)
                if case_draft_service.is_ai_scenario(scenario)
                else {},
            }
        )
    return executable, skipped


def _retry_root_run_id(db: Session, original: E2ERun) -> int:
    """最早可追溯记录。旧任务缺少明确来源时，从本次选中的记录开始。"""
    snapshot = original.config_snapshot or {}
    parent = snapshot.get("retry_of_run_id")
    root = snapshot.get("retry_root_run_id")
    if original.trigger_type != "retry" or type(parent) is not int or type(root) is not int:
        return original.id
    if not 0 < root <= parent < original.id:
        return original.id
    # 仅查编号，避免载入可能很大的历史场景和步骤快照。
    return db.query(E2ERun.id).filter(
        E2ERun.id == root, E2ERun.project_id == original.project_id,
        E2ERun.environment_id == original.environment_id, E2ERun.suite_id == original.suite_id,
    ).scalar() or original.id


def _environment_revision(env: E2EEnvironment) -> str:
    """仅存执行目标与配置更新时间的摘要，登录凭证不进入报告。"""
    return fingerprint({
        "env": env.id, "project": env.project_id, "enabled": env.enabled, "isolated": env.isolated,
        "base": env.base_url, "origins": env.allow_origins, "updated": env.updated_at,
    })


@dataclass
class _RunPlan:
    """预检与提交共用，只给客户端逐项结论。步骤、认证及快照留在服务端。"""
    suite: E2ESuite | None
    env: E2EEnvironment
    project_id: int | None = None
    executable: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def key(self, retry_of: E2ERun | None = None) -> str:
        retry = {} if retry_of is None else {"retry": (
            retry_of.id, retry_of.project_id, retry_of.execution_mode, retry_of.config_snapshot,
            retry_of.scenario_snapshot,
        )}
        return fingerprint({
            **retry,
            "suite": (self.suite.id, self.suite.updated_at, self.suite.config) if self.suite else None,
            "env": (self.env.id, self.env.updated_at, self.env.isolated, self.env.base_url, self.env.allow_origins),
            "project": self.project_id, "items": self.items,
            # 旧场景的 captured_at 在取证时生成，不属于计划本身。
            "executable": [{**row, "source": {k: v for k, v in row["source"].items() if k != "captured_at"}}
                           for row in self.executable],
        })


def _build_plan(db: Session, suite_id: int | None, environment_id: int, scenario_ids: list[int] | None) -> _RunPlan:
    if bool(scenario_ids) == bool(suite_id):
        raise HTTPException(status_code=400, detail="必须且只能指定套件或待执行场景（suite_id / scenario_ids 二选一）")
    suite = db.get(E2ESuite, suite_id) if suite_id else None
    if suite_id and (suite is None or suite.deleted_at is not None):
        raise HTTPException(status_code=404, detail="套件不存在")
    env = db.get(E2EEnvironment, environment_id)
    if env is None or env.deleted_at is not None:
        raise HTTPException(status_code=404, detail="环境不存在")
    plan = _RunPlan(suite, env)
    if suite and not suite.enabled:
        plan.errors.append("套件已停用，不能执行")
    if not env.enabled:
        plan.errors.append("环境已停用，不能执行")
    phases = (
        [("setup", suite.setup_refs), ("main", suite.scenario_refs), ("teardown", suite.teardown_refs)]
        if suite else [("main", [{"scenario_id": sid} for sid in scenario_ids or []])]
    )
    refs = []
    for phase, group in phases:
        for ref in group or []:
            ref = ref if isinstance(ref, dict) else {}
            raw = ref.get("scenario_id")
            sid = coerce_scenario_ref_id(raw) if not isinstance(raw, bool) else None
            refs.append((phase, sid, coerce_scenario_ref_id(ref.get("version"))))
    ids = {sid for _, sid, _ in refs if sid}
    found = {row.id: row for row in db.query(E2EScenario).filter(
        E2EScenario.id.in_(ids), E2EScenario.deleted_at.is_(None)
    )}
    all_scenarios = list(found.values())
    # P2-05：套件/环境/场景的项目归属必须一致；全 NULL 或只有一个非空值才允许。
    # 43 号 P4.3：错误文案指明冲突双方（项目名），不再只报项目 ID。
    project_ids = {item for item in [suite.project_id if suite else None, env.project_id, *(s.project_id for s in all_scenarios)] if item is not None}
    if len(project_ids) > 1:
        from app.models import Project  # 延迟导入，避免循环

        names = {
            item.id: item.name
            for item in db.query(Project).filter(Project.id.in_(sorted(project_ids))).all()
        }
        parts = []
        if suite is not None and suite.project_id is not None:
            parts.append(f"套件「{suite.name}」属于项目「{names.get(suite.project_id, '未知')}」")
        if env.project_id is not None:
            parts.append(f"环境「{env.name}」属于项目「{names.get(env.project_id, '未知')}」")
        for scenario in all_scenarios:
            if scenario.project_id is not None:
                parts.append(f"场景「{scenario.name}」属于项目「{names.get(scenario.project_id, '未知')}」")
        plan.errors.append("执行关联的项目归属不一致，不能跨项目组合执行：" + "；".join(parts))
    plan.project_id = next(iter(project_ids), None) if len(project_ids) < 2 else None


    for phase, sid, version in refs:
        scenario = found.get(sid)
        entry = {"phase": phase, "scenario_id": sid, "ref_version": version}
        if scenario is None:
            if not suite:
                raise HTTPException(status_code=404, detail=f"场景 #{sid} 不存在")
            reason = f"套件引用的场景 #{sid} 不存在" if sid else "套件引用的场景编号无效"
            plan.items.append({**entry, "status": "blocked", "reason": reason})
            continue
        entry.update(
            name=scenario.name, version=scenario.current_version, project_id=scenario.project_id,
            enabled=scenario.enabled, review_status=scenario.review_status,
            requires_write=bool(scenario.requires_write or compute_requires_write(scenario.steps or [])
                                or compute_requires_write(scenario.cleanup_steps or [])),
            has_assertion=scenario_has_assertion(scenario.steps or []),
            has_cleanup=bool(scenario.cleanup_steps),
            has_repeat=any(step.get("action") == "repeat" for step in scenario.steps or [] if isinstance(step, dict)),
        )
        entry["requires_isolation"] = bool(entry["requires_write"] or compute_requires_isolation(scenario.steps or [])
                                           or compute_requires_isolation(scenario.cleanup_steps or []))
        try:
            executable, skipped = _executable_snapshot(
                db, [scenario], env, strict=phase != "main" or not suite, phase=phase,
            )
        except HTTPException as error:
            if error.status_code != 400:
                raise
            entry.update(status="blocked", reason=str(error.detail))
        else:
            plan.executable.extend(executable)
            plan.skipped.extend(skipped)
            if skipped:
                entry.update(status="skipped", reason="已停用" if not scenario.enabled else "尚未审核通过")
            else:
                entry.update(status="ready", reason="")
        plan.items.append(entry)
    if not plan.executable and not any(row["status"] == "blocked" for row in plan.items):
        plan.errors.append("套件没有可执行场景（全部被跳过或未配置）")
    return plan


def _check_plan_environment(plan: _RunPlan) -> None:
    """预检入口多检查地址和凭证占位。兼容旧脚本由 Runner 处理未定义变量。"""
    try:
        parsed = urlparse(plan.env.base_url or "")
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.port == 0:
            raise ValueError
    except ValueError:
        plan.errors.append("测试环境缺少有效的网站地址，请先检查环境配置")
    ready = [item for item in plan.items if item["status"] == "ready"]
    for index, problem in missing_login_settings(plan.executable, plan.env.auth_config or {}).items():
        ready[index].update(status="blocked", reason=problem)


def preflight_run(db: Session, suite_id: int | None, environment_id: int, *, scenario_id: int | None = None) -> dict:
    """本机只读，不连目标环境、不占执行闸。活跃任务仍在创建时加锁复查。"""
    plan = _build_plan(db, suite_id, environment_id, [scenario_id] if scenario_id is not None else None)
    source = {"suite_id": suite_id} if suite_id is not None else {"scenario_id": scenario_id}
    return {**source, **_preflight_data(db, plan)}


def _preflight_data(db: Session, plan: _RunPlan, retry_of: E2ERun | None = None) -> dict:
    _check_plan_environment(plan)
    active = _active_run(db)
    ok = not plan.errors and active is None and not any(row["status"] == "blocked" for row in plan.items)
    return {
        "project_id": plan.project_id, "environment_id": plan.env.id,
        "isolated": plan.env.isolated, "active_run_id": active.id if active else None,
        "items": plan.items, "errors": plan.errors, "can_run": ok,
        "preflight_key": plan.key(retry_of) if ok else None,
    }


def create_run(
    db: Session,
    suite_id: int | None,
    environment_id: int,
    config: dict | None = None,
    trigger_type: str = "manual",
    scenario_ids: list[int] | None = None,
    project_override: int | None = None,
    execution_mode: str = "smoke",
    *,
    retry_of: E2ERun | None = None,
    preflight_key: str | None = None,
    delivery_binding: dict | None = None,
) -> E2ERun:
    """创建一次执行。两种入口：套件（suite_id）或单场景试运行（scenario_ids，此时 suite_id 为空）。

    project_override（43 号 P3.5）：重试时继承原 run 的归属快照；资产已改归属则报冲突。
    execution_mode（0035，49 号 1b T2.3）：执行期策略（Run 级），smoke|regression。"""
    plan = _build_plan(db, suite_id, environment_id, scenario_ids)
    if preflight_key is not None:
        if retry_of is not None:
            _retry_policy(retry_of, plan)
        _check_plan_environment(plan)
        if preflight_key != plan.key(retry_of):
            raise HTTPException(status_code=409, detail="套件、场景或环境已变化，请重新检查后再执行")
        if retry_of is not None and plan.project_id != retry_of.project_id:
            raise HTTPException(status_code=409, detail="原执行与当前资产的项目归属不同，请重新核对")
    if plan.errors:
        raise HTTPException(status_code=400, detail=plan.errors[0])
    for row in plan.items:
        if row["status"] == "blocked":
            raise HTTPException(status_code=400, detail=row["reason"])
    suite, env = plan.suite, plan.env
    executable, skipped = plan.executable, plan.skipped
    run_project_id = plan.project_id

    # 43 号 P3.5：重试继承原执行归属快照；若当前资产已改归属则拒绝并指明冲突。
    if retry_of is not None:
        project_override = retry_of.project_id
    if project_override is not None or retry_of is not None:
        if run_project_id is not None and run_project_id != project_override:
            source = f"归属项目 #{project_override}" if project_override is not None else "未归属项目"
            raise HTTPException(
                status_code=400,
                detail=f"原执行{source}，但当前关联资产已属于项目 #{run_project_id}；"
                "资产归属变更后不支持跨项目重试，请确认后再执行",
            )
        run_project_id = project_override

    # P1-04：活跃检查、run 创建、提交、线程启动全部在锁内，避免两个请求同时越过闸门。
    with _gate_lock:
        active = _active_run(db)
        if active:
            # 43 号 P13：429 指明「谁在跑」——全平台串行是既定安全设计（单闸=1）
            raise HTTPException(
                status_code=429,
                detail=f"已有 E2E 任务执行中（run #{active.id}，并发闸=1，全平台同一时间只能执行一个 Web 任务），请等待完成或取消",
            )
        # 仅服务端重跑入口可写入来源。与新任务一起提交，不参与 Runner 配置。
        snapshot = _merge_config(config, suite)
        if preflight_key is not None:
            snapshot["environment_revision"] = _environment_revision(env)
        # 登记 122。仅核对过冻结范围的服务端入口能写绑定。普通执行和重跑均不继承。
        if delivery_binding is not None and retry_of is None:
            snapshot["delivery"] = delivery_binding
        if retry_of is not None:
            snapshot["retry_of_run_id"] = retry_of.id
            snapshot["retry_root_run_id"] = _retry_root_run_id(db, retry_of)
        run = E2ERun(
            project_id=run_project_id,
            suite_id=suite.id if suite else None,
            environment_id=env.id,
            status="queued",
            trigger_type=trigger_type,
            execution_mode=execution_mode,
            config_snapshot=snapshot,
            scenario_snapshot=executable,
            total_count=len(executable),
            skipped_count=len(skipped),
            started_at=_now(),
            heartbeat_at=_now(),
        )
        db.add(run)
        try:
            db.flush()
            for item in skipped:
                db.add(
                    E2EStepResult(
                        run_id=run.id,
                        scenario_id=item.get("scenario_id"),
                        scenario_version=int(item.get("version") or 0),
                        step_index=-1,
                        action="scenario:skipped",
                        phase=item.get("phase", "main"),
                        target_snapshot=None,
                        expected={},
                        status="skipped",
                        error_code="suite",
                        error_message=str(item.get("reason") or "")[:2000],
                    )
                )
            db.commit()
            db.refresh(run)
        except Exception:
            db.rollback()
            raise
        try:
            _start_worker(run.id)
        except Exception as error:  # noqa: BLE001
            # 线程启动失败：把已创建的 run 收敛为 error，释放并发闸，不留下永久 queued。
            logger.exception("E2E Worker 启动失败 run=%s", run.id)
            run.status = "error"
            run.error_summary = f"Worker 启动失败: {type(error).__name__}"
            run.finished_at = _now()
            db.commit()
            raise HTTPException(status_code=500, detail="E2E Worker 启动失败，任务已标记为失败") from error
    return run


# ------------------------------------------------------------------ worker


def _start_worker(run_id: int) -> None:
    # Register before start so shutdown/tests cannot observe an empty worker set in the startup gap.
    worker = threading.Thread(target=_run_worker, args=(run_id,), daemon=True)
    with _worker_lock:
        _worker_threads.add(worker)
        try:
            worker.start()
        except BaseException:
            _worker_threads.discard(worker)
            raise


def _run_worker(run_id: int) -> None:
    try:
        _run_worker_body(run_id)
    finally:
        _unregister_worker(run_id)


def _refresh(db: Session, run: E2ERun) -> None:
    db.refresh(run)


def _cancel_requested(db: Session, run: E2ERun) -> bool:
    """取消请求或终态；Worker 在初始化关键点检查，避免取消后继续启动 Runner。"""
    _refresh(db, run)
    return run.status in TERMINAL_RUN_STATUSES or run.cancel_requested_at is not None


def _finish_active(db: Session, run: E2ERun, status: str, summary: str) -> bool:
    """只在任务仍活跃时写终态；晚到的成功/异常不得覆盖 cancelled/interrupted。"""
    updated = db.query(E2ERun).filter(E2ERun.id == run.id, E2ERun.status.in_(ACTIVE_RUN_STATUSES)).update(
        {"status": status, "error_summary": (summary or "")[:500], "finished_at": _now()},
        synchronize_session=False,
    )
    db.commit()
    _refresh(db, run)
    return bool(updated)


def _error_summary(error: BaseException) -> str:
    text = f"{type(error).__name__}: {error}".replace("\n", " ")
    return text[:300]


def _auth_env(env: E2EEnvironment | None) -> dict:
    """F3 表单登录：把解密后的凭证放进子进程环境变量（不进 task.json/日志/证据/回传）。

    解密失败优雅降级为空密码：登录场景会按断言失败，平台不崩、不泄露明文。
    """
    auth = dict((env.auth_config or {}) if env else {})
    if auth.get("mode") != "form":
        return {}
    result: dict = {}
    username = str(auth.get("username") or "")
    if username:
        result["ATP_E2E_AUTH_USERNAME"] = username
    token = auth.get("password_encrypted")
    if token:
        try:
            result["ATP_E2E_AUTH_PASSWORD"] = decrypt(str(token))
        except Exception:  # noqa: BLE001
            logger.warning("E2E 表单登录凭证解密失败（ATP_SECRET_KEY 缺失或凭证损坏）；登录场景对应占位变量将按未定义变量失败")
    # 未配置的凭证不注入：场景中使用对应占位变量会 E2E_019 fail-fast（比空密码静默提交更可读）
    return result


def build_runner_task(run: E2ERun, env: E2EEnvironment | None, run_directory: Path) -> dict:
    """Runner 任务参数（独立函数便于单测）：headless 读 config_snapshot 的落库值，
    缺失按 True（历史执行记录兼容——旧版固定无头）。

    38 号 F2：场景带 phase；链级变量（chain_timestamp/chain_random_string）由后端生成一次、
    全链共享；reuse_session=true 时下发会话文件路径（由 Runner 在 setup 后写入、后续场景注入）。
    """
    config_snapshot = run.config_snapshot or {}
    started_ms = int(run.started_at.timestamp() * 1000) if run.started_at else int(time.time() * 1000)
    chain_vars = {
        "chain_timestamp": str(started_ms),
        "chain_random_string": uuid.uuid4().hex[:8],
    }
    reuse_session = bool(config_snapshot.get("reuse_session"))
    session_file = run_directory / "session-state.json" if reuse_session else None
    auth_config = dict((env.auth_config or {}) if env else {})
    auth = None
    if auth_config.get("mode") == "form":
        # 只下发非敏感元信息；账号密码经子进程环境变量注入（不进 task.json/日志/证据）
        auth = {
            "mode": "form",
            "loginUrl": auth_config.get("login_url") or "",
            "successLocator": auth_config.get("success_locator"),
        }
    # 易用性（外部验证发现）：base_url 是用户显式声明的执行目标，自动纳入网络允许清单；
    # 避免「环境只填 base_url → 执行 fail-closed 缺少 allowlist」的困惑（allow_origins 仍可补充其他域名）。
    allow_origins = list((env.allow_origins or []) if env else [])
    if env and env.base_url:
        parsed = urlparse(env.base_url)
        base_origin = f"{parsed.scheme}://{parsed.netloc}"
        if base_origin not in allow_origins:
            allow_origins.insert(0, base_origin)
    return {
        "runId": run.id,
        "baseUrl": env.base_url if env else "",
        "allowOrigins": allow_origins,
        "scenarios": [
            {
                "name": item["name"],
                "phase": item.get("phase", "main"),
                "steps": item["steps"],
                "cleanup_steps": item.get("cleanup_steps") or [],
                # 0033（49 号 1a）：下发给 Runner；1b 起 Runner 按版本兼容新旧 DSL
                "schemaVersion": item.get("schema_version") or "1.0",
            }
            for item in run.scenario_snapshot or []
        ],
        "config": {
            "headless": bool(config_snapshot.get("headless", True)),
            "auth": auth,
            # P2-01：前端/快照 → Runner 全链路；历史缺键默认 True（旧版行为），不改变既有任务
            "continue_on_failure": bool(config_snapshot.get("continue_on_failure", True)),
            "chainVars": chain_vars,
            "flowOverallTimeoutMs": config_snapshot.get("flow_overall_timeout_ms"),
            "reuseSession": reuse_session,
            "sessionStateFile": str(session_file) if session_file else None,
            "timeoutMs": config_snapshot.get("timeout_ms"),
            "navigationTimeoutMs": config_snapshot.get("navigation_timeout_ms"),
            "artifactDir": str(run_directory),
            "overallTimeoutMs": config_snapshot.get("overall_timeout_ms"),
            # 0035：执行模式下发（smoke 模式下 Runner 跳过循环步骤）
            "executionMode": run.execution_mode or "smoke",
        },
    }


def _run_worker_body(run_id: int) -> None:
    """Worker 全生命周期保护（P1-03 / ADD-P1-03-A）。

    初始化各阶段（目录/env/task/写盘/启动）都有取消检查点；任何异常统一收敛为 error；
    会话必关；已终态任务不被后续异常覆盖；取消后不得继续启动 Runner。
    """
    db = _new_session()
    run: E2ERun | None = None
    started = time.monotonic()

    def cancelled_or_timeout() -> bool:
        if _cancel_requested(db, run):
            _finish_active(db, run, "cancelled", "取消请求已受理（初始化阶段）")
            return True
        if time.monotonic() - started > INIT_TIMEOUT_SECONDS:
            _finish_active(db, run, "error", "初始化超时（E2E_INIT_TIMEOUT）")
            return True
        return False

    try:
        run = db.get(E2ERun, run_id)
        if run is None:
            return
        if run.status in TERMINAL_RUN_STATUSES:
            return
        updated = db.query(E2ERun).filter(E2ERun.id == run_id, E2ERun.status == "queued").update(
            {"status": "preparing"}, synchronize_session=False)
        db.commit()
        if not updated:
            return
        if cancelled_or_timeout():
            return

        run_directory = paths.ensure_run_dir(run_id)
        task_file = run_directory / "task.json"
        result_file = run_directory / "result.json"
        cancel_file = run_directory / "cancel.flag"
        if cancelled_or_timeout():
            return

        env = db.get(E2EEnvironment, run.environment_id)
        if env is None or env.deleted_at is not None:
            _finish_active(db, run, "error", "执行环境不存在或已删除")
            return
        expected = (run.config_snapshot or {}).get("environment_revision")
        if expected and expected != _environment_revision(env):
            _finish_active(db, run, "error", "任务入队后环境已变化，未启动浏览器。请重新检查后再执行。")
            return
        task = build_runner_task(run, env, run_directory)
        build_task_file(run_id, task, run_directory)
        if cancelled_or_timeout():
            return

        def on_event(event: dict) -> None:
            event_type = event.get("type")
            try:
                changes = {"heartbeat_at": _now()}
                if event_type in ("scenario_started", "step_done", "scenario_done"):
                    changes["status"] = "running"
                if event_type == "scenario_started" and event.get("browserPid"):
                    changes["chromium_pid"] = int(event["browserPid"])
                updated = db.query(E2ERun).filter(E2ERun.id == run_id,
                    E2ERun.status.in_(ACTIVE_RUN_STATUSES)).update(changes, synchronize_session=False)
                db.commit()
                if updated and event_type == "scenario_done":
                    index = event.get("scenarioIndex")
                    if (type(event.get("runId")) is int and event["runId"] == run_id
                            and type(index) is int and 0 <= index < len(task["scenarios"])):
                        with _worker_lock:
                            _live_scenarios.setdefault(run_id, set()).add(index)
                if updated and "chromium_pid" in changes:
                    process_owner.record_owner(run_id, "chromium", changes["chromium_pid"])
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.exception("E2E 进度持久化失败 run=%s", run_id)

        def on_start(pid: int) -> None:
            try:
                db.query(E2ERun).filter(E2ERun.id == run_id, E2ERun.status.in_(ACTIVE_RUN_STATUSES)).update(
                    {"runner_pid": int(pid)}, synchronize_session=False)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.exception("E2E runner_pid 落库失败 run=%s", run_id)

        exit_code = launch_runner(task_file, result_file, cancel_file, on_event, run_id, on_start=on_start, extra_env=_auth_env(env))
        if exit_code != 0:
            _finish_active(db, run, "error", f"Runner 退出码 {exit_code}")
            return
        if not result_file.exists():
            _finish_active(db, run, "error", "Runner 未产出结果文件")
            return
        result = json.loads(result_file.read_text(encoding="utf-8"))
        _persist_result(db, run, result)
    except Exception as error:  # noqa: BLE001
        logger.exception("E2E Worker 异常 run=%s", run_id)
        db.rollback()
        if run is not None:
            try:
                _finish_active(db, run, "error", _error_summary(error))
            except Exception:  # noqa: BLE001
                logger.exception("E2E Worker 终态落库失败 run=%s", run_id)
                db.rollback()
    finally:
        db.close()
        _cleanup_old_artifacts()


# ------------------------------------------------------------------ 结果落库


def _persist_result(db: Session, run: E2ERun, result: dict) -> None:
    # Acquire the SQLite write transaction before checking terminal state, including a racing watchdog.
    active = db.query(E2ERun).filter(E2ERun.id == run.id, E2ERun.status.in_(ACTIVE_RUN_STATUSES)).update(
        {"heartbeat_at": _now()}, synchronize_session=False)
    if not active:
        db.rollback()
        # 取消 watchdog 已收敛/平台重启已置 interrupted：晚到的结果不得覆盖终态
        return
    db.refresh(run)
    if type(result.get("runId")) is not int or result["runId"] != run.id:
        raise ValueError("Runner 结果与当前任务编号不一致")
    # Runner 状态为大写（PASSED/FAILED/ERROR/CANCELLED），平台口径统一小写
    status = str(result.get("status") or "error").lower()
    run.status = status if status in ("passed", "failed", "error", "cancelled") else "error"
    if run.status == "passed" and run.cancel_requested_at is not None:
        run.status = "cancelled"
        run.error_summary = "已接收取消，未采纳迟到的通过结果"
    if run.status == "passed":
        validate_success(run.scenario_snapshot or [], result, run.execution_mode)
    counts = result.get("counts") or {}
    run.passed_count = counts.get("passed", 0)
    run.failed_count = counts.get("failed", 0)
    run.error_count = counts.get("error", 0)
    run.skipped_count = (run.skipped_count or 0) + counts.get("skipped", 0)
    run.finished_at = _now()
    run.duration_ms = int(result.get("durationMs") or 0)
    if status in ("failed", "error", "cancelled") and not run.error_summary:
        server_error = str(result.get("errorMessage") or "").strip()
        if not server_error:
            for item in result.get("scenarios") or []:
                error = item.get("error") or {}
                if error.get("message"):
                    server_error = str(error["message"])
                    break
        if server_error:
            run.error_summary = server_error.replace("\n", " ")[:500]

    scenarios = result.get("scenarios") or []
    snapshot = run.scenario_snapshot or []
    for index, scenario_result in enumerate(scenarios):
        snapshot_item = snapshot[index] if index < len(snapshot) else {}
        scenario_id = snapshot_item.get("scenario_id")
        scenario_version = snapshot_item.get("version", 0)
        phase = snapshot_item.get("phase", "main")
        snapshot_steps = snapshot_item.get("steps") or []
        scenario_status = str(scenario_result.get("status") or "").lower()
        error = scenario_result.get("error") or {}
        # 场景级结果行（38 号 F2）：每个场景一条，phase 落库，用于阶段统计/residue 派生。
        db.add(
            E2EStepResult(
                run_id=run.id,
                scenario_id=scenario_id,
                scenario_version=scenario_version,
                phase=phase,
                step_index=-1,
                action="scenario:result",
                target_snapshot=None,
                expected={},
                status=scenario_status if scenario_status != "skipped" else "skipped",
                error_code=str(error.get("code") or ""),
                error_message=str(error.get("message") or "")[:2000],
            )
        )
        if scenario_status == "skipped":
            # P2-08：执行期跳过独立一行，与套件期跳过分开；前置失败导致的跳过用 flow 标记（38 号 F2）。
            db.add(
                E2EStepResult(
                    run_id=run.id,
                    scenario_id=scenario_id,
                    scenario_version=scenario_version,
                    phase=phase,
                    step_index=-1,
                    action="scenario:skipped",
                    target_snapshot=None,
                    expected={},
                    status="skipped",
                    error_code="flow" if str(error.get("code") or "") == "E2E_018" else "run",
                    error_message=str(error.get("message") or "前序场景失败，跳过")[:2000],
                )
            )
        for step in scenario_result.get("steps") or []:
            step_index = int(step.get("index", 0))
            snapshot_step = snapshot_steps[step_index] if 0 <= step_index < len(snapshot_steps) else {}
            # T2.2：循环子步骤（round/subIndex）的原始定义取父 repeat 步骤的 steps[subIndex]
            sub_index = step.get("subIndex")
            if isinstance(sub_index, int) and isinstance(snapshot_step.get("steps"), list) and 0 <= sub_index < len(snapshot_step["steps"]):
                step_def = snapshot_step["steps"][sub_index] or {}
            else:
                step_def = snapshot_step or {}
            actual = step.get("actual") or {}
            if type(sub_index) is int and sub_index >= 0:
                actual = {**actual, "sub_index": sub_index}
            if step.get("extracted") is not None:
                actual = {**actual, "extracted": step["extracted"]}
            if step.get("skipReason"):
                actual = {**actual, "skip_reason": str(step["skipReason"])[:200]}
            db.add(
                E2EStepResult(
                    run_id=run.id,
                    scenario_id=scenario_id,
                    scenario_version=scenario_version,
                    phase=phase,
                    step_index=step_index,
                    round=int(step.get("round", 0) or 0),
                    action=step.get("action", ""),
                    target_snapshot=(step_def or {}).get("target"),
                    expected=(step_def or {}).get("expected", {}),
                    status=str(step.get("status") or "").lower(),
                    error_code=step.get("errorCode", ""),
                    error_message=(step.get("errorMessage") or "")[:2000],
                    actual=actual or None,
                    started_at=_parse_dt(step.get("startedAt")),
                    finished_at=None,
                    duration_ms=int(step.get("durationMs") or 0),
                )
            )
        artifacts = scenario_result.get("artifacts") or {}
        for artifact_type, key in (("SCREENSHOT", "screenshotPath"), ("TRACE", "tracePath")):
            absolute = artifacts.get(key)
            if not absolute:
                continue
            relative = paths.relative_to_run_dir(run.id, absolute)
            if not relative:
                continue
            size = 0
            try:
                size = os.path.getsize(absolute)
            except OSError:
                pass
            db.add(E2EArtifact(run_id=run.id, artifact_type=artifact_type, relative_path=relative, file_size=size))
        # 清理步骤（33 §13.2）：单独记录（step_index 从 100 起偏移），不改变场景状态
        cleanup = scenario_result.get("cleanup") or {}
        planned = snapshot_item.get("cleanup_steps") or []
        cleanup_rows = cleanup.get("steps") or []
        for cleanup_step in cleanup_rows:
            db.add(
                E2EStepResult(
                    run_id=run.id,
                    scenario_id=scenario_id,
                    scenario_version=scenario_version,
                    phase=phase,
                    step_index=100 + int(cleanup_step.get("index", 0)),
                    action=f"cleanup:{cleanup_step.get('action', '')}",
                    target_snapshot=None,
                    expected={},
                    actual=cleanup_step.get("actual") or None,
                    status=str(cleanup_step.get("status") or "").lower(),
                    error_code=cleanup_step.get("errorCode", ""),
                    error_message=(cleanup_step.get("errorMessage") or "")[:2000],
                    started_at=None,
                    finished_at=None,
                    duration_ms=int(cleanup_step.get("durationMs") or 0),
                )
            )
        # R1 P1-05：清理状态单独落一行（不改 run 状态、不新增表字段）；取消/浏览器关闭时明确 not_executed。
        if snapshot_item.get("cleanup_steps"):
            if cleanup.get("executed"):
                complete = len(planned) == len(cleanup_rows) and all(
                    type(row.get("index")) is int and row["index"] == i
                    and row.get("action") == planned[i].get("action")
                    and row.get("status") == "PASSED" and count_matches(planned[i], row)
                    for i, row in enumerate(cleanup_rows)
                )
                cleanup_status = str(cleanup.get("status") or "not_executed").lower()
                if cleanup_status == "passed" and not complete:
                    cleanup_status = "not_executed"
                cleanup_message = "" if cleanup_status == "passed" else (
                    "清理步骤执行失败" if cleanup_status == "failed" else "清理记录不完整或步骤被跳过")
            else:
                cleanup_status = "not_executed"
                cleanup_message = str(cleanup.get("reason") or "not_executed")
            db.add(
                E2EStepResult(
                    run_id=run.id,
                    scenario_id=scenario_id,
                    scenario_version=scenario_version,
                    phase=phase,
                    step_index=199,
                    action="cleanup:result",
                    target_snapshot=None,
                    expected={},
                    status=cleanup_status,
                    error_code="",
                    error_message=cleanup_message[:2000],
                    started_at=None,
                    finished_at=None,
                    duration_ms=0,
                )
            )
    db.commit()


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


# ------------------------------------------------------------------ 取消 / 恢复 / 重试 / 清理


def cancel_run(db: Session, run_id: int) -> E2ERun:
    run = db.get(E2ERun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    if run.status not in ACTIVE_RUN_STATUSES:
        raise HTTPException(status_code=409, detail=f"任务已处于终态（{run.status}），不能取消")
    run.cancel_requested_at = _now()
    db.commit()
    # 取消文件（Runner 轮询）→ 已取消证据不得删除
    try:
        paths.ensure_run_dir(run_id)
        (paths.run_dir(run_id) / "cancel.flag").write_text("cancel", encoding="utf-8")
    except OSError:
        pass
    _schedule_force_kill(run_id)
    return run


def _schedule_force_kill(run_id: int, grace_seconds: int = 20) -> None:
    """取消 watchdog（ADD-P1-03-A）：不依赖 Runner 进程是否已创建。

    - 有进程：强杀后兜底 cancelled；
    - 无进程（queued/preparing/初始化阻塞）：同样落 cancelled，Worker 的初始化检查点在恢复后识别终态并退出；
    - 已终态：不覆盖。
    """

    def watchdog():
        time.sleep(grace_seconds)
        proc = get_process(run_id)
        killed = False
        if proc is not None and proc.poll() is None:
            kill_tree(proc.pid)
            killed = True
        db = _new_session()
        try:
            run = db.get(E2ERun, run_id)
            if run is not None and run.status in ACTIVE_RUN_STATUSES:
                run.status = "cancelled"
                run.error_summary = (
                    "取消超时，Runner 被强制终止（清理未执行）"
                    if killed
                    else "取消请求已受理（Runner 尚未启动；初始化阶段将由终态检查中止）"
                )
                run.finished_at = _now()
                db.commit()
        finally:
            db.close()

    threading.Thread(target=watchdog, daemon=True).start()


def _retry_source(db: Session, run_id: int) -> tuple[E2ERun, list[int] | None]:
    original = db.get(E2ERun, run_id)
    if original is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    if original.status in ACTIVE_RUN_STATUSES:
        raise HTTPException(status_code=409, detail="原任务尚未结束，不能重试")
    if not original.environment_id:
        raise HTTPException(status_code=400, detail="原执行未记录环境，无法重跑。请重新选择环境执行。")
    snapshot = original.scenario_snapshot or []
    if not isinstance(snapshot, list) or any(
        not isinstance(row, dict) or type(row.get("scenario_id")) is not int or row["scenario_id"] <= 0
        or row.get("phase", "main") not in ("setup", "main", "teardown") for row in snapshot
    ):
        raise HTTPException(status_code=400, detail="无法核对原执行的场景清单，请重新选择场景执行")
    if original.suite_id is not None:
        return original, None
    if not snapshot or any(row.get("phase", "main") != "main" for row in snapshot):
        raise HTTPException(status_code=400, detail="原试跑缺少完整场景清单，请重新选择场景执行")
    return original, [row["scenario_id"] for row in snapshot]


def _retry_changes(original: E2ERun, plan: _RunPlan) -> list[str]:
    """用阶段和场景编号逐次匹配重复项，仅比较两份计划中实际入选的行。"""
    labels = {"setup": "前置", "main": "主体", "teardown": "清理"}
    pending = defaultdict(deque)
    for pos, old in enumerate(original.scenario_snapshot or [], start=1):
        pending[old.get("phase", "main"), old["scenario_id"]].append((pos, old))
    changes = []
    previous = (original.config_snapshot or {}).get("environment_revision")
    if previous and previous != _environment_revision(plan.env):
        changes.append("环境配置已变化，请核对本次网站地址和隔离设置。")
    order = []
    # 编号与用户看到的逐项清单一致，跳过项和阻塞项仍占所在的位置。
    positions = (i for i, item in enumerate(plan.items, start=1) if item["status"] == "ready")
    for pos, row in zip(positions, plan.executable, strict=True):
        key = row["phase"], row["scenario_id"]
        label = f"本次第 {pos} 项 · {labels[key[0]]} #{key[1]}"
        if not pending[key]:
            changes.append(f"新增 · {label} v{row['version']}")
            continue
        index, old = pending[key].popleft()
        order.append(index)
        if not old.get("version"):
            changes.append(f"{label} · 原版本未记录，本次 v{row['version']}")
        elif row["version"] != old["version"]:
            changes.append(f"{label} · v{old['version']} → v{row['version']}")
        elif old.get("steps") != row["steps"] or (old.get("cleanup_steps") or []) != row["cleanup_steps"]:
            changes.append(f"{label} · 版本号相同，但步骤已变化或原步骤不完整")
    for (phase, sid), remaining in pending.items():
        for pos, _ in remaining:
            changes.append(f"从执行范围移除 · 原第 {pos} 项 · {labels[phase]} #{sid}")
    if any(a > b for a, b in zip(order, order[1:])):
        changes.append("保留场景的执行顺序已变化，请按本次清单核对。")
    return changes


def _retry_policy(original: E2ERun, plan: _RunPlan) -> dict:
    effective, sources = _resolve_config(original.config_snapshot, plan.suite)
    for key, value in effective.items():
        if key.endswith("_ms") and value is not None and (type(value) is not int or not 0 <= value <= 2**53 - 1):
            raise HTTPException(status_code=400, detail="无法核对原执行或套件的超时设置，请检查后重新执行")
    phases = {row["phase"] for row in plan.executable}
    if effective["reuse_session"] and phases - {"setup"} and "setup" not in phases:
        plan.errors.append("本次需要复用会话，但缺少可保存登录状态的前置场景。请核对套件后再执行。")
    return {**effective, "sources": sources}


def preflight_retry(db: Session, run_id: int) -> tuple[E2ERun, dict]:
    original, scenario_ids = _retry_source(db, run_id)
    plan = _build_plan(db, original.suite_id, original.environment_id, scenario_ids)
    if original.project_id != plan.project_id:
        raise HTTPException(status_code=409, detail="原执行与当前资产的项目归属不同，不能重跑。请核对项目。")
    policy = _retry_policy(original, plan)
    changes = _retry_changes(original, plan)
    data = _preflight_data(db, plan, original)
    # 不回传 URL 内的账号、口令、查询参数、片段或认证配置。
    try:
        parsed = urlparse(plan.env.base_url or "")
        target = parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], params="", query="", fragment="").geturl()
    except ValueError:
        target = ""
    config = original.config_snapshot or {}
    return original, {
        **data, "run_id": run_id, "suite_id": original.suite_id,
        "execution_mode": original.execution_mode or "smoke", "headless": policy.pop("headless"), "policy": policy,
        "environment_name": plan.env.name, "target": target,
        "environment_recorded": bool(config.get("environment_revision")),
        "original_count": len(original.scenario_snapshot or []), "changes": changes,
    }


def retry_run(db: Session, run_id: int, *, preflight_key: str | None = None) -> E2ERun:
    original, scenario_ids = _retry_source(db, run_id)
    return create_run(
        db,
        original.suite_id,
        original.environment_id,
        config=original.config_snapshot or {},
        trigger_type="retry",
        scenario_ids=scenario_ids,
        retry_of=original,
        preflight_key=preflight_key,
        # 0035：重试继承原执行的模式（执行期事实，不重新推导）
        execution_mode=original.execution_mode or "smoke",
    )


def recover_interrupted_runs() -> None:
    """平台启动恢复：活跃任务 → interrupted + 孤儿进程清理（34 §9.6）。失败不阻断启动。

    进程只清理「owner 记录可验证属于当前实例/当前 run」的 PID（ADD-P1-01-A）：
    沙箱备份库携带的生产 PID、历史 NULL runner_pid、PID 复用等一律不杀，只置状态。
    """
    db = _new_session()
    try:
        rows = db.query(E2ERun).filter(E2ERun.status.in_(ACTIVE_RUN_STATUSES)).all()
        for run in rows:
            task_file = paths.run_dir(run.id) / "task.json"
            if process_owner.runner_owned(run.id, run.runner_pid, task_file):
                kill_tree(run.runner_pid)
            if process_owner.chromium_owned(run.id, run.chromium_pid):
                kill_tree(run.chromium_pid)
            run.status = "interrupted"
            run.error_summary = "平台重启中断（interrupted）"
            run.finished_at = _now()
        db.commit()
    finally:
        db.close()


def compute_e2e_run_stats(
    db: Session,
    project_id: int | None = 0,
    *,
    window_days: int = RUN_STATS_WINDOW_DAYS,
) -> dict:
    """E2E 执行统计唯一实现（方案 60 §5.1）：/api/e2e/runs/stats 与 GET /api/dashboard/summary 共用。

    口径（写死，两处同源同实现）：
    - 窗口：`started_at >= utcnow - window_days`（UTC 朴素时间，与库内存储一致）；
      `started_at` 为空的行不能进入窗口，排除并计入 `excluded_no_started_at`；
    - runs：窗口内全部 run（含 queued/preparing/running 等非终态）；
    - terminal：passed/failed/error/cancelled/interrupted；
    - 分子 passed；`rate = passed / terminal`（terminal=0 → None，保留 4 位小数）；
    - 项级：passed=Σpassed_count，failed=Σ(failed_count+error_count)，
      skipped=Σ(blocked_count+skipped_count)（不含 skipped 进项级分母）；
    - project_id 语义与 /api/e2e/runs 一致：None/0=全部项目，-1=未归属，正整数=该项目。
    """
    if project_id not in (None, 0):
        if project_id == -1:
            project_filters = (
                E2EScenario.project_id.is_(None),
                E2ERun.project_id.is_(None),
            )
        else:
            project_filters = (
                E2EScenario.project_id == project_id,
                E2ERun.project_id == project_id,
            )
    else:
        project_filters = None

    scenario_query = db.query(func.count(E2EScenario.id)).filter(
        E2EScenario.deleted_at.is_(None), E2EScenario.review_status == "draft"
    )
    if project_filters is not None:
        scenario_query = scenario_query.filter(project_filters[0])
    pending_review = scenario_query.scalar()

    since = datetime.utcnow() - timedelta(days=window_days)
    # 聚合只读计数字段，历史场景快照和分析正文不必进内存。保留运行中任务的项级进度。
    run_query = db.query(
        E2ERun.status,
        func.count(E2ERun.id).label("runs"),
        func.sum(E2ERun.passed_count).label("passed"),
        func.sum(E2ERun.failed_count).label("failed"),
        func.sum(E2ERun.error_count).label("errors"),
        func.sum(E2ERun.blocked_count).label("blocked"),
        func.sum(E2ERun.skipped_count).label("skipped"),
    ).filter(E2ERun.started_at >= since)
    no_started_query = db.query(func.count(E2ERun.id)).filter(E2ERun.started_at.is_(None))
    if project_filters is not None:
        run_query = run_query.filter(project_filters[1])
        no_started_query = no_started_query.filter(project_filters[1])
    rows = run_query.group_by(E2ERun.status).all()
    status_counts = Counter({item.status: item.runs for item in rows})
    terminal = sum(status_counts[status] for status in TERMINAL_RUN_STATUSES)
    passed = status_counts["passed"]
    return {
        "project_id": project_id if project_id not in (None, 0) else 0,
        "pending_review": pending_review,
        "runs": sum(status_counts.values()),
        "terminal": terminal,
        "passed": passed,
        "failed": status_counts["failed"],
        "error": status_counts["error"],
        "cancelled": status_counts["cancelled"],
        "interrupted": status_counts["interrupted"],
        "items_passed": sum(item.passed or 0 for item in rows),
        "items_failed": sum((item.failed or 0) + (item.errors or 0) for item in rows),
        "items_skipped": sum((item.blocked or 0) + (item.skipped or 0) for item in rows),
        "excluded_no_started_at": no_started_query.scalar(),
        "rate": round(passed / terminal, 4) if terminal else None,
    }


def _cleanup_old_artifacts() -> None:
    """证据保留策略（34 §9.5）：超过保留期的终态 run 目录与证据行一起清理；跳过 active run。"""
    db = _new_session()
    try:
        cutoff = _now() - timedelta(days=settings.e2e_artifact_retention_days)
        stale = (
            db.query(E2ERun)
            .filter(E2ERun.status.notin_(ACTIVE_RUN_STATUSES), E2ERun.finished_at.isnot(None), E2ERun.finished_at < cutoff)
            .all()
        )
        for run in stale:
            db.query(E2EArtifact).filter(E2EArtifact.run_id == run.id).delete()
            shutil.rmtree(paths.run_dir(run.id), ignore_errors=True)
        db.commit()
    finally:
        db.close()
