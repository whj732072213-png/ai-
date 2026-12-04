# V1.0 验收 · 浏览器全量 UI 走查报告

- **日期**：2026-12-04
- **环境**：隔离验收实例 `http://127.0.0.1:8012`（FastAPI + Vue SPA 同源，独立验收库；生产实例 8000 全程未连接）
- **方法**：Chrome headless=new（158.0.8127.108）经 CDP 9222 驱动，1440×900，`Network.setCacheDisabled` 强制禁缓存；每页 = 导航 → 等待渲染 → 收集 JS console error / 未捕获异常 / ≥400 响应（含响应体摘要）/ 加载失败事件 → 截图 → 断言关键元素。**全程只读**：未点击任何写操作按钮（保存配置、测试连接、审核提交、生成、删除一律未点），未修改任何产品代码。
- **验收数据**：项目 id=3「V1.0验收-人资12041214」（741 需求 / 726 测试点 / 26 用例）与 id=4「V1.0验收-支付12041214」；质量报告 id=9；评测任务 id=1–4；执行记录 id=1–3。
- **结论**：**有条件放行**（P0=0，P1=0；P2=1 展示缺陷 + 4 个观察项，均不阻断主链路；P2-1 对应验收清单项「接口用例详情：请求/断言展示」需产品确认口径）。

## 环境与过程声明

- 忽略规则：`/api/ping` 与静态资源 404（favicon 等）不计入失败网络请求；本次走查两者均未出现。
- 布局细粒度目检：执行模型无图像输入，肉眼级布局比对未做（标注「未目检」）；替代校验 = 每张截图像素统计（非空白、颜色数 >1000）+ 关键文本断言 + 截图留证。27 张截图全部为有效渲染页（1440×900，无白屏风险）。
- 原始证据：`screenshots/*.png`（27 张）、`evidence.json`（每页断言结果、console/网络事件、API 参数与计数）。

## 逐页走查结果

