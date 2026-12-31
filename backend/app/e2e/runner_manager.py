"""E2E Runner 子进程编排（34 §9.6）：task JSON 入 / result JSON 出 / stdout JSON-lines 进度 /
取消文件 / 进程注册表（force-kill 依据）/ 孤儿清理。

设计约束：Runner 不写 SQLite；数据库写入由 Python 侧统一处理（本模块只做进程与文件）。
测试通过 monkeypatch launch_runner 模拟 Runner，不依赖 node 环境。
"""
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from app.core.config import BACKEND_ROOT
from app.core.runtime_env import (
    NODE_MIN_MAJOR,
    NODE_MIN_VERSION,
    NODE_RULE,
    is_supported_node_version,
    parse_node_version,
)
from app.e2e import process_owner

RUNNER_DIR = BACKEND_ROOT.parent / "e2e-runner"
BROWSERS_PATH = RUNNER_DIR / ".pw-browsers"

# {run_id: Popen}——取消 watchdog 的强制终止句柄
PROCESS_REGISTRY: dict[int, subprocess.Popen] = {}
_REGISTRY_LOCK = threading.Lock()


def register_process(run_id: int, proc: subprocess.Popen) -> None:
    with _REGISTRY_LOCK:
        PROCESS_REGISTRY[run_id] = proc


def unregister_process(run_id: int) -> None:
    with _REGISTRY_LOCK:
        PROCESS_REGISTRY.pop(run_id, None)


def get_process(run_id: int) -> subprocess.Popen | None:
    with _REGISTRY_LOCK:
        return PROCESS_REGISTRY.get(run_id)


def _descendants(pid: int) -> list[int]:
    """基于 ps 的父子表收集后代 PID（尽力而为；ps 不可用时返回空）。"""
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=3
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    children: dict[int, list[int]] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        children.setdefault(parent, []).append(child)
    collected: list[int] = []
    stack = list(children.get(pid, []))
    while stack:
        item = stack.pop()
        collected.append(item)
        stack.extend(children.get(item, []))
    return collected


def _signal_group_or_pid(pid: int, sig: int) -> None:
    """Popen(start_new_session=True) 的 pid==pgid==sid 时按进程组杀；否则只杀该 PID。"""
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except OSError:
        pass


def kill_tree(pid: int | None, grace_seconds: int = 5) -> None:
    """终止进程树：先收集后代，SIGTERM → 宽限 → SIGKILL；Runner 为独立进程组。

    先杀后代再杀父，避免父死导致子进程被 reparent 后找不到；不按全局进程名 pkill。
    """
    if not pid:
        return
    try:
        os.kill(pid, 0)
    except OSError:
        return
    descendants = _descendants(pid)
    _signal_group_or_pid(pid, 15)  # SIGTERM
    deadline = __import__("time").time() + grace_seconds
    while __import__("time").time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        __import__("time").sleep(0.3)
    for child in reversed(descendants):
        _signal_group_or_pid(child, 9)
    _signal_group_or_pid(pid, 9)  # SIGKILL


def build_task_file(run_id: int, task: dict, run_directory: Path) -> Path:
    task_file = run_directory / "task.json"
    task_file.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
    return task_file


# 统一运行环境（2026-12-17）：Runner 与 scripts/check-node-version.mjs 同策略——
# Node 20.11+（20.x）或 ≥22.0.0；NODE_MIN_MAJOR / NODE_MIN_VERSION / NODE_RULE 由 app.core.runtime_env 提供。

# 阶段一 T3（2026-12-11）：Runner 子进程环境最小白名单。
# 只透传 Node 运行所需变量 + 本次任务所需认证变量；平台密钥（ATP_SECRET_KEY）、
# LLM Key（ATP_LLM_*）与父进程其余环境变量一律不进入子进程（不可复制整份环境再删已知秘密）。
RUNNER_ENV_ALLOWLIST = frozenset(
    {
        "PATH",  # node/系统命令查找
        "HOME",  # Playwright/Chromium 缓存定位
        "TMPDIR", "TMP", "TEMP",  # Playwright 临时目录
        "LANG", "LC_ALL", "LC_CTYPE",  # 编码与时区显示
        "PLAYWRIGHT_BROWSERS_PATH",  # 浏览器安装目录（launch_runner 内部强制设置）
        # F3 表单登录任务凭证（main.mjs 唯一读取的任务变量；值经 extra_env 传入，不落 task.json）
        "ATP_E2E_AUTH_USERNAME",
        "ATP_E2E_AUTH_PASSWORD",
    }
)


