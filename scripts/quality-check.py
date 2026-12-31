#!/usr/bin/env python3
"""统一本地质量检查入口（任意 cwd 可运行；脚本按自身位置解析仓库根）。

默认流程：
  1) 运行环境检查（Python backend/.venv、Node 20.11+/22、npm >=10）——失败即停止，避免级联失败；
  2) 后端全量 pytest（backend/.venv/bin/python -m pytest tests -q）；
  3) 前端构建（npm run build，含 Node 预检、项目/执行/评测契约检查、vue-tsc、vite build）。
     隔离构建：设置 `ATP_BUILD_OUT_DIR=<临时目录>` 时 Vite 输出到该目录，不覆盖正式 `frontend/dist`
     （夜间/未验收批次必须使用；最终部署批次不设置该变量以写正式 dist）。

可选：
  --env-only          仅运行环境检查
  --p0-only           可信度专项，不执行正式库写入、外部业务回归或付费模型调用
  --contracts-only    环境检查 + 契约专项：A1/A2 既有契约（项目/执行/A1 任务）+ A2 公共核心与 Golden
                      + A2-3A 评测核心契约测试（保持原有 3 文件不缩水）
  --with-e2e          追加 e2e-runner 测试（Playwright，按需使用）
  --with-eval-browser 追加 A2-3A 评测核心浏览器交互回归（临时 DB/临时端口/临时目录；约 1–2 分钟）

说明：
- 纯 Python 单元测试不依赖 Node，可直接运行（例如 `backend/.venv/bin/python -m pytest tests/test_project.py -q`
  或 `-m "not node_contract"`）；本入口作为整仓质量门禁会先校验 Node。
- Node 环境不满足时后端契约测试的 `conftest.py` 会把 Node 测试收敛为 1 项明确环境错误并列出未执行数量，
  不会用 skip/xfail 掩盖；本入口则在测试/构建前直接失败。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.runtime_env import (  # noqa: E402
    E2E_RUNNER_DIR,
    format_runtime_report,
    resolve_backend_python,
    check_runtime_env,
)

# 历史 3 文件（A1 任务 / A2 项目 / A2 执行）保持原范围，供既有入口与测试引用。
CONTRACT_FILES = [
    "tests/test_jobs_contract.py",
    "tests/test_project_contract.py",
    "tests/test_execution_contract.py",
]
# A2 公共核心/Golden（方案85）与 评测及 Web E2E 契约测试；`--contracts-only` 全部纳入且不缩减旧范围。
CONTRACT_CORE_FILES = [
    "tests/test_contract_core.py",
    "tests/test_contract_core_golden.py",
]
EVALUATION_CONTRACT_FILES = [
    "tests/test_evaluation_contract.py",
    "tests/test_evaluation_3b_contract.py",
]
CONTRACT_SUITE_FILES = CONTRACT_FILES + CONTRACT_CORE_FILES + EVALUATION_CONTRACT_FILES + [
    "tests/test_web_e2e_contract.py",
]


P0_FILES = [
    f"tests/test_{name}.py" for name in (
        "plan102_semantics", "plan102_semantic_gold", "plan102_integration_review", "execution_diagnostics", "execution_contract",
        "p0_evidence", "p0_candidate", "p0_candidate_execution", "p0_faults", "p0_runner", "reports",
        "reanalysis_regression", "functional_cases", "requirement_testpoints", "b2_review_restore",
        "api_env_project_ownership", "api_sequence", "phase3_execution_contract", "execution_cancel_race",
        "execution_governance_c1", "e2e_worker_lifecycle", "e2e_run_api", "e2e_flow", "upstream_quality", "independent_audit_runner", "security",
        "job_start_recovery", "job_governance", "evaluation_truth", "evaluation_recheck",
        "prompt_trace", "llm_max_tokens", "analyze_skip_cache", "evaluation_low_cost",
    )
]


def _run_step(name: str, cmd: list[str], cwd: Path) -> int:
    print(f"\n== {name} ==", flush=True)
    print("$ " + " ".join(cmd), flush=True)
    env = os.environ.copy()
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    if proc.returncode != 0:
        print(f"{name} 失败（exit {proc.returncode}）。", flush=True)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="统一本地质量检查：运行环境前置 → 后端全量 pytest → 前端 build（可选契约专项/e2e/评测浏览器回归）"
    )
    parser.add_argument("--env-only", action="store_true", help="只检查运行环境")
    parser.add_argument(
        "--contracts-only",
        action="store_true",
        help="环境检查 + 契约专项（A1/A2 既有 + A2 公共核心/Golden + 评测及 Web E2E 契约；不跑全量/构建；不可与 --with-e2e/--with-eval-browser 同用）",
    )
    parser.add_argument("--with-e2e", action="store_true", help="后端全量与前端 build 后追加 e2e-runner 测试")
    parser.add_argument(
        "--with-eval-browser",
        action="store_true",
        help="后端全量与前端 build 后追加 A2-3A 评测核心浏览器回归（隔离临时环境）",
    )
    parser.add_argument("--p0-only", action="store_true", help="离线可信度回归，包括本机票务故障注入")
    args = parser.parse_args(argv)
    if args.p0_only and (args.env_only or args.contracts_only or args.with_e2e or args.with_eval_browser):
        parser.error("--p0-only 需单独运行")
    if args.env_only and args.contracts_only:
        parser.error("--env-only 与 --contracts-only 不能同时使用")
    if args.contracts_only and (args.with_e2e or args.with_eval_browser):
        parser.error("--contracts-only 不能与 --with-e2e / --with-eval-browser 同时使用")

    print("== 运行环境检查（Python/Node/npm）==", flush=True)
    report = check_runtime_env()
    print(format_runtime_report(report), flush=True)
    if not report.ok:
        print("\n运行环境不满足：后续测试/构建未执行（先按上方「解决办法」修复环境）。", flush=True)
        return 1
    if args.env_only:
        print("\n运行环境检查通过（--env-only）。", flush=True)
        return 0

    backend_python = resolve_backend_python() or sys.executable
    npm = report.npm.path
    assert npm, "运行环境通过但未解析到 npm"
    steps: list[tuple[str, list[str], Path]] = []
    if args.p0_only:
        steps.append(("P0 可信度专项", [backend_python, "-m", "pytest", *P0_FILES, "-q"], BACKEND))
        steps.append(("覆盖报告与退款对账", [npm, "run", "check:reports"], FRONTEND))
        steps.append(("本机隔离浏览器证据", [npm, "run", "check:evidence"], E2E_RUNNER_DIR))
    elif args.contracts_only:
        steps.append(
            (
                "契约专项（A1/A2 既有 + A2 公共核心/Golden + 评测及 Web E2E 契约）",
                [backend_python, "-m", "pytest", *CONTRACT_SUITE_FILES, "-q"],
                BACKEND,
            )
        )
    else:
        steps.append(("后端全量 pytest", [backend_python, "-m", "pytest", "tests", "-q"], BACKEND))
        steps.append(("前端 build", [npm, "run", "build"], FRONTEND))
        if args.with_e2e:
            steps.append(("e2e-runner 测试", [npm, "test"], E2E_RUNNER_DIR))
            steps.append(("覆盖报告浏览器检查", [npm, "run", "check:coverage"], E2E_RUNNER_DIR))
            steps.append(("临时订单与报告交叉核对", [backend_python, "scripts/verify-web-evidence.py"], ROOT))
        if args.with_eval_browser:
            steps.append(
                (
                    "A2-3A 评测核心浏览器回归（隔离临时环境）",
                    [backend_python, "scripts/verify-evaluation-browser-regression.py"],
                    ROOT,
                )
            )

    for name, cmd, cwd in steps:
        code = _run_step(name, cmd, cwd)
        if code != 0:
            return code
    print("\nP0 专项通过，仅代表离线回归范围。" if args.p0_only else "\n全部质量检查通过。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