| # | 页面 | 检查项 | 结果 | 截图 | 说明 |
|---|---|---|---|---|---|
| 1 | 工作台 `/` | 概览卡片、最近操作、下一步 | ✅ | [01-dashboard.png](screenshots/01-dashboard.png) | 10 张 el-card 渲染；「下一步 / 最近执行 / 最近操作（审核审计）/ 最近项目」四区块齐全 |
| 2 | 项目管理 `/projects` | 项目列表 | ✅ | [02-projects.png](screenshots/02-projects.png) | 4 行：V1.0验收-人资 / 支付、示例-商城 / 人资 |
| 3 | 文档中心 `/documents` | 列表、类型列、诊断入口 | ✅ | [03-documents.png](screenshots/03-documents.png) [04-document-diagnosis.png](screenshots/04-document-diagnosis.png) | 2 个文档；行内「版本」→ 抽屉「查看」→「诊断报告」正常展开（诊断 JSON + 解析结果 + 原文） |
| 4 | AI 需求分析 `/requirements` | 默认「仅看待复核」减负视图 | ✅ | [05a-requirement-list.png](screenshots/05a-requirement-list.png) | 按钮文案「仅看待复核 ✓」+ 提示条「当前仅显示「待复核」…」存在；默认列出待复核条目 |
| 4b | 同上 | 切换「全部」 | ✅ | [05b-requirement-all-project3.png](screenshots/05b-requirement-all-project3.png) | 点击后提示条消失，进入全部视图 |
| 4c | 同上 | 按项目过滤 project_id=3 | ✅ | 同上 | 下拉选择「V1.0验收-人资」后列表刷新，分页「共 741 条」与验收数据一致 |
| 4d | 同上 | 需求详情抽屉 | ✅ | [05c-requirement-detail.png](screenshots/05c-requirement-detail.png) | 可信度摘要 alert、业务规则表（规则/类型/明确/待确认/证据列）、需求证据、待澄清/质疑点、「通过并锁定」「驳回」按钮全部存在 |
| 5 | 测试点管理 `/testpoints?project_id=3` | 列表、详情抽屉 | ✅ | [06a-testpoints.png](screenshots/06a-testpoints.png) [06b-testpoint-detail.png](screenshots/06b-testpoint-detail.png) | 列表 20 行/页（共 726）；详情抽屉含标题/来源/依据/描述/预期行为/关联业务规则/来源证据与「通过并锁定 / 驳回 / 编辑」 |
| 6 | 测试用例管理 `/testcases?project_id=3` | 功能用例列表 | ✅ | [07a-testcase-functional.png](screenshots/07a-testcase-functional.png) | 默认「待复核」筛选下 6 行（功能用例全量 14）；类型列、版本列、导出 Excel 按钮存在 |
| 6b | 同上 | 功能用例详情 | ✅ | [07b-testcase-functional-detail.png](screenshots/07b-testcase-functional-detail.png) | 测试步骤/预期结果编辑区、依据业务规则、来源证据时间线、版本历史（含回滚入口）齐全 |
| 6c | 同上 | 接口用例列表 | ✅ | [07c-testcase-api.png](screenshots/07c-testcase-api.png) | 切换到「接口用例」正常，待复核 1 行（全量 12） |
| 6d | 同上 | 接口用例详情：请求/断言展示 | ❌ | [07d-testcase-api-detail.png](screenshots/07d-testcase-api-detail.png) | **缺陷 P2-1**：抽屉未渲染 request/assertions（API 返回中有 method/path/headers/query/body 与 3 条断言），仅显示测试步骤/测试数据/预期结果编辑框（本例均为空）；「断言」字样只出现在质量提示文案中。详见发现汇总 |
| 7 | AI 评测中心 `/evaluations` | 概览 + 任务列表 | ✅ | [08a-evaluations.png](screenshots/08a-evaluations.png) [08b-evaluation-tasks.png](screenshots/08b-evaluation-tasks.png) | 概览卡（累计评测任务/累计样本/最近任务状态）；「评测任务」页签选项目 3 后列出 4 个已完成任务（含 执行评测/查看报告/详情 操作） |
| 7b | 同上 | 金标数据集页签 | ✅ | [08c-evaluation-datasets.png](screenshots/08c-evaluation-datasets.png) | 项目 3 下列出 2 个数据集（验收金标-人资 等，各 5 样本） |
| 7c | 同上 | 任务 run 详情（id=4） | ✅ | [08d-evaluation-run4.png](screenshots/08d-evaluation-run4.png) | 指标明细表（含「金标对照一致率」80%）、问题分布、样本结果表（结果/问题中文差异码/复核列） |
| 7d | 同上 | 样本详情（金标对照 + 人工复核） | ✅ | [08e-evaluation-sample.png](screenshots/08e-evaluation-sample.png) | 规则结果表（status=失败 + 差异码中文标签「预期结果与金标不一致」）、人工复核 radio（认可结论/标记误报/标记漏报/需补充需求信息）+「保存复核」按钮（未点击） |
| 8 | 环境管理 `/environments` | 环境列表 | ✅ | [09-environments.png](screenshots/09-environments.png) | 3 个环境：e2e-mock-hr、e2e-mock-hr-full、e2e-mock-hr-empty |
| 9 | 执行中心 `/executions` | 记录列表 + exec 详情 | ✅ | [10a-executions.png](screenshots/10a-executions.png) [10b-execution-detail.png](screenshots/10b-execution-detail.png) [10c-execution-snapshot.png](screenshots/10c-execution-snapshot.png) | 3 条执行记录；详情抽屉用例级结果表（用例/结果/等级/耗时/错误信息/快照）14 行，失败原因展示；行内「查看」弹请求/响应快照对话框 |
| 10 | 质量检查 `/quality` | 报告列表 + 报告 id=9 详情 | ✅ | [11a-quality.png](screenshots/11a-quality.png) [11b-quality-report9.png](screenshots/11b-quality-report9.png) | 9 份历史报告；报告 9：总体状态 alert「待优化（0 阻断 · 794 警告 · 23 通过）」、分节评分卡（需求 50 / 测试点 100 / 测试用例 100）、关联率、疑似遗漏、问题明细 853 条 |
| 10b | 同上 | 问题列表筛选 | ✅ | [11c-quality-filter.png](screenshots/11c-quality-filter.png) | 等级筛选「阻断」→ 共 0 条，与 failed_count=0 一致 |
| 11 | AI 配置 `/ai-config` | 模型表单存在 | ✅ | [12-ai-config.png](screenshots/12-ai-config.png) | 供应商/Base URL/模型名/API Key/Temperature/Embedding 模型 + 保存配置/测试连接按钮存在；**未点击「测试连接」**（避免真实 LLM 调用），未修改任何配置 |
| 12 | 兜底路由 `/not-exist-xyz` | 404 页而非空白 | ✅ | [13-notfound.png](screenshots/13-notfound.png) | 标题「页面不存在 · AI 自动化测试平台」，el-result 404 +「返回工作台」按钮 |