def check_node_version(node: str) -> str | None:
    """校验 Node 是否满足统一策略（20.11+ 或 22+）；不满足/无法解析返回可读错误（None=通过）。"""
    try:
        result = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError) as error:
        return (
            f"无法执行 {node} --version（{error}）；E2E Runner 需要 Node ≥{NODE_MIN_VERSION}"
            f"（{NODE_RULE}）"
        )
    version = result.stdout.strip()
    parsed = parse_node_version(version)
    if result.returncode != 0 or parsed is None:
        return (
            f"无法解析 Node 版本（{version or '无输出'}）；"
            f"E2E Runner 需要 Node ≥{NODE_MIN_VERSION}（{NODE_RULE}）"
        )
    if not is_supported_node_version(version):
        return (
            f"当前 Node 版本为 {version}，E2E Runner 需要 Node ≥{NODE_MIN_VERSION}"
            f"（{NODE_RULE}）；请切换 Node 版本后重试"
        )
    return None


def build_runner_env(extra_env: dict | None = None) -> dict[str, str]:
    """构建 Runner 子进程环境：只含白名单变量（最小透传，fail closed）。"""
    env: dict[str, str] = {
        key: os.environ[key] for key in RUNNER_ENV_ALLOWLIST if key in os.environ
    }
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_PATH)
    for key, value in (extra_env or {}).items():
        if key not in RUNNER_ENV_ALLOWLIST:
            raise RuntimeError(f"Runner 环境白名单不允许透传变量: {key}")
        env[key] = str(value)
    return env


def launch_runner(
    task_file: Path,
    result_file: Path,
    cancel_file: Path,
    on_event,
    run_id: int,
    on_start=None,
    extra_env: dict | None = None,
) -> int:
    """启动真实 Node Runner 子进程，逐行消费进度事件，返回退出码。

    stdout = JSON-lines 进度；stderr = 运行日志（脱敏后仅摘要，不整体落库）。
    退出码：0 正常（业务结果在 result 文件）；2 task 非法；3 Runner 崩溃。
    """
    node = shutil.which("node")
    if not node:
        raise RuntimeError(
            f"未找到 node 可执行文件，无法启动 E2E Runner（需要 Node ≥{NODE_MIN_VERSION}；{NODE_RULE}）"
        )
    if not (RUNNER_DIR / "src" / "main.mjs").exists():
        raise RuntimeError(f"E2E Runner 工程不存在: {RUNNER_DIR}")
    version_error = check_node_version(node)
    if version_error:
        raise RuntimeError(f"E2E Runner 无法启动：{version_error}")

    # 阶段一 T3：最小白名单环境（不复制父进程环境；平台密钥/LLM Key 不得进入子进程）
    env = build_runner_env(extra_env)

    cmd = [
        node,
        str(RUNNER_DIR / "src" / "main.mjs"),
        "--task-file",
        str(task_file),
        "--result-file",
        str(result_file),
        "--cancel-file",
        str(cancel_file),
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(RUNNER_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,  # P2-09：独立进程组，强杀可覆盖 Chromium/子进程
    )
    register_process(run_id, proc)
    # 进程所有权落盘（PID + 启动时间 + 实例根 + task 文件）；恢复时只清理可验证归属的进程
    process_owner.record_owner(run_id, "runner", proc.pid, task_file=task_file)
    if on_start is not None:
        try:
            on_start(proc.pid)
        except Exception:  # noqa: BLE001
            # PID 落库失败不阻断执行；owner.json 已提供恢复线索
            pass

    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                on_event(json.loads(line))
            except json.JSONDecodeError:
                continue
        return proc.wait()
    finally:
        unregister_process(run_id)
        if proc.poll() is None:
            kill_tree(proc.pid)
