"""E2E 进程所有权记录（ADD-P1-01-A / P2-09）。

Runner/Chromium 启动时在 run 目录写 owner.json（PID + 启动时间 + 实例根 + 任务文件）。
恢复/强杀前必须校验：实例根一致、PID 一致、启动时间一致、命令行归属一致。
- 沙箱备份库中的生产 PID：run 目录/owner 文件不在沙箱根下 → 校验失败，不杀；
- 历史 runner_pid=NULL / 无 owner 文件：不猜测，只置状态并记录。
"""
import json
import os
import subprocess

from app.e2e import paths

OWNER_FILE = "owner.json"


def _ps(pid: int, field: str) -> str:
    try:
        result = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", f"{field}="],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def process_started_at(pid: int) -> str:
    """进程启动时间（lstart），用于防 PID 复用；取不到返回空串。"""
    return _ps(pid, "lstart")


def process_command(pid: int) -> str:
    return _ps(pid, "command")


def _lsof(pid: int, field: str) -> str:
    """ps 不可用时的身份线索（cwd/txt）；受限环境也能读取。"""
    try:
        result = subprocess.run(
            ["lsof", "-a", "-p", str(int(pid)), "-d", field, "-Fn"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    for line in result.stdout.splitlines():
        if line.startswith("n"):
            return line[1:].strip()
    return ""


def process_executable(pid: int) -> str:
    return _lsof(pid, "txt")


def process_cwd(pid: int) -> str:
    return _lsof(pid, "cwd")


def _owner_path(run_id: int):
    return paths.run_dir(run_id) / OWNER_FILE


def read_owner(run_id: int) -> dict:
    try:
        data = json.loads(_owner_path(run_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def record_owner(run_id: int, kind: str, pid: int | None, *, task_file=None) -> None:
    """记录某类进程所有权；写失败不影响执行（恢复时只会更保守）。"""
    if not pid:
        return
    try:
        directory = paths.ensure_run_dir(run_id)
        data = read_owner(run_id)
        data[kind] = {
            "pid": int(pid),
            "started_at": process_started_at(int(pid)),
            "executable": process_executable(int(pid)),
            "cwd": process_cwd(int(pid)),
            "instance_root": str(paths.runs_root()),
            "task_file": str(task_file) if task_file else None,
        }
        temp = directory / ".owner.json.tmp"
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, _owner_path(run_id))
    except OSError:
        return


def _command_matches(kind: str, command: str) -> bool:
    lowered = (command or "").lower()
    if kind == "runner":
        return "e2e-runner" in lowered and "main.mjs" in lowered
    if kind == "chromium":
        return "chromium" in lowered or "/chrome" in lowered or "chrome " in lowered
    return True


def owned(run_id: int, kind: str, pid: int | None, *, task_file=None) -> bool:
    """校验 pid 是否确属当前实例/当前 run 的该类进程。任何信息缺失都返回 False。"""
    if not pid:
        return False
    entry = read_owner(run_id).get(kind)
    if not isinstance(entry, dict):
        return False
    if entry.get("pid") != int(pid):
        return False
    if entry.get("instance_root") != str(paths.runs_root()):
        return False
    if task_file is not None and entry.get("task_file") != str(task_file):
        return False
    started_at = entry.get("started_at") or ""
    current_started = process_started_at(int(pid))
    if started_at and current_started and current_started != started_at:
        return False  # PID 复用
    executable = entry.get("executable") or ""
    cwd = entry.get("cwd") or ""
    if executable and process_executable(int(pid)) != executable:
        return False
    if cwd and process_cwd(int(pid)) != cwd:
        return False
    command = process_command(int(pid))
    if command:
        return _command_matches(kind, command)
    # ps 受限（如受控运行环境）：用已记录的 exe/cwd 兜底，仍要求身份线索存在
    if not (started_at or executable or cwd):
        return False
    lowered = executable.lower()
    if kind == "runner":
        return "node" in lowered
    if kind == "chromium":
        return "chromium" in lowered or "chrome" in lowered
    return True


def runner_owned(run_id: int, pid: int | None, task_file=None) -> bool:
    return owned(run_id, "runner", pid, task_file=task_file)


def chromium_owned(run_id: int, pid: int | None) -> bool:
    return owned(run_id, "chromium", pid)
