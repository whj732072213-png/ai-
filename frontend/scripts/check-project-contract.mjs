// A2 第一组：项目接口跨端契约检查（OpenAPI ↔ frontend/src/api/projects.ts）。
//
// 公共核心（2026-12-17 方案85/B）：OpenAPI 工件读取与 schema 解析、TS AST 解析、字段/必填/
// 可空/字面量/数组/动态对象比较、响应引用/联合校验、API 返回类型校验与错误定位已提取至
// `scripts/contracts/lib/`；本文件只保留项目域配置（schema↔TS 映射、五 schema pairs、三路径
// 响应引用、归档联合、deleteProject/listProjects 返回约定、成功摘要、CLI 默认值）与主流程。
// A1 任务检查器策略不同且保持独立冻结；执行检查器直接依赖公共核心，不再依赖本文件。
//
// 用法（在 frontend/ 下）：
//   node scripts/check-project-contract.mjs                         # 构建门禁：基线工件 ↔ projects.ts
//   node scripts/check-project-contract.mjs --openapi <live.json>   # 额外核对后端 live OpenAPI 基线字段
//   --contract <path>  基线工件（默认 scripts/contracts/projects.openapi.json）
//   --source <path>    前端契约源码（默认 ../src/api/projects.ts）
//   --openapi <path>   可选：后端实时/变异 OpenAPI；校验基线字段未被删改，额外字段允许
//   --help             用法
// 退出码：0 通过；1 契约不一致；2 用法/IO/语法错误。不新增任何 npm 依赖（仅用已有 typescript）。
//
// 契约策略：
// 1. 基线工件定义前端必须声明并校验的实际依赖字段（Project / ProjectPage /
//    ProjectArchiveAffected / ProjectArchivePreview / ProjectArchiveConfirmed）。
// 2. 前端少字段、字段改类型/改字面量/改成可空/改成可选、或声明基线外字段 → 失败。
// 3. 后端 live OpenAPI 允许新增兼容字段（ProjectBrief/ProjectArchiveAffected 等额外属性）；
//    但基线字段被删除、改类型/改可空/改字面量，或三路径成功/错误响应引用被改 → 失败。
// 4. 动态统计字段（project_assets 注册的 provider/归档 hook 新键）由后端 extra 保留，
//    不要求进入基线/前端；模拟 provider 的运行时验证由 pytest 负责。
// 5. 基线工件需要显式更新时，重跑 scripts/export-project-contract.py 并同步前端/测试。
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { displayPath, parseContractCli } from "./contracts/lib/cli.mjs";
import {
  ContractError,
  compareBaselineObjectToLive,
  expectedFromSchema,
  isPlainObject,
  loadOpenApiInputs,
  refName,
  requiredSet,
  resolveRef,
  schemaFingerprint,
} from "./contracts/lib/openapi-schema.mjs";
import {
  refsInSchema,
  responseSchema,
  validateAliasOrUnionApiReturn,
  validateExactApiReturns,
  validateResponseRefs as coreValidateResponseRefs,
  validateUnionAlias,
} from "./contracts/lib/response-contract.mjs";
import {
  classifyTsType,
  compareBaselineSchemaToFrontend as coreCompareBaselineSchemaToFrontend,
  compareFieldToExpected as coreCompareFieldToExpected,
  findFunction,
  findInterface,
  findTypeAlias,
  flattenUnion,
  parseInterfaceFields,
  parseTypeScriptSource,
  promiseReturnTypeNames,
} from "./contracts/lib/typescript-contract.mjs";

const scriptDir = import.meta.dirname;
const defaultContractPath = resolve(scriptDir, "contracts", "projects.openapi.json");
const defaultSourcePath = resolve(scriptDir, "..", "src", "api", "projects.ts");
const USAGE =
  "用法: node scripts/check-project-contract.mjs [--contract <path>] [--source <path>] [--openapi <path>]";

