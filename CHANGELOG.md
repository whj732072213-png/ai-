# CHANGELOG

> 记录每次迭代的功能新增、修改、修复及兼容性变化。
> 详细背景与决策见 `docs/06-迭代记录.md`；维护规则见 `docs/00-AI开发工程规范.md` 第五条。
> 基线（测试数）以 `backend && ./.venv/bin/python -m pytest tests -q` 实际输出为准。

## 2026-12-03 · P0 修复：测试点页「批量生成功能用例」422（事件对象顶掉参数）

**修复**
- 测试点页批量生成：模板 `@click="generateCases"` 把方法名直接绑给事件，Vue 会以 `MouseEvent` 调用，`ids ?? 勾选行` 采信了事件对象，请求体变成 `test_point_ids: {"isTrusted":...}`，后端 Pydantic 报 `test_point_ids: Input should be a valid list`。改为显式调用 `@click="generateCases()"`，并在函数内用 `Array.isArray` 防御（非数组一律回落到当前勾选行）。
- 新增构建期静态检查 `frontend/scripts/check-event-bindings.mjs`：扫描 `.vue`，禁止把带参数的方法直接绑给 `@click`；已接入 `npm run build`（先跑 `check:handlers`，失败阻断构建）。当前全前端仅历史这一处命中。
- 行内「生成用例」（`@click="generateCases([row.id])"`）行为不变。

**兼容性说明**：纯前端修复，无 API/数据库/数据变化；后端接口契约不变。`npm run build` 多一步静态检查（无新增依赖）。

**基线**：pytest **472 passed**；`npm run build` 通过；headless Chrome + CDP 真实点击验证：修复前请求体为事件对象，修复后为 `[19,18,17,16,80]` 且无错误提示。

---

## 2026-12-03 · 全文档口径核查 + 文档目录架构（docs/13）

**修改（纯文档，无代码/数据库/接口变化）**
- 数字漂移修正：docs/08 代码地图（29→30 表、89→95 端点）、docs/04 端点 94/89→95。
- 缺陷状态如实化：defect-list 修复进展表——DEF-012 ✅（A1）、DEF-013/017 🟡 部分、DEF-004/007 补验收/待优化标注。
- 新增 `docs/13-文档目录与维护指南.md`：目录全景 / 单一事实来源映射 / 防漂移口径 / 维护规则；docs/10 §12 导航归并至 13。

**基线**：pytest 472 passed（不变）；前端 build 通过。

---

## 2026-12-03 · 文档目录去重（docs/10 指针化 + 数字漂移修正）

**修改（纯文档，无代码/数据库/接口变化）**
- `docs/10` 瘦身：数据模型/API 总览/异步模型/不变量摘要改为「速记 + 权威指针」（权威=04/05/08），功能矩阵补可信度升级 A1/A2/A3/B2/C1/C2 落点。
- `docs/01` §3 增加现状指针（实现矩阵见 10、V1.0 明细见 02）。
- 数字漂移修正（以代码为准）：表数 29→30、端点数 94→95、docs/10 基线 400→472、迁移版本统一 0015。

**基线**：pytest 472 passed（不变）；前端 build 通过。

---

## 2026-12-03 · 验证轮：真实实例冒烟 + C1 合并吞点修复 + 目录精简与验证手册

**修复**
- **C1 集成缺陷（冒烟发现）**：接口测试点 `_merge` 按「spec+请求体」签名去重，业务错误码点与正向点请求相同被合并吞掉，真实路径业务码断言点生成为 0。最小修复：`category=business_error` 的点跳过合并去重；补 `generate_and_store` 真实编排路径回归断言。

**验证**
- 生产库快照副本 + 隔离端口 8011 真实实例冒烟 **25/25 通过**：老链路（列表/质量检查/待复核门禁/OpenAPI 接口链）零回归；新能力（`trace` 字段兼容、`evidence_support`、真实 LLM 下 `coverage_plan`、错误码结构化 + 业务码断言点）真实验证。脚本存档 `docs/test-reports/evidence/20261203-smoke-verify.py`。

