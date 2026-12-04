# Phase 2 执行中心实施计划（V1.1/V1.2 前端化）

| 项 | 内容 |
|---|---|
| 文档名称 | Phase 2 执行中心实施计划 |
| 版本 | v1（待确认） |
| 日期 | 2026-11-26 |
| 依据 | `docs/plans/01-产品需求总框架.md` 3.6 节、`docs/plans/02-V1.0产品需求与范围说明书.md`（V1.1+ 能力） |
| 状态 | ✅ 已实施（P2A–P2C，2026-11-26）；执行保持同步（决策 E1） |

---

## 0. 开源高 star 项目思路借鉴

| 借鉴来源 | 思路 | 落到本平台 |
|---|---|---|
| **HttpRunner**（4k+ star） | 三段式 `variables → request → extract → validate`；extract 从响应提取变量供后续接口使用；内置 HTML 报告 | V1.3「接口间数据传递」直接沿用 extract/validate 模型；用例 `request` 已含断言，未来加 `extract` 字段即可串联 |
| **Postman** | 环境 = 变量集合；Collection Runner 批量执行与迭代 | 环境管理已实现；执行中心对标 Runner（选环境→跑→看结果） |
| **Schemathesis** | 属性化 fuzz 生成变异用例 | 已集成（V1.1） |
| **Langfuse / LangSmith** | LLM 调用 trace 树、Prompt 版本管理、用户反馈标注（👍/👎）、成本统计 | V1.4「AI 失败分析/质量评估」：在现有 LlmCallLog 上补：结果评分字段、失败归因标签、用例生成后的人工通过率统计 |
| **DeepEval / RAGAS** | LLM 输出评测指标（G-Eval 等） | V1.4 可对 AI 生成的需求/测试点抽样打分，形成质量基线 |
| **Playwright Trace Viewer** | 执行过程可视回放 | V2.0 UI 自动化时借鉴 |
| **pytest-html / Allure** | 报告分层：概要 + 详情 + 附件 | 已用 Allure；执行中心页做概要列表，详情下钻到快照 |

**本阶段（P2A–P2C）吸收的核心思想**：
1. 执行中心 = Postman Runner 体验：选环境 → 执行 → 实时状态 → 结果下钻（快照即"请求响应回放"）。
2. 执行异步化采用"任务即记录"：Execution 本身就是任务状态机（queued→running→completed/failed），前端轮询，不引入队列。
3. 用例请求结构向 HttpRunner 对齐：现有 `request{mutation}` 已接近，V1.3 只需加 `extract` 与变量引用语法 `{{var}}`（与现有 `{{token}}` 替换机制一致）。

---

## 1. 目标与范围

| 阶段 | 内容 | 现状 |
|---|---|---|
| V1.0 | 项目/文档/需求分析/测试点/测试用例 | ✅ 完成（需求中心闭环 + 前端工作台 + 审核/导出/保护，379 测试） |
| V1.1 | OpenAPI 解析和 API 自动化脚本生成 | 🟡 后端完成；前端缺生成入口（仅 CLI/Swagger） |
| V1.2 | 自动化执行、日志和测试报告 | 🟡 后端 80%（执行/结果/Allure）；前端无执行中心与报告页；执行同步阻塞需改轮询 |
| V1.3+ | 场景编排/失败分析/UI 自动化 | ❌ 未开始 |

本阶段目标：**补齐 V1.1 前端入口 + V1.2 前端化**，让接口自动化从「上传 OpenAPI → 生成接口测试点/用例 → 审核 → 执行 → 查看结果」全链路可在页面完成。

---

## 1. 目标与范围

### 1.1 目标
用户可以在前端完成接口自动化全链路，不再依赖 CLI/Swagger。

### 1.2 范围
1. **文档中心补接口生成入口**：OpenAPI 文档 → 「生成接口测试点」→「生成接口用例」→ 审核（复用现有 `/documents/{id}/points|cases|approve|stats`）。
2. **环境管理页**：环境 CRUD（name/base_url/token/allow_hosts/timeout/max_response_bytes），复用 `GET/POST /environments`。
3. **执行中心页**：选择环境与等级 → 创建执行 → 轮询进度 → 查看结果（用例级状态/耗时/错误/请求响应快照）+ Allure 目录指引。
4. **执行异步化**：`POST /executions` 改为「创建即返回 + 后台执行 + 轮询」，前端不再阻塞等待（当前同步最长 600s）。
5. **pytest 脚本导出入口**（可选）：执行中心提供导出按钮（`POST /exports`）。

### 1.3 非目标（本阶段不做）
- 执行报告图表化（Allure 已覆盖，页面只做结果列表 + 目录指引）。
- 接口间数据传递/场景编排（V1.3）。
- AI 失败原因分析（V1.4）。
- 执行定时/批量环境（个人单用户，够用即可）。
- 环境 token 加密（沿用现状，标注技术债）。

---

## 2. 决策冻结表

