"""E2E 存储路径与文件安全工具（34 §9.5/§13.4）。

证据文件统一落在「当前实例」的 e2e_runs_root/run-{id}/ 下；DB 只存相对路径。
- 生产默认：backend/storage/e2e/runs（历史路径保持不变）；
- 沙箱：ATP_E2E_RUNS_ROOT 指向独立目录，避免与生产 run_id 撞目录；
- 读历史证据：当前根找不到时只读回退 legacy 根；写/清理只使用当前根。
"""
from pathlib import Path

from app.core.config import BACKEND_ROOT, settings

# 历史默认根（生产兼容基线）：只用于读取回退，不用于新写入/清理。
LEGACY_RUNS_ROOT = BACKEND_ROOT / "storage" / "e2e" / "runs"


def runs_root() -> Path:
    """当前实例的证据根；运行时读取配置，便于测试/沙箱覆盖。"""
    configured = str(getattr(settings, "e2e_runs_root", "") or "").strip()
    if not configured:
        return LEGACY_RUNS_ROOT
    return Path(configured).expanduser().resolve()


def run_dir(run_id: int) -> Path:
    return runs_root() / f"run-{run_id}"


def legacy_run_dir(run_id: int) -> Path:
    return LEGACY_RUNS_ROOT / f"run-{run_id}"


def ensure_run_dir(run_id: int) -> Path:
    directory = run_dir(run_id)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _safe_candidate(base: Path, relative_path: str) -> Path | None:
    if not relative_path or "\x00" in relative_path:
        return None
    base = base.resolve()
    candidate = (base / relative_path).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def safe_artifact_path(run_id: int, relative_path: str) -> Path | None:
    """解析证据相对路径：优先当前实例根，缺失时只读回退 legacy 根。

    必须位于该 run 目录内，防路径穿越；非法或两处都不存在返回 None。
    """
    if not relative_path or "\x00" in relative_path:
        return None
    candidates = [run_dir(run_id)]
    legacy = legacy_run_dir(run_id)
    if legacy.resolve() != run_dir(run_id).resolve():
        candidates.append(legacy)
    for base in candidates:
        candidate = _safe_candidate(base, relative_path)
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def relative_to_run_dir(run_id: int, absolute_path: str | Path) -> str | None:
    """Runner 产出的绝对路径 → 相对当前 run 目录的路径（落库口径，与 safe_artifact_path 对称）。"""
    try:
        resolved = Path(absolute_path).resolve()
        return str(resolved.relative_to(run_dir(run_id).resolve()))
    except (ValueError, OSError):
        return None