**文档**
- 新增 `docs/12-核心处理链路可信度升级-人工验证手册.md`（逐项人工验证清单 + 边验证边小修复协作约束）。
- 目录精简：`docs/03/07/09`（已实施阶段计划）移入 `docs/archive/`；删除过期评审快照 tar.gz；README/02/10 索引与基线同步（README 基线 3400→472 漂移修正）。

**兼容性说明**：仅 `_merge` 一处行为修正（业务错误码点保留独立）；无数据库迁移、无接口变化。

**基线**：pytest **472 passed**；前端 `npm run build` 通过。

---

## 2026-12-03 · 需求→测试点/用例下游导航

**新增**
- **需求列表「下游」可点击**：`测试点 N / 用例 N` 为蓝色链接，点击带 `project_id + requirement_id` 跳到测试点/用例页并自动按该需求过滤；`N=0` 置灰并提示「尚未生成」。
- **需求详情查看入口**：详情抽屉增加「查看测试点（N）/ 查看用例（N）」按钮，与 AI 评审同区。
- **`GET /api/requirements?ids=1,2`**：按 ID 批量取需求（逗号分隔，非法 `400`），用于深链下拉选项补齐。

**修复**
- **大项目深链丢筛选**：测试点/用例页只加载项目前 500 条需求做下拉选项，目标需求不在其中时旧逻辑会清空筛选；现按 `ids` 单独补齐，深链稳定生效。

**兼容性说明**：`ids` 为纯新增查询参数，不影响既有入参；测试点页 `requirement_id` 与 `requirement_ids` 并存；用例页单值 `requirement_id` 保持原语义。无数据库迁移、无既有 API 破坏。

**基线**：pytest **472 passed**（470 + 2 API 测试）；前端 `npm run build` 通过；真实服务重启后已用 `ids=38,108`、`requirement_id=38` 验证。

---

## 2026-12-03 · 需求页测试点生成按钮状态化与二次确认

**修改**
- **按钮状态化**：需求已生成测试点时，行内按钮由「生成测试点」变为「重新生成」（warning 色），`title` 显示已生成条数与保护范围；再次点击先弹二次确认，避免重复点击无感覆盖与重复 LLM 消耗。
- **批量同样确认**：所选需求中含已有测试点时，批量生成前先二次确认。
- **保护语义不变**：确认后仅更新未锁定/未人工编辑的测试点；已通过/已驳回/人工编辑资产受保护；同指纹更新不重复新增。

**兼容性说明**：纯前端 UI 交互修改，不改后端、数据库与 API。未直接置灰按钮——需求页是当前唯一测试点生成入口，置灰会失去「重新生成」能力；若需彻底禁用需先迁移重新生成入口。

**基线**：pytest **470 passed**（无后端改动）；前端 `npm run build` 通过。

---

## 2026-12-03 · 需求页生成测试点后的状态/计数误导修复

**修复**
- **生成后下游计数不刷新**：单条/批量生成测试点成功后自动重新加载需求列表，「下游：测试点 N」立即更新，无需手动刷新。
- **无效筛选项**：移除「AI 需求分析」审核状态筛选中的「已生成」——后端不会把需求置为该状态，选中后始终为空列表。
- **语义提示**：「下游」表头增加 tooltip，明确生成测试点/用例不会改变需求的审核状态。

**兼容性说明**：前端 UI 修复 + 1 条后端回归测试，不改后端状态机、数据库与 API；需求审核状态仍只按 draft/needs_review/approved/rejected 流转。

**基线**：pytest **470 passed**（469 + 1 回归）；前端 `npm run build` 通过。

**遗留**：测试点页/用例页的「已生成」筛选同样无数据来源，后续可一并移除。

---

## 2026-12-03 · 核心处理链路可信度升级 Phase B/C（方向二覆盖规划 + 方向三可执行性校验）

**新增**
- **B2 生成前覆盖规划**：`app/testpoint/coverage_plan.py`——生成前按「规则×维度（正/反/边界/状态/权限/幂等）」计算缺口清单（确定性关键字 + 已有覆盖回填；LLM 中文分类与模板英文分类读取期归一映射），注入生成提示，生成后同算法回算未解决缺口写入 `stats.coverage_plan`；不落库、不阻断。
- **C1 断言字段白名单**：`app/casegen/assertion_guard.py`——LLM 接口用例 jsonpath 断言字段必须来自响应 schema / 业务码字段约定；未声明字段标 needs_review（`assertion_field_unverified`）+ 质量问题，不静默丢弃。

