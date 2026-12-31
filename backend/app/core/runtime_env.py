"""运行环境检查（Python / Node / npm）与 Node 契约测试前置门禁。

设计：
- Node 版本策略复用仓库唯一入口 `scripts/check-node-version.mjs`（通过 `--json` 调用），
  本模块仅在 Node 缺失/预检脚本无法运行时使用同规则 fallback，避免两套判定漂移。
- 最低运行环境（2026-12-17 统一）：
  * Python >= 3.11，使用 `backend/.venv`（文档/测试命令）；
  * Node 20.11+（20.x）或 >= 22.0.0（最低 20.11.0；`import.meta.dirname` 自 20.11.0 起可用，
    `--test-concurrency` 自 20.10.0 起可用；Node 21 非 LTS 且 Vite 6 不支持）；
  * npm >= 10（Node 20.11/22 自带；frontend lockfile v3、e2e-runner lockfile v2，脚本按 npm 10 验证）。
- 错误信息必须包含：当前版本、解析路径、最低要求、原因、解决办法；不硬编码个人安装路径。
- 本模块仅标准库，不导入应用配置/数据库；可供后端测试、CLI、质量入口复用。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
E2E_RUNNER_DIR = REPO_ROOT / "e2e-runner"
NODE_CHECK_SCRIPT = REPO_ROOT / "scripts" / "check-node-version.mjs"

PYTHON_MIN_VERSION = "3.11"
PYTHON_MIN_TUPLE = (3, 11, 0)
NODE_MIN_VERSION = "20.11.0"
NODE_MIN_MAJOR = 20
NODE_MIN_MINOR = 11
NODE_RANGE = "^20.11.0 || >=22.0.0"
NODE_RULE = (
    "Node 20.11+（20.x）或 ≥22.0.0；契约检查器/前端脚本依赖 import.meta.dirname（Node 20.11.0+），"
    "e2e-runner 使用 --test-concurrency（Node 20.10.0+）；Node 21 非 LTS 且 Vite 6 不支持"
)
NODE_REMEDY = (
    "请切换到 Node 20.11+（20.x）或 22+ LTS，并确保 node 与 npm 来自同一套安装："
    "例如 `nvm use 22`，或把 Node 22 的 bin 目录放到 PATH 前面"
    "（如 `export PATH=\"<node22-bin>:$PATH\"`）；然后运行 `node --version`、`npm --version` 与 "
    "`backend/.venv/bin/python scripts/check-runtime-env.py` 复验。不要混用不同版本的 Node/npm。"
)
NPM_MIN_VERSION = "10.0.0"
NPM_MIN_TUPLE = (10, 0, 0)
NPM_RULE = "npm ≥10（与 Node 20.11/22 配套；frontend lockfile v3、e2e-runner lockfile v2，脚本按 npm 10 验证）"
NPM_REMEDY = (
    "使用 Node 20.11+（20.x）或 22+ 自带的 npm（>=10），确保 `node` 与 `npm` 来自同一安装且 PATH 顺序一致；"
    "运行 `npm --version` 与 `backend/.venv/bin/python scripts/check-runtime-env.py` 复验。"
)
PYTHON_REMEDY = (
    "在仓库根执行：`cd backend && python3 -m venv .venv && ./.venv/bin/pip install -r requirements.txt`，"
    "之后统一用 `backend/.venv/bin/python` 运行测试/环境检查；不要使用低于 3.11 的系统 Python。"
)


class RuntimeEnvironmentError(RuntimeError):
    """Node/Python/npm 运行环境不满足时抛出；消息含当前版本、路径、最低要求、原因与解决办法。"""

    def __init__(self, message: str, check: "CheckResult | None" = None):
        super().__init__(message)
        self.check = check


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    current: str | None
    path: str | None
    minimum: str
    rule: str
    reason: str = ""
    remedy: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RuntimeEnvReport:
    python: CheckResult
    node: CheckResult
    npm: CheckResult

    @property
    def checks(self) -> tuple[CheckResult, ...]:
        return (self.python, self.node, self.npm)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failures(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if not check.ok)


def _path_env(path_env: str | None) -> str:
    return path_env if path_env is not None else os.environ.get("PATH", "")


def _run_env(env: dict[str, str] | None, path_env: str | None) -> dict[str, str]:
    result = dict(env if env is not None else os.environ)
    if path_env is not None:
        result["PATH"] = path_env
    return result


def _first_version(text: str, pattern: str) -> tuple[int, int, int] | None:
    match = re.search(pattern, text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------


def resolve_backend_python() -> str | None:
    """返回仓库 backend/.venv 的 Python（跨平台候选）；未创建时返回 None。"""
    candidates = [
        BACKEND_DIR / ".venv" / "bin" / "python",
        BACKEND_DIR / ".venv" / "Scripts" / "python.exe",
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def check_python(python_path: str | None = None) -> CheckResult:
    display_name = "Python"
    target = python_path or resolve_backend_python()
    minimum = PYTHON_MIN_VERSION
    rule = "Python ≥3.11（使用 backend/.venv）"
    if target is None:
        reason = "未找到 backend/.venv 的 Python（项目要求 Python ≥3.11 且使用虚拟环境）"
        return CheckResult(
            name=display_name,
            ok=False,
            current=None,
            path=None,
            minimum=minimum,
            rule=rule,
            reason=reason,
            remedy=PYTHON_REMEDY,
            details={"backend_dir": str(BACKEND_DIR)},
        )
    try:
        proc = subprocess.run(
            [target, "--version"], capture_output=True, text=True, timeout=15, env=_run_env(None, None)
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(
            name=display_name,
            ok=False,
            current=None,
            path=str(target),
            minimum=minimum,
            rule=rule,
            reason=f"无法执行 {target} --version（{exc}）；Python 可能不存在或不可执行",
            remedy=PYTHON_REMEDY,
        )
    text = (proc.stdout or "") + (proc.stderr or "")
    parsed = _first_version(text, r"Python\s+(\d+)\.(\d+)(?:\.(\d+))?")
    if proc.returncode != 0 or parsed is None:
        return CheckResult(
            name=display_name,
            ok=False,
            current=text.strip() or None,
            path=str(target),
            minimum=minimum,
            rule=rule,
            reason=f"无法解析 Python 版本（输出：{text.strip() or '无'}）",
            remedy=PYTHON_REMEDY,
        )
    current = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    if parsed < PYTHON_MIN_TUPLE:
        return CheckResult(
            name=display_name,
            ok=False,
            current=current,
            path=str(target),
            minimum=minimum,
            rule=rule,
            reason=f"当前 Python {current} 低于最低要求 {PYTHON_MIN_VERSION}",
            remedy=PYTHON_REMEDY,
        )
    return CheckResult(
        name=display_name,
        ok=True,
        current=current,
        path=str(target),
        minimum=minimum,
        rule=rule,
    )


# ---------------------------------------------------------------------------
# Node（优先调用 scripts/check-node-version.mjs --json；缺失/脚本不可用时 fallback）
# ---------------------------------------------------------------------------


def parse_node_version(version: str | None) -> tuple[int, int, int] | None:
    """解析 "v16.20.2" / "20.11" → (major, minor, patch)；非法返回 None。"""
    raw = str(version or "").strip()
    match = re.match(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", raw)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0)


def is_supported_node_version(version: str | None) -> bool:
    """与 scripts/check-node-version.mjs 同策略：20.11+（20.x）或 ≥22；Node 21 拒绝。"""
    parsed = parse_node_version(version)
    if parsed is None:
        return False
    major, minor, _patch = parsed
    if major == 20:
        return minor >= NODE_MIN_MINOR
    return major >= 22


def _node_min_failure(
    *,
    current: str | None,
    path: str | None,
    reason: str,
    details: dict[str, Any] | None = None,
    minimum: str = NODE_MIN_VERSION,
    rule: str = NODE_RULE,
    remedy: str = NODE_REMEDY,
) -> CheckResult:
    return CheckResult(
        name="Node",
        ok=False,
        current=current,
        path=path,
        minimum=minimum,
        rule=rule,
        reason=reason,
        remedy=remedy,
        details=details or {},
    )


def _node_from_script_payload(target: str, payload: dict[str, Any]) -> CheckResult:
    current = str(payload.get("current") or "").strip() or None
    minimum = str(payload.get("minimum") or NODE_MIN_VERSION)
    rule = str(payload.get("rule") or NODE_RULE)
    reason = str(payload.get("reason") or "")
    remedy = str(payload.get("remedy") or NODE_REMEDY)
    script_ok = bool(payload.get("ok"))
    policy_ok = is_supported_node_version(current)
    ok = script_ok and policy_ok
    if not ok and not reason:
        if current is None:
            reason = "无法解析 Node 版本"
        elif not policy_ok:
            reason = f"当前 Node {current} 不在支持范围（{rule}）"
        else:
            reason = "Node 版本预检未通过"
    return CheckResult(
        name="Node",
        ok=ok,
        current=current,
        path=target,
        minimum=minimum,
        rule=rule,
        reason=reason,
        remedy=remedy,
        details={
            "nodePath": payload.get("nodePath"),
            "range": payload.get("range"),
            "script": str(NODE_CHECK_SCRIPT),
        },
    )


def _node_fallback_version_check(
    target: str, run_env: dict[str, str], *, cause: str = ""
) -> CheckResult:
    try:
        proc = subprocess.run(
            [target, "--version"], capture_output=True, text=True, timeout=15, env=run_env
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _node_min_failure(
            current=None,
            path=target,
            reason=f"无法执行 {target} --version（{exc}）",
            details={"fallback": True, "cause": cause},
        )
    version = (proc.stdout or proc.stderr or "").strip()
    parsed = parse_node_version(version)
    if proc.returncode != 0 or parsed is None:
        return _node_min_failure(
            current=version or None,
            path=target,
            reason=f"无法解析 Node 版本（输出：{version or '无'}）",
            details={"fallback": True, "cause": cause},
        )
    if not is_supported_node_version(version):
        return _node_min_failure(
            current=version,
            path=target,
            reason=(
                f"当前 Node {version} 不在支持范围：契约检查器/前端脚本依赖 import.meta.dirname（Node 20.11.0+），"
                "e2e-runner 使用 --test-concurrency（Node 20.10.0+）；Node 21 非 LTS 且 Vite 6 不支持"
            ),
            details={"fallback": True, "cause": cause},
        )
    return CheckResult(
        name="Node",
        ok=True,
        current=version,
        path=target,
        minimum=NODE_MIN_VERSION,
        rule=NODE_RULE,
        details={"fallback": True, "cause": cause},
    )


def check_node(
    *,
    path_env: str | None = None,
    node_path: str | None = None,
    env: dict[str, str] | None = None,
) -> CheckResult:
    """解析并校验 Node；复用 check-node-version.mjs，返回结构化结果。"""
    effective_path = _path_env(path_env)
    target = node_path or shutil.which("node", path=effective_path)
    if target is None:
        return _node_min_failure(
            current=None,
            path=None,
            reason=f"未找到 node 可执行文件（PATH 中无 node；PATH={effective_path or '（空）'}）",
            details={"path_env": effective_path},
        )
    target = str(Path(target))
    run_env = _run_env(env, path_env)
    script = NODE_CHECK_SCRIPT
    cause = ""
    if script.is_file():
        try:
            proc = subprocess.run(
                [target, str(script), "--json"],
                capture_output=True,
                text=True,
                timeout=20,
                env=run_env,
            )
            payload = json.loads((proc.stdout or "").strip())
            if isinstance(payload, dict) and "ok" in payload and "current" in payload:
                return _node_from_script_payload(target, payload)
            cause = f"预检脚本输出无法解析（stdout={proc.stdout[:200]!r}, stderr={proc.stderr[:200]!r}）"
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            cause = f"预检脚本执行/解析失败（{exc}）"
    else:
        cause = f"缺少版本预检脚本 {script}"
    return _node_fallback_version_check(target, run_env, cause=cause)


def require_node_toolchain(
    *,
    path_env: str | None = None,
    node_path: str | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Node 契约测试前调用：不满足时抛 RuntimeEnvironmentError（含完整环境说明）。"""
    check = check_node(path_env=path_env, node_path=node_path, env=env)
    if not check.ok:
        raise RuntimeEnvironmentError(format_check_failure(check), check=check)
    assert check.path is not None
    return check.path