| 编号 | 决策 | 推荐 | 说明 |
|---|---|---|---|
| E1 | 执行同步/异步 | **已改为支持后台执行（2026-12-02）**：`POST /executions` 支持 `wait:false` 后台子进程 + 前端轮询进度，`wait:true` 保留同步语义（决策 E1 已废止，见 docs/08 决策 1） | 长任务后台化与全平台一致 |
| E2 | 执行历史 | 新增 `GET /executions` 列表（分页倒序） | 轻量后端改动 |
| E3 | 接口生成入口位置 | 文档中心行内按钮（生成测试点/生成用例/查看统计） | 与需求侧入口风格一致 |
| E4 | 执行结果页 | 复用 `GET /executions/{id}` 现有结构，不新增聚合接口 | 最小改动 |
| E5 | 环境 token 展示 | 列表不回显明文（后端已有行为，确认即可） | 安全 |
| E6 | 并发执行限制 | 前端执行期间禁用按钮（同一时间只跑一个执行） | 个人工具够用 |

---

## 3. 后端改动

| 文件 | 改动 |
|---|---|
| `app/api/routes.py` | ① 新增 `GET /executions` 列表（分页倒序，返回 execution 概要 + 环境名）；② 环境 CRUD 已有，确认 token 不回显；③ `POST /executions` 保持同步不变 |
| 测试 | `tests/test_execution_api.py` 新增：列表接口分页/倒序；同步执行链路（本地 http server + approved 用例 → 创建执行 → 结果落库，mock 子进程汇总路径） |

---

## 4. 前端改动

| 文件 | 改动 |
|---|---|
| `src/api/environments.ts`（新） | 环境 CRUD |
| `src/api/executions.ts`（新） | 创建执行（timeout 660s）/历史列表/详情/导出脚本 |
| `src/views/DocumentsView.vue` | 行内按钮：生成测试点/生成用例（仅 doc_type=openapi 显示） |
| `src/views/EnvironmentsView.vue`（新） | 环境管理页（表格 + 表单对话框） |
| `src/views/ExecutionsView.vue`（新） | 执行中心：环境选择 + 等级多选 + 执行（同步 loading + 提示耗时）→ 完成后展示结果；历史列表；详情抽屉（结果表 + 快照折叠 + Allure 指引） |
| `src/router/routes.ts` | 新增菜单：环境管理（`/environments`）、执行中心（`/executions`） |

---

## 5. 测试计划

| 测试 | 覆盖 |
|---|---|
| `tests/test_execution_api.py` | 执行历史列表分页/倒序；同步执行链路（本地 http server + approved 接口用例 → POST /executions → 结果落库与汇总正确；mock 子进程执行部分） |
| 回归 | 全量 pytest 379+ 全绿；前端 `npm run build` 通过 |

Mock 策略：执行目标用本地 `http.server`（参照 `tests/e2e.py` 的 Handler）；LLM 沿用 `test_e2e_flows.py` 的 mock。

---

## 6. 交付批次与 DOD

| 批次 | 内容 | DOD |
|---|---|---|
| P2A | 环境管理页（前端 + 确认 token 不回显） | 环境 CRUD 可用；build 通过 |
| P2B | `GET /executions` 历史列表接口 + 测试 | test_execution_api 全绿 |
| P2C | 执行中心页（同步执行/历史/结果/Allure 指引）+ 文档中心接口生成入口 | 执行链路可跑通；build 通过 |
| P2D | 文档更新（05 使用说明/04 交接/06 迭代记录）+ 全量回归 | 379+ 全绿；文档同步 |

每批完成后按 `AGENTS.md` 硬约束回归并记录。

---

## 7. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 后台线程与请求 db session 冲突 | 后台任务自建 `SessionLocal`，不传递请求 session |
| 执行子进程并发（重复点击创建） | execution 状态幂等：仅 running→completed 一次汇总；前端防重复提交 |
| 轮询接口无鉴权被频繁调用 | 单用户本地工具，可接受 |
| 大响应快照撑大页面 | 快照已截断（response 2000 字符/大小上限），前端折叠展示 |

---

## 8. 验收对照（总框架 3.6）

| 总框架要求 | 本阶段 |
|---|---|
| OpenAPI 文档解析和接口管理 | 已有；前端补生成入口 |
| API 测试点及自动化脚本生成 | 已有；前端补入口 + 导出按钮 |
| 请求参数、请求头和认证配置 | 环境管理（base_url/token/allow_hosts） |
| 响应结果及 JSON Schema 校验 | 已有（执行器）；结果页展示 |
| 测试环境管理 | P2A |
| 执行任务创建和批量执行 | P2B/P2C |
| 执行状态、日志、请求响应和断言结果查看 | P2C 结果页 |
| 执行报告及历史记录查询 | P2C 列表 + Allure 指引 |

---

## 9. 变更记录

| 版本 | 日期 | 说明 |
|---|---|---|
| v1 | 2026-11-26 | 初稿（决策 E1 调整为保持同步执行） |
| v1.1 | 2026-11-26 | P2A–P2C 实施完成：环境管理页、执行中心页、文档中心生成入口、`GET /executions`；修复接口用例/测试点 project_id 继承；迁移 0008；pytest 127 passed + 端到端自测 15 步通过 |
