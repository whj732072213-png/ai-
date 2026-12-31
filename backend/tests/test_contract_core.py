"""A2 契约检查器公共核心（frontend/scripts/contracts/lib/）的依赖边界与核心能力测试。

覆盖：
- 公共核心只依赖 node 标准库/既有 typescript/同目录模块，不反向导入业务检查器或业务模块，无循环依赖；
- 执行检查器不再依赖项目检查器；A1 保持独立（不导入公共核心）；
- 公共核心导出完整；顶层数组响应（items.$ref）可被响应引用校验识别（不强制对象包装）；
- A2-3A 真实评测需要的最小扩展：数值联合（progress）与嵌套动态 map（not_applicable_reasons/skipped_reasons），
  且既有 any/标量 map 文案与行为、A2 Golden 不变；
- 项目检查器保留原有 20 个导出、import 不执行 CLI；两检查器默认命令与 --help 保持可用。

Golden 行为对照见 `test_contract_core_golden.py`；既有 100 项契约测试保持不变并在质量流程运行。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
SCRIPTS_DIR = FRONTEND_DIR / "scripts"
LIB_DIR = SCRIPTS_DIR / "contracts" / "lib"
PROJECT_CHECKER = SCRIPTS_DIR / "check-project-contract.mjs"
EXECUTION_CHECKER = SCRIPTS_DIR / "check-execution-contract.mjs"
JOB_CHECKER = SCRIPTS_DIR / "check-job-contract.mjs"
PACKAGE_JSON = FRONTEND_DIR / "package.json"

LIB_FILES = tuple(sorted(LIB_DIR.glob("*.mjs")))
ALLOWED_LIB_EXTERNALS = ("node:fs", "node:path", "typescript")

PROJECT_LEGACY_EXPORTS = (
    "ContractError",
    "isPlainObject",
    "refName",
    "resolveRef",
    "schemaFingerprint",
    "expectedFromSchema",
    "requiredSet",
    "compareBaselineObjectToLive",
    "responseSchema",
    "refsInSchema",
    "validateResponseRefs",
    "findInterface",
    "findTypeAlias",
    "findFunction",
    "flattenUnion",
    "classifyTsType",
    "parseInterfaceFields",
    "compareFieldToExpected",
    "compareBaselineSchemaToFrontend",
    "promiseReturnTypeNames",
)


def _relative_import_specifiers(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    # 仅解析静态 import/export-from；忽略注释中的示例（本项目 lib 无动态 import）。
    return re.findall(r'(?:from|import)\s*\(?\s*"(\.[^"]+)"', text)


def _all_import_specifiers(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return re.findall(r'(?:from|import)\s*\(?\s*"([^"]+)"', text)


def _depends_on(path: Path, target: Path, seen: set[Path] | None = None) -> bool:
    seen = seen or set()
    if path in seen:
        return False
    seen.add(path)
    for specifier in _relative_import_specifiers(path):
        resolved = (path.parent / specifier).resolve()
        if resolved == target.resolve() or _depends_on(resolved, target, seen):
            return True
    return False


def test_public_core_dependency_direction_and_acyclic():
    assert LIB_FILES, "缺少公共核心文件"
    names = {path.name for path in LIB_FILES}
    assert {"openapi-schema.mjs", "typescript-contract.mjs", "response-contract.mjs", "cli.mjs"} <= names
    for lib_file in LIB_FILES:
        for specifier in _all_import_specifiers(lib_file):
            if specifier.startswith("."):
                target = (lib_file.parent / specifier).resolve()
                assert target.is_file(), f"{lib_file.name} 相对导入不存在：{specifier}"
                assert target.parent == LIB_DIR.resolve(), (
                    f"公共核心不得导入业务检查器/业务模块：{lib_file.name} → {specifier}"
                )
                assert "check-" not in target.name
            else:
                assert specifier in ALLOWED_LIB_EXTERNALS, f"公共核心出现未允许依赖：{lib_file.name} → {specifier}"
        # 无循环依赖
        assert not _depends_on(lib_file, lib_file), f"公共核心存在循环依赖：{lib_file.name}"

    project_text = PROJECT_CHECKER.read_text(encoding="utf-8")
    execution_text = EXECUTION_CHECKER.read_text(encoding="utf-8")
    job_text = JOB_CHECKER.read_text(encoding="utf-8")
    assert "check-project-contract" not in execution_text, "执行检查器仍依赖项目检查器"
    assert "check-execution-contract" not in project_text, "项目检查器不应依赖执行检查器"
    assert "./contracts/lib/" in execution_text, "执行检查器应直接依赖公共核心"
    assert "./contracts/lib/" in project_text, "项目检查器应依赖公共核心"
    assert "contracts/lib" not in job_text and "check-project-contract" not in job_text
    assert "check-execution-contract" not in job_text


def test_commands_and_build_gate_unchanged():
    pkg = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = pkg["scripts"]
    assert scripts["check:project-contract"] == "node scripts/check-project-contract.mjs"
    assert scripts["check:execution-contract"] == "node scripts/check-execution-contract.mjs"
    build = scripts["build"]
    assert build.startswith("npm run check:node && ")
    assert build.index("npm run check:project-contract") < build.index("npm run check:execution-contract")
    assert "vue-tsc --noEmit" in build and "vite build" in build
    # 公共核心目录仅包含实际模块与说明，不预建未来模块目录/占位文件。
    assert [path.name for path in sorted(LIB_DIR.iterdir()) if path.is_dir()] == []
    assert {path.suffix for path in LIB_DIR.iterdir()} <= {".mjs", ".md"}


@pytest.mark.node_contract
def test_core_exports_and_top_level_array_response_support():
    array_spec = {
        "components": {"schemas": {"Item": {"type": "object", "properties": {"id": {"type": "integer"}}}}},
        "paths": {
            "/api/items": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {"$ref": "#/components/schemas/Item"},
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
    }
    array_expected = {"path": "/api/items", "method": "get", "code": "200", "refs": ["Item"]}
    array_spec_json = json.dumps(array_spec, ensure_ascii=False)
    array_expected_json = json.dumps(array_expected, ensure_ascii=False)
    script = f"""
