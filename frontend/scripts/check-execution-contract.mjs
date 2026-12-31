// A2 第二组：接口执行跨端契约检查（OpenAPI ↔ frontend/src/api/executions.ts）。
//
// 工程复用（2026-12-17 方案85/B）：OpenAPI 工件读取/schema 解析、TS AST 解析、必填/可空/枚举/
// 字面量/数组/引用/动态 Record 比较、基线↔live 兼容新增检查、响应引用/联合校验、API 返回类型
// 校验与错误定位统一来自 `scripts/contracts/lib/` 公共核心。本检查器不再导入项目检查器，
// 与项目检查器可独立运行（公共核心不反向依赖任何业务检查器；A1 策略不同保持独立冻结）。
// 本文件仅保留执行域配置：schema ↔ TS 接口映射、五端点响应引用、创建联合分支与 API 返回约定。
//
// 用法（在 frontend/ 下）：
//   node scripts/check-execution-contract.mjs                         # 构建门禁：基线工件 ↔ executions.ts
//   node scripts/check-execution-contract.mjs --openapi <live.json>   # 额外核对后端 live 基线字段
//   --contract <path>  基线工件（默认 scripts/contracts/executions.openapi.json）
//   --source <path>    前端契约源码（默认 ../src/api/executions.ts）
//   --openapi <path>   可选：后端实时/变异 OpenAPI；允许额外兼容字段，基线字段/响应引用被删改则失败
//   --help             用法
// 退出码：0 通过；1 契约不一致；2 用法/IO/语法错误。仅使用既有 typescript 依赖。
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { displayPath, parseContractCli } from "./contracts/lib/cli.mjs";
import {
  ContractError,
  compareBaselineObjectToLive,
  isPlainObject,
  loadOpenApiInputs,
} from "./contracts/lib/openapi-schema.mjs";
import {
  validateAliasOrUnionApiReturn,
  validateExactApiReturns,
  validateResponseRefs,
  validateUnionAlias,
} from "./contracts/lib/response-contract.mjs";
import {
  compareBaselineSchemaToFrontend,
  findInterface,
  parseInterfaceFields,
  parseTypeScriptSource,
} from "./contracts/lib/typescript-contract.mjs";

const scriptDir = import.meta.dirname;
const USAGE =
  "用法: node scripts/check-execution-contract.mjs [--contract <path>] [--source <path>] [--openapi <path>]";

const SCHEMA_PAIRS = [
  { schemaName: "CandidateObservation", tsName: "CandidateObservation" },
  { schemaName: "ExecutionSummary", tsName: "ExecutionSummary" },
  { schemaName: "ExecutionPage", tsName: "ExecutionPage" },
  { schemaName: "ExecutionBrief", tsName: "ExecutionBrief" },
  { schemaName: "ExecutionResult", tsName: "ExecutionResult" },
  { schemaName: "ExecutionDetail", tsName: "ExecutionDetail" },
  { schemaName: "ExecutionFailureSummary", tsName: "ExecutionFailureSummary" },
  { schemaName: "ExecutionPreviewCase", tsName: "ExecutionPreviewCase" },
  { schemaName: "ExecutionPreview", tsName: "ExecutionPreview" },
  { schemaName: "ExecutionSyncResponse", tsName: "ExecutionSyncResponse" },
  { schemaName: "ExecutionBackgroundResponse", tsName: "ExecutionBackgroundResponse" },
  { schemaName: "ExecutionCancelResponse", tsName: "ExecutionCancelResponse" },
];

// 错误 schema 无前端 interface，但必须在基线/ live 中存在且字段不漂移。
const EXTRA_LIVE_SCHEMAS = ["ExecutionSimpleError", "ExecutionPolicyError", "ExecutionPolicyErrorDetail"];
const REQUIRED_SCHEMAS = [...SCHEMA_PAIRS.map((pair) => pair.schemaName), ...EXTRA_LIVE_SCHEMAS];

