#!/usr/bin/env python3
"""统一运行环境检查：Python（backend/.venv）、Node、npm。

任意 cwd 可运行（脚本按自身位置解析仓库根）：
    backend/.venv/bin/python scripts/check-runtime-env.py

Node 版本策略复用 scripts/check-node-version.mjs（--json）；当前/最低版本、解析路径、原因与
解决办法会在失败时逐项打印。退出码：0 通过；1 有检查项不满足；2 用法错误。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.runtime_env import check_runtime_env, format_runtime_report  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查 Python(backend/.venv)、Node(20.11+/22)、npm(>=10) 运行环境；任意 cwd 可用"
    )
    parser.parse_args(argv)
    report = check_runtime_env()
    print(format_runtime_report(report), flush=True)
    if report.ok:
        print("\n运行环境检查通过。", flush=True)
        return 0
    print("\n运行环境检查失败：请按上方「解决办法」调整后重试（不要混用不同 Node/npm 或低于 3.11 的 Python）。", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
