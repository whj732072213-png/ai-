// Web E2E 响应生成与只读检查。构建不重写基线，更新需显式 --write。
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { parseContractCli } from "./contracts/lib/cli.mjs";
import { loadOpenApiInputs, refName } from "./contracts/lib/openapi-schema.mjs";
import { parseTypeScriptSource } from "./contracts/lib/typescript-contract.mjs";

const dir = dirname(fileURLToPath(import.meta.url));
const fatal = message => { throw new Error(message); };
const defaults = {
  contract: join(dir, "contracts/e2e.openapi.json"),
  source: join(dir, "../src/api/e2e.ts"),
};

// 名称和路由独立锁定，防止类型相同的 approve / reject 等调用互换。
const bindings = {
  "get /api/e2e/environments/choices": "listE2eEnvironmentChoices",
  "get /api/e2e/environments": "listE2eEnvironments",
  "post /api/e2e/environments": "createE2eEnvironment",
  "get /api/e2e/environments/{env_id}": "getE2eEnvironment",
  "put /api/e2e/environments/{env_id}": "updateE2eEnvironment",
  "delete /api/e2e/environments/{env_id}": "deleteE2eEnvironment",
  "post /api/e2e/environments/{env_id}/test-connection": "testE2eEnvironmentConnection",
  "get /api/e2e/requirements/choices": "listE2eRequirementChoices",
  "get /api/e2e/scenarios/choices": "listE2eScenarioChoices",
  "get /api/e2e/scenarios": "listE2eScenarios",
  "post /api/e2e/scenarios": "createE2eScenario",
  "get /api/e2e/scenarios/{scenario_id}": "getE2eScenario",
  "put /api/e2e/scenarios/{scenario_id}": "updateE2eScenario",
  "delete /api/e2e/scenarios/{scenario_id}": "deleteE2eScenario",
  "post /api/e2e/scenarios/{scenario_id}/approve": "approveE2eScenario",
  "post /api/e2e/scenarios/{scenario_id}/reject": "rejectE2eScenario",
  "post /api/e2e/scenarios/{scenario_id}/clone": "cloneE2eScenario",
  "get /api/e2e/scenarios/{scenario_id}/history": "scenarioHistory",
  "post /api/e2e/scenarios/validate": "validateE2eScenario",
  "post /api/e2e/scenarios/bulk-review": "bulkReviewE2eScenarios",
  "get /api/e2e/suites/choices": "listE2eSuiteChoices",
  "get /api/e2e/suites": "listE2eSuites",
  "get /api/e2e/suites/{suite_id}/trend": "getE2eSuiteTrend",
  "get /api/e2e/suites/{suite_id}": "getE2eSuite",
  "post /api/e2e/suites": "createE2eSuite",
  "put /api/e2e/suites/{suite_id}": "updateE2eSuite",
  "delete /api/e2e/suites/{suite_id}": "deleteE2eSuite",
  "post /api/e2e/runs": "createE2eRun",
  "get /api/e2e/scenarios/{scenario_id}/preflight": "preflightE2eScenario",
  "get /api/e2e/runs/preflight": "preflightE2eRun",
  "get /api/e2e/runs": "listE2eRuns",
  "get /api/e2e/runs/{run_id}": "getE2eRun",
  "get /api/e2e/runs/{run_id}/status": "e2eRunStatus",
  "get /api/e2e/runs/{run_id}/steps": "e2eRunSteps",
  "get /api/e2e/runs/{run_id}/artifacts": "e2eRunArtifacts",
  "post /api/e2e/runs/{run_id}/cancel": "cancelE2eRun",
  "get /api/e2e/runs/{run_id}/retry-preflight": "preflightE2eRetry",
  "post /api/e2e/runs/{run_id}/retry": "retryE2eRun",
  "post /api/e2e/runs/{run_id}/analyze-failure": "analyzeE2eFailure",
  "post /api/e2e/source/scan": "scanE2eSource",
  "get /api/e2e/source/candidates": "listE2eSourceCandidates",
  "post /api/e2e/source/candidates/import": "importE2eCandidate",
  "get /api/e2e/source/config": "getE2eSourceConfig",
  "put /api/e2e/source/config": "saveE2eSourceConfig",
  "get /api/e2e/runs/stats": "e2eRunStats",
  "get /api/e2e/ownership/preview": "previewE2eOwnership",
  "post /api/e2e/ownership/assign": "assignE2eOwnership",
  "post /api/e2e/ai/generate-draft": "generateE2eDraft",
  "post /api/e2e/ai/generate-chain-draft": "generateE2eChainDraft",
  "post /api/e2e/ai/import-draft": "importE2eDraft",
  "post /api/e2e/ai/testcase-draft": "previewCaseDraft",
  "post /api/e2e/ai/testcase-drafts/import": "importCaseDrafts",
  "post /api/e2e/scenarios/{scenario_id}/probe": "probeE2eScenario",
  "get /api/e2e/scenarios/{scenario_id}/locator-checks": "listLocatorChecks",
  "get /api/e2e/runs/{run_id}/artifacts/{artifact_id}/download": "e2eArtifactUrl"
};

