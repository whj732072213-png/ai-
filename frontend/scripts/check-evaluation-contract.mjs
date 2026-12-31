// A2-3A + N2 A2-3B：评测中心核心与辅助接口跨端契约检查（OpenAPI ↔ frontend/src/api/evaluations.ts）。
//
// 工程复用（方案85/B 公共核心首次新业务模块接入）：OpenAPI 工件读取/schema 解析、TS AST 解析、
// 必填/可空/枚举/字面量/数组/引用/动态与嵌套 map 比较、基线↔live 兼容新增检查、响应引用/联合校验、
// API 返回类型校验与错误定位统一来自 `scripts/contracts/lib/` 公共核心。本文件仅保留评测域配置：
// 40 组 schema↔TS 接口映射、22 操作响应引用（含 400/404/409/500 错误引用与 422）、复测 200 联合、
// 21 个精确 API 返回（含顶层数组 EvaluationBatch[]）+ 复测联合别名返回、错误-only schema 与成功摘要；不复制解析/比较逻辑。
//
// 范围：A2-3A 核心 10 操作 + N2 A2-3B 辅助 11 操作（datasets get/post/detail、batches、sampling-plan、
// sampling、judge-calibration、regressions get/post/patch/check）；共 19 paths/22 ops，顶层数组保持不包装。
//
// 用法（在 frontend/ 下）：
//   node scripts/check-evaluation-contract.mjs                         # 构建门禁：基线工件 ↔ evaluations.ts
//   node scripts/check-evaluation-contract.mjs --openapi <live.json>   # 额外核对后端 live 基线字段
//   --contract <path>  基线工件（默认 scripts/contracts/evaluations.openapi.json）
//   --source <path>    前端契约源码（默认 ../src/api/evaluations.ts）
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
  "用法: node scripts/check-evaluation-contract.mjs [--contract <path>] [--source <path>] [--openapi <path>]";

// 评测域 schema ↔ 前端 interface（同名）；含嵌套响应/证据/报告子模型，全部逐字段核对。
const SCHEMA_PAIRS = [
  { schemaName: "EvaluationCandidate", tsName: "EvaluationCandidate" },
  { schemaName: "EvaluationCandidatePage", tsName: "EvaluationCandidatePage" },
  { schemaName: "EvaluationRunSummary", tsName: "EvaluationRunSummary" },
  { schemaName: "EvaluationRunPage", tsName: "EvaluationRunPage" },
  { schemaName: "EvaluationOverview", tsName: "EvaluationOverview" },
  { schemaName: "EvaluationExecuteResponse", tsName: "EvaluationExecuteResponse" },
  { schemaName: "EvaluationRecheckPreview", tsName: "EvaluationRecheckPreview" },
  { schemaName: "EvaluationRunReport", tsName: "EvaluationRunReport" },
  { schemaName: "EvaluationQualityConclusion", tsName: "EvaluationQualityConclusion" },
  { schemaName: "EvaluationScope", tsName: "EvaluationScope" },
  { schemaName: "EvaluationReviewSummary", tsName: "EvaluationReviewSummary" },
  { schemaName: "EvaluationTopFailedIssue", tsName: "EvaluationTopFailedIssue" },
  { schemaName: "EvaluationJudgeCalibration", tsName: "EvaluationJudgeCalibration" },
  { schemaName: "EvaluationJudgeCalibrationGroup", tsName: "EvaluationJudgeCalibrationGroup" },
  { schemaName: "EvaluationRegressionSummary", tsName: "EvaluationRegressionSummary" },
  { schemaName: "EvaluationComparison", tsName: "EvaluationComparison" },
  { schemaName: "EvaluationComparisonItem", tsName: "EvaluationComparisonItem" },
  { schemaName: "EvaluationPriorReview", tsName: "EvaluationPriorReview" },
  { schemaName: "EvaluationEvidenceContext", tsName: "EvaluationEvidenceContext" },
  { schemaName: "EvaluationEvidenceDocument", tsName: "EvaluationEvidenceDocument" },
  { schemaName: "EvaluationEvidenceRequirement", tsName: "EvaluationEvidenceRequirement" },
  { schemaName: "EvaluationEvidenceRule", tsName: "EvaluationEvidenceRule" },
  { schemaName: "EvaluationEvidenceSpec", tsName: "EvaluationEvidenceSpec" },
  { schemaName: "EvaluationSample", tsName: "EvaluationSample" },
  { schemaName: "EvaluationSampleListItem", tsName: "EvaluationSampleListItem" },
  { schemaName: "EvaluationSampleDetail", tsName: "EvaluationSampleDetail" },
  { schemaName: "EvaluationSamplePage", tsName: "EvaluationSamplePage" },
  // A2-3B（N2）：datasets / batches / sampling / regressions；JudgeCalibration 复用既有 pair。
  { schemaName: "EvaluationDataset", tsName: "EvaluationDataset" },
  { schemaName: "EvaluationDatasetListItem", tsName: "EvaluationDatasetListItem" },
  { schemaName: "EvaluationDatasetSample", tsName: "EvaluationDatasetSample" },
  { schemaName: "EvaluationDatasetDetail", tsName: "EvaluationDatasetDetail" },
  { schemaName: "EvaluationDatasetPage", tsName: "EvaluationDatasetPage" },
  { schemaName: "EvaluationBatch", tsName: "EvaluationBatch" },
  { schemaName: "EvaluationSamplingPlanCounts", tsName: "EvaluationSamplingPlanCounts" },
  { schemaName: "EvaluationSamplingPlan", tsName: "EvaluationSamplingPlan" },
  { schemaName: "EvaluationRegressionConstraint", tsName: "EvaluationRegressionConstraint" },
  { schemaName: "EvaluationRegressionList", tsName: "EvaluationRegressionList" },
  { schemaName: "EvaluationRegressionMissingGolden", tsName: "EvaluationRegressionMissingGolden" },
  { schemaName: "EvaluationRegressionCheckViolation", tsName: "EvaluationRegressionCheckViolation" },
  { schemaName: "EvaluationRegressionCheck", tsName: "EvaluationRegressionCheck" },
];