// 基线 schema 名称 ↔ 前端 interface 名称（ProjectBrief 在前端叫 Project）。
const TS_NAME_BY_SCHEMA = {
  ProjectBrief: "Project",
  ProjectPage: "ProjectPage",
  ProjectArchiveAffected: "ProjectArchiveAffected",
  ProjectArchivePreview: "ProjectArchivePreview",
  ProjectArchiveConfirmed: "ProjectArchiveConfirmed",
};

function tsNameForSchemaSchemaName(name) {
  return TS_NAME_BY_SCHEMA[name] || name;
}

// 项目域响应引用/归档联合配置（业务专属，保留在本检查器）。
const EXPECTED_RESPONSE_REFS = [
  { path: "/api/projects", method: "get", code: "200", refs: ["ProjectPage"] },
  { path: "/api/projects/{project_id}", method: "get", code: "200", refs: ["ProjectBrief"] },
  { path: "/api/projects/{project_id}", method: "get", code: "404", refs: ["ProjectError"] },
  { path: "/api/projects/{project_id}", method: "delete", code: "400", refs: ["ProjectError"] },
  { path: "/api/projects/{project_id}", method: "delete", code: "404", refs: ["ProjectError"] },
];

const EXPECTED_UNION_REFS = {
  path: "/api/projects/{project_id}",
  method: "delete",
  code: "200",
  branches: ["ProjectArchivePreview", "ProjectArchiveConfirmed"],
};

function usageError(message) {
  console.error(`${USAGE}\n错误：${message}`);
  process.exit(2);
}

function fatal(message) {
  console.error(`项目契约检查无法执行：${message}`);
  process.exit(2);
}

function parseCli(argv) {
  return parseContractCli(argv, {
    defaults: { contract: defaultContractPath, source: defaultSourcePath },
    usageError,
  });
}

// ---------------------------------------------------------------------------
// 兼容导出（原有 A2 项目检查器 20 个导出保持可用；执行检查器已改为直接依赖公共核心）
// ---------------------------------------------------------------------------

export {
  ContractError,
  isPlainObject,
  refName,
  resolveRef,
  schemaFingerprint,
  expectedFromSchema,
  requiredSet,
  compareBaselineObjectToLive,
  responseSchema,
  refsInSchema,
  findInterface,
  findTypeAlias,
  findFunction,
  flattenUnion,
  classifyTsType,
  parseInterfaceFields,
  promiseReturnTypeNames,
};

// 项目域默认值兼容包装：ref 期望的 TS 名称沿用 ProjectBrief→Project 映射；响应引用默认使用项目表。
export function compareFieldToExpected(options) {
  return coreCompareFieldToExpected({
    ...options,
    tsNameForSchema: options?.tsNameForSchema || tsNameForSchemaSchemaName,
  });
}

export function compareBaselineSchemaToFrontend(schemaName, schemaRoot, tsFields, problems, options = {}) {
  return coreCompareBaselineSchemaToFrontend(schemaName, schemaRoot, tsFields, problems, {
    ...options,
    tsNameForSchema: options.tsNameForSchema || tsNameForSchemaSchemaName,
  });
}

export function validateResponseRefs(
  spec,
  label,
  problems,
  expectedResponseRefs = EXPECTED_RESPONSE_REFS,
  expectedUnions = [EXPECTED_UNION_REFS],
) {
  return coreValidateResponseRefs(spec, label, problems, expectedResponseRefs, expectedUnions);
}

// ---------------------------------------------------------------------------
// 项目域校验配置
// ---------------------------------------------------------------------------

function validateFrontendUnionAndFunctions(sourceFile, baselineRoot, problems) {
  const unionSchema = responseSchema(baselineRoot, EXPECTED_UNION_REFS.path, EXPECTED_UNION_REFS.method, EXPECTED_UNION_REFS.code);
  const expectedBranches = unionSchema ? refsInSchema(unionSchema) : [];
  validateUnionAlias(sourceFile, {
    aliasName: "ProjectArchiveResponse",
    expectedBranches,
    problems,
    missingMessage: "前端缺少 ProjectArchiveResponse 联合类型（归档预览/确认）",
    expectedDescription: "基线归档分支",
  });
  validateAliasOrUnionApiReturn(sourceFile, {
    functionName: "deleteProject",
    aliasName: "ProjectArchiveResponse",
    expectedBranches,
    problems,
    description: "（归档预览/确认联合）",
  });
  validateExactApiReturns(sourceFile, [{ name: "listProjects", expected: "ProjectPage" }], problems);
}