function operations(spec) {
  const result = {};
  for (const [path, methods] of Object.entries(spec.paths)) {
    if (!path.startsWith("/api/e2e/")) continue;
    for (const [method, operation] of Object.entries(methods)) {
      const key = method + " " + path;
      const content = operation.responses["200"].content;
      if (path.endsWith("/download")) {
        assert.deepEqual(content, { "application/octet-stream": { schema: { type: "string", format: "binary" } } }, key);
        result[key] = [];
      } else {
        assert.deepEqual(Object.keys(content), ["application/json"], key);
        const schema = content["application/json"].schema;
        const refs = schema.anyOf ?? [schema];
        result[key] = refs.map(item => refName(item.$ref) || fatal(key + " 缺少响应引用"));
        assert.equal(refs.length, key.endsWith("/testcase-drafts/import") ? 2 : 1, key);
      }
    }
  }
  assert.deepEqual(Object.keys(result).sort(), Object.keys(bindings).sort(), "Web E2E 路由或方法变化");
  return result;
}

function generate(spec, ops) {
  const schemas = spec.components.schemas;
  const used = new Set(Object.values(ops).flat());
  function field(node) {
    if (node.$ref) {
      const name = refName(node.$ref);
      if (!name || !schemas[name]) fatal("未解析的引用 " + node.$ref);
      used.add(name);
      return name === "E2EAction" ? "E2EStep" : name;
    }
    if (node.anyOf) return [...new Set(node.anyOf.map(field))].join(" | ");
    if (node.enum) return node.enum.map(x => JSON.stringify(x)).join(" | ");
    if (node.type === "array") return "Array<" + field(node.items) + ">";
    if (node.type === "object" && node.additionalProperties && !node.properties) {
      const value = node.additionalProperties === true ? "unknown" : field(node.additionalProperties);
      return "Record<string, " + value + ">";
    }
    if (Object.keys(node).length === 0) return "unknown"; // list[Any] 的元素
    return ({ integer: "number", number: "number", boolean: "boolean", string: "string", null: "null" })[node.type]
      ?? fatal("未支持的 Web 响应字段 " + JSON.stringify(node));
  }
  const declarations = [];
  let fields = 0;
  // Set 遍历也会处理 field 递归加入的依赖。
  for (const name of used) {
    const schema = schemas[name];
    if (!schema?.properties || schema.type !== "object") fatal("无效响应 " + name);
    const lines = Object.entries(schema.properties).map(([key, value]) => {
      fields++;
      const optional = schema.required?.includes(key) ? "" : "?";
      return "  " + key + optional + ": " + field(value) + ";";
    });
    declarations.push("export interface " + name + " {\n" + lines.join("\n") + "\n}");
  }
  const header = '// 由 check-e2e-contract.mjs --write 生成。动作参数沿用手写 DSL。\nimport type { E2EStep } from "./e2e";\n\n';
  return { text: header + declarations.sort().join("\n\n") + "\n", used, fields };
}

