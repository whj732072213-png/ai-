"""v1.2 阶段 1（T1-1/T1-3/T1-4/T1-5/T1-6）：后台任务通用治理。

单一事实来源：任务状态语义映射、幂等创建、线程注册、协作式取消与重试计数都收敛到这里，
各路由/runner 只复用，不重复建设（docs/plans/20 §4、docs/plans/21 §9 阶段 1）。

原则（用户六项决策）：
- 状态：新旧值兼容并存，映射层归一，不破坏性迁移；
- 幂等：DB 唯一约束兜底（不依赖先查后插），重复创建返回既有任务；
- 取消：协作式（runner 在块/条目边界检查），已发出的 LLM 请求等其返回；
- 心跳：heartbeat_at 优先于 updated_at 参与 stall 判定；
- 并发：进程内信号量/上限（无分布式组件）。
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AiJob

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# T1-1 统一状态语义（映射层；旧值不动，逐步收敛）
# ---------------------------------------------------------------------------

# 规范状态集合（docs/plans/20 §4.2）
CANONICAL_STATUSES = (
    "pending",
    "running",
    "retrying",
    "partial_success",
    "completed",
    "failed",
    "cancelled",
    "stalled",
)

# ai_job 旧值 → 规范值
_STATUS_ALIASES = {
    "queued": "pending",
    "succeeded": "completed",
    "partial_succeeded": "partial_success",
}

# execution / evaluation_run 域的状态（不同表，仅统一展示口径）
_EXECUTION_ALIASES = {
    "pending": "pending",
    "running": "running",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}

TERMINAL_STATUSES = {"completed", "failed", "cancelled", "partial_success"}


def normalize_status(raw: str | None) -> str:
    """任意域的状态值 → 规范状态（未知值原样返回，不掩盖）。"""
    if not raw:
        return "unknown"
    return _EXECUTION_ALIASES.get(raw) or _STATUS_ALIASES.get(raw, raw)


# ---------------------------------------------------------------------------
# T1-4 协作式取消
# ---------------------------------------------------------------------------


class JobCancelled(Exception):
    """runner 检测到取消请求后抛出；由 runner 捕获并把任务落为 cancelled。"""


def is_cancelled(db: Session, job_id: int) -> bool:
    job = db.get(AiJob, job_id)
    return bool(job and job.cancel_requested_at is not None and job.status == "running")


def mark_cancelled(db: Session, job_id: int) -> None:
    job = db.get(AiJob, job_id)
    if job is None or job.status != "running":
        return
    job.status = "cancelled"
    job.finished_at = datetime.utcnow()
    db.commit()


# ---------------------------------------------------------------------------
# T1-3 幂等创建（唯一约束兜底，不用先查后插）
# ---------------------------------------------------------------------------


def build_idempotency_key(
    job_type: str,
    resource_type: str | None,
    resource_id: int | None,
    input_fingerprint: str | None,
    attempt: int,
) -> str:
    return f"{job_type}:{resource_type or '-'}:{resource_id or 0}:{input_fingerprint or '-'}:{attempt}"


def create_job(
    db: Session,
    *,
    job_type: str,
    params: dict,
    resource_type: str | None = None,
    resource_id: int | None = None,
    input_fingerprint: str | None = None,
    config_snapshot: dict | None = None,
    prompt_version: str = "",
    retry_of: int | None = None,
) -> tuple[AiJob, bool]:
    """幂等创建任务。重复（并发/重放）创建返回既有任务（created=False）。

    唯一约束 (type, resource_type, resource_id, input_fingerprint, retry_count) 只对
    input_fingerprint 非空的行生效（部分索引）；指纹为空的行不参与防重（与旧行为一致）。
    """
    attempt = 0
    if retry_of is not None:
        parent = db.get(AiJob, retry_of)
        if parent is not None:
            attempt = (parent.retry_count or 0) + 1
    job = AiJob(
        type=job_type,
        status="running",  # 创建即运行：与现状一致（无排队机制；规范值 pending 留给未来队列）
        params=params,
        prompt_version=prompt_version,
        resource_type=resource_type,
        resource_id=resource_id,
        idempotency_key=build_idempotency_key(job_type, resource_type, resource_id, input_fingerprint, attempt),
        input_fingerprint=input_fingerprint,
        config_snapshot=config_snapshot,
        retry_count=attempt,
        max_retries=settings.job_max_retries,
        heartbeat_at=datetime.utcnow(),
        current_stage="starting",
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(AiJob)
            .filter(
                AiJob.type == job_type,
                AiJob.resource_type == resource_type,
                AiJob.resource_id == resource_id,
                AiJob.input_fingerprint == input_fingerprint,
                AiJob.retry_count == attempt,
                AiJob.status == "running",  # 唯一索引只覆盖活跃行：终态任务不阻塞再次运行
            )
            .order_by(AiJob.id.asc())
            .first()
        )
        if existing is not None:
            logger.info("任务幂等命中（type=%s resource=%s/%s attempt=%s），复用 job#%s", job_type, resource_type, resource_id, attempt, existing.id)
            return existing, False
        raise
    db.refresh(job)
    return job, True


# ---------------------------------------------------------------------------
# 线程注册表（heartbeat 判定的「本进程存活」依据；进程重启后自然清空）
# ---------------------------------------------------------------------------

_ACTIVE_THREADS: dict[int, threading.Thread] = {}
_ACTIVE_THREADS_LOCK = threading.Lock()


def register_thread(job_id: int, thread: threading.Thread) -> None:
    with _ACTIVE_THREADS_LOCK:
        _ACTIVE_THREADS[job_id] = thread


def unregister_thread(job_id: int) -> None:
    with _ACTIVE_THREADS_LOCK:
        _ACTIVE_THREADS.pop(job_id, None)


def thread_alive(job_id: int) -> bool:
    with _ACTIVE_THREADS_LOCK:
        thread = _ACTIVE_THREADS.get(job_id)
    return thread is not None and thread.is_alive()


def start_background_thread(job: AiJob, target, args=(), kwargs=None) -> threading.Thread:
    """注册并启动后台任务线程（全部 AiJob 任务统一走这里，保证 stall 判定能识别存活线程）。"""
    thread = threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True)
    register_thread(job.id, thread)
    thread.start()
    return thread


# ---------------------------------------------------------------------------
# T1-6 全局并发闸（进程内；无分布式组件）
# ---------------------------------------------------------------------------

_LLM_SLOT = threading.Semaphore(settings.llm_global_concurrency)


@contextmanager
def llm_slot():
    """全局 LLM 调用闸：跨任务共享的信号量，避免各任务并发池简单相加打满 provider。"""
    with _LLM_SLOT:
        yield


def running_job_count(db: Session) -> int:
    return db.query(AiJob).filter(AiJob.status == "running").count()
