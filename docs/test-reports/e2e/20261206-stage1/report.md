# 阶段 1 隔离浏览器回归 · 分层复核与降级统一（2026-12-06 · HEAD `62c6b36` 代码）

**结论**：✅ **放行**。最新代码在隔离实例上通过 **API 断言 7 项 + 浏览器 DOM 点击 8 项**，覆盖用户点名的四个重点区域；未发现阻断性缺陷。生产部署前确认无活动任务后已重启（见 §5）。

## 环境

| 项 | 值 |
|---|---|
| 被测版本 | `62c6b36`（阶段 1 分层复核/降级统一/关联精确化 + RequirementsView 部分失败提示修复） |
| 隔离实例 | `127.0.0.1:8011`，数据库 = 生产库一致快照副本 `.tmp/e2e-stage1/stage1.db`（复制库内加合成数据，生产零污染） |
| LLM | 本地 mock（9778）：按 system prompt 特征分流四类任务；支持「首次失败、重试成功」fail-once（失败=400 BadRequest，立即收敛） |
| 浏览器 | Chrome 158 headless（`--no-sandbox`，本机沙箱限制所需），CDP 9223，1440×900，DOM 真实点击（截图证据） |
| 前端 | 最新 `npm run build` 产物 |

## 覆盖范围与结果

### 1. inferred/unknown 分层队列（R2）
- API：`GET /requirements?review_status=needs_review&reasoning_type=inferred` → 8 条全部 inferred；`unknown` → 99 条全部 unknown；非法值 400。**新分析产物**：explicit→draft、inferred→needs_review。
- 浏览器：需求页「仅看待复核」内点击「推断/信息不足」页签 → 页签激活、行数与 API 总数一致（截图 `01/02`）。
- 说明：旧资产不自动改写（存量 inferred/draft 不进队列），与「未经确认不算已审核」口径一致。

### 2. explicit 降级告警（R3）
- API：PRD v2/v3 重分析 → `requirements_skipped_degraded=1` + `explicit_degraded` 质量告警；需求「员工入职审批」保留 explicit、draft、未失效。
- 浏览器：需求页点击「AI 分析文档」触发 v3 分析 → 完成提示含「质量提示 1 条 + 保留上一轮明确依据」；切「全部」视图确认该需求仍为「明确」且无「已失效」标签（截图 `03/04`）。

### 3. 上游不确定阻止生成可执行用例（R8b）
- API：unknown 需求上的测试点生成用例 → 用例 `needs_review` + `upstream_uncertain` + `requirement_unknown`；执行筛选（approved）不含该用例。
- 浏览器：用例页深链查看 → 行内「待复核」标签（截图 `05`）。

### 4. 三条生成链失败/部分失败提示与重试（R1）
| 链 | 失败场景（API） | 重试（API） | 浏览器 UI |
|---|---|---|---|
| 接口测试点 | /flaky LLM 失败 → `partial_succeeded`，`llm_errors` 列出 `GET /flaky` | retry → `succeeded` | 文档中心点「生成测试点」→ 弹「部分接口 LLM 生成失败：GET /flaky + 可重试」；再次生成 → 成功（截图 `06/07`） |
| 接口用例 | 仅 flaky LLM 点 → 0 产出 → `failed`，error 含 LLM 明细 | retry → `succeeded`（to_insert=1） | 失败任务提示走全局错误提示；重试走 `POST /jobs/{id}/retry` |
| 需求测试点 | LLM 失败 + 模板点产出 → `partial_succeeded`（仅模板测试点） | retry → `succeeded` | 需求页行内「重新生成」（经生成前说明→二次确认）→ 弹「测试点生成部分完成：…仅模板测试点，可重新生成重试」（截图 `08`，本轮新增文案） |

## 过程中发现并修复

- **RequirementsView 需求测试点轮询未区分部分完成**：`pollTestpointJob` 对 `partial_succeeded` 也按成功提示——与本轮后端降级语义不一致。已修复：单条/批量均展示「部分完成 + 降级明细 + 可重试」（`62c6b36` 之后追加，本回归用修复后构建验证）。
- 浏览器脚本层面（非产品缺陷）：`--no-sandbox` 需显式开启；队列页签断言需以 API 总数为口径（列表「可信度」列对待复核项显示「待复核」而非依据类型）。

## 未覆盖/剩余风险

- 执行并发 429、执行动态超时、生成规划阶段进度的浏览器复现不在本轮重点清单（上一轮已做 API/单测覆盖，浏览器验证留待下次）。
- 生产实例上 mock 之外的真实 LLM 慢任务尚未观测（本轮 mock 毫秒级完成）。

## 证据

- 截图：`docs/test-reports/e2e/20261206-stage1/01..08*.png`
- API 断言明细：`docs/test-reports/e2e/20261206-stage1/api-results.json`
- 隔离脚本：`.tmp/e2e-stage1/{mock_llm.py,seed_api.py,browser_check.mjs,reset_and_seed.sh}`（临时目录，可随清理删除）

## 生产部署

- 部署前检查：运行中 AiJob=0、运行中执行=0，无活动任务。
- 已重启：旧进程 74721 → 新进程（venv python）监听 8000；`/health`、`/api/ping` 正常；前端为含分层队列/部分失败提示的最新构建。