**修改**
- **C1 Word 接口错误码结构化**：`parsers/docx_api.py` 从错误码表提取 `security.business_error_codes` / `business_code_field`（纯 JSON 承载，无迁移；`error_codes` 口径合并兼容）；`testpoint/rules.py` 每条业务错误码生成一个「HTTP 200 + `$.code`=业务码」断言点（上限 10）。
- **C2 条件式预期门禁 + prompt_version 回填**：功能用例预期含条件分支（若/如果/或/可能/待确认等）→ needs_review + 质量问题；新生成功能用例 `prompt_version` 回填 `get_prompt_version()`。

**兼容性说明**：需求测试点生成响应新增 `stats.coverage_plan`（纯新增键）；接口用例新增 needs_review 触发条件与 `quality_issues` 键；docx 接口解析 security 新增 JSON 键；无数据库迁移、无接口破坏；前端仅需求页新增 1 行缺口提示。

**基线**：pytest **469 passed**（451 + 18 新增）；前端 `npm run build` 通过。

**遗留**：B2 维度定义与白名单放行规则待真实基准校准（试运行值）；Phase D 评测闭环为后续批次。

---

## 2026-12-03 · 核心处理链路可信度升级 Phase A（方向一：业务规则标准化与追溯）

> 定位：**平台核心处理链路可信度升级**（非底层重构）。依据 `docs/11` 方案二轮修订；原则：最小改动、局部增强、可验证、可回滚；不重构、不破坏性迁移、不改 Prompt 体系/分节评分算法。

**新增**
- **A1 编号/章节追溯（DEF-012）**：`app/requirement/trace_refs.py`——确定性提取分块内 `R-/E-/S-` 规则编号与「第N章/表N/N.N.N」章节引用，按表格行映射到规则名（归一化包含 + 二元组 Dice 兜底，容忍 LLM 轻微改写）；分析落库合并进 `Requirement.meta`（`rule_codes/sections/rule_trace`）；需求列表/详情响应新增 `trace` 字段。
- **A3 证据语义支持度观测**：`app/quality/evidence_support.py`——规则文本与需求证据引文的确定性共现分档；写入 `QualityCheck.sections.evidence_support`，**仅观测**（不生成 issues、不阻断生成、不改变资产状态、不参与总数聚合），阈值 0.35/0.15 为试运行值。

**修改**
- **A2 覆盖口径统一（DEF-005/017 残留）**：`app/testpoint/rule_refs.py` 统一解析——`rule_refs` 权威键 `BusinessRule.id`，历史行只有 `name` 时按**需求范围**兜底映射；质量检查 `REQ_RULE_NOT_COVERED` 覆盖统计改走统一解析；功能用例 `rule_refs` 只写实际覆盖的规则（LLM 未输出 covered_rules 时兜底全量关联），生成统计 `uncovered_rules` 条目新增 `rule_ids`（保留 `rules` 名称）。

**兼容性说明**：需求响应 `trace` 为纯新增字段；`uncovered_rules` 条目为新增 `rule_ids` 键；无数据库迁移、无接口破坏；前端零改动（质量页按固定分节渲染，自动忽略新观测分节）。

**基线**：pytest **451 passed**（427 + 24 新增）；前端 `npm run build` 通过。

**遗留**：A1/A3 数值目标待真实基准校准（试运行值，未验收）；方向二 B2（生成前覆盖规划）、方向三 C1/C2（断言白名单+错误码结构化、条件式预期门禁+prompt_version 回填）为后续批次。

---

## 2026-12-02（晚六）· 缺陷清单批次三（DEF-004 + 刷新/深链 + 空/损坏文件）