import * as openapi from {json.dumps((LIB_DIR / "openapi-schema.mjs").as_uri())};
import * as tsContract from {json.dumps((LIB_DIR / "typescript-contract.mjs").as_uri())};
import * as response from {json.dumps((LIB_DIR / "response-contract.mjs").as_uri())};
import * as cli from {json.dumps((LIB_DIR / "cli.mjs").as_uri())};
const expected = {{
  openapi: ["ContractError","isPlainObject","loadJsonFile","loadOpenApiInputs","refName","resolveRef","schemaFingerprint","expectedFromSchema","requiredSet","compareBaselineObjectToLive"],
  tsContract: ["parseTypeScriptSource","findInterface","findTypeAlias","findFunction","flattenUnion","classifyTsType","parseInterfaceFields","compareFieldToExpected","compareBaselineSchemaToFrontend","promiseReturnTypeNames"],
  response: ["responseSchema","refsInSchema","validateResponseRefs","validateUnionAlias","validateExactApiReturns","validateAliasOrUnionApiReturn"],
  cli: ["parseContractCli","displayPath"],
}};
for (const [modName, names] of Object.entries(expected)) {{
  const mod = {{openapi, tsContract, response, cli}}[modName];
  for (const name of names) {{
    if (typeof mod[name] !== "function") throw new Error(`缺少导出 ${{modName}}.${{name}}`);
  }}
}}
// 顶层数组响应：不得要求包成分页/包装对象；items.$ref 应被响应引用校验与 refsInSchema 识别。
const arraySpec = {array_spec_json};
const problems = [];
response.validateResponseRefs(arraySpec, "array", problems, [{array_expected_json}], []);
if (problems.length) throw new Error(`顶层数组响应引用校验失败：${{problems.join(";")}}`);
const refs = response.refsInSchema(arraySpec.paths["/api/items"].get.responses["200"].content["application/json"].schema);
if (!refs.includes("Item")) throw new Error(`refsInSchema 未识别数组 items 引用：${{JSON.stringify(refs)}}`);
const expectedArray = openapi.expectedFromSchema({{ type: "array", items: {{ $ref: "#/components/schemas/Item" }} }}, arraySpec);
if (expectedArray.kind !== "array" || expectedArray.item?.kind !== "ref" || expectedArray.item?.name !== "Item") {{
  throw new Error(`expectedFromSchema 未支持数组：${{JSON.stringify(expectedArray)}}`);
}}
// 直接 $ref / union 的原有行为保持。
const unionRefs = response.refsInSchema({{ anyOf: [{{ $ref: "#/components/schemas/A" }}, {{ $ref: "#/components/schemas/B" }}] }});
if (JSON.stringify(unionRefs) !== JSON.stringify(["A","B"])) throw new Error(`union refs 行为变化：${{JSON.stringify(unionRefs)}}`);
console.log(JSON.stringify({{ ok: true, refs, expectedArray }}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["refs"] == ["Item"]


@pytest.mark.node_contract
def test_project_checker_preserves_legacy_exports_without_cli_side_effect():
    script = f"""
import * as checker from {json.dumps(PROJECT_CHECKER.as_uri())};
const expected = {json.dumps(list(PROJECT_LEGACY_EXPORTS))};
const missing = expected.filter((name) => !(name in checker));
if (missing.length) throw new Error(`项目检查器缺少兼容导出：${{missing.join(",")}}`);
for (const [name, value] of Object.entries(checker)) {{
  if (typeof value !== "function") throw new Error(`导出 ${{name}} 不是函数/类`);
}}
console.log(JSON.stringify({{ ok: true, exports: expected.length }}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    assert proc.stdout.strip().splitlines()[-1] == '{"ok":true,"exports":20}'
    # import 不应触发 CLI main（否则会输出契约检查摘要或读取默认文件失败）。
    assert "项目契约检查" not in proc.stdout + proc.stderr


@pytest.mark.node_contract
def test_cli_error_exit_code_2_preserved(tmp_path):
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    bad_source = tmp_path / "bad.ts"
    bad_source.write_text("export interface Project {\n", encoding="utf-8")
    missing = tmp_path / "missing.json"
    for checker, prefix in (
        (PROJECT_CHECKER, "项目契约检查无法执行"),
        (EXECUTION_CHECKER, "执行契约检查无法执行"),
    ):
        unknown = subprocess.run(
            ["node", str(checker), "--bogus"], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
        )
        assert unknown.returncode == 2 and "错误：未知参数：--bogus" in unknown.stderr
        missing_arg = subprocess.run(
            ["node", str(checker), "--contract"], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
        )
        assert missing_arg.returncode == 2 and "参数 --contract 缺少路径" in missing_arg.stderr
        no_file = subprocess.run(
            ["node", str(checker), "--contract", str(missing)],
            cwd=str(FRONTEND_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert no_file.returncode == 2 and prefix in no_file.stderr and "无法读取基线契约工件" in no_file.stderr
        invalid_json = subprocess.run(
            ["node", str(checker), "--contract", str(bad_json)],
            cwd=str(FRONTEND_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert invalid_json.returncode == 2 and "不是合法 JSON" in invalid_json.stderr
        invalid_source = subprocess.run(
            ["node", str(checker), "--source", str(bad_source)],
            cwd=str(FRONTEND_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert invalid_source.returncode == 2 and prefix in invalid_source.stderr
        assert "前端源码存在语法错误" in invalid_source.stderr


@pytest.mark.node_contract
def test_checkers_default_commands_and_help_unchanged():
    project = subprocess.run(
        ["node", str(PROJECT_CHECKER)], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
    )
    execution = subprocess.run(
        ["node", str(EXECUTION_CHECKER)], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
    )
    assert project.returncode == 0, project.stdout + project.stderr
    assert execution.returncode == 0, execution.stdout + execution.stderr
    assert "项目契约检查通过" in project.stdout
    assert "执行契约检查通过" in execution.stdout
    assert "未提供 --openapi" in project.stdout and "未提供 --openapi" in execution.stdout
    for checker, usage in (
        (PROJECT_CHECKER, "用法: node scripts/check-project-contract.mjs"),
        (EXECUTION_CHECKER, "用法: node scripts/check-execution-contract.mjs"),
    ):
        help_proc = subprocess.run(
            ["node", str(checker), "--help"], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
        )
        assert help_proc.returncode == 0, help_proc.stderr
        assert usage in help_proc.stdout


@pytest.mark.node_contract
def test_numeric_union_and_nested_map_core_extensions(tmp_path):
    """A2-3A 最小扩展：数值联合归一化 + 嵌套 map 比较/指纹；既有 map 行为与文案不变。"""
    good = tmp_path / "good.ts"
    good.write_text(
        "interface Sample {\n"
        "  progress: number;\n"
        "  reasons: Record<string, Record<string, number>>;\n"
        "  oldMap: Record<string, number>;\n"
        "}\n",
        encoding="utf-8",
    )
    bad_nested = tmp_path / "bad-nested.ts"
    bad_nested.write_text(
        "interface Sample {\n  progress: number;\n  reasons: Record<string, Record<string, string>>;\n  oldMap: Record<string, number>;\n}\n",
        encoding="utf-8",
    )
    bad_top = tmp_path / "bad-top.ts"
    bad_top.write_text(
        "interface Sample {\n  progress: number;\n  reasons: string[];\n  oldMap: Record<string, number>;\n}\n",
        encoding="utf-8",
    )
    bad_numeric = tmp_path / "bad-numeric.ts"
    bad_numeric.write_text(
        "interface Sample {\n  progress: string;\n  reasons: Record<string, Record<string, number>>;\n  oldMap: Record<string, number>;\n}\n",
        encoding="utf-8",
    )
    bad_old_map = tmp_path / "bad-old-map.ts"
    bad_old_map.write_text(
        "interface Sample {\n  progress: number;\n  reasons: Record<string, Record<string, number>>;\n  oldMap: Record<string, string>;\n}\n",
        encoding="utf-8",
    )
    baseline = {
        "components": {
            "schemas": {
                "Sample": {
                    "type": "object",
                    "additionalProperties": True,
                    "required": ["progress", "reasons", "oldMap"],
                    "properties": {
                        "progress": {"anyOf": [{"type": "integer"}, {"type": "number"}]},
                        "reasons": {
                            "type": "object",
                            "additionalProperties": {
                                "type": "object",
                                "additionalProperties": {"type": "integer"},
                            },
                        },
                        "oldMap": {"type": "object", "additionalProperties": {"type": "integer"}},
                    },
                }
            }
        }
    }
    script = f"""
import * as openapi from {json.dumps((LIB_DIR / "openapi-schema.mjs").as_uri())};
import * as tsContract from {json.dumps((LIB_DIR / "typescript-contract.mjs").as_uri())};
const baseline = {json.dumps(baseline, ensure_ascii=False)};
const fatal = (message) => {{ throw new Error(message); }};

// 1) 数值联合：只接受 integer|number，归一化为 number；nullable 保留；一般联合仍失败。
const numeric = openapi.expectedFromSchema({{ anyOf: [{{ type: "integer" }}, {{ type: "number" }}] }}, baseline);
if (numeric.kind !== "number" || numeric.nullable !== false) throw new Error(`数值联合归一化失败：${{JSON.stringify(numeric)}}`);
const numericNullable = openapi.expectedFromSchema({{ anyOf: [{{ type: "integer" }}, {{ type: "number" }}, {{ type: "null" }}] }}, baseline);
if (numericNullable.kind !== "number" || numericNullable.nullable !== true) throw new Error(`可空数值联合失败：${{JSON.stringify(numericNullable)}}`);
let generalUnionRejected = false;
try {{ openapi.expectedFromSchema({{ anyOf: [{{ type: "string" }}, {{ type: "integer" }}] }}, baseline); }}
catch (error) {{ generalUnionRejected = error instanceof openapi.ContractError && /不受支持/.test(error.message); }}
if (!generalUnionRejected) throw new Error("一般字段联合未明确失败");

// 2) 嵌套 map：期望归一化 + 基线↔live 指纹。
const nested = openapi.expectedFromSchema({{ type: "object", additionalProperties: {{ type: "object", additionalProperties: {{ type: "integer" }} }} }}, baseline);
if (nested.kind !== "map" || nested.value?.kind !== "map" || nested.value?.value?.kind !== "number") {{
  throw new Error(`嵌套 map 期望归一化失败：${{JSON.stringify(nested)}}`);
}}
const liveProblems = [];
openapi.compareBaselineObjectToLive("Sample", baseline, baseline, liveProblems);
if (liveProblems.length) throw new Error(`同构 live 不应报漂移：${{liveProblems.join(";")}}`);
const drifted = JSON.parse(JSON.stringify(baseline));
drifted.components.schemas.Sample.properties.reasons.additionalProperties.additionalProperties = {{ type: "string" }};
const driftProblems = [];
openapi.compareBaselineObjectToLive("Sample", baseline, drifted, driftProblems);
if (!driftProblems.some((item) => item.includes("Sample.reasons") && item.includes("后端类型漂移"))) {{
  throw new Error(`嵌套 map live 漂移未检出：${{JSON.stringify(driftProblems)}}`);
}}

// 3) 前端比较：正确形状通过；嵌套值/顶层/数值/既有标量 map 错误均定位。
function compare(file) {{
  const sourceFile = tsContract.parseTypeScriptSource(file, fatal);
  const iface = tsContract.findInterface(sourceFile, "Sample");
  const problems = [];
  const fields = tsContract.parseInterfaceFields(sourceFile, iface, problems, "Sample");
  const count = tsContract.compareBaselineSchemaToFrontend("Sample", baseline, fields, problems);
  return {{ count, problems }};
}}
const ok = compare({json.dumps(str(good))});
if (ok.problems.length || ok.count !== 3) throw new Error(`正确嵌套 map/数值联合应通过：${{JSON.stringify(ok)}}`);
const wrongNested = compare({json.dumps(str(bad_nested))});
if (!wrongNested.problems.some((p) => p.includes("Sample.reasons") && p.includes("动态对象值类型不一致") && p.includes("Record<string, Record<string, number>>"))) {{
  throw new Error(`嵌套 map 值类型错误未定位：${{JSON.stringify(wrongNested.problems)}}`);
}}
const wrongTop = compare({json.dumps(str(bad_top))});
if (!wrongTop.problems.some((p) => p.includes("Sample.reasons") && p.includes("动态对象类型不一致") && p.includes("Record<string, Record<string, number>>"))) {{
  throw new Error(`嵌套 map 顶层类型错误未定位：${{JSON.stringify(wrongTop.problems)}}`);
}}
const wrongNumeric = compare({json.dumps(str(bad_numeric))});
if (!wrongNumeric.problems.some((p) => p.includes("Sample.progress") && p.includes("类型不一致"))) {{
  throw new Error(`数值联合类型错误未定位：${{JSON.stringify(wrongNumeric.problems)}}`);
}}
const wrongOldMap = compare({json.dumps(str(bad_old_map))});
if (!wrongOldMap.problems.some((p) => p === "Sample.oldMap：动态对象值类型不一致（基线 Record<string, number>，前端 Record<string, string>）")) {{
  throw new Error(`既有标量 map 文案/行为变化：${{JSON.stringify(wrongOldMap.problems)}}`);
}}
console.log(JSON.stringify({{ ok: true, wrongNested: wrongNested.problems, wrongTop: wrongTop.problems }}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["ok"] is True

@pytest.mark.node_contract
def test_array_promise_and_array_map_core_extensions_for_a2_3b(tmp_path):
    """A2-3B 最小扩展：Promise<Ref[]> 顶层数组返回解析 + 动态对象数组 Record<string, any>[] 比较；既有行为不变。"""
    good = tmp_path / "good.ts"
    good.write_text(
        "export interface Batch { id: number; }\n"
        "export interface Plan { items: Record<string, any>[]; }\n"
        "export function listBatches(): Promise<Batch[]> { return []; }\n",
        encoding="utf-8",
    )
    bad_items = tmp_path / "bad-items.ts"
    bad_items.write_text(
        "export interface Batch { id: number; }\n"
        "export interface Plan { items: string[]; }\n"
        "export function listBatches(): Promise<Batch[]> { return []; }\n",
        encoding="utf-8",
    )
    bad_return = tmp_path / "bad-return.ts"
    bad_return.write_text(
        "export interface Batch { id: number; }\n"
        "export interface Plan { items: Record<string, any>[]; }\n"
        "export function listBatches(): Promise<Batch> { return { id: 1 }; }\n",
        encoding="utf-8",
    )
    baseline = {
        "components": {
            "schemas": {
                "Batch": {"type": "object", "additionalProperties": True, "required": ["id"], "properties": {"id": {"type": "integer"}}},
                "Plan": {
                    "type": "object", "additionalProperties": True, "required": ["items"],
                    "properties": {"items": {"type": "array", "items": {"type": "object", "additionalProperties": True}}},
                },
            }
        }
    }
    script = f"""
import * as openapi from {json.dumps((LIB_DIR / "openapi-schema.mjs").as_uri())};
import * as tsContract from {json.dumps((LIB_DIR / "typescript-contract.mjs").as_uri())};
import * as responseContract from {json.dumps((LIB_DIR / "response-contract.mjs").as_uri())};
import {{ resolve }} from "node:path";
const fatal = (message) => {{ throw new Error(message); }};
const baseline = {json.dumps(baseline, ensure_ascii=False)};
const goodFile = tsContract.parseTypeScriptSource(resolve({json.dumps(str(good))}), fatal);
const fn = tsContract.findFunction(goodFile, "listBatches");
const names = tsContract.promiseReturnTypeNames(fn.type);
if (JSON.stringify(names) !== JSON.stringify(["Batch[]"])) throw new Error(`顶层数组返回解析失败：${{JSON.stringify(names)}}`);
if (tsContract.findInterface(goodFile, "Batch").name.text !== "Batch") throw new Error("缺少 Batch");
const planIface = tsContract.findInterface(goodFile, "Plan");
const tsFields = tsContract.parseInterfaceFields(goodFile, planIface, [], "Plan");
const problems = [];
const compared = tsContract.compareBaselineSchemaToFrontend("Plan", baseline, tsFields, problems);
if (compared !== 1 || problems.length) throw new Error(`动态对象数组比较失败：${{JSON.stringify(problems)}}`);
const badItemsFile = tsContract.parseTypeScriptSource(resolve({json.dumps(str(bad_items))}), fatal);
const badProblems = [];
tsContract.compareBaselineSchemaToFrontend("Plan", baseline, tsContract.parseInterfaceFields(badItemsFile, tsContract.findInterface(badItemsFile, "Plan"), [], "Plan"), badProblems);
if (!badProblems.some((p) => p.includes("Plan.items"))) throw new Error(`坏数组元素未定位：${{JSON.stringify(badProblems)}}`);
const badReturnFile = tsContract.parseTypeScriptSource(resolve({json.dumps(str(bad_return))}), fatal);
const badReturnProblems = [];
responseContract.validateExactApiReturns(badReturnFile, [{{ name: "listBatches", expected: "Batch[]" }}], badReturnProblems);
if (!badReturnProblems.some((p) => p.includes("Promise<Batch[]>") && p.includes("listBatches"))) throw new Error(`坏数组返回未定位：${{JSON.stringify(badReturnProblems)}}`);
console.log("A2-3B array promise/map core extensions OK");
"""
    # 前端契约核心测试用 Node 执行，标记 node_contract 以复用 Node 门禁。
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "A2-3B array promise/map core extensions OK" in proc.stdout
