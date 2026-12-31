#!/usr/bin/env python3
"""导出 A2/A2-3A 跨端契约基线工件（项目 / 接口执行 / 评测核心；历史文件名保留，避免移动既有脚本）。

用法（仓库根目录）：
    backend/.venv/bin/python scripts/export-project-contract.py                       # 默认 project
    backend/.venv/bin/python scripts/export-project-contract.py --group execution     # A2 第二组执行接口
    backend/.venv/bin/python scripts/export-project-contract.py --group evaluation    # A2-3A 评测核心接口
    backend/.venv/bin/python scripts/export-project-contract.py --group e2e           # A2-4A/4B Web
    backend/.venv/bin/python scripts/export-project-contract.py --output /tmp/x.json

产物：
- project    → frontend/scripts/contracts/projects.openapi.json（A2 第一组；默认，原行为不变）
- execution  → frontend/scripts/contracts/executions.openapi.json（A2 第二组；原行为不变）
- evaluation → frontend/scripts/contracts/evaluations.openapi.json（A2-3A 核心与 A2-3B 辅助接口）
包含对应路径与响应 schemas；为基线依赖清单，后端后续兼容新增字段无需立即重生成
（构建门禁允许工件外字段；pytest 以 live OpenAPI 校验基线字段未被删改）。

注意：只有在「有意升级前端基线依赖」时才重生成并同步前端类型/测试；若仅因后端兼容新增统计
字段而重生成，新字段会立即变成基线必需字段，导致前端未声明时构建门禁失败。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.main import app  # noqa: E402

DEFAULT_OUTPUTS = {
    "e2e": ROOT / "frontend" / "scripts" / "contracts" / "e2e.openapi.json",
    "project": ROOT / "frontend" / "scripts" / "contracts" / "projects.openapi.json",
    "execution": ROOT / "frontend" / "scripts" / "contracts" / "executions.openapi.json",
    "evaluation": ROOT / "frontend" / "scripts" / "contracts" / "evaluations.openapi.json",
}

# 各契约组仅保留所需操作；方法/响应按当前路由契约选取（共用同一 OpenAPI 提取逻辑）。
GROUP_OPERATIONS = {
    "e2e": {
        "/api/e2e/environments": ("get", "post"),
        "/api/e2e/environments/choices": ("get",),
        "/api/e2e/environments/{env_id}": ("get", "put", "delete"),
        "/api/e2e/environments/{env_id}/test-connection": ("post",),
        "/api/e2e/scenarios": ("get", "post"),
        "/api/e2e/requirements/choices": ("get",),
        "/api/e2e/scenarios/choices": ("get",),
        "/api/e2e/scenarios/{scenario_id}": ("get", "put", "delete"),
        "/api/e2e/scenarios/{scenario_id}/approve": ("post",),
        "/api/e2e/scenarios/{scenario_id}/reject": ("post",),
        "/api/e2e/scenarios/bulk-review": ("post",),
        "/api/e2e/scenarios/{scenario_id}/clone": ("post",),
        "/api/e2e/scenarios/{scenario_id}/history": ("get",),
        "/api/e2e/ai/generate-draft": ("post",),
        "/api/e2e/ai/generate-chain-draft": ("post",),
        "/api/e2e/ai/import-draft": ("post",),
        "/api/e2e/ai/testcase-draft": ("post",),
        "/api/e2e/ai/testcase-drafts/import": ("post",),
        "/api/e2e/scenarios/{scenario_id}/preflight": ("get",),
        "/api/e2e/scenarios/{scenario_id}/probe": ("post",),
        "/api/e2e/scenarios/{scenario_id}/locator-checks": ("get",),
        "/api/e2e/scenarios/validate": ("post",),
        "/api/e2e/suites": ("get", "post"),
        "/api/e2e/suites/choices": ("get",),
        "/api/e2e/suites/{suite_id}/trend": ("get",),
        "/api/e2e/suites/{suite_id}": ("get", "put", "delete"),
        "/api/e2e/runs": ("post", "get"),
        "/api/e2e/runs/preflight": ("get",),
        "/api/e2e/runs/stats": ("get",),
        "/api/e2e/runs/{run_id}": ("get",),
        "/api/e2e/runs/{run_id}/status": ("get",),
        "/api/e2e/runs/{run_id}/steps": ("get",),
        "/api/e2e/runs/{run_id}/artifacts": ("get",),
        "/api/e2e/runs/{run_id}/artifacts/{artifact_id}/download": ("get",),
        "/api/e2e/runs/{run_id}/cancel": ("post",),
        "/api/e2e/runs/{run_id}/retry-preflight": ("get",),
        "/api/e2e/runs/{run_id}/retry": ("post",),
        "/api/e2e/runs/{run_id}/analyze-failure": ("post",),
        "/api/e2e/source/config": ("get", "put"),
        "/api/e2e/source/scan": ("post",),
        "/api/e2e/source/candidates": ("get",),
        "/api/e2e/source/candidates/import": ("post",),
        "/api/e2e/ownership/preview": ("get",),
        "/api/e2e/ownership/assign": ("post",),
    },
    "project": {
        "/api/projects": ("get",),
        "/api/projects/{project_id}": ("get", "delete"),
    },
    "execution": {
        "/api/executions": ("get", "post"),
        "/api/executions/preview": ("post",),
        "/api/executions/{execution_id}": ("get",),
        "/api/executions/{execution_id}/cancel": ("post",),
    },
    # A2-3A 评测中心核心 10 操作（9 paths）+ N2 A2-3B 辅助 11 操作（9 paths）= 21 ops/18 paths。
    "evaluation": {
        "/api/evaluations/candidates": ("get",),
        "/api/evaluations/overview": ("get",),
        "/api/evaluations/runs": ("get", "post"),
        "/api/evaluations/runs/{run_id}": ("get",),
        "/api/evaluations/runs/{run_id}/execute": ("post",),
        "/api/evaluations/runs/{run_id}/report": ("get",),
        "/api/evaluations/runs/{run_id}/samples": ("get",),
        "/api/evaluations/runs/{run_id}/samples/{result_id}": ("get",),
        "/api/evaluations/runs/{run_id}/samples/{result_id}/review": ("patch",),
        "/api/evaluations/runs/{run_id}/recheck": ("post",),
        "/api/evaluations/datasets": ("get", "post"),
        "/api/evaluations/datasets/{dataset_id}": ("get",),
        "/api/evaluations/batches": ("get",),
        "/api/evaluations/sampling-plan": ("get",),
        "/api/evaluations/sampling": ("post",),
        "/api/evaluations/judge-calibration": ("get",),
        "/api/evaluations/regressions": ("get", "post"),
        "/api/evaluations/regressions/{constraint_id}": ("patch",),
        "/api/evaluations/regressions/check": ("post",),
    },
}
# 兼容历史导入名（默认项目组）。
SELECTED_OPERATIONS = GROUP_OPERATIONS["project"]


def _collect_refs(node, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            _collect_refs(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_refs(value, found)


def build_contract(spec: dict, selected_operations: dict | None = None) -> dict:
    operations = selected_operations or SELECTED_OPERATIONS
    paths: dict = {}
    refs: set[str] = set()
    for path, methods in operations.items():
        raw_path = spec["paths"][path]
        # 只保留选中的方法与实际响应（保留 200/400/404/422，用于错误契约核对）。
        selected = {}
        for method in methods:
            operation = dict(raw_path[method])
            # 本工件只固化「响应契约」（与 checker 校验范围一致）；请求体模型（RunIn 等）不属于
            # 本批响应基线，避免工件随请求模型演进产生误导性漂移。
            operation.pop("requestBody", None)
            selected[method] = operation
            _collect_refs(operation, refs)
        paths[path] = selected

    all_schemas = spec.get("components", {}).get("schemas", {})
    collected: dict = {}
    pending = set(refs)
    while pending:
        name = pending.pop()
        if name in collected:
            continue
        schema = all_schemas.get(name)
        if schema is None:
            raise SystemExit(f"无法解析 schema ref: {name}")
        collected[name] = schema
        sub_refs: set[str] = set()
        _collect_refs(schema, sub_refs)
        pending |= sub_refs - set(collected)

    if operations is GROUP_OPERATIONS["e2e"]:
        label, version = "Web E2E", "a2-4a+4b"
    elif operations is GROUP_OPERATIONS["project"]:
        label, version = "Project", "a2-group1"
    elif operations is GROUP_OPERATIONS["execution"]:
        label, version = "Execution", "a2-group2"
    else:
        label, version = "Evaluation", "a2-3a+3b"
    return {
        "openapi": spec.get("openapi", "3.1.0"),
        "info": {
            "title": f"AutoTest Platform · {label} API Contract Baseline",
            "version": version,
        },
        "paths": paths,
        "components": {"schemas": {name: collected[name] for name in sorted(collected)}},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 A2/A2-3A/A2-3B 跨端契约基线工件（项目/执行/评测核心+辅助接口）")
    parser.add_argument("--group", choices=sorted(GROUP_OPERATIONS), default="project", help="契约组（默认 project）")
    parser.add_argument("--output", default=None, help="输出路径（默认按组写入 frontend/scripts/contracts/）")
    args = parser.parse_args()
    contract = build_contract(app.openapi(), GROUP_OPERATIONS[args.group])
    output = Path(args.output) if args.output else DEFAULT_OUTPUTS[args.group]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"契约基线已写入：{output}（group={args.group}，paths={len(contract['paths'])}，schemas={len(contract['components']['schemas'])}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