// 执行域响应引用/联合配置（业务专属，保留在本检查器）。
const EXPECTED_RESPONSE_REFS = [
  { path: "/api/executions", method: "get", code: "200", refs: ["ExecutionPage"] },
  { path: "/api/executions", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/executions/preview", method: "post", code: "200", refs: ["ExecutionPreview"] },
  { path: "/api/executions/preview", method: "post", code: "400", refs: ["ExecutionPolicyError"] },
  { path: "/api/executions/preview", method: "post", code: "409", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions/preview", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/executions", method: "post", code: "400", refs: ["ExecutionPolicyError"] },
  { path: "/api/executions", method: "post", code: "409", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions", method: "post", code: "429", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/executions/{execution_id}", method: "get", code: "200", refs: ["ExecutionDetail"] },
  { path: "/api/executions/{execution_id}", method: "get", code: "400", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions/{execution_id}", method: "get", code: "404", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions/{execution_id}", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/executions/{execution_id}/cancel", method: "post", code: "200", refs: ["ExecutionCancelResponse"] },
  { path: "/api/executions/{execution_id}/cancel", method: "post", code: "409", refs: ["ExecutionSimpleError"] },
  { path: "/api/executions/{execution_id}/cancel", method: "post", code: "422", refs: ["HTTPValidationError"] },
];

const EXPECTED_UNION_REFS = [
  {
    path: "/api/executions",
    method: "post",
    code: "200",
    branches: ["ExecutionSyncResponse", "ExecutionBackgroundResponse"],
  },
];

const CREATE_UNION_ALIAS = "ExecutionCreateResponse";
const CREATE_UNION_BRANCHES = ["ExecutionSyncResponse", "ExecutionBackgroundResponse"];

const EXACT_API_RETURNS = [
  { name: "listExecutions", expected: "ExecutionPage" },
  { name: "getExecution", expected: "ExecutionDetail" },
  { name: "previewExecution", expected: "ExecutionPreview" },
  { name: "cancelExecution", expected: "ExecutionCancelResponse" },
];

function usageError(message) {
  console.error(`${USAGE}\n错误：${message}`);
  process.exit(2);
}

function fatal(message) {
  console.error(`执行契约检查无法执行：${message}`);
  process.exit(2);
}

function parseCli(argv) {
  return parseContractCli(argv, {
    defaults: {
      contract: resolve(scriptDir, "contracts", "executions.openapi.json"),
      source: resolve(scriptDir, "..", "src", "api", "executions.ts"),
    },
    usageError,
  });
}

function validateCreateUnionAndApiReturns(sourceFile, problems) {
  validateUnionAlias(sourceFile, {
    aliasName: CREATE_UNION_ALIAS,
    expectedBranches: CREATE_UNION_BRANCHES,
    problems,
    missingMessage: `前端缺少 ${CREATE_UNION_ALIAS} 联合类型（同步/后台创建响应）`,
  });
  validateExactApiReturns(sourceFile, EXACT_API_RETURNS, problems);
  validateAliasOrUnionApiReturn(sourceFile, {
    functionName: "createExecution",
    aliasName: CREATE_UNION_ALIAS,
    expectedBranches: CREATE_UNION_BRANCHES,
    problems,
    description: "（同步/后台联合）",
  });
}

function main() {
  const options = parseCli(process.argv.slice(2));
  if (options.help) {
    console.log(USAGE);
    process.exit(0);
  }
  const { contract, live } = loadOpenApiInputs(options, fatal);
  const sourceFile = parseTypeScriptSource(options.source, fatal);

  const problems = [];
  validateResponseRefs(contract, "基线工件", problems, EXPECTED_RESPONSE_REFS, EXPECTED_UNION_REFS);
  for (const schemaName of REQUIRED_SCHEMAS) {
    if (!isPlainObject(contract?.components?.schemas?.[schemaName])) {
      problems.push(`基线工件缺少 schema ${schemaName}`);
    }
  }

  let comparedTotal = 0;
  for (const pair of SCHEMA_PAIRS) {
    const iface = findInterface(sourceFile, pair.tsName);
    if (!iface) {
      problems.push(`前端缺少 interface ${pair.tsName}（${pair.schemaName} 对应类型）`);
      continue;
    }
    const tsFields = parseInterfaceFields(sourceFile, iface, problems, pair.tsName);
    comparedTotal += compareBaselineSchemaToFrontend(pair.schemaName, contract, tsFields, problems);
  }
  validateCreateUnionAndApiReturns(sourceFile, problems);

  if (live !== null) {
    validateResponseRefs(live, "live OpenAPI", problems, EXPECTED_RESPONSE_REFS, EXPECTED_UNION_REFS);
    for (const pair of SCHEMA_PAIRS) compareBaselineObjectToLive(pair.schemaName, contract, live, problems);
    for (const schemaName of EXTRA_LIVE_SCHEMAS) compareBaselineObjectToLive(schemaName, contract, live, problems);
  }

  if (problems.length > 0) {
    console.error(`执行契约检查失败（${problems.length} 项）：`);
    for (const problem of problems) console.error(`- ${problem}`);
    console.error(
      `  基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}${live ? `；live OpenAPI：${displayPath(options.openapi)}` : ""}`,
    );
    process.exit(1);
  }

  const pairSummary = SCHEMA_PAIRS.map((pair) => `${pair.schemaName} ↔ ${pair.tsName}`).join("、");
  console.log(`执行契约检查通过：${pairSummary}的必填性、类型、枚举/字面量、引用、数组、动态对象与可空性一致。`);
  console.log(`  - 已比对基线依赖字段：${comparedTotal} 个`);
  console.log("  - 创建响应联合：ExecutionSyncResponse | ExecutionBackgroundResponse ↔ ExecutionCreateResponse");
  console.log("  - 前端 API：listExecutions→ExecutionPage、getExecution→ExecutionDetail、previewExecution→ExecutionPreview、createExecution→ExecutionCreateResponse、cancelExecution→ExecutionCancelResponse");
  console.log(`  - 基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}`);
  if (live) {
    console.log(`  - live OpenAPI 基线字段/响应引用核对通过（允许额外兼容字段）：${displayPath(options.openapi)}`);
  } else {
    console.log("  - 未提供 --openapi：仅核对基线工件 ↔ 前端；后端 live 字段由 pytest 传入 --openapi 核对");
  }
}

// 作为 CLI 直接运行时执行执行契约门禁；被其他模块 import 时只复用 lib 导出。
const isDirectCli = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (isDirectCli) {
  try {
    main();
  } catch (error) {
    if (error instanceof ContractError) {
      console.error(`执行契约检查失败：${error.message}`);
      process.exit(1);
    }
    console.error(`执行契约检查无法执行：${error?.stack || error}`);
    process.exit(2);
  }
}
