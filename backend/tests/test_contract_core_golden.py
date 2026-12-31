"""A2 项目/执行契约检查器 Golden 行为对照（重构前基线 → 公共核心提取后）。

设计：
- 先对重构前（A1/A2 冻结、方案85 尚未改检查器）的两个检查器运行本文件所有输入用例，
  把 `退出码 + 规范化 stdout/stderr` 保存为 `contract_core_golden.json`（行为基线）。
- 之后每次运行：当前检查器结果必须与 Golden 完全一致；错误诊断仍定位到模块+字段。
- 设置 `CONTRACT_LEGACY_ROOT=<重构前代码快照>` 时，同时运行重构前检查器，要求
  「重构前 == 当前 == Golden」三方一致（可重复的重构前后对照）。
- 仅 `CONTRACT_GOLDEN_UPDATE=1` 允许写 Golden（仅在重构前生成基线时使用；正常测试/CI 禁用）。

约束：本文件只构造输入（临时目录）并调用 Node 检查器，不修改检查器/工件/业务源码，
不写正式 storage/DB。所有用例标记 `node_contract`（Node 20.11+/22 环境门禁生效）。
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
PROJECT_CHECKER = FRONTEND_DIR / "scripts" / "check-project-contract.mjs"
EXECUTION_CHECKER = FRONTEND_DIR / "scripts" / "check-execution-contract.mjs"
PROJECT_CONTRACT = FRONTEND_DIR / "scripts" / "contracts" / "projects.openapi.json"
EXECUTION_CONTRACT = FRONTEND_DIR / "scripts" / "contracts" / "executions.openapi.json"
PROJECT_SOURCE = FRONTEND_DIR / "src" / "api" / "projects.ts"
EXECUTION_SOURCE = FRONTEND_DIR / "src" / "api" / "executions.ts"
GOLDEN_PATH = Path(__file__).with_name("contract_core_golden.json")

UPDATE = os.environ.get("CONTRACT_GOLDEN_UPDATE") == "1"
LEGACY_ROOT = Path(os.environ["CONTRACT_LEGACY_ROOT"]).resolve() if os.environ.get("CONTRACT_LEGACY_ROOT") else None

REQUIRED_CATEGORIES = {
    "baseline-pass",
    "required-field-removed",
    "type-drift",
    "nullability-drift",
    "requiredness-drift",
    "enum-literal-drift",
    "union-branch",
    "nested-object-drift",
    "array-member-type",
    "ref-error",
    "api-return",
    "backend-additive",
    "dynamic-fields",
    "index-signature",
    "error-location",
}

BASE_PROJECT_CONTRACT = json.loads(PROJECT_CONTRACT.read_text(encoding="utf-8"))
BASE_EXECUTION_CONTRACT = json.loads(EXECUTION_CONTRACT.read_text(encoding="utf-8"))
BASE_PROJECT_SOURCE = PROJECT_SOURCE.read_text(encoding="utf-8")
BASE_EXECUTION_SOURCE = EXECUTION_SOURCE.read_text(encoding="utf-8")

SourceEdit = Callable[[str], str]
JsonEdit = Callable[[dict], None]


@dataclass(frozen=True)
class Case:
    id: str
    checker: str  # project | execution
    description: str
    categories: tuple[str, ...]
    expect_exit: int
    source_edit: SourceEdit | None = None
    contract_edit: JsonEdit | None = None
    live_edit: JsonEdit | None = None
    diagnostics: tuple[str, ...] = ()
    locate: str | None = None


def _replace_once(text: str, old: str, new: str) -> str:
    count = text.count(old)
    assert count == 1, f"Golden 变更锚点应唯一，实际 {count} 次：{old[:80]!r}"
    return text.replace(old, new, 1)


def _source_replace(old: str, new: str) -> SourceEdit:
    return lambda text: _replace_once(text, old, new)


def _source_insert_after(anchor: str, insertion: str) -> SourceEdit:
    return lambda text: _replace_once(text, anchor, anchor + insertion)


def _union_branches(contract: dict, path: str, method: str, code: str = "200") -> list:
    schema = contract["paths"][path][method]["responses"][code]["content"]["application/json"]["schema"]
    branches = schema["anyOf"]
    assert isinstance(branches, list) and branches
    return branches


def _project_union_remove(contract: dict) -> None:
    branches = _union_branches(contract, "/api/projects/{project_id}", "delete")
    assert any(b.get("$ref", "").endswith("/ProjectArchiveConfirmed") for b in branches)
    branches[:] = [b for b in branches if not b.get("$ref", "").endswith("/ProjectArchiveConfirmed")]
    assert len(branches) == 1


def _project_union_add_unexpected(contract: dict) -> None:
    _union_branches(contract, "/api/projects/{project_id}", "delete").append(
        {"$ref": "#/components/schemas/ProjectError"}
    )


def _execution_union_remove(contract: dict) -> None:
    branches = _union_branches(contract, "/api/executions", "post")
    assert any(b.get("$ref", "").endswith("/ExecutionBackgroundResponse") for b in branches)
    branches[:] = [b for b in branches if not b.get("$ref", "").endswith("/ExecutionBackgroundResponse")]
    assert len(branches) == 1


def _execution_union_add_unexpected(contract: dict) -> None:
    _union_branches(contract, "/api/executions", "post").append(
        {"$ref": "#/components/schemas/ExecutionPolicyError"}
    )


def _project_ref_error(contract: dict) -> None:
    contract["components"]["schemas"]["ProjectBrief"] = {"$ref": "#/components/schemas/MissingBrief"}


def _execution_ref_error(contract: dict) -> None:
    contract["components"]["schemas"]["ExecutionSummary"] = {"$ref": "#/components/schemas/MissingExecution"}


def _project_live_additive(live: dict) -> None:
    # 动态统计/兼容新增：ProjectBrief additionalProperties=true，live 可多字段（如未来统计 provider）。
    live["components"]["schemas"]["ProjectBrief"]["properties"]["future_dynamic_stat"] = {"type": "integer"}


def _project_live_nested_drift(live: dict) -> None:
    # 嵌套对象 ProjectArchiveAffected（被 ProjectArchivePreview.affected 引用）字段类型漂移。
    live["components"]["schemas"]["ProjectArchiveAffected"]["properties"]["testcases"]["type"] = "string"


def _execution_live_additive(live: dict) -> None:
    live["components"]["schemas"]["ExecutionResult"]["properties"]["future_trace"] = {"type": "string"}


def _execution_live_nested_drift(live: dict) -> None:
    # 嵌套对象 ExecutionPreviewCase（被 ExecutionPreview.cases[] 引用）字段类型漂移。
    live["components"]["schemas"]["ExecutionPreviewCase"]["properties"]["level"]["type"] = "integer"


def _execution_live_dynamic_map_closed(live: dict) -> None:
    # 动态脱敏对象 request_snapshot 从开放 map 变成闭合对象 → 应检测到动态字段会被过滤。
    live["components"]["schemas"]["ExecutionResult"]["properties"]["request_snapshot"]["additionalProperties"] = False


PROJECT_CASES: tuple[Case, ...] = (
    Case(
        id="project-baseline-pass",
        checker="project",
        description="原始正确契约通过（基线工件 ↔ projects.ts）",
        categories=("baseline-pass",),
        expect_exit=0,
        diagnostics=("项目契约检查通过", "ProjectBrief ↔ Project", "已比对基线必需依赖字段：", "未提供 --openapi"),
    ),
    Case(
        id="project-live-additive-dynamic-pass",
        checker="project",
        description="后端兼容新增动态统计字段通过（live 额外字段允许）",
        categories=("backend-additive", "dynamic-fields"),
        expect_exit=0,
        live_edit=_project_live_additive,
        diagnostics=("live OpenAPI 基线字段/响应引用核对通过", "项目契约检查通过"),
    ),
    Case(
        id="project-required-field-removed-fail",
        checker="project",
        description="前端删除必填依赖字段失败",
        categories=("required-field-removed", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  name: string;\n", ""),
        diagnostics=("ProjectBrief.name：前端未声明基线依赖字段",),
        locate="ProjectBrief.name",
    ),
    Case(
        id="project-type-changed-fail",
        checker="project",
        description="字段类型改变失败",
        categories=("type-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  description: string;\n", "  description: number;\n"),
        diagnostics=("ProjectBrief.description：类型不一致（基线 string，前端 number）",),
        locate="ProjectBrief.description",
    ),
    Case(
        id="project-nullability-changed-fail",
        checker="project",
        description="字段可空性改变失败",
        categories=("nullability-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  description: string;\n", "  description: string | null;\n"),
        diagnostics=("ProjectBrief.description：可空性不一致（基线非空，但前端允许 null）",),
        locate="ProjectBrief.description",
    ),
    Case(
        id="project-requiredness-changed-fail",
        checker="project",
        description="字段必填性改变失败",
        categories=("requiredness-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  is_builtin: boolean;\n", "  is_builtin?: boolean;\n"),
        diagnostics=("ProjectBrief.is_builtin：必填性不一致（基线 required，但前端为可选/允许 undefined）",),
        locate="ProjectBrief.is_builtin",
    ),
    Case(
        id="project-literal-changed-fail",
        checker="project",
        description="字面量（const）改变失败",
        categories=("enum-literal-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  deleted: false;\n", "  deleted: true;\n"),
        diagnostics=("ProjectArchivePreview.deleted：字面量不一致（基线 false，前端 true）",),
        locate="ProjectArchivePreview.deleted",
    ),
    Case(
        id="project-union-branch-removed-fail",
        checker="project",
        description="归档响应联合分支删除失败",
        categories=("union-branch", "error-location"),
        expect_exit=1,
        contract_edit=_project_union_remove,
        diagnostics=("缺少联合分支 ProjectArchiveConfirmed", "ProjectArchiveResponse"),
        locate="ProjectArchiveConfirmed",
    ),
    Case(
        id="project-union-branch-unexpected-fail",
        checker="project",
        description="归档响应联合非法增加分支失败",
        categories=("union-branch", "error-location"),
        expect_exit=1,
        contract_edit=_project_union_add_unexpected,
        diagnostics=("出现未契约化联合分支 ProjectError",),
        locate="ProjectError",
    ),
    Case(
        id="project-nested-object-drift-fail",
        checker="project",
        description="嵌套对象（ProjectArchiveAffected）字段漂移失败",
        categories=("nested-object-drift", "error-location"),
        expect_exit=1,
        live_edit=_project_live_nested_drift,
        diagnostics=("ProjectArchiveAffected.testcases：后端类型漂移（基线 number，live string）",),
        locate="ProjectArchiveAffected.testcases",
    ),
    Case(
        id="project-array-member-type-fail",
        checker="project",
        description="数组成员类型错误失败（ProjectPage.items）",
        categories=("array-member-type", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  items: Project[];\n", "  items: ProjectArchiveAffected[];\n"),
        diagnostics=(
            "ProjectPage.items：数组元素类型不一致（基线 ProjectBrief[]（前端应为 Project[]），前端 ProjectArchiveAffected[]）",
        ),
        locate="ProjectPage.items",
    ),
    Case(
        id="project-ref-error-fail",
        checker="project",
        description="$ref 引用无法解析失败",
        categories=("ref-error", "error-location"),
        expect_exit=1,
        contract_edit=_project_ref_error,
        diagnostics=("无法解析 $ref：#/components/schemas/MissingBrief",),
        locate="MissingBrief",
    ),
    Case(
        id="project-api-return-changed-fail",
        checker="project",
        description="前端 API 返回类型变化失败（listProjects）",
        categories=("api-return", "error-location"),
        expect_exit=1,
        source_edit=_source_replace(
            "): Promise<ProjectPage> {",
            "): Promise<Project> {",
        ),
        diagnostics=("listProjects 返回类型应为 Promise<ProjectPage>，实际 Promise<Project>",),
        locate="listProjects",
    ),
    Case(
        id="project-union-alias-changed-fail",
        checker="project",
        description="前端归档联合别名成员变化失败",
        categories=("union-branch", "api-return", "error-location"),
        expect_exit=1,
        source_edit=_source_replace(
            "export type ProjectArchiveResponse = ProjectArchivePreview | ProjectArchiveConfirmed;",
            "export type ProjectArchiveResponse = ProjectArchivePreview;",
        ),
        diagnostics=(
            "ProjectArchiveResponse：联合成员应恰好为基线归档分支 ProjectArchivePreview | ProjectArchiveConfirmed",
        ),
        locate="ProjectArchiveResponse",
    ),
    Case(
        id="project-index-signature-fail",
        checker="project",
        description="宽泛索引签名仍然失败",
        categories=("index-signature", "error-location"),
        expect_exit=1,
        source_edit=_source_insert_after("export interface Project {\n", "  [key: string]: unknown;\n"),
        diagnostics=("前端 Project 含索引签名（不允许用宽泛索引绕过依赖字段校验）",),
        locate="Project",
    ),
    Case(
        id="project-frontend-extra-field-fail",
        checker="project",
        description="前端声明基线外字段仍然失败",
        categories=("error-location",),
        expect_exit=1,
        source_edit=_source_replace(
            "  e2e_runs: number;\n}\n",
            "  e2e_runs: number;\n  future_ui_hint?: string;\n}\n",
        ),
        diagnostics=("ProjectBrief.future_ui_hint：前端声明了基线契约外字段",),
        locate="ProjectBrief.future_ui_hint",
    ),
)

EXECUTION_CASES: tuple[Case, ...] = (
    Case(
        id="execution-baseline-pass",
        checker="execution",
        description="原始正确契约通过（基线工件 ↔ executions.ts）",
        categories=("baseline-pass",),
        expect_exit=0,
        diagnostics=("执行契约检查通过", "ExecutionSummary ↔ ExecutionSummary", "未提供 --openapi"),
    ),
    Case(
        id="execution-live-additive-dynamic-pass",
        checker="execution",
        description="后端兼容新增字段通过，动态 snapshot 开放映射保持",
        categories=("backend-additive", "dynamic-fields"),
        expect_exit=0,
        live_edit=_execution_live_additive,
        diagnostics=("live OpenAPI 基线字段/响应引用核对通过", "执行契约检查通过"),
    ),
    Case(
        id="execution-required-field-removed-fail",
        checker="execution",
        description="前端删除必填依赖字段失败",
        categories=("required-field-removed", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  project_status: string;\n", ""),
        diagnostics=("ExecutionSummary.project_status：前端未声明基线依赖字段",),
        locate="ExecutionSummary.project_status",
    ),
    Case(
        id="execution-type-changed-fail",
        checker="execution",
        description="字段类型改变失败",
        categories=("type-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  project_status: string;\n", "  project_status: number;\n"),
        diagnostics=("ExecutionSummary.project_status：类型不一致（基线 string，前端 number）",),
        locate="ExecutionSummary.project_status",
    ),
    Case(
        id="execution-nullability-changed-fail",
        checker="execution",
        description="字段可空性改变失败",
        categories=("nullability-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  environment_id: number | null;\n", "  environment_id: number;\n"),
        diagnostics=("ExecutionSummary.environment_id：可空性不一致（基线允许 null，前端未声明 null）",),
        locate="ExecutionSummary.environment_id",
    ),
    Case(
        id="execution-requiredness-changed-fail",
        checker="execution",
        description="字段必填性改变失败",
        categories=("requiredness-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  project_status: string;\n", "  project_status?: string;\n"),
        diagnostics=("ExecutionSummary.project_status：必填性不一致（基线 required，但前端为可选/允许 undefined）",),
        locate="ExecutionSummary.project_status",
    ),
    Case(
        id="execution-enum-changed-fail",
        checker="execution",
        description="枚举联合改变失败（selection_mode）",
        categories=("enum-literal-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace(
            '  selection_mode: "explicit" | "filtered";\n', '  selection_mode: "explicit";\n'
        ),
        diagnostics=(
            'ExecutionPreview.selection_mode：枚举/字面量联合不一致（基线 ["explicit","filtered"]，前端 "explicit"）',
        ),
        locate="ExecutionPreview.selection_mode",
    ),
    Case(
        id="execution-literal-changed-fail",
        checker="execution",
        description="字面量改变失败（cancelled）",
        categories=("enum-literal-drift", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  cancelled: true;\n", "  cancelled: false;\n"),
        diagnostics=("ExecutionCancelResponse.cancelled：字面量不一致（基线 true，前端 false）",),
        locate="ExecutionCancelResponse.cancelled",
    ),
    Case(
        id="execution-union-branch-removed-fail",
        checker="execution",
        description="创建响应联合分支删除失败",
        categories=("union-branch", "error-location"),
        expect_exit=1,
        contract_edit=_execution_union_remove,
        diagnostics=(
            "缺少联合分支 ExecutionBackgroundResponse",
            "联合分支应恰好为 ExecutionSyncResponse | ExecutionBackgroundResponse",
        ),
        locate="ExecutionBackgroundResponse",
    ),
    Case(
        id="execution-union-branch-unexpected-fail",
        checker="execution",
        description="创建响应联合非法增加分支失败",
        categories=("union-branch", "error-location"),
        expect_exit=1,
        contract_edit=_execution_union_add_unexpected,
        diagnostics=("出现未契约化联合分支 ExecutionPolicyError",),
        locate="ExecutionPolicyError",
    ),
    Case(
        id="execution-nested-object-drift-fail",
        checker="execution",
        description="嵌套对象（ExecutionPreviewCase）字段漂移失败",
        categories=("nested-object-drift", "error-location"),
        expect_exit=1,
        live_edit=_execution_live_nested_drift,
        diagnostics=("ExecutionPreviewCase.level：后端类型漂移（基线 string，live number）",),
        locate="ExecutionPreviewCase.level",
    ),
    Case(
        id="execution-array-member-type-fail",
        checker="execution",
        description="数组成员类型错误失败（ExecutionPage.items）",
        categories=("array-member-type", "error-location"),
        expect_exit=1,
        source_edit=_source_replace("  items: ExecutionSummary[];\n", "  items: ExecutionBrief[];\n"),
        diagnostics=(
            "ExecutionPage.items：数组元素类型不一致（基线 ExecutionSummary[]（前端应为 ExecutionSummary[]），前端 ExecutionBrief[]）",
        ),
        locate="ExecutionPage.items",
    ),
    Case(
        id="execution-ref-error-fail",
        checker="execution",
        description="$ref 引用无法解析失败",
        categories=("ref-error", "error-location"),
        expect_exit=1,
        contract_edit=_execution_ref_error,
        diagnostics=("无法解析 $ref：#/components/schemas/MissingExecution",),
        locate="MissingExecution",
    ),
    Case(
        id="execution-api-return-changed-fail",
        checker="execution",
        description="前端 API 精确返回类型变化失败（getExecution）",
        categories=("api-return", "error-location"),
        expect_exit=1,
        source_edit=_source_replace(
            "): Promise<ExecutionDetail> {\n  return http.get(`/executions/${id}`",
            "): Promise<ExecutionSummary> {\n  return http.get(`/executions/${id}`",
        ),
        diagnostics=("getExecution 返回类型应为 Promise<ExecutionDetail>，实际 Promise<ExecutionSummary>",),
        locate="getExecution",
    ),
    Case(
        id="execution-union-alias-changed-fail",
        checker="execution",
        description="前端创建联合别名成员变化失败",
        categories=("union-branch", "api-return", "error-location"),
        expect_exit=1,
        source_edit=_source_replace(
            "export type ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse;",
            "export type ExecutionCreateResponse = ExecutionSyncResponse;",
        ),
        diagnostics=(
            "ExecutionCreateResponse：联合成员应恰好为 ExecutionSyncResponse | ExecutionBackgroundResponse",
        ),
        locate="ExecutionCreateResponse",
    ),
    Case(
        id="execution-index-signature-fail",
        checker="execution",
        description="宽泛索引签名仍然失败",
        categories=("index-signature", "error-location"),
        expect_exit=1,
        source_edit=_source_insert_after(
            "export interface ExecutionSummary {\n", "  [key: string]: unknown;\n"
        ),
        diagnostics=("前端 ExecutionSummary 含索引签名（不允许用宽泛索引绕过依赖字段校验）",),
        locate="ExecutionSummary",
    ),
    Case(
        id="execution-frontend-extra-field-fail",
        checker="execution",
        description="前端声明基线外字段仍然失败",
        categories=("error-location",),
        expect_exit=1,
        source_edit=_source_replace(
            "  skipped_conflict: number | null;\n}\n\nexport interface ExecutionBrief {",
            "  skipped_conflict: number | null;\n  future_ui_hint?: string;\n}\n\nexport interface ExecutionBrief {",
        ),
        diagnostics=("ExecutionSummary.future_ui_hint：前端声明了基线契约外字段",),
        locate="ExecutionSummary.future_ui_hint",
    ),
    Case(
        id="execution-dynamic-map-closed-fail",
        checker="execution",
        description="动态 snapshot 从开放映射改闭合时失败（动态字段保留保护）",
        categories=("dynamic-fields", "nested-object-drift", "error-location"),
        expect_exit=1,
        live_edit=_execution_live_dynamic_map_closed,
        diagnostics=("ExecutionResult.request_snapshot：后端类型漂移（基线 map-open<any>，live map-closed）",),
        locate="ExecutionResult.request_snapshot",
    ),
)

ALL_CASES: tuple[Case, ...] = PROJECT_CASES + EXECUTION_CASES
CASES_BY_ID = {case.id: case for case in ALL_CASES}

CHECKER_PATHS = {"project": PROJECT_CHECKER, "execution": EXECUTION_CHECKER}
BASE_CONTRACTS = {"project": BASE_PROJECT_CONTRACT, "execution": BASE_EXECUTION_CONTRACT}
BASE_SOURCES = {"project": BASE_PROJECT_SOURCE, "execution": BASE_EXECUTION_SOURCE}
CONTRACT_FILENAMES = {"project": "project.contract.json", "execution": "execution.contract.json"}
SOURCE_FILENAMES = {"project": "projects.ts", "execution": "executions.ts"}


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _build_inputs(case: Case, case_dir: Path) -> list[str]:
    case_dir.mkdir(parents=True, exist_ok=True)
    contract = copy.deepcopy(BASE_CONTRACTS[case.checker])
    if case.contract_edit is not None:
        case.contract_edit(contract)
    contract_path = case_dir / CONTRACT_FILENAMES[case.checker]
    _write_json(contract_path, contract)

    source = BASE_SOURCES[case.checker]
    if case.source_edit is not None:
        source = case.source_edit(source)
    source_path = case_dir / SOURCE_FILENAMES[case.checker]
    source_path.write_text(source, encoding="utf-8")

    args = ["--contract", str(contract_path), "--source", str(source_path)]
    if case.live_edit is not None:
        live = copy.deepcopy(BASE_CONTRACTS[case.checker])
        case.live_edit(live)
        live_path = case_dir / f"{case.checker}.live.openapi.json"
        _write_json(live_path, live)
        args.extend(["--openapi", str(live_path)])
    return args


def _ensure_legacy_dependencies() -> None:
    """重构前快照（git archive/worktree）通常不含 node_modules；仅在其临时目录内链接当前依赖。"""
    if LEGACY_ROOT is None:
        return
    target = LEGACY_ROOT / "frontend" / "node_modules"
    source = FRONTEND_DIR / "node_modules"
    if target.exists() or target.is_symlink():
        return
    assert source.is_dir(), f"当前 frontend/node_modules 不存在，无法为重构前快照提供既有依赖：{source}"
    target.symlink_to(source, target_is_directory=True)


def _run_checker(checker_path: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(checker_path), *args],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )


def _normalize(text: str, case_dir: Path) -> str:
    normalized = text.replace("\r\n", "\n")
    needles = {
        str(case_dir),
        str(case_dir.resolve()),
        os.path.realpath(str(case_dir)),
    }
    for needle in sorted(needles, key=len, reverse=True):
        if needle:
            normalized = normalized.replace(needle, "<CASE>")
    lines = [line.rstrip() for line in normalized.splitlines()]
    return "\n".join(lines).strip("\n")


def _payload(proc: subprocess.CompletedProcess, case_dir: Path) -> dict:
    return {
        "exit_code": proc.returncode,
        "stdout": _normalize(proc.stdout or "", case_dir),
        "stderr": _normalize(proc.stderr or "", case_dir),
    }


def _assert_diagnostics(case: Case, payload: dict) -> None:
    combined = payload["stdout"] + "\n" + payload["stderr"]
    for token in case.diagnostics:
        assert token in combined, f"{case.id} 缺少关键诊断 {token!r}\n{combined}"
    if case.locate is not None:
        assert case.locate in combined, f"{case.id} 未定位到 {case.locate!r}\n{combined}"


def _assert_equals(case: Case, actual: dict, expected: dict) -> None:
    assert actual["exit_code"] == expected["exit_code"], f"{case.id} 退出码变化: {actual} != {expected}"
    for stream in ("stdout", "stderr"):
        assert actual[stream] == expected[stream], (
            f"{case.id} {stream} 与 Golden 不一致\n--- expected ---\n{expected[stream]}\n--- actual ---\n{actual[stream]}"
        )
    _assert_diagnostics(case, actual)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _golden_metadata() -> dict:
    return {
        "schema_version": 1,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "generated_from_commit": os.environ.get("CONTRACT_GOLDEN_COMMIT", "pre-refactor"),
        "pre_refactor_checker_sha256": {
            "check-project-contract.mjs": _sha256(PROJECT_CHECKER),
            "check-execution-contract.mjs": _sha256(EXECUTION_CHECKER),
        },
        "pre_refactor_source_sha256": {
            "projects.ts": _sha256(PROJECT_SOURCE),
            "executions.ts": _sha256(EXECUTION_SOURCE),
        },
        "note": "Golden 由重构前（方案85 修改检查器之前）的检查器生成；正常测试禁止更新。",
    }


@pytest.mark.node_contract
@pytest.mark.parametrize("case", ALL_CASES, ids=[case.id for case in ALL_CASES])
def test_contract_core_golden(case: Case, tmp_path):
    case_dir = tmp_path / case.id
    args = _build_inputs(case, case_dir)
    proc = _run_checker(CHECKER_PATHS[case.checker], args)
    payload = _payload(proc, case_dir)

    if UPDATE:
        assert LEGACY_ROOT is None, "生成 Golden 基线时不得同时设置 CONTRACT_LEGACY_ROOT"
        assert proc.returncode == case.expect_exit, (
            f"{case.id} 预期退出码 {case.expect_exit}，实际 {proc.returncode}\n{payload}"
        )
        _assert_diagnostics(case, payload)
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8")) if GOLDEN_PATH.exists() else {"meta": _golden_metadata(), "cases": {}}
        golden["meta"] = _golden_metadata()
        golden["cases"][case.id] = {
            "checker": case.checker,
            "description": case.description,
            "categories": list(case.categories),
            "expect_exit": case.expect_exit,
            "locate": case.locate,
            **payload,
        }
        GOLDEN_PATH.write_text(json.dumps(golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return

    assert GOLDEN_PATH.is_file(), f"缺少 Golden 基线 {GOLDEN_PATH}；请仅在重构前用 CONTRACT_GOLDEN_UPDATE=1 生成"
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    expected = golden["cases"].get(case.id)
    assert expected is not None, f"Golden 缺少用例 {case.id}"
    assert expected["exit_code"] == case.expect_exit, f"Golden 用例 {case.id} 预期退出码与用例定义不一致"
    _assert_equals(case, payload, expected)

    if LEGACY_ROOT is not None:
        _ensure_legacy_dependencies()
        legacy_checker = LEGACY_ROOT / "frontend" / "scripts" / CHECKER_PATHS[case.checker].name
        assert legacy_checker.is_file(), f"CONTRACT_LEGACY_ROOT 缺少重构前检查器：{legacy_checker}"
        legacy_proc = _run_checker(legacy_checker, args)
        legacy_payload = _payload(legacy_proc, case_dir)
        _assert_equals(case, legacy_payload, expected)
        assert payload == legacy_payload, f"{case.id} 重构前/当前输出不一致"


def test_contract_core_golden_coverage_and_metadata():
    if not GOLDEN_PATH.exists():
        if UPDATE:
            return
        pytest.fail(f"缺少 Golden 基线 {GOLDEN_PATH}")
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert golden["meta"]["schema_version"] == 1
    assert golden["meta"]["generated_from_commit"]
    for name, digest in golden["meta"]["pre_refactor_checker_sha256"].items():
        assert name in ("check-project-contract.mjs", "check-execution-contract.mjs")
        assert len(digest) == 64
    assert set(golden["cases"]) == set(CASES_BY_ID), "Golden 用例应与脚本用例集合一致"
    for checker in ("project", "execution"):
        covered = {
            category
            for case in ALL_CASES
            if case.checker == checker
            for category in case.categories
        }
        missing = REQUIRED_CATEGORIES - covered
        assert not missing, f"{checker} Golden 未覆盖类别：{sorted(missing)}"
        paths = [c for c in ALL_CASES if c.checker == checker and c.expect_exit == 0]
        fails = [c for c in ALL_CASES if c.checker == checker and c.expect_exit != 0]
        assert paths and fails
        assert all(c.locate for c in fails if "error-location" in c.categories)
    # 每个失败用例的错误应包含模块/字段定位（或明确 $ref 目标）；Golden 中已存完整诊断。
    for case in ALL_CASES:
        entry = golden["cases"][case.id]
        assert entry["checker"] == case.checker
        assert entry["exit_code"] == case.expect_exit
        combined = entry["stdout"] + "\n" + entry["stderr"]
        for token in case.diagnostics:
            assert token in combined, (case.id, token)
        if case.locate:
            assert case.locate in combined, (case.id, case.locate)