function findSchemasForFrontend(baselineRoot, problems) {
  const pairs = [
    { schemaName: "ProjectBrief", tsName: "Project" },
    { schemaName: "ProjectPage", tsName: "ProjectPage" },
    { schemaName: "ProjectArchiveAffected", tsName: "ProjectArchiveAffected" },
    { schemaName: "ProjectArchivePreview", tsName: "ProjectArchivePreview" },
    { schemaName: "ProjectArchiveConfirmed", tsName: "ProjectArchiveConfirmed" },
  ];
  for (const pair of pairs) {
    if (!isPlainObject(baselineRoot?.components?.schemas?.[pair.schemaName])) {
      problems.push(`基线工件缺少 schema ${pair.schemaName}`);
    }
  }
  return pairs;
}

// ---------------------------------------------------------------------------
// 主流程
// ---------------------------------------------------------------------------

function main() {
  const options = parseCli(process.argv.slice(2));
  if (options.help) {
    console.log(USAGE);
    process.exit(0);
  }
  const { contract, live } = loadOpenApiInputs(options, fatal);
  const sourceFile = parseTypeScriptSource(options.source, fatal);

  const problems = [];
  validateResponseRefs(contract, "基线工件", problems);
  const pairs = findSchemasForFrontend(contract, problems);

  let comparedTotal = 0;
  for (const pair of pairs) {
    const iface = findInterface(sourceFile, pair.tsName);
    if (!iface) {
      problems.push(`前端缺少 interface ${pair.tsName}（${pair.schemaName} 对应类型）`);
      continue;
    }
    const tsFields = parseInterfaceFields(sourceFile, iface, problems, pair.tsName);
    comparedTotal += compareBaselineSchemaToFrontend(pair.schemaName, contract, tsFields, problems);
  }
  validateFrontendUnionAndFunctions(sourceFile, contract, problems);

  if (live !== null) {
    validateResponseRefs(live, "live OpenAPI", problems);
    for (const pair of pairs) compareBaselineObjectToLive(pair.schemaName, contract, live, problems);
    compareBaselineObjectToLive("ProjectError", contract, live, problems);
  }

  if (problems.length > 0) {
    console.error(`项目契约检查失败（${problems.length} 项）：`);
    for (const problem of problems) console.error(`- ${problem}`);
    console.error(`  基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}${live ? `；live OpenAPI：${displayPath(options.openapi)}` : ""}`);
    process.exit(1);
  }

  const pairSummary = pairs.map((pair) => `${pair.schemaName} ↔ ${pair.tsName}`).join("、");
  console.log(`项目契约检查通过：${pairSummary}的必填性、类型、字面量、引用与可空性一致。`);
  console.log(`  - 已比对基线必需依赖字段：${comparedTotal} 个`);
  console.log("  - 归档响应联合：ProjectArchivePreview | ProjectArchiveConfirmed ↔ ProjectArchiveResponse");
  console.log("  - 前端 API：deleteProject → ProjectArchiveResponse；listProjects → ProjectPage");
  console.log(`  - 基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}`);
  if (live) {
    console.log(`  - live OpenAPI 基线字段/响应引用核对通过（允许额外兼容字段）：${displayPath(options.openapi)}`);
  } else {
    console.log("  - 未提供 --openapi：仅核对基线工件 ↔ 前端；后端 live 字段由 pytest 传入 --openapi 核对");
  }
}

// 作为 CLI 直接运行时执行项目契约门禁；被其他模块 import 时只复用导出函数。
const isDirectCli = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (isDirectCli) {
  try {
    main();
  } catch (error) {
    if (error instanceof ContractError) {
      console.error(`项目契约检查失败：${error.message}`);
      process.exit(1);
    }
    console.error(`项目契约检查无法执行：${error?.stack || error}`);
    process.exit(2);
  }
}