**修复**
- **P1 DEF-004 真实歧义识别**：新增 `app/requirement/ambiguity.py`——① 确定性冲突规则（同字段多数值阈值、舍入/取整口径不一致、未明确/待确认表述）在需求分析结束时自动执行，产出 `kind=ambiguity/inconsistency/incomplete` 的 Clarification 并按需求归属；② 文档级 LLM 评审 `POST /api/documents/{id}/ambiguity-review`（跨需求矛盾/歧义/不完整，模型不可用降级并显式提示），缓存键含内容指纹、幂等去重。
- **P2 DEF-010/014 刷新/深链**：`RequirementsView/TestpointsView` 增加 hydration 门控，首屏初始化期间不再把默认项目/空筛选写回 URL，深链（`project_id`/`document_id`/`requirement_ids`）不再丢参；需求页刷新/重进时自动恢复运行中分析任务的进度与轮询。
- **P2 DEF-015/016 空文件/损坏 docx**：上传空文件/纯空白文件返回 400「文件为空或无可解析内容」；损坏或非有效 docx 解析异常统一转 400「文件损坏或不是有效的 docx」；分析 0 分块明确报「文档无有效内容」而非静默成功。

**兼容性说明**：新增端点 `POST /api/documents/{id}/ambiguity-review`；文档上传对空/损坏文件从「接受/500」改为 400；确定性歧义检测随需求分析自动执行（无 LLM 依赖，测试环境零网络调用）；无数据库迁移。

**基线**：pytest 427 passed；前端 `npm run build`（含 vue-tsc）通过。

**遗留（按用户指示暂缓，不影响主流程）**：DEF-011/012/013/017/018/019（需求粒度/编号追溯/用例预期指标/质量误报/批量上限/分类统一）留待后续批次。

---

## 2026-12-02（晚五）· 启动日志可观测性

**修复**
- `migrations/env.py` 调用 `fileConfig(..., disable_existing_loggers=False)`，避免 Alembic 配置关闭 uvicorn logger；迁移完成后可正常看到 `Application startup complete` 与 `Uvicorn running on ...`，后台任务面板不再看起来“卡在迁移”。

**兼容性说明**：仅日志配置；无接口、数据库、业务逻辑变更。

**基线**：pytest 415 passed。

---

## 2026-12-02（晚四）· 缺陷清单批次一/二

**修复**
- **P0**：同名文档跨项目上传不再复用/移动其他项目文档；版本号按版本表最大值递增，杜绝重复版本。
- **P1**：Word 接口文档自动识别并解析接口清单/参数/请求体/HTTP 200/公共错误码；接口测试点按参数/边界/错误码生成，去除 2 条空模板；接口 needs_review 点不再生成 0 请求/0 断言空壳用例；回调按渠道签名生成缺签名/PAY_2002 点。
- **P1**：docx 分块修正——表题与表格同块、章节切换强制分块、跳过标题页/目录/封面表。
- **P1**：测试点规则关联补齐；inferred/unknown 一律待复核；不可修改字段冲突按“负向待复核、期望成功拒绝”处理。
- **P1**：功能用例注入项目/领域约束，HR 用例出现电商对象标 needs_review。

**兼容性说明**：新增 `app/parsers/docx_api.py`；`api_markdown` 现在可来自 docx；接口点/用例生成对无契约文档更严格（宁缺毋滥）；无数据库迁移。

**基线**：pytest 415 passed；前端 build 通过。

---

## 2026-12-02（晚三）· 易用性修复

**修复**
- 待澄清/质疑点的“为什么质疑”不再直出后端术语 `reasoning_type=unknown`；新增 `reason_text` 用户可读文案，历史 `duplicate_of=ID` 转为“与需求 #ID 内容可能重复，可确认后合并”。
- 需求详情“问题/为什么质疑”两列统一做用户文案清洗，兼容历史数据。

**兼容性说明**：`reason` 字段保留机器码（前端合并逻辑仍可用）；新增 `reason_text` 字段，现有调用不受影响；无数据库迁移。

**基线**：pytest 402 passed；前端 build 通过。

---

## 2026-12-02（晚二）· v1.4.0-dev 补档

**新增（P0 质量控制）**
- 确定性质量校验服务 `backend/app/quality/`：需求/测试点/用例校验 + 关联追溯 + 重复检查 + 分节评分（无综合总分）；规则复用评测中心 M01/M03/M04 同源判定；每条问题可上溯到具体需求。
- `quality_check` 历史表（迁移 0015）：每次检查独立留存；自动触发按 job_id 幂等。
- API：`POST /api/quality/check`、`GET /api/quality/reports`、`GET /api/quality/reports/{id}`。
- 前端：QualityView 质量检查页（分节评分/关联率/疑似遗漏/重复/不合格三视角 + 定位跳转）；需求分析、测试点生成、功能用例生成完成后自动触发对应范围校验。