# ---------------------------------------------------------------------------
# npm
# ---------------------------------------------------------------------------


def check_npm(
    *,
    path_env: str | None = None,
    npm_path: str | None = None,
    env: dict[str, str] | None = None,
) -> CheckResult:
    effective_path = _path_env(path_env)
    target = npm_path or shutil.which("npm", path=effective_path)
    if target is None:
        return CheckResult(
            name="npm",
            ok=False,
            current=None,
            path=None,
            minimum=NPM_MIN_VERSION,
            rule=NPM_RULE,
            reason=f"未找到 npm 可执行文件（PATH 中无 npm；PATH={effective_path or '（空）'}）",
            remedy=NPM_REMEDY,
            details={"path_env": effective_path},
        )
    target = str(Path(target))
    run_env = _run_env(env, path_env)
    try:
        proc = subprocess.run(
            [target, "--version"], capture_output=True, text=True, timeout=20, env=run_env
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(
            name="npm",
            ok=False,
            current=None,
            path=target,
            minimum=NPM_MIN_VERSION,
            rule=NPM_RULE,
            reason=f"无法执行 {target} --version（{exc}）",
            remedy=NPM_REMEDY,
        )
    text = (proc.stdout or "") + (proc.stderr or "")
    parsed = _first_version(text, r"(\d+)\.(\d+)\.(\d+)")
    if proc.returncode != 0 or parsed is None:
        return CheckResult(
            name="npm",
            ok=False,
            current=text.strip() or None,
            path=target,
            minimum=NPM_MIN_VERSION,
            rule=NPM_RULE,
            reason=f"无法解析 npm 版本（输出：{text.strip() or '无'}）",
            remedy=NPM_REMEDY,
        )
    current = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    if parsed < NPM_MIN_TUPLE:
        return CheckResult(
            name="npm",
            ok=False,
            current=current,
            path=target,
            minimum=NPM_MIN_VERSION,
            rule=NPM_RULE,
            reason=f"当前 npm {current} 低于最低要求 {NPM_MIN_VERSION}",
            remedy=NPM_REMEDY,
        )
    return CheckResult(
        name="npm",
        ok=True,
        current=current,
        path=target,
        minimum=NPM_MIN_VERSION,
        rule=NPM_RULE,
    )


# ---------------------------------------------------------------------------
# 汇总/格式化
# ---------------------------------------------------------------------------


def check_runtime_env(
    *,
    python_path: str | None = None,
    path_env: str | None = None,
    node_path: str | None = None,
    npm_path: str | None = None,
    env: dict[str, str] | None = None,
) -> RuntimeEnvReport:
    python = check_python(python_path=python_path)
    node = check_node(path_env=path_env, node_path=node_path, env=env)
    npm = check_npm(path_env=path_env, npm_path=npm_path, env=env)
    return RuntimeEnvReport(python=python, node=node, npm=npm)


def format_check_failure(check: CheckResult) -> str:
    current = check.current if check.current is not None else "未找到"
    if check.path:
        resolved = check.path
    else:
        path_env = check.details.get("path_env")
        suffix = f"；PATH={path_env if path_env else '（空）'}" if path_env is not None else ""
        resolved = f"未找到（PATH 中无 {check.name} 可执行文件{suffix}）"
    lines = [
        f"[运行环境错误] {check.name} 不满足要求",
        f"当前：{current}",
        f"解析路径：{resolved}",
        f"最低要求：{check.minimum}（{check.rule}）",
    ]
    if check.reason:
        lines.append(f"原因：{check.reason}")
    if check.remedy:
        lines.append(f"解决办法：{check.remedy}")
    return "\n".join(lines)


def format_runtime_report(report: RuntimeEnvReport) -> str:
    lines: list[str] = []
    for check in report.checks:
        if check.ok:
            lines.append(
                f"[通过] {check.name} {check.current}（解析路径：{check.path}；最低要求：{check.minimum}）"
            )
        else:
            lines.append(format_check_failure(check))
    return "\n".join(lines)


def format_runtime_error(report: RuntimeEnvReport) -> str:
    return "\n\n".join(format_check_failure(check) for check in report.failures)


__all__ = [
    "BACKEND_DIR",
    "E2E_RUNNER_DIR",
    "FRONTEND_DIR",
    "NODE_CHECK_SCRIPT",
    "NODE_MIN_MAJOR",
    "NODE_MIN_MINOR",
    "NODE_MIN_VERSION",
    "NODE_RANGE",
    "NODE_RULE",
    "NPM_MIN_VERSION",
    "PYTHON_MIN_VERSION",
    "REPO_ROOT",
    "CheckResult",
    "RuntimeEnvReport",
    "RuntimeEnvironmentError",
    "check_node",
    "check_npm",
    "check_python",
    "check_runtime_env",
    "format_check_failure",
    "format_runtime_error",
    "format_runtime_report",
    "is_supported_node_version",
    "parse_node_version",
    "require_node_toolchain",
    "resolve_backend_python",
]