// 错误/校验 schema 无前端 interface，但必须在基线/ live 中存在且字段不漂移。
const EXTRA_LIVE_SCHEMAS = ["EvaluationError", "HTTPValidationError", "ValidationError"];
const REQUIRED_SCHEMAS = [...SCHEMA_PAIRS.map((pair) => pair.schemaName), ...EXTRA_LIVE_SCHEMAS];

// 评测域响应引用（200 成功 + 400/404/409/500 业务错误 + 422 校验；复测 200 联合由 EXPECTED_UNION_REFS 校验）。
const EXPECTED_RESPONSE_REFS = [
  { path: "/api/evaluations/candidates", method: "get", code: "200", refs: ["EvaluationCandidatePage"] },
  { path: "/api/evaluations/candidates", method: "get", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/candidates", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/overview", method: "get", code: "200", refs: ["EvaluationOverview"] },
  { path: "/api/evaluations/overview", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs", method: "get", code: "200", refs: ["EvaluationRunPage"] },
  { path: "/api/evaluations/runs", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs", method: "post", code: "200", refs: ["EvaluationRunSummary"] },
  { path: "/api/evaluations/runs", method: "post", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}", method: "get", code: "200", refs: ["EvaluationRunSummary"] },
  { path: "/api/evaluations/runs/{run_id}", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/execute", method: "post", code: "200", refs: ["EvaluationExecuteResponse"] },
  { path: "/api/evaluations/runs/{run_id}/execute", method: "post", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/execute", method: "post", code: "409", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/execute", method: "post", code: "500", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/execute", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/report", method: "get", code: "200", refs: ["EvaluationRunReport"] },
  { path: "/api/evaluations/runs/{run_id}/report", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/report", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples", method: "get", code: "200", refs: ["EvaluationSamplePage"] },
  { path: "/api/evaluations/runs/{run_id}/samples", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}", method: "get", code: "200", refs: ["EvaluationSampleDetail"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}/review", method: "patch", code: "200", refs: ["EvaluationSample"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}/review", method: "patch", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/samples/{result_id}/review", method: "patch", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/runs/{run_id}/recheck", method: "post", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/recheck", method: "post", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/recheck", method: "post", code: "409", refs: ["EvaluationError"] },
  { path: "/api/evaluations/runs/{run_id}/recheck", method: "post", code: "422", refs: ["HTTPValidationError"] },
  // A2-3B：11 操作响应（含错误/422；batches 200 为顶层数组，items 仍须单一引用 EvaluationBatch）。
  { path: "/api/evaluations/datasets", method: "get", code: "200", refs: ["EvaluationDatasetPage"] },
  { path: "/api/evaluations/datasets", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/datasets", method: "post", code: "200", refs: ["EvaluationDataset"] },
  { path: "/api/evaluations/datasets", method: "post", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/datasets", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/datasets/{dataset_id}", method: "get", code: "200", refs: ["EvaluationDatasetDetail"] },
  { path: "/api/evaluations/datasets/{dataset_id}", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/datasets/{dataset_id}", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/batches", method: "get", code: "200", refs: ["EvaluationBatch"], array: true },
  { path: "/api/evaluations/batches", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/sampling-plan", method: "get", code: "200", refs: ["EvaluationSamplingPlan"] },
  { path: "/api/evaluations/sampling-plan", method: "get", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/sampling-plan", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/sampling", method: "post", code: "200", refs: ["EvaluationRunSummary"] },
  { path: "/api/evaluations/sampling", method: "post", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/sampling", method: "post", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/sampling", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/judge-calibration", method: "get", code: "200", refs: ["EvaluationJudgeCalibration"] },
  { path: "/api/evaluations/judge-calibration", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/regressions", method: "get", code: "200", refs: ["EvaluationRegressionList"] },
  { path: "/api/evaluations/regressions", method: "get", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/regressions", method: "post", code: "200", refs: ["EvaluationRegressionConstraint"] },
  { path: "/api/evaluations/regressions", method: "post", code: "400", refs: ["EvaluationError"] },
  { path: "/api/evaluations/regressions", method: "post", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/regressions/{constraint_id}", method: "patch", code: "200", refs: ["EvaluationRegressionConstraint"] },
  { path: "/api/evaluations/regressions/{constraint_id}", method: "patch", code: "404", refs: ["EvaluationError"] },
  { path: "/api/evaluations/regressions/{constraint_id}", method: "patch", code: "422", refs: ["HTTPValidationError"] },
  { path: "/api/evaluations/regressions/check", method: "post", code: "200", refs: ["EvaluationRegressionCheck"] },
  { path: "/api/evaluations/regressions/check", method: "post", code: "422", refs: ["HTTPValidationError"] },
];

const EXPECTED_UNION_REFS = [
  {
    path: "/api/evaluations/runs/{run_id}/recheck",
    method: "post",
    code: "200",
    branches: ["EvaluationRecheckPreview", "EvaluationRunSummary"],
  },
];

// 工件精确范围（19 paths/22 ops）：A2-3A 核心 10 + A2-3B 辅助 11 与候选查询；混入其他路径/方法失败。
const EXPECTED_OPERATIONS = {
  "/api/evaluations/candidates": ["get"],
  "/api/evaluations/overview": ["get"],
  "/api/evaluations/runs": ["get", "post"],
  "/api/evaluations/runs/{run_id}": ["get"],
  "/api/evaluations/runs/{run_id}/execute": ["post"],
  "/api/evaluations/runs/{run_id}/report": ["get"],
  "/api/evaluations/runs/{run_id}/samples": ["get"],
  "/api/evaluations/runs/{run_id}/samples/{result_id}": ["get"],
  "/api/evaluations/runs/{run_id}/samples/{result_id}/review": ["patch"],
  "/api/evaluations/runs/{run_id}/recheck": ["post"],
  "/api/evaluations/datasets": ["get", "post"],
  "/api/evaluations/datasets/{dataset_id}": ["get"],
  "/api/evaluations/batches": ["get"],
  "/api/evaluations/sampling-plan": ["get"],
  "/api/evaluations/sampling": ["post"],
  "/api/evaluations/judge-calibration": ["get"],
  "/api/evaluations/regressions": ["get", "post"],
  "/api/evaluations/regressions/{constraint_id}": ["patch"],
  "/api/evaluations/regressions/check": ["post"],
};

const RECHECK_UNION_ALIAS = "EvaluationRecheckResponse";
const RECHECK_UNION_BRANCHES = ["EvaluationRecheckPreview", "EvaluationRunSummary"];

const EXACT_API_RETURNS = [
  { name: "listEvaluationCandidates", expected: "EvaluationCandidatePage" },
  { name: "evaluationOverview", expected: "EvaluationOverview" },
  { name: "listEvaluationRuns", expected: "EvaluationRunPage" },
  { name: "createEvaluationRun", expected: "EvaluationRunSummary" },
  { name: "getEvaluationRun", expected: "EvaluationRunSummary" },
  { name: "executeEvaluationRun", expected: "EvaluationExecuteResponse" },
  { name: "getEvaluationReport", expected: "EvaluationRunReport" },
  { name: "listEvaluationSamples", expected: "EvaluationSamplePage" },
  { name: "getEvaluationSample", expected: "EvaluationSampleDetail" },
  { name: "reviewEvaluationSample", expected: "EvaluationSample" },
  // A2-3B（N2）：11 个辅助接口前端返回类型；batches 保持顶层数组。
  { name: "createEvaluationDataset", expected: "EvaluationDataset" },
  { name: "listEvaluationDatasets", expected: "EvaluationDatasetPage" },
  { name: "getEvaluationDataset", expected: "EvaluationDatasetDetail" },
  { name: "listEvaluationBatches", expected: "EvaluationBatch[]" },
  { name: "getSamplingPlan", expected: "EvaluationSamplingPlan" },
  { name: "createSamplingRun", expected: "EvaluationRunSummary" },
  { name: "getJudgeCalibration", expected: "EvaluationJudgeCalibration" },
  { name: "listRegressions", expected: "EvaluationRegressionList" },
  { name: "createRegression", expected: "EvaluationRegressionConstraint" },
  { name: "patchRegression", expected: "EvaluationRegressionConstraint" },
  { name: "checkRegressions", expected: "EvaluationRegressionCheck" },
];

function usageError(message) {
  console.error(`${USAGE}\n错误：${message}`);
  process.exit(2);
}

function fatal(message) {
  console.error(`评测契约检查无法执行：${message}`);
  process.exit(2);
}

function parseCli(argv) {
  return parseContractCli(argv, {
    defaults: {
      contract: resolve(scriptDir, "contracts", "evaluations.openapi.json"),
      source: resolve(scriptDir, "..", "src", "api", "evaluations.ts"),
    },
    usageError,
  });
}

/**
 * 严格度补充（独立复核 P2-1 边界）：
 * - 基线工件必须精确为 9 paths/10 ops，混入 A2-3B/其他路径或方法失败；
 * - 所有非联合期望响应（200/400/404/409/500/422）必须是对应单一 $ref，出现 anyOf/额外分支或改型失败；
 *   复测 200 联合由 validateResponseRefs(EXPECTED_UNION_REFS) 精确校验。
 * live 允许额外兼容路径/字段，但 10 个核心操作的非联合响应仍必须保持直接引用（不可悄悄包联合/改型）。
 */
function validateScopeAndExactRefs(spec, label, problems, { checkScope }) {
  const paths = spec?.paths ?? {};
  if (checkScope) {
    for (const [path, methods] of Object.entries(EXPECTED_OPERATIONS)) {
      if (!isPlainObject(paths[path])) {
        problems.push(`${label}缺少契约路径：${path}`);
        continue;
      }
      const actual = Object.keys(paths[path]).filter((method) => ["get", "post", "put", "patch", "delete"].includes(method));
      for (const method of actual) {
        if (!methods.includes(method)) problems.push(`${label}包含契约外操作：${method.toUpperCase()} ${path}`);
      }
      for (const method of methods) {
        if (!actual.includes(method)) problems.push(`${label}缺少契约操作：${method.toUpperCase()} ${path}`);
      }
    }
    for (const path of Object.keys(paths)) {
      if (!(path in EXPECTED_OPERATIONS)) problems.push(`${label}包含契约外路径：${path}`);
    }
  }
  for (const expected of EXPECTED_RESPONSE_REFS) {
    const operation = paths?.[expected.path]?.[expected.method];
    if (!operation) continue;
    const schema = operation?.responses?.[expected.code]?.content?.["application/json"]?.schema;
    if (!schema) continue;
    let ref = isPlainObject(schema) && typeof schema.$ref === "string" ? schema.$ref.split("/").pop() : null;
    // A2-3B：顶层数组响应（batches）必须是 array，且 items 为单一契约引用；不强制包装成对象。
    if (expected.array) {
      ref = null;
      if (
        isPlainObject(schema) &&
        schema.type === "array" &&
        isPlainObject(schema.items) &&
        typeof schema.items.$ref === "string"
      ) {
        ref = schema.items.$ref.split("/").pop();
      }
    }
    if (!ref || !expected.refs.includes(ref)) {
      problems.push(
        `${label}：${expected.method.toUpperCase()} ${expected.path} ${expected.code} 响应出现未契约化分支/形态（应为 ${expected.array ? `${expected.refs.join(" | ")}[]（顶层数组 items 单一引用）` : expected.refs.join(" | ")}，实际 ${ref || "非单一 $ref"}）`,
      );
    }
  }
}

function validateFrontendUnionAndApiReturns(sourceFile, problems) {
  validateUnionAlias(sourceFile, {
    aliasName: RECHECK_UNION_ALIAS,
    expectedBranches: RECHECK_UNION_BRANCHES,
    problems,
    missingMessage: `前端缺少 ${RECHECK_UNION_ALIAS} 联合类型（复测预览/复测任务）`,
  });
  validateExactApiReturns(sourceFile, EXACT_API_RETURNS, problems);
  validateAliasOrUnionApiReturn(sourceFile, {
    functionName: "recheckEvaluationRun",
    aliasName: RECHECK_UNION_ALIAS,
    expectedBranches: RECHECK_UNION_BRANCHES,
    problems,
    description: "（复测预览/复测任务联合）",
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
  validateScopeAndExactRefs(contract, "基线工件", problems, { checkScope: true });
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
  validateFrontendUnionAndApiReturns(sourceFile, problems);

  if (live !== null) {
    validateResponseRefs(live, "live OpenAPI", problems, EXPECTED_RESPONSE_REFS, EXPECTED_UNION_REFS);
    validateScopeAndExactRefs(live, "live OpenAPI", problems, { checkScope: false });
    for (const pair of SCHEMA_PAIRS) compareBaselineObjectToLive(pair.schemaName, contract, live, problems);
    for (const schemaName of EXTRA_LIVE_SCHEMAS) compareBaselineObjectToLive(schemaName, contract, live, problems);
  }

  if (problems.length > 0) {
    console.error(`评测契约检查失败（${problems.length} 项）：`);
    for (const problem of problems) console.error(`- ${problem}`);
    console.error(
      `  基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}${live ? `；live OpenAPI：${displayPath(options.openapi)}` : ""}`,
    );
    process.exit(1);
  }

  const pairSummary = SCHEMA_PAIRS.slice(0, 6).map((pair) => `${pair.schemaName} ↔ ${pair.tsName}`).join("、");
  console.log(`评测契约检查通过：${pairSummary}等 ${SCHEMA_PAIRS.length} 组契约的必填性、类型、枚举/字面量、引用、数组、动态对象、嵌套对象与可空性一致。`);
  console.log(`  - 已比对基线依赖字段：${comparedTotal} 个`);
  console.log("  - 复测响应联合：EvaluationRecheckPreview | EvaluationRunSummary ↔ EvaluationRecheckResponse");
  console.log("  - 前端 API：核心 10 + 辅助 11 + 候选查询返回类型一致（含顶层数组 EvaluationBatch[]）");
  console.log(`  - 基线工件：${displayPath(options.contract)}；前端源码：${displayPath(options.source)}`);
  if (live) {
    console.log(`  - live OpenAPI 基线字段/响应引用核对通过（允许额外兼容字段）：${displayPath(options.openapi)}`);
  } else {
    console.log("  - 未提供 --openapi：仅核对基线工件 ↔ 前端；后端 live 字段由 pytest 传入 --openapi 核对");
  }
}

// 作为 CLI 直接运行时执行评测契约门禁；被其他模块 import 时只复用纯函数。
const isDirectCli = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (isDirectCli) {
  try {
    main();
  } catch (error) {
    if (error instanceof ContractError) {
      console.error(`评测契约检查失败：${error.message}`);
      process.exit(1);
    }
    console.error(`评测契约检查无法执行：${error?.stack || error}`);
    process.exit(2);
  }
}