function checkClient(path, ops) {
  const source = parseTypeScriptSource(path, fatal);
  const functions = new Map();
  for (const statement of source.statements) {
    if (!ts.isVariableStatement(statement) ||
        !statement.modifiers?.some(m => m.kind === ts.SyntaxKind.ExportKeyword)) continue;
    for (const decl of statement.declarationList.declarations) {
      if (!ts.isArrowFunction(decl.initializer) || decl.type || decl.initializer.type) fatal("需直接导出带契约类型的 Web API 函数");
      functions.set(decl.name.text, decl.initializer.body);
    }
  }
  assert.equal(functions.size, Object.keys(bindings).length, "调用数量变化");
  for (const [key, name] of Object.entries(bindings)) {
    const [method, path] = key.split(" ");
    const body = functions.get(name) ?? fatal("缺少导出 " + name);
    if (path.endsWith("/download")) {
      assert.equal(body.getText(), "`/api/e2e/runs/\${runId}/artifacts/\${artifactId}/download`", name);
      continue;
    }
    const returns = ops[key].map(t => "Wire." + t).join("|");
    let call = body;
    if (ts.isAsExpression(body)) {
      assert.equal(body.type.getText().replace(/\s/g, ""), "Promise<" + returns + ">", name);
      call = body.expression;
      if (ts.isAsExpression(call) && call.type.kind === ts.SyntaxKind.UnknownKeyword) call = call.expression;
      assert(ts.isCallExpression(call) && call.expression.getText() === "http." + method, name + " HTTP 方法变化");
    } else {
      assert(ts.isCallExpression(call) && call.expression.getText() === "get" && method === "get", name);
      assert.equal(call.typeArguments?.[0]?.getText(), returns, name);
    }
    const url = call.arguments[0];
    const actual = ts.isStringLiteral(url) ? url.text : url.getText().slice(1, -1);
    const expected = path.slice(4).replace(/\{\w+\}/g, name === "getE2eSuiteTrend" ? "${suiteId}" : "${id}");
    assert.equal(actual, expected, name + " 地址变化");
  }
}

function main() {
  const args = process.argv.slice(2);
  const write = args.includes("--write");
  const options = parseContractCli(args.filter(a => a !== "--write"), { defaults, usageError: fatal });
  if (options.help) return console.log("check-e2e-contract.mjs [--contract 文件] [--source 文件] [--openapi 文件] [--write]");
  const { contract, live } = loadOpenApiInputs(options, fatal);
  const ops = operations(contract);
  const { text, used, fields } = generate(contract, ops);
  if (live) {
    assert.deepEqual(operations(live), ops, "Web 成功响应引用变化");
    for (const name of used) {
      // 比较原始 JSON 类型，保留 TS 中均表示为 number 的 integer/number 差异。
      const normalize = schema => JSON.parse(JSON.stringify(schema, (k, v) =>
        ["title", "description", "examples"].includes(k) && typeof v === "string" ? undefined : v));
      assert.deepEqual(normalize(live.components.schemas[name]), normalize(contract.components.schemas[name]), name);
    }
  }
  checkClient(options.source, ops);
  const output = join(dirname(options.source), "e2e.contract.ts");
  if (write) writeFileSync(output, text);
  if (readFileSync(output, "utf8") !== text) fatal("生成的 Web 响应类型与基线不一致，请核对后使用 --write");
  console.log("Web E2E 契约通过", Object.keys(bindings).length, "个操作", used.size, "个响应模型", fields, "个字段", live ? "含后端 OpenAPI" : "前端与基线");
}

try { main(); } catch (error) {
  console.error("Web E2E 契约失败", error.message);
  process.exitCode = 1;
}
