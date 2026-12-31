# 契约检查公共核心（`frontend/scripts/contracts/lib/`）

> 2026-12-17 方案85 / 方案B 局部提取产物；同日 A2-3A 评测中心核心契约首次以「薄检查器 + 域配置」接入。
> 仅服务 A2 契约检查工具与后续契约组；不包含业务模块。A1 任务检查器保持独立冻结，不使用本目录；测试辅助公共化延后二期。

## 1. 模块与职责

| 文件 | 职责 | 对外导出（主要） |
|---|---|---|
| `openapi-schema.mjs` | OpenAPI 工件读取/顶层校验；`$ref` 解析；schema 指纹、TS 期望归一化、必填集合；基线↔live 兼容比较 | `ContractError`、`isPlainObject`、`loadJsonFile`、`loadOpenApiInputs`、`refName`、`resolveRef`、`schemaFingerprint`、`expectedFromSchema`、`requiredSet`、`compareBaselineObjectToLive` |
| `typescript-contract.mjs` | TS 源码读取与语法校验；接口/别名/函数定位；联合展开与类型分类；接口字段解析；字段/数组/动态对象比较；Promise 返回类型提取 | `parseTypeScriptSource`、`findInterface`、`findTypeAlias`、`findFunction`、`flattenUnion`、`classifyTsType`、`parseInterfaceFields`、`compareFieldToExpected`、`compareBaselineSchemaToFrontend`、`promiseReturnTypeNames` |
| `response-contract.mjs` | 路径响应 `$ref`/联合校验；前端联合别名与 API 返回类型校验；`refsInSchema` 支持直接 `$ref`、`anyOf/oneOf`、数组 `items`、对象 `properties`/`additionalProperties` | `responseSchema`、`refsInSchema`、`validateResponseRefs`、`validateUnionAlias`、`validateExactApiReturns`、`validateAliasOrUnionApiReturn` |
| `cli.mjs` | 通用参数解析（`--contract/--source/--openapi/--help`，缺失路径/未知参数由检查器 `usageError` 处理）；相对 cwd 路径显示 | `parseContractCli`、`displayPath` |

**不在公共核心**：schema↔TS 名称映射、路径/响应引用表、联合分支、API 返回表、错误-only schema 列表、成功/失败摘要文案、CLI 默认路径、致命错误前缀、业务特殊规则。这些必须留在对应检查器或其配置中。

## 2. 依赖方向（单向、无环）

```
node:fs / node:path / typescript
        ↑
openapi-schema.mjs ← typescript-contract.mjs ← response-contract.mjs
        ↑                      ↑
        └──────────── cli.mjs（仅 node:path，独立）
        ↑
check-project-contract.mjs（+ 项目域配置）   check-execution-contract.mjs（+ 执行域配置）   check-evaluation-contract.mjs（+ 评测域配置）
```

- 公共核心**不导入**任何检查器或 `frontend/src` 业务模块；`cli.mjs` 独立。
- 执行检查器不再导入项目检查器；A2 两检查器可独立运行；A1 不导入本目录。
- 项目检查器保留原有 20 个导出（含默认项目映射/响应引用表的兼容包装），供既有外部引用；执行检查器直接使用核心默认（同名映射）；评测检查器仅导入核心，不复制解析/比较逻辑。
- 无循环依赖；`node_modules/typescript` 为既有依赖，无新增 npm/pip 依赖。

## 3. 业务检查器最小接入步骤（A2-3A 评测中心已按此落地，供后续组复用）

1. **模型与基线**：为新增/重点修改的 JSON 接口补明确响应模型与 `$ref`；扩展 `scripts/export-project-contract.py` 支持新 `--group` 导出基线工件。已有内联对象保持兼容，不为抽取工具改正式响应结构。
   - A2-3A 落地：`backend/app/schemas/evaluations.py`、`--group evaluation` → `frontend/scripts/contracts/evaluations.openapi.json`（9 paths / 10 ops / 28 schemas；A2-3B 接口不纳入）。
2. **新建检查器**（A2-3A 已落地 `frontend/scripts/check-evaluation-contract.mjs`）：仅写域配置 + 主流程，导入公共核心：
   ```js
   import { displayPath, parseContractCli } from "./contracts/lib/cli.mjs";
   import {
     ContractError, compareBaselineObjectToLive, isPlainObject, loadOpenApiInputs,
   } from "./contracts/lib/openapi-schema.mjs";
   import {
     validateResponseRefs, validateUnionAlias, validateExactApiReturns,
     validateAliasOrUnionApiReturn,
   } from "./contracts/lib/response-contract.mjs";
   import {
     compareBaselineSchemaToFrontend, findInterface, parseInterfaceFields, parseTypeScriptSource,
   } from "./contracts/lib/typescript-contract.mjs";
   // 本模块配置：SCHEMA_PAIRS、TS_NAME_BY_SCHEMA、EXPECTED_RESPONSE_REFS、EXPECTED_UNION_REFS、EXACT_API_RETURNS...
   // 复用 main 编排：loadOpenApiInputs → validateResponseRefs → pairs 循环 →
   //   validateUnionAlias/validateExactApiReturns/validateAliasOrUnionApiReturn → live 对比 → 输出/退出码。
   ```
   可复制 `check-project-contract.mjs` 的薄主流程并把域配置替换为新域；不要复制核心解析/比较逻辑。评测检查器仅保留 25 组 schema↔TS 映射、10 端点响应/错误引用、复测联合、9 个精确 API 返回+1 个联合返回、错误-only schema、精确范围/非联合响应无额外分支校验与摘要。