## 全程监控汇总

- **JS console error**：0 条（含来源文件维度，全 12 个页面上下文 + 全部抽屉/弹窗交互）
- **未捕获异常（Runtime.exceptionThrown）**：0 条
- **≥400 的 XHR/fetch 响应**：0 个（`/api/ping` 与静态资源 404 忽略项本次均未出现）
- **网络加载失败（loadingFailed）**：0 个
- **白屏/空渲染**：无（27 张截图全部为有效渲染内容）

---

## 发现汇总

### P0（白屏/崩溃/主链路阻断）
无。

### P1（功能错误）
无。

### P2（展示瑕疵）

**P2-1 · 接口用例详情抽屉不展示「请求/断言」结构化内容**——**✅ 已修复（2026-12-04 走查后小修）**
- 页面：测试用例管理 `/testcases?project_id=3&case_type=api` → 行内「详情」
- 复现路径：接口用例列表 → 详情 → 抽屉仅见 标题/优先级/前置条件/测试步骤/测试数据/预期结果 编辑区 + 版本历史；用例 #203 的 `request`（GET /v1/org/units、headers、query rootCode=ROOT_001）与 `assertions`（status_code=200、jsonpath $.data、contains ROOT_001）在 API 响应中存在但 UI 未渲染；抽屉中「断言」字样仅出现在质量提示「断言字段「$.data」未在文档声明…」里。
- 截图：[07d-testcase-api-detail.png](screenshots/07d-testcase-api-detail.png)（修复前）；证据：`evidence.json` 中 `api_detail.drawer_text`。
- 影响：用户无法在用例详情页核对接口请求与断言（验收清单「接口用例详情：请求/断言展示」❌）。
- **修复**：`TestcasesView.vue` 详情抽屉为接口用例新增「接口请求」描述区（方法/路径/路径参数/Query/Headers/请求体）与「断言」表（类型/路径/期望值）；`api/testcases.ts` 接口补 `request/assertions` 字段。前端 build 通过（含 vue-tsc）；修复后 CDP 复核见 `screenshots/14-api-detail-fixed.png` 与证据 `evidence-fixed.json`。

### 观察项（人工口径已处置，2026-12-04 拍板）

1. **金标对照 verdict 未呈现**：样本详情「规则结果」表展示 status（通过/失败/待复核）与差异码中文标签（如「预期结果与金标不一致」），但 API 中的 verdict 枚举（exact_match / critical_missing）未在任何 UI 元素渲染（搜索前端模板无 verdict 展示）。证据：08e 截图 + run4 样本 16 API 数据（status=failed, verdict=critical_missing, issues=[expected_changed]）。**口径：V1.0 接受现有中文结果与差异说明；内部枚举展示列入 V1.1。**
2. **默认项目为列表首项**：需求分析与评测中心默认项目 = API 首个项目「V1.0验收-支付」（id=4）而非验收主项目人资；评测概览在默认项目下显示空任务列表（有正确空态文案「当前还没有评测记录…」），需手动切换项目。**口径：V1.0 接受；选择器与空状态清晰即可。**
3. **质量报告明细行数与检查计数口径不同**：报告 id=9 检查计数 817（23 通过 + 794 警告），问题明细 853 行（845 警告 + 8 提示）。明细行与检查非一一对应（一个检查可产生多行或提示级补充项），界面未标注换算口径。**口径：按「对象级统计」与「问题明细」两种口径理解，后续补充说明文案。**
4. **列表默认「待复核」减负筛选**：需求/用例列表默认只显示待复核（需求页有明确提示条与切换按钮，用例页为同类设计）。**口径：人工确认用例页已有提示条，本观察项关闭。**

## 未验证项

- 细粒度布局目检（像素级对齐/遮挡）：执行模型无图像输入，标注「未目检」；已用像素统计 + 文本断言 + 截图留证（27 张截图可人工复核）。
- 写操作链路（审核提交、生成测试点/用例、执行、保存配置、测试连接等）：本次为只读走查，按要求未执行，避免真实 LLM 调用与数据变更。
- 生产实例 8000：全程未连接、未截图。