**兼容性说明**：生成/执行链路零改动；仅新增表与端点；接口链资产单列不参与（P0 范围=需求链）。

**基线**：pytest 400 passed；前端 build 通过；迁移 0015。

---

## 2026-12-02（晚）· v1.4.0-dev 补档

**优化**
- 代码去重：`_canonical`（3 份）收敛为 `fingerprint.canonical` 单一实现。
- 文档：新增 `docs/10-产品需求全景-现状版.md`（功能矩阵/主链路/数据模型/API/不变量/结构健康度/文档导航）；端点数 89→91 修正（实际 91 个端点）。

**兼容性说明**：无接口、数据库变更；`/llm/logs`（历史轻量端点，无 UI 使用）保留兼容，新调用统一用 `/ai/call-logs`。

**基线**：pytest 394 passed；前端 build 通过。

---

## 2026-12-02 · v1.4.0-dev（当日迭代合并档）

**新增**
- 接口测试点/用例、单·批量需求测试点、执行中心全部支持 `wait:false` 后台执行 + 进度/ETA 轮询（长任务全后台化）。
- 执行详情回传脱敏快照（request/response_snapshot）；执行超时按用例数动态放大（2h 封顶）。
- LLM 缓存键全面内容指纹化（user prompt + system prompt）；坏缓存主动作废、upsert 可修复。
- 批量文档摘要接口 `POST /api/projects/documents-summary`；`GET /review-records` 全局最近列表（工作台「最近操作」卡片）。
- 备份/恢复 CLI：`python -m app.cli backup` / `restore --source <文件>`。
- 用例版本回滚前端入口；文档版本抽屉诊断报告展示。
- 前端 vendor 分包（业务主包 1.07MB→7KB）；全局渲染错误兜底；一键打包审查脚本「打包审查.command」。

**修复（审查驱动）**
- 审计 22 项全清：软删除资产写保护、快照 body 脱敏、待复核资产保护、LLM Base URL 元数据拦截加固、幽灵待办、embedding_model 字段丢失、轮询泄漏、僵尸任务、深链、删除预演等。
- 用户审查报告 P0/P1 全清：fuzz 指纹碰撞（内容寻址）、stale 重新生成可复活、干净检出测试、重复 content_hash 500、路径参数 URL 编码、上传阻塞事件循环、OpenAPI 非法结构降级、深嵌套 schema 截断、allOf 丢字段、mysqldump SQL、断言边界、returncode 检查、评测全关拒绝、Excel 公式注入、LLM 空 choices、导出 json_schema 断言、422 中文化等。
- 需求合并补 ReviewRecord 审计与影响面计数。

**兼容性说明**
- 生成/执行类端点新增 `wait` 参数（默认 true 保持同步语义）；既有调用方不受影响。
- fuzz 测试点指纹方案升级为内容寻址：重新生成后旧指纹行将按 stale 逻辑收敛，历史数据保留。
- `GET /review-records` 过滤参数改为可选（新增 `limit`），旧调用兼容。

**基线**：pytest 394 passed；前端 `npm run build`（含 vue-tsc）通过；迁移 0014。

---

## 历史版本（2026-11-25 ~ 2026-12-01 摘要）

- **V1.0 需求中心**：项目/文档/需求分析/测试点/功能用例/审核/Excel 导出闭环（含软删除、人工资产保护、证据逐字校验、LLM 优雅降级）。
- **V1.1 OpenAPI**：接口测试点/用例生成、pytest 导出。
- **V1.2 执行中心**：环境管理、执行、结果快照、Allure。
- **增量**：需求分析异步+断点续跑+进度 ETA；表格进 chunk；抽取并发化；功能用例生成并发化+后台化；规则覆盖检测；批量操作；审核流转轻量化；AI 评测中心 P0（M01–M05）。
- **迁移**：0001–0014。