3. **台前门禁**：确认 `frontend/package.json` 的 `check:node` 与 `npm run build` 顺序加入新检查脚本；默认工件路径与 `--source` 指向本组文件。
   - A2-3A 落地：`check:evaluation-contract` 接在 `check:execution-contract` 之后、`vue-tsc` 之前；A1/A2 既有门禁顺序与严格度不变。
4. **测试**：新增本组契约测试（参考 `backend/tests/test_evaluation_contract.py` 的 live 兼容新增 + 22 项变异 + 错误定位，以及 A2 Golden 对照）；先保存接入前行为基线，再接入核心；保持错误定位到 `模块.字段` 与退出码 0/1/2。
   - A2-3A 未新增独立 Golden：评测检查器首次落地，以 `test_evaluation_contract.py` 的 live/兼容新增/22 项变异与新旧响应对比为行为基线；A2 既有 34 例 Golden 保持逐字节不变。
5. **A2 之外模块**：不改动项目/执行检查器配置与基线；执行检查器不反向依赖项目检查器。

**顶层数组响应**：公共核心已支持数组 schema 的期望归一化（`expectedFromSchema`）与 `refsInSchema` 的 `items` 递归，`validateResponseRefs` 可按 `items.$ref` 校验顶层数组响应，**无需也不得**为了检查工具把数组接口改成分页/包装对象。当前 A2 两检查器仍只比较对象契约；未来模块若为顶层数组响应，前端类型比较需在核心新增数组顶层比较入口（以 `expectedFromSchema`/`classifyTsType` 为基础，保持错误定位），不在本批预建空实现。

**前端专属字段**：优先放独立 ViewModel；确需留在接口类型中的可选展示/兼容字段，必须显式登记例外及原因，并受校验；不得用 `any`、宽泛索引签名或全部可选化绕过字段检查。本批只确立策略，A2 现有严格度不变（前端多字段仍失败）。

**内联对象**：新增/重点修改 JSON 接口优先响应模型 + `$ref`；已有内联对象保持兼容，不因抽取核心修改正式业务响应结构；内联对象字段比较不属本批核心范围。A2-3A 将报告/证据/样本子对象全部建模为命名模型 + `$ref`（JSON 形状不变），未扩展内联对象比较。

**非 JSON 接口**：文件下载、二进制、流式响应不纳入 JSON Schema 跨端字段检查；后续接入必须单独验证 HTTP 状态码、Content-Type、Content-Disposition（适用时）、文件内容/下载/流式协议、错误响应、访问范围与敏感信息保护；排除 JSON 检查不免除测试。

## 4. 行为基线与回归

- Golden：`backend/tests/contract_core_golden.json`（重构前生成，含 34 用例：项目 16、执行 18；覆盖正确通过、必填/类型/可空/必填性/枚举字面量/联合/嵌套/数组/$ref/API 返回/兼容新增/动态字段/索引签名/错误定位）。
- A2-3A 最小扩展（2026-12-17，真实评测契约需要）：
  * **数值联合**：`expectedFromSchema` 接受 `anyOf/oneOf` 仅由 `integer`/`number` 组成的数值联合，归一化为 `number`（用于 `progress` 保留 `0`/`0.0` 原表示）；一般字段联合仍明确失败。
  * **嵌套 map**：`compareFieldToExpected` 的 map 比较递归支持 `Record<string, Record<string, number>>`（用于 `not_applicable_reasons/skipped_reasons`）；any/标量 map 的行为与文案、A2 Golden 保持逐字节不变；其他 map 值形态仍明确失败。
  * 数组/内联对象/前端例外机制/顶层数组 TS 比较未扩展；A2-3A 额外以域配置收紧“精确 9 paths/10 ops + 非联合响应直接 `$ref`”（独立复核 P2-1，核心未改）；A2-3A 通过命名子模型（`$ref`）与现有 `$ref`/数组能力完成，未为工具改业务 JSON。
- 测试：`backend/tests/test_contract_core_golden.py`（当前 vs Golden；`CONTRACT_LEGACY_ROOT=<重构前快照>` 时三方对照）、`backend/tests/test_contract_core.py`（依赖方向/无环/导出/顶层数组/数值联合与嵌套 map/默认命令/help）、`backend/tests/test_evaluation_contract.py`（A2-3A 25 组契约 live/兼容新增/22 项变异/错误定位/10 接口行为）。
- 运行：
  ```bash
  # 当前 vs Golden
  cd backend && ./.venv/bin/python -m pytest tests/test_contract_core_golden.py tests/test_contract_core.py -q
  # 重构前后三方对照（重构前快照可为 git archive 到 /tmp；测试会在临时快照内链接当前 node_modules）
  CONTRACT_LEGACY_ROOT=/tmp/contract-legacy ./.venv/bin/python -m pytest tests/test_contract_core_golden.py -q
  # 仅重构前生成/更新基线（正常测试禁止）
  CONTRACT_GOLDEN_UPDATE=1 CONTRACT_GOLDEN_COMMIT=$(git rev-parse --short HEAD) ./.venv/bin/python -m pytest tests/test_contract_core_golden.py -q
  ```
- 既有命令、`npm run build` 门禁、基线工件、退出码、错误诊断、严格度保持不变；方案85证据见 `docs/test-reports/review/20261217-contract-core/`；A2-3A 证据见 `docs/test-reports/review/20261217-a2-3a-evaluations/`。
