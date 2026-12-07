# CHANGELOG

> 记录每次迭代的功能新增、修改、修复及兼容性变化。
> 详细背景与决策见 `docs/06-迭代记录.md`；维护规则见 `docs/00-AI开发工程规范.md` 第五条。
> 基线（测试数）以 `backend && ./.venv/bin/python -m pytest tests -q` 实际输出为准。

## 2026-12-08 · B2 前端失效原因/时间 + 执行冲突跳过展示 + 用户手册 v1.9

**新增**
- `labels.ts`：`STALE_REASON_MAP`/`staleReasonLabel`（6 类失效原因中文映射，未知/NULL→「原因未记录」）。
- 需求详情「已失效」标签按真实 `stale_reason` 显示 + 失效时间；`Requirement` 接口补 `stale_reason/stale_at`。
- 执行中心 `skipped_conflict`：启动提示/完成摘要/详情三处披露「跳过失效 M 条、冲突 N 条」+ 详情「跳过」描述项。
- 用户手册 v1.9：失效原因/时间可视化、执行冲突跳过，3 张真实浏览器截图（1440×900，隔离库副本 + 真实合并/执行操作）。

**验证**
- 前端 `npm run build` 通过；浏览器 E2E（Chrome CDP + 隔离库 8011）三场景 DOM 断言全过（0 JS 异常/0 console error/0 4xx5xx）；后端 pytest 750 基线不变。

## 2026-12-08 · 易用性术语规范 B2 后端阶段（失效/保护/冲突/恢复/审计闭环）

**新增**
- `core/review.py`：单条复核 `ensure_not_stale`（stale→409）、恢复资格 `restore_eligibility`（B5.1 单条/批量子集）、恢复副作用 `apply_restore`（只清 stale 三列）、上游有效性 `upstream_classify`（B6 判定表）。
- `core/conflict.py`：对象级冲突读写 `get_conflicts`/`set_conflicts`/`obj_has_unresolved`。
- 单条复核端点 ×3（`/requirements|testpoints|testcases/{id}/manual-review`，失效→409）；单条恢复 ×3 + 批量恢复 ×3（`restore`/`bulk-restore`，含上游追溯/B6 分类）；冲突确认 ×3（`conflict-ack`，单个 ack/全部确认 `conflict_cleared`/重复 409）。
- 迁移 `0024` 已应用到生产库（真实库备份 `autotest-pre0024-20261208-005159.db`；副本演练 upgrade/downgrade/upgrade 通过、门禁对比行数不变、28 条历史失效回填 `absent_in_reanalysis`）。

**修改**
- 失效写入点补全：缺席级联/收尾（R12-R15）与生成差异收尾（T1/C1）写 `stale_reason/stale_at` 列，受保护资产写冲突（不再静默跳过）。
- 审计（D10）：自动失效写入点（规则收尾/缺席收尾/生成差异收尾）写 `action=stale` 动作级审计，`after` 含 `stale_assets`/`conflict_assets` 明细。
- 执行/导出：存在未解决冲突的用例不参与执行/pytest/Excel 导出，披露 `skipped_conflict`。

**兼容性**
- 批量复核保持「跳过失效」语义；单条复核改走新端点（旧前端单元素数组调 bulk 仍按批量语义兼容）。
- pytest **750 passed** + 前端 build 通过；平台已重启（PID 42915）加载 B2 新代码。

## 2026-12-08 · 易用性术语规范 A 批 + B1 迁移 0024 代码开发

**新增**
- 前端术语统一层：`glossary.ts`（9 枚举 + 26 概念术语词典）、`TermTip.vue`、`HelpDrawer.vue`（顶栏「帮助与术语」抽屉）；品牌名统一「AI 自动化测试平台」。
- 迁移 `0024`：requirement/test_point/test_case/business_rule 加 stale_reason/stale_at，test_case 加 meta，execution 加 skipped_conflict，requirement.stale 索引；回填 absent_in_reanalysis 并 `json_remove` 清理旧 meta.stale_reason 键（双源消解）。

**修改**
- `labels.ts`：REASONING 五词统一（依据不足/AI 推断/原文明确）、credibilityLevel 复用字典、lookup 拆分闭合枚举/开放集合。
- 全站「审核→复核」术语统一（8 视图）；「随机抽验→抽样复核」「失效状态→数据状态」「已生成→AI 生成」；三页复核状态下拉字典化。
- 三个 brief 加 stale_reason/stale_at；execution 响应加 skipped_conflict；模型同步 5 处新字段。

**维护**
- 归档 32 方案 v1.0–v1.3 与 B0 决策清单 v1–v3.1 至 docs/archive/；清理只读核查 WAL/SHM 临时文件。

**测试**
- pytest **732 passed**（728 基线 + 4 迁移测试）+ 前端 build 通过。

## 2026-12-07 · 工程结构治理轮（零业务变更）

**维护**
- 临时文件与缓存清理约 1.2GB：`.tmp/` E2E 产物（1.1GB，证据本体均已入库 docs/test-reports/）、venv 内外 `__pycache__` 611 目录、`.pytest_cache`、`.hypothesis`、`.DS_Store`、孤儿 WAL。
- `.gitignore` 新增 6 条规则：`**/.pytest_cache/`、`.coverage`/`.coverage.*`、`*.log`、`.~*`/`~$*`（Office 锁文件）、`!backend/.env.example`。
- 文档：归档 2026-12-02 验收轮 4 份一次性报告与 2026-12-04 审查指南快照至 `docs/archive/`；根目录新建活版 `审查指南.md`；全仓防漂移数字统一（基线 **728 passed**、端点 **110**、表 **33**、迁移 **0023**）；`docs/13` 登记新成员。

**修复**
- `打包审查.command`：`tar --exclude` 在 macOS bsdtar 上静默失效（审查包曾会夹带真实数据库/密钥/依赖），改用 `-X` 排除清单并补 `.tmp`/`.hypothesis`/`.coverage` 等；实测 36M 审查包零敏感内容。
- `backend/app/api/routes.py`：删除重复的 `@router.get("/review-records")` 装饰器（冗余注册，无行为影响）。

**修改**
- `backend/requirements.txt`：补声明 `python-dotenv>=1.0`（pydantic-settings 加载 .env 所需）；移除 0 引用的 `pymysql`、`sqlparse`。
- `backend/.env.example`：补齐 21 个调优键（LLM 超时/并发闸/一致性分析等），与 `app/core/config.py` Settings 字段一一对应。
- `README.md`：补依赖安装步骤、initdb/alembic 口径统一、手册图数改为「以 docx 为准」。
- `打包交付.command`：排除清单防御性补 `backend/.hypothesis`、`.coverage`。

**兼容性**
- 零业务变更；整理前基线 pytest 728 passed → 整理后 728 passed；前端 build 通过；平台重启（PID 12677）后 /health、/api/ping 与核心 API 冒烟正常，真实数据完好。
- 已知：`tests/test_walkthrough_fixes.py::test_execution_gate_releases_after_completion` 为全量负载下的时序敏感测试（整理前已存在，A/B 验证与本轮无关），后续修复轮处理。

---

## 2026-12-07 · HTML/ZIP 原型链路 Chrome 真实按钮走查 + 手册真实截图（零代码）

**新增（文档）**
- 按 `docs/plans/14` 契约完成 Chrome 真实按钮业务走查：隔离库副本 + 8011 + headless Chrome（CDP）真实点击 12/12 场景**放行**（文档中心类型标签 → 上传 ZIP 引导 → 真实 LLM 分析（3/3 块，11 需求）→ 需求详情证据抽屉 → 重新解析新版本 → 版本抽屉诊断页面清单 → 上传单 HTML → `.rp` 源文件拒绝提示），0 JS 异常；生产库零写入。报告与证据：`docs/test-reports/e2e/20261207-htmlzip/`（report.md + 10 张截图 + 请求审计）。
- 用户手册 v1.8：新增 4.3.1「HTML 原型与原型包」章节，插入 **6 张 1440×900 真实走查截图**（类型标签/上传引导/分析完成/证据抽屉/版本诊断/.rp 拒绝）。

**兼容性**
- 零代码变更；后端测试基线不变（728 passed）。

---

## 2026-12-07 · ZIP 原型包摄取 + 性能/易用性验证（docs/plans/31 阶段 B，pytest 728 passed）

**新增**
- 文档中心支持 `.zip` 离线 HTML 原型包（Axure/Mockplus 等导出，doc_type=`html_zip`）：内存解压不写盘；防路径穿越（绝对路径/`..` 跳级）、压缩炸弹（压缩比>200 且 >1MB）、加密成员拒绝；上限 5000 成员/解压 200MB/单页 5MB/总 HTML 50MB/500 页；`resources/data/plugins/__MACOSX` 等运行时目录不落库只计数；按 `index.html` 构建页面清单（每页标题/控件/链接/可见字数/编码/SPA 标志）；无 HTML 的包（如 Axure `.rp` 源文件）给出可行动提示；中文成员名还原（无 UTF-8 标志按 UTF-8→GBK 严格解码）。
- `Document.raw` 存页面源码清单 JSON → 「重新解析」生成新版本可用；投影与 html 类型同构（chunker/证据链路复用）；大纲=页面标题；缓存命名空间 `requirement_htmlzip_v1`（指纹覆盖上下文+证据条目）。
- 前端：标签「HTML 原型包」、上传 accept + `.zip`、reparse 白名单、支持文案。

**修改（证据链 3 处修复，真实 Axure 样本验证发现）**
- 正文段落缺失证据条目：HTML 解析器每个可见文字段自身成为原子证据条目（此前纯正文页面的 LLM 引文无从校验）。
- 空条目列表回退修复：HTML 家族分块 `evidence_text=[]`（无条目）不再回退 `chunk.text`——无条目=无证据，合成标注不可冒充原文。
- Axure div 换行折叠误杀修复：仅 HTML 家族在**单个原子条目内**增加"去空白"兜底匹配（跨控件拼接仍被拒）；其余格式 `_quote_ok` 语义零变化。

**性能/易用性验证（真实开源样本）**
- 真实 Axure 导出包（GitHub Axure-QQMusic，411 成员/解压 36MB）解析 **56ms**；261KB 单页 **33ms**；5MB 大页 **1.6s**；41 页合成包 <5s（测试固化）。
- 错误提示/诊断/重解析/GKB 文件名全链路实测；验证报告 `docs/test-reports/html-prototype-perf-usability-20261207.md`。
- 真实库端到端（项目「HTML 原型验收」重解析+真实 LLM 重分析）：doc 9 单 HTML 6 需求/证据 38、doc 10 自造 3 页包 15 需求/证据 42、doc 11 **真实 Axure 包 35 需求/87 规则/证据 176**——**越界全部 0**。

**测试**
- 新增 `tests/test_html_zip_ingest.py`（18 例：穿越/绝对路径/加密/压缩炸弹/成员与页面上限/超大页跳过/非 ZIP/无 HTML 包/入口与资源排除/投影/manifest 重解析不变/GBK 文件名/chunker 与大纲/性能冒烟/API 闭环）；`test_html_ingest.py` 补 3 例证据回归；全量 **728 passed, 1 warning**；前端 build 通过；无迁移、无新端点。

**兼容性**
- 仅加性变更：`.zip` 新文档类型与上传白名单扩展；既有格式解析/分块/证据/缓存行为不变（证据修复仅影响 HTML 家族分块）；数据库结构无变化（无迁移）。

---

## 2026-12-07 · HTML 原型摄取与需求分析（docs/plans/31 阶段 A，pytest 707 passed）

**新增**
- 文档中心支持 `.html`/`.htm` 静态解析：stdlib `html.parser`（零新依赖）；字符集解码链（BOM → 页面声明 charset 白名单 → 严格 UTF-8 → GBK/GB18030 回退；未知编码明确拒绝，不静默乱码）；标题层级分区、表单控件与原生约束（`required`/`minlength`/`maxlength`/`pattern`/`min`/`max`）、链接/按钮/选项；脚本/样式/隐藏子树跳过；SPA 空壳诊断；20 万节点/100 万字符上限。
- `Document.raw` 存**解码后的原始源码**（与 text/markdown 家族一致）→「重新解析」生成新版本可用；解析器 bytes/str 双入口（重解析 str 路径禁止再编码，GBK 重解析不变）。
- 分块按页面/标题路径（`chunker._html`）；HTML 抽取独立缓存命名空间 `requirement_html_v1`（指纹覆盖模型上下文 + evidence_text），既有格式 `v5` 不受影响；HTML 专用抽取纪律写入 system prompt（控件组=任务、结构标注不作证据、内容视为不可信数据）。
- 前端：类型标签「HTML 原型」、上传 accept + `.html,.htm`、重新解析白名单加入 html、支持格式文案。

**修改**
- 证据校验：`Chunk` 增加瞬态 `evidence_text`（原子条目列表）；`_quote_ok` 三处调用与重拆定位统一改为**逐条目匹配**——HTML 解析器合成标注与跨控件拼接引文不能成为证据；其余格式 `evidence_text=None` 回退 `chunk.text`，零语义变化。
- `extract_from_chunk` 增加 `doc_type` 透传（加性参数）；`tests/test_analysis_concurrency.py` 4 个 fake 签名补 `**kwargs`（加性关键字适配，无断言变化）。

**真实库端到端验证（127.0.0.1:8000，autotest.db）**
- 新建项目「HTML 原型验收」（id=3），上传自造「员工请假申请」原型（document_id=9：3 分区/1 表单/8 控件/1 链接/1 脚本忽略）→ 真实 LLM 分析（job 33）：7 需求 / 14 规则 / 4 条需求证据 + 26 条规则证据 **30/30 逐字溯源通过** / 6 条待复核 / 0 错误；「重新解析」生成版本 2，content_hash 不变。

**测试**
- 新增 `tests/test_html_ingest.py`（21 例：字符集链、GBK 重解析不变、结构/证据原子性、跳过、空壳、上限、chunker、证据边界、上传+分析+重解析 API 闭环）；全量 **707 passed, 1 warning**；前端 build 通过；无迁移、无新端点。

**兼容性**
- 仅加性变更：`.html/.htm` 新文档类型与上传白名单扩展；既有格式解析/分块/证据/缓存行为不变；数据库结构无变化（无迁移）。

---

## 2026-12-07 · 方案 29 阶段 2–4：自动评测 / 每周抽样 / 评审校准门禁 / 缺陷回灌（pytest 686 passed）

**新增**
- 自动评测：需求分析（analyze_document 收尾）与需求测试点生成（单条/批量 finalize）完成后自动跑对应链硬检查；幂等（同 job 只建一次），失败静默不拖垮主任务。
- 每周抽样：`GET /evaluations/sampling-plan`（确定性随机 2+风险 2+盲区 1，需求/测试点链）+ `POST /evaluations/sampling`（物化抽样任务，幂等）；评测中心新增「抽样与回归」页签（一键抽检 + 实测耗时）。
- 评审器校准门禁：`GET /evaluations/judge-calibration`；抽样人工结论 <20 条时 LLM 评审仅作筛查（`status=uncalibrated`），不进入汇总。
- 缺陷回灌：迁移 **0023** `regression_constraint` 表；`GET/POST /evaluations/regressions`、`PATCH .../{id}`、`POST .../check`；分析完成自动重跑命中检查（只提示不改资产）。
- 报告新增 `judge_calibration` 与 `regression_summary`；前端「抽样与回归」页签与报告块。

**测试**
- 新增 `tests/test_evaluation_low_cost.py`（6 例：自动评测幂等、测试点自动评测、抽样计划与任务、校准门禁、回灌命中、分析 hook 端到端）；全量 **686 passed, 1 warning**；前端 build 通过；迁移 0023 副本往返验证。

**兼容性**
- 仅加性变更（新表/新端点/新列/新页签）；既有评测任务与资产行为不变。

---

## 2026-12-07 · 方案 29 阶段 1：评测对象通用化（pytest 680 passed）

**新增**
- 评测中心支持「需求分析」「需求测试点」评测：`target_type=requirement/testpoint`；来源 `document/requirement/generation_batch/manual_selection`；需求链指标 `structure/evidence_traceable/state_consistency/duplicate`，测试点链指标 `structure/association/expected_verifiable/duplicate`（未勾选默认全量启用，全部显式关闭才拒绝）。
- 迁移 **0022**：`evaluation_dataset.is_anchor`（锚点集）、`evaluation_sample_result.human_review_minutes`（抽检实测耗时）。
- 口径定义 `docs/plans/30-评测口径定义.md`；用户手册 v1.4 增补 **4.8.2 评测流程详解**（六步，标注已上线/规划中）。

**修改（兼容性）**
- `EvaluationRunIn.target_type` 扩展四类、`source_type` 增加 `document`（加性）；`EvaluationReviewIn` 增加可选 `duration_minutes`；人工复核端点落库该字段。
- 测试 **680 passed, 1 warning**（+4）；前端 build 通过；生产已自动重启部署（PID 94815，迁移 0022 生效）。

---

## 2026-12-07 · 采纳方案 27 + 用户手册 v1.4 重写（文档，零代码变更）

- 方案 27 正式采纳（产品拍板）：取代 `docs/plans/26`，解除「100 条金标前置」（降为候选资料池；首轮校准 15–20 条短约束 ≈1.5h）；`docs/plans/25/26` 已加取代/修订标注。
- 用户手册升级 **v1.4**：新增「本版更新 v1.4」（验收修复四项 + 方案 27）；第 4.8 章新增 **4.8.1 质量评判原则（方案 27 · 规划中）**——全量硬检查 + 每周盲抽检 ≤5 份 + 限定用途 LLM 评审 + 缺陷回归 + 版本盲对比；报告不合成总分，未抽检产出只称「自动检查通过」。
- `docs/05` 变更记录 v53 + FAQ 两条；`docs/08` 下一迭代候选改为按方案 27 阶段 0–4 实施。
- 无业务代码、API、数据库变更；评测中心现有能力保持不变，新功能按阶段陆续上线。

---

## 2026-12-07 · HTML 原型需求分析方案（方案 28，零代码）

- 新增 `docs/plans/28-HTML原型需求分析方案.md`：调研 Axure/Mockplus 离线 HTML 包、Figma Make/v0 代码原型交付方式，建议先实现 `.html/.htm` 静态解析并复用现有需求链路，ZIP 包后续按真实样本决定。
- 方案明确脚本不执行、资源不联网、HTML 不渲染；对页面结构、表单约束、证据来源和现有 `_quote_ok` 逐字校验提出设计要求。
- **状态**：待 DeepSeek/用户复评；本轮无代码、API、数据库或生产服务变更，未运行测试。

## 2026-12-07 · 评测中心低成本质量评判方案（方案 27，零代码）

- 新增 `docs/plans/27-评测中心低成本质量评判方案.md`：提出全量自动硬检查、每周最多 5 份分层盲抽、经人工确认的缺陷约束回归、有限 LLM 评审校准及版本 A/B 比较，替代完整 100 条金标作为日常评测前置的逻辑。
- 保留现有用例快照金标兼容；扩展到需求、测试点、用例三条链路；报告区分机器检查、人工抽样、LLM 线索和效率，不生成单一质量总分。
- **状态**：已采纳（2026-12-07 产品拍板），待按阶段 0–4 实施；取代 plans/26，解除 100 条金标前置（降为候选资料池）；实施前按验证报告 `docs/reviews/2026-12-07-plans27-方案验证与变更评估.md` 的 4 处修正点提交拆解。不含代码、API、数据库或生产数据变更；未运行测试。

## 2026-12-07 · 验收反馈修复：取消竞态 / 0-0 进度 / 429 双提示 / 金标证据回退（pytest 676 passed）

**修复**
- 执行取消终态竞态（P1）：worker 终态改为 `_finalize_if_running` 条件 UPDATE（`WHERE status='running'`）；取消端点先提交 cancelled 再 killpg；超时/启动失败/子进程失败/完成/线程异常路径统一条件更新——已取消的执行不会被 `failed/subprocess_failed/-15` 覆盖。
- 慢 LLM 首个响应前进度 0/0：testpoint/casegen 在首个 LLM 调用前发布 `planned=0/total`；前端规划文案区分「等待模型响应」与「已完成 n/N」。
- 并发 429 双重提示：`ExecutionsView.run()` catch 检查拦截器已提示标记，不再叠加泛化「执行失败」。

**修改**
- 金标精简包：规则级证据生产库为 0 行（旧资产），构建器回退需求级引文并新增「证据级」列；30/30 规则证据已填（全部需求级回退，标注说明注明规则级证据待重新分析补齐）。

**测试**：新增 `tests/test_execution_cancel_race.py`（4 例，含完整取消竞态复现）；更新 2 处进度断言。全量 **676 passed, 1 warning**；前端 build 通过。

---

## 2026-12-07 · 全系统验收阶段性验证（无业务代码变更）

**验证**
- 后端 `672 passed, 1 warning`；前端构建通过；生产 8000 健康检查通过。
- 隔离浏览器补测执行并发 429、动态超时、慢 LLM 规划进度和执行取消；发现取消状态偶发竞态、首个 LLM 响应前进度仍为 0/0、429 可能重复提示。
- 只读检查 100 条金标精简包：人工/仲裁列尚未填写，30 条规则的 AI 预标注证据引文列为空。
- 全系统 33 项清单、真实 Key 质量验收、人工标注和两轮队列观察未全部完成。详细结果见 `docs/test-reports/manual-acceptance-20261207-results.md`。

## 2026-12-06 · 阶段 1 隔离浏览器回归 + 生产部署 + 金标标注子集

**修复**
- 需求页需求测试点轮询对 `partial_succeeded` 仍提示成功（与后端降级语义不一致）→ 单条/批量改为「部分完成 + 降级明细 + 可重试」提示（`RequirementsView.vue`）。

**验证（隔离环境，最新代码）**
- 浏览器 DOM 点击 8 项 + API 断言 7 项全部通过：分层复核队列（推断 8/信息不足 99）、explicit 降级告警 UI、上游门禁用例展示、三条生成链失败/部分失败提示与重试。证据 `docs/test-reports/e2e/20261206-stage1/`。
- 生产部署：确认无活动任务后重启 8000（新进程 81188），/health、/api/ping、`reasoning_type` 筛选实测正常；无迁移。

**新增**
- `docs/tools/build_golden_subset.py`：金标人工标注精简包（关键冲突/歧义 40 + 信息不足 30 + 关键规则 30 = 100 条，预计 5.3h + 仲裁缓冲 ≈ 7.8h ≤ 8h；候选池 `golden-prestudy.xlsx` 不要求标完）→ `backend/storage/pilot/golden-v1-subset.xlsx`。

**测试**：pytest **672 passed, 1 warning**；前端 build 通过。

---

## 2026-12-06 · 复核报告阶段 1 实施 + 金标基准启动（pytest 672 passed）

**修改**
- 分层复核（产品拍板）：inferred/unknown 需求默认 `needs_review`（未经确认不算已审核）；explicit 仍落 draft。explicit→inferred 降级保留旧内容 + 写 `explicit_degraded` 质量告警（不再静默丢需求）。
- 降级统一可见：需求测试点（单条/批量）与接口用例链任务状态映射——LLM 失败且无产出→failed；部分失败/全挂有结构化产出→partial_succeeded，`result.llm_errors` 列出失败接口。
- 上游门禁：需求 unknown 或存在未解决冲突/歧义时，接口用例自动 `needs_review`（`upstream_uncertain`）；预期结果缺失的 LLM 测试点自动待复核。
- LLM 测试点规则关联精确化：完整规则名唯一命中才挂接，短名/多同名保持空关联（未验证），不再首命中错挂。

**新增**
- `GET /requirements` 支持 `reasoning_type=explicit/inferred/unknown`（分层复核队列筛选；非法值 400）。
- `python -m app.cli golden-export`：金标 AI 预标注工作簿导出（冲突/歧义 > unknown > inferred > explicit 分层 + 文档轮转均衡抽样，上限 `--limit`）。
- `docs/plans/25-金标基准与日常收益-阶段二计划.md`（标注协议/指标/一周排期）。
- 测试 `tests/test_stage1_review_policy.py`（9 例）。

**兼容性说明**：`generate_for_point`（casegen）新增可选 `status_out` 参数（加性，旧调用不变）；inferred 新分析产物审核状态由 draft 改为 needs_review（需求语义变化，`test_sample_prd_quality.py` 一处断言同步更新）；用例更新路径同步门禁状态。pytest **672 passed, 1 warning**；前端 build 通过。

---

## 2026-12-06 · 平台风险与日常收益复核（文档，零代码变更）

- 新增 `docs/reviews/2026-12-06-平台风险与日常收益复核报告.md`：当前代码（HEAD `7229a41`）只读复核——浏览器/部署验证边界、12 项残余风险表（高 3/中 5/低 4，均带文件:行号证据）、质量判断、三阶段迭代路线与量化验收标准、下一轮 5 项任务、5 个待确认问题。
- 更新 `docs/reviews/2026-12-06-平台风险与日常收益-DeepSeek复核任务.md`：HEAD 与生产部署状态两处事实（迁移 0021 已执行并重启，备份 `autotest-20261206-210305.db`）。
- 无业务代码、API、数据库变更。

---

## 2026-12-06 · 核心场景浏览器走查清单修复（P0×2 / P1×3 / P2×6）

**修复**
- P0-1：Schemathesis 测试点纳入 stale 清理口径——契约/fuzz 策略变化后本轮未再生成的未保护 fuzz 点置失效；受保护资产不失效、不覆盖；同指纹重新出现复活。
- P0-2：接口 LLM 部分失败任务落 `partial_succeeded`（`result.llm_errors` 列出失败接口），前端展示失败接口清单与重试入口，规则/fuzz 资产保留。
- P1-1：完整且成功的文档重分析做差异收尾——本轮未出现的未受保护旧需求及下游规则/测试点/用例置失效（`absent_staled/absent_protected_skipped` 计数）；部分失败/取消/子集重跑不触发；稳定指纹复活。
- P1-2：执行创建/详情/列表返回服务端动态超时 `timeout_seconds`；前端轮询上限与后端一致（历史行回退本地公式）；停止等待提示明确「任务仍在后台运行」。
- P1-3：执行并发闸——同时 running 的执行数超 `ATP_EXECUTION_MAX_CONCURRENCY`（默认 1）时新执行 429，取消/完成/异常自动释放。
- P2-1：生成任务规划/LLM 阶段纳入进度（`stage=planning`），消除 0/0 空窗。
- P2-2：同文档测试点/用例生成互斥升级为后端权威保证（跨标签页/API 生效）：跨类型 409、同参数幂等复用、异参 409；跨文档并行保持。
- P2-3：失效测试点禁用「生成用例」入口并提示重新生成。
- P2-4：执行启动提示/完成摘要披露失效用例跳过数（`skipped_stale`）。
- P2-6：casegen dry-run 按 `(test_point_id, fingerprint)` 批内去重，预览与正式落库统计口径一致。

**新增**
- 迁移 **0021**：`execution` 加 `timeout_seconds`（Integer，可空）与 `skipped_stale`（Integer，可空）；可 downgrade。
- 配置项 `ATP_EXECUTION_MAX_CONCURRENCY`（默认 1）。
- 测试 `tests/test_walkthrough_fixes.py`（15 用例）；更新 `tests/test_ai_job_api.py`。

**修改（兼容性）**
- `POST /executions` 与 `GET /executions/{id}`、`GET /executions` 响应新增 `timeout_seconds/skipped_stale`（加性字段；历史行为 NULL）。
- 同文档第二类生成任务由 200 幂等复用改为 **409**（P2-2 语义变化，前端 A2 已适配；`tests/test_ai_job_api.py` 相应更新）。
- 接口测试点生成任务在 LLM 部分失败时状态由 `succeeded` 改为 `partial_succeeded`（P0-2）。
- 需求重分析新增文档级 stale 收尾（仅完整成功时生效）。
- `POST /executions` 在并发满时由正常创建改为 429（P1-3）。

**测试**：pytest **663 passed, 1 warning**（648+15）；前端 build 通过；迁移 0021 在真实库副本 upgrade/downgrade 往返验证。

---

## 2026-12-06 · 核心场景复核与风险清单（文档）

- 新增 `docs/reviews/2026-12-06-核心场景浏览器走查与高优先级问题清单.md`：记录最新 HEAD 的关键浏览器增量回归、此前 29/29 报告的版本边界，以及 P0/P1/P2 代码风险和可复制给 DeepSeek 的复核提示。
- 本轮无业务代码、API、数据库或依赖变更；未重跑 pytest 全量或前端 build。

## 2026-12-06 · docs/plans/24 全量实施：按钮文案与交互优化 + 执行治理（pytest 648 passed）

**新增**
- 需求详情 `split_into` 拆分谱系字段 + 前端「查看子需求」抽屉；`POST /requirements/{id}/resplit` 增加 `reopen=true` 显式「重新开放并拆分」（受保护需求人工确认后拆分，审计 `resplit_reopen`，原审核记录保留）。
- `POST /executions/{id}/cancel`：批次取消，killpg 真实终止 pytest 进程组；执行失败原因持久化（`error_code/return_code/error_summary`，脱敏摘要 ≤2000 字符、先脱敏再截断）。
- 迁移 **0020**：`execution` 加 `error_code/return_code/error_summary`。
- 文档列表 `requirement_count`（排除软删、含失效，与一致性分析输入同口径）。

**修改**
- 文档中心「歧义评审」按钮全链路改名「一致性分析」（历史任务标「歧义评审（旧版）」）；生成任务由页面级单例改多任务映射（同文档测试点/用例互斥、跨文档并行、页面重进挂接）。
- 测试点批量审核（通过/驳回）跳过失效条目，返回实际 `affected/skipped`；前端禁选失效行。
- `POST /testcases/export-excel` 改为**附件流下载**：服务端生成安全文件名，不再接受客户端路径；新增 `requirement_id/test_point_id` 筛选；失效跳过数与主查询同口径；`X-Export-Count`/`X-Export-Skipped` 响应头。
- 执行僵尸判定：由固定 15 分钟改为「后台线程与 pytest 子进程均不存活才兜底 failed(stalled)」；动态超时 `min(7200, max(600, N×(单用例超时+5)+120))` 秒，单用例超时取环境 timeout 回退全局 request_timeout。
- 用例单条审核补确认（通过/驳回后果分别说明）、列表「已锁定」标记；Prompt 保存提示明示「当前生成链路暂不使用」；工作台中断文案与手动刷新；评测「查看报告/详情」合并；需求列表「通过并锁定」统一。

**兼容性说明**：`POST /testcases/export-excel` 响应由 JSON 改为附件流（破坏性，前端同步迁移）；`bulk-review` 新增 `skipped` 字段（加性）；`resplit` 新增 `reopen` 参数（加性）；执行测试 fake 由 `subprocess.run` 改为 `Popen` 语义（仅测试内部）。pytest **648 passed**（630+18）；前端 build 通过。

---

## 2026-12-06 · 需求「拆得更细」单条重拆（移除拆解粒度反馈）

**新增**
- `POST /api/requirements/{id}/resplit`：单条需求按需细拆——`dry_run=true` 同步预览候选子需求（证据引文定位原文块 + 窄 prompt 只拆这一条，不落库）；`dry_run=false` 默认异步 job（`wait=true` 同步兼容）。提交时：插入子需求（复用抽取持久化路径：证据逐字校验/规则落库/Prompt 版本，产物一律待复核）、原需求置失效（`meta.split_into`）、下游规则/测试点/用例置 stale（不物理删、不搬资产）、写 ReviewRecord 审计；重复拆分幂等软删上一轮子需求；与存量需求指纹冲突的候选自动过滤；无法定位原文/无有效引文/不可再拆均明确报错。
- 前端：需求详情抽屉「拆得更细」按钮 + 预览确认弹窗（原文块/下游失效影响/候选表格；锁定/人工确认的需求禁用置灰并提示）。

**移除**
- `POST /api/requirements/{id}/granularity-feedback` 端点与前端「拆解粒度反馈」下拉；`too_coarse → 文档级强制细抽` 与 `too_fine → 测试点提示注入` 消费逻辑一并移除（粒度自动纠偏由分析期 `_is_too_coarse` 质量门 + 同轮细粒度重抽承担；「拆得太细」沿用既有手工合并入口）。
- 需求详情接口不再返回 `granularity_feedback` 字段。

**兼容性说明**：移除端点与响应字段为破坏性变更（前端同步更新，无外部调用方）；存量需求 `meta.granularity_feedback` 保留无害，不再被消费；澄清 `kind=granularity` 历史行仍可展示。无迁移。pytest **630 passed**（移除 7 条反馈测试，新增 11 条 resplit/Prompt 追溯测试）；前端 build 通过。

---

## 2026-12-06 凌晨 · 现有功能易用性/性能加固

**修复**
- 迁移 **0019**：补 6 处高频点击路径索引（`execution_result.execution_id`、`execution.status`、`test_case.status`、`test_point.review_status`、`evaluation_dataset_sample` 双外键）。
- 需求 AI 评审 `POST /api/requirements/{id}/review` **默认改异步**：返回 `job_id` 轮询（点击即响应，原同步 LLM 1~2 分钟阻塞）；`wait=true` 保留同步；任务支持取消/重试/心跳，模型不可用本地规则兜底并标 degraded。
- 执行详情 `GET /api/executions/{id}` 支持 `page/size/status` 服务端分页与过滤（新增 `total_results`；`size=0` 兼容旧全量）；前端轮询改 `size=1` 只取总数，详情 50/页按需拉取。

**兼容性说明**：评审端点默认行为由同步改为异步（同步契约经 `?wait=true` 保留）；新增查询参数为加性；迁移可 downgrade。pytest **626 passed**（+3）；前端 build 通过；生产库已升级 0019 并重启。

---

## 2026-12-05 深夜 · v1.2 阶段 2：需求一致性分析 MVP

**新增**
- 迁移 **0018**：新表 `fact`（需求可比较业务事实）与 `issue_candidate`（候选关系，A<B 唯一约束）；`requirement_embedding` 加 `dimension/embedding_version`。
- `backend/app/consistency/`：`embed.py`（向量增量/分批刷新、同模型同版本比较、未配置降级）、`facts.py`（确定性 Fact 抽取：数值阈值/舍入/时间口径，覆盖业务规则文本，证据关联）、`candidates.py`（规则/术语/Embedding 三路候选召回与排序）、`judge.py`（LLM 批量精审：Schema+引用校验、not_issue/uncertain、候选数+Token 预算、超限标待处理）、`merge.py`（归并落 Clarification，幂等）、`service.py`（编排与异步任务）。
- `POST /api/documents/{id}/consistency-review`：默认异步 job（`stage/stage_label/coverage` 轮询），`wait=true` 同步，`use_llm=false` 只跑规则链；**全部需求参与候选发现（废除原 400 条隐式上限）**；覆盖口径区分「无候选/待精审/精审完成/失败」。
- 前端：文档中心「歧义评审」按钮切换为一致性分析引擎（阶段进度条 + 覆盖摘要弹窗）；工作台任务类型「一致性分析」。

**修改**
- 语义去重（`_detect_duplicates`）切换到 `consistency.embed` 增量刷新，比较限定同模型+同版本空间。
- 生成/评审链路不受影响；旧 `/ambiguity-review` 端点保留兼容，两者共用 Clarification 幂等去重，不重复产生。

**兼容性说明**：新增端点与表为加性；迁移可 downgrade；前端按钮行为变化（歧义评审 → 一致性分析）。Embedding 语义召回需配置 embedding 模型后自动生效（未配置走规则/术语召回，不阻断）。pytest **623 passed**（+15 阶段 2 测试）；前端 build 通过；生产库已升级 0018 并重启。

---

## 2026-12-05 深夜 · v1.2 阶段 1：后台任务基础治理

**新增**
- `backend/app/core/jobs.py`：任务治理单一事实来源——状态映射（`status_norm`，旧值兼容并存）、幂等创建 `create_job`、线程注册、协作取消、全局 LLM 信号量。
- `POST /api/jobs/{job_id}/cancel`（协作式取消：块/条目边界生效，任务落 `cancelled`）与 `POST /api/jobs/{job_id}/retry`（终态任务重试，retry_count+1 参与幂等键；stalled 僵尸先落 failed；达上限 409）。
- 六个生成/评审创建点接入幂等防重（point_gen/case_gen/functional_case/requirement_testpoint/bulk/ambiguity_review）：并发重复创建由 DB 唯一约束兜底并复用既有任务。
- 前端：工作台运行中任务卡「取消」；文档中心生成/歧义评审进度条「取消」+ 失败/中断弹窗一键「重试」（自动续轮询新任务）。

**修改**
- 全部任务类型接入 `heartbeat_at` 心跳；`POST /jobs/recover` 扩展到全部 AiJob 类型（原先只处理需求分析）；执行域 15 分钟僵尸兜底扩展到详情接口。
- 全局 LLM 信号量（`ATP_LLM_GLOBAL_CONCURRENCY`，默认 8）与后台任务并发上限（`ATP_BACKGROUND_JOB_MAX_CONCURRENCY`，默认 6，超限 429）；`ATP_JOB_MAX_RETRIES`（默认 2）。
- 用例生成读事务在进入 LLM 循环前提交（不在未提交事务期间等待模型响应）。
- `GET /jobs*` 响应新增 `status_norm/stage/retry_count/error_code/heartbeat_at/cancel_requested_at`（旧 `status` 原样保留）。

**数据变更**
- 迁移 **0017**：`ai_job` 加 14 个可空治理列 + 幂等唯一部分索引（只覆盖活跃且指纹非空行，终态任务不阻塞再次运行）；可 downgrade；生产库已升级，副本往返验证数据不丢。

**兼容性说明**：新增端点与响应字段全部为加性；旧 `status` 值（succeeded/partial_succeeded）原样保留；任务创建行为不变（仍创建即 running）。pytest **608 passed**（+14 治理测试）；前端 build 通过。遗留：单任务 Token 预算（阶段 2）、executions 并发闸（阶段 5）。

---

## 2026-12-05 晚 · v1.2 首轮只读审计与实施拆解（零代码改动）

**文档**
- 新增 `docs/plans/20-v1.2-整体架构升级与实施需求文档.md`（用户交付的 v1.2 版本级需求规范入库）。
- 新增 `docs/plans/21-v1.2-代码现状与差距审计报告.md`：6 个只读子审计 + 主审计亲验，每项结论带文件/表/端点/测试依据；含现状与差距（§2-§8）、阶段 0-5 任务拆解（任务/依赖/修改文件/迁移/测试/风险 + 建议实施顺序，§9）、20 条待确认假设（§10，前 10 条需拍板）。
- `docs/06/08/13`、README、`docs/plans/10` §12 同步（迭代记录/快照/索引登记）。

**兼容性说明**：纯文档与审计，无代码/API/数据库变更；pytest 594 passed、build 基线不变。下一步待用户确认 §10 拍板事项后进入阶段 1（后台任务治理）。

---

## 2026-12-05 · 文档歧义评审超时修复（默认后台任务 + 分块并发）

**修复**
- 文档中心「歧义评审」在 759 条需求的 Word 文档上触发前端 `timeout of 120000ms exceeded`：根因是 400 条上限 → 7 块 LLM **串行**评审实测 **352s**（39–74s/块），超过 axios 120s；后端请求实际继续执行，并已落库 252 条澄清。现改为**默认后台任务**：`POST /api/documents/{id}/ambiguity-review` 立即返回 `job_id`，前端轮询 `GET /api/jobs/{id}` 展示分块进度/ETA；`wait=true` 仍可同步调用。
- 分块 LLM 评审改为**并发执行**（默认 4，`ATP_AMBIGUITY_LLM_CONCURRENCY` 可调），7 块由 7 波降为 2 波；块失败隔离、跨块去重、400 条上限语义不变。
- 同一文档已有运行中评审任务时复用该 job，避免重复调用与计费；注册活线程避免慢块被 `/jobs` 误判 `is_stalled`。
- 前端行内进度条（N/M 块 · 已用时/预计剩余）、完成统计弹窗；「部分完成」文案区分分块失败（可重试）与超出 400 条上限（未纳入本次评审）。

**兼容性说明**
- `POST /api/documents/{id}/ambiguity-review` **默认行为由同步改为异步**（返回 `{job_id,status,type}`）；需要旧同步响应（含 `findings` 明细）的调用方请加 `?wait=true`。
- 新增 AiJob 类型 `ambiguity_review`；无数据库迁移；新配置 `ATP_AMBIGUITY_LLM_CONCURRENCY`（默认 4）。
- pytest **594 passed**；`npm run build` 通过。

---

## 2026-12-05 · 用户使用手册 v1.1（驾驶舱/全局样式 + 评测中心/AI 配置截图）

**文档**
- `docs/18-平台用户使用手册.docx` 升级 v1.1：新增「本版更新」页；4.1 工作台按新「驾驶舱」重写（含数据链路状态颜色/流转表：已完成绿✓ / 当前建议白高亮 / 未开始灰序号 / AI 状态 / 中断任务提示，点击直达、全宽与响应式说明）；4.8 AI 评测中心补充四页签、空态创建入口与创建弹窗/金标空态截图；4.11 AI 配置补充 Embedding 用途/同源要求/测试方法及内置模型示例表（OpenAI/BAAI/Ollama、维度）。
- 全量 19 张截图于 2026-12-05 按当前构建重拍（1440×900），新增 dashboard-chain / evaluations-create / evaluations-datasets / ai-config-embedding 截图；`docs/tools/gen_manual_docx.py` 截图目录修正、输出直接写 docs/18、封面版本/基线更新。

**兼容性说明**：纯文档与截图更新，无代码/API/数据库变更；pytest 589 passed 不变。

---

## 2026-12-05 · 样式重构后按钮回归 + Embedding 说明强化

**修改**
- AI 配置 Embedding 下拉选项改为「模型名 + 服务商/维度」：text-embedding-3-small（OpenAI · 1536 维）、text-embedding-3-large（OpenAI · 3072 维）、bge-m3（BAAI 开源 · 1024 维 · 多语言）、bge-large-zh-v1.5（BAAI 开源 · 1024 维 · 中文）、nomic-embed-text（Ollama 本地 · 768 维）；说明明确需与上方 Base URL 同源且服务商支持 OpenAI 兼容 `/embeddings`，不支持时留空即可。
- 按钮功能回归：无头 Chrome + 隔离库真实点击 40 项（导航/弹窗/抽屉/确认框/筛选/分页/Toast，含命中检测）全部通过，0 JS 异常/0 console error/0 HTTP≥400；未发现样式重构导致的按钮失效。

**兼容性说明**：仅 AI 配置前端展示与文案调整，无 API/数据库变更；pytest 589 passed、npm run build 通过；证据 `docs/test-reports/button-regression-20261205/`。

---

## 2026-12-05 · 工作台驾驶舱重做 + 全局字体/结构统一

**修改**
- 工作台改为全宽驾驶舱：移除内容居中限宽（修复超宽屏两侧大留白），深色驾驶舱头部承载日期/状态/快捷入口/可点击数据链路，5 张指标卡桌面一行（1200 以下 3 列、768 以下 2 列），两栏面板（下一步建议/待办/最近项目 + 运行中任务/最近执行/最近操作），留白与字号适度。
- 全局字体与结构统一：去掉 `el-main` 与 `.page` 双重内边距、统一全宽页面内边距；顶栏 64px、页面标题 16px/600、卡片标题 15px/600、卡片圆角 10px、表头 600 字重、对话框/抽屉标题 16px/600、指标数字 24–26px。
- 修复全宽后暴露的需求列表固定「操作」列遮挡「优先级」列（58px），收紧列宽后 10 列全部可见；统一表格行内按钮间距 6px 避免操作列折行（操作列 264px，行高 55→32px）；孤儿 AI 任务（is_stalled）不再显示为运行中。

**兼容性说明**：仅前端样式/布局调整，无 API/数据库变更；全量 pytest 589 passed、npm run build 通过；前后对比及 1440/1920 截图见 `docs/test-reports/dashboard-redesign-20261205/`。

---

## 2026-12-05 · 浏览器交互式 UX 复检（第二轮，真实点击走查）

**修复**
- 测试点表格列宽重排：修复来源列被 fixed 操作列遮挡、操作按钮折行（行高 55→32px），「待复核原因」改 tag ⓘ+tooltip，失效状态筛选补联动。
- 文档中心：修复「自动识别」下拉默认空值；列宽重排后 7 列全可见；重新解析按钮按类型条件显示；接口测试点/用例生成 popover 参数补可见 label 与示例。
- 环境管理：表单补 Token/允许 Host/超时/响应上限字段说明；列表响应上限显示为 MB；同名覆盖确认与非法 Base URL 提示实测生效。
- 评测中心：概览空态加创建直达按钮、金标数据集空态补引导；执行中心 0 可执行用例改为 warning 提示（不再提示“执行已开始”）。
- 质量检查疑似遗漏补总数；AI 配置 Prompt 任务类型改为内置枚举下拉。

**兼容性说明**：纯前端交互与文案调整，无 API/数据库变更；pytest 589 passed、前端 build 通过。走查证据见 `docs/test-reports/ux-walkthrough-20261205/`。

---

## 2026-12-05 · 易用性体检修复批次（AI 配置 / 调用日志 / 列表与空态）

**新增**
- `POST /api/ai/test-embedding`：Embedding 模型连通性自检（复用已保存 Base URL/API Key，支持表单覆盖；返回 `dimension`/`latency_ms`/`model`，错误文案脱敏），供「AI 配置」页「测试 Embedding」使用。
- AI 配置页 Embedding 模型改为「示例下拉 + 可自由输入 + 一键自检」，说明拆为「用途 / 怎么填 / 示例」。

**修复**
- 调用日志支持任务类型/状态筛选与分页（默认 20，可切 50/100，显示总数；筛选后回第 1 页），状态以 tag 展示、成本格式化，补齐文档歧义评审/评测 LLM 评审枚举。
- 「页面渲染出现异常」不再对接口失败重复弹出（接口错误只提示一次具体原因）。
- 需求分析：修复分析按钮永久 loading（jobId 残留导致 analyzing 无法复位）；行内通过/驳回加确认与 loading；粒度反馈后详情即时刷新；批量生成测试点对「待复核被跳过」前置提示并修正结果提示等级。
- 测试点：新增失效状态筛选、分页尺寸切换、生成任务运行中禁用重复提交、编辑后抽屉同步刷新。
- 评测中心：创建任务切换项目时重载选项并清空已选；执行中禁用其它执行按钮并提示；任务列表补进度/创建时间；去掉重复数据集请求。
- 质量检查：筛选自动回第 1 页；进入页面自动打开最新报告、打开报告重置筛选并置顶。
- 执行中心：完成汇总按失败数用 warning 样式；详情结果表限高+筛选+分页；修正「最长约 10 分钟」为 2 小时。
- 文档中心：重新解析仅文本类文档可用（加确认/loading），版本抽屉加 loading 与当前版本标记，无项目时禁用上传并引导建项目。
- 环境/项目：修正 Token「加密保存」错误文案；同名环境覆盖二次确认；项目搜索/删除分页复位；系统地址标注为备注字段；后端错误文案中文化。
- 统一列表空态（表格 `#empty` 插槽），移除页面重复空态。

**兼容性说明**：无数据库迁移；新增 1 个只读自检端点；前端 dist 全量重建；既有 API 响应结构未变（`/ai/call-logs` 此前已支持分页参数）。

---

## 2026-12-04 · 交付打包规则（对外交付包 / 源码交付包）

**新增**
- `打包交付.command`（可重复使用）：双击 → **对外交付包**（普通使用者安装包：后端源码+迁移+前端 dist+docs/05/18+CHANGELOG+脱敏 .env.example+启动/停止脚本）；`bash 打包交付.command source` → **源码交付包**（开发者版：前端完整源码+backend/tests，不含 dist）。统一排除：内部文档（00/04/06/08/13、plans/、releases/、archive/、test-reports/、assets/、tools/）、AGENTS/审查指南/打包脚本、backend/storage、真实 .env、缓存与开发依赖。规则只作用于打包内容，**不从仓库删除内部文件、不改动版本 tag**。
- README 增补「打包交付」说明与发布记录索引现状修正（基线 581→583、发布记录/验收报告去「草稿」字样、任务记录标注已归档）。

**兼容性说明**：纯打包工具与文档，无代码变化；后端 583 passed / 前端 build 不变。

---

## 2026-12-04 · **V1.0.0 发布（带已知限制准出，tag `v1.0.0`）**

- 人工拍板「带已知限制准出」：六条准出条件证据全部满足；限制=异常场景真实环境注入未专项执行（自动化覆盖，§5.4 部分验证），按规划 §5.5 备注发布。
- 发布基线：pytest **583 passed**、前端 build（含 vue-tsc + 事件绑定检查）通过、迁移 0016、30 表 / 95 端点；真实文档 4 链路验收 + 浏览器全量 UI 走查（P0=0/P1=0/P2-1 已修复）+ 粒度反馈 + 阈值校准全部完成。
- 版本冻结自准出起生效：只接受阻断性 Bug 修复；新功能与优化进 V1.1（路线见 docs/plans/19 §7）。
- 文档：发布记录转正 `docs/releases/21`、验收报告定稿 `docs/releases/22`、任务记录归档 `docs/releases/20`、规划决策清单勾选 `docs/plans/19` §9；4 个 UI 观察项口径处置记录在案。

**兼容性说明**：本条目为版本收口，无代码变化（后端 583 passed / 前端 build 不变）。

---

## 2026-12-04 · V1.0.0 收尾三项：全量 UI 走查 + 粒度判读反馈 + 评测阈值校准

**新增**
- 浏览器全量 UI 走查（Chrome CDP headless，12 页 + 抽屉交互，只读）：console error=0、≥400 请求=0、白屏=0；结论 P0=0/P1=0/P2=1/观察项 4；证据 `docs/test-reports/e2e/20261204-v100-ui/`（27 截图 + 报告）。
- 需求粒度判读（HR/支付各抽样 30 条）与反馈：18 条过细需求写入 `too_fine` 粒度反馈（meta+澄清+审计）；A/B 实测反馈后测试点更精炼（5 vs 7，冗余碎片消失）；报告 `docs/test-reports/granularity-judgment-20261204/`。
- 评测阈值校准（真实数据标定）：金标对照 0.6/0.5、A3 0.35/0.15 **维持现值并留证据**（误配率 2.3%/2.0%；A3 60 条标注基线，unsupported 档 55% 为值型证据引文，属抽取粒度问题）；报告与标注集 `docs/test-reports/threshold-calibration-20261204/`。

**修复**
- UI 走查 P2-1：接口用例详情抽屉新增「接口请求」（方法/路径/参数/头/体）与「断言」（类型/路径/期望值）展示（`TestcasesView.vue` + `api/testcases.ts` 类型补齐），CDP 定向复核通过。

**修改**
- `evaluation/metrics.py`、`quality/evidence_support.py`：阈值常量不变，注释与 `limitation` 补充校准依据与值型证据口径说明（非行为变更）。

**兼容性说明**：零迁移、零端点增删；后端行为无变化（pytest 583 passed 不变）；前端为纯展示增强。

**基线**：pytest **583 passed**（不变）；前端 build（含 vue-tsc）通过；迁移 0016。

---

## 2026-12-04 · V1.0.0 真实文档端到端验收（4 文档全链路 + 2 缺陷修复）

**验收**（隔离库 + 8012 + mock 9777，生产库零写入；证据 `docs/test-reports/e2e/20261204-v100-real-docs/`）
- 功能链路：HR-PRD 741 需求→62 测试点→14 用例；支付-PRD 735 需求→22 测试点→10 用例；审核/编辑/回滚/审计全走通。
- 接口链路：Word 接口文档 31+30 specs→测试点 664/594→LLM 用例 12/8（契约校验真实拦截 1 条未声明断言字段）；mock 执行（1 通过/10 业务码差异，原因清晰）+ pytest 导出 11 条。
- 金标闭环（真实数据）：draft 拒绝 400；跨项目/类型/不存在 3×400；干净基线 5/5 exact_match 100%→漂移精准检出 failed/critical_missing（80%）；质量检查 817 对象；A3 新口径真实分布 709/55/29/0。

**修复（验收发现，先补失败测试后修复）**
- 功能用例回滚不恢复业务内容：`rollback_case` 扩展为恢复快照中存在的全部业务内容字段（steps/preconditions/expected_result/test_data/module_name）。
- 空 token 执行整批崩溃（`Illegal header value b'Bearer '`）：`_prepare_headers` 替换 `{{token}}` 后丢弃空值/裸 `Bearer` 头，未鉴权直接执行并如实记录。

**兼容性说明**：零迁移、零端点增删；回滚行为变化（修复缺陷，向后兼容——历史快照缺字段时按 `field in snapshot` 守卫跳过）。

**基线**：pytest **583 passed**（581 + 2 回归）；前端 build 通过；迁移 0016。

---

## 2026-12-04 · 文档目录分层重组（活文档留根 + plans/ + releases/）

**修改**
- `docs/` 按生命周期分层：根目录只留活文档（00/04/05/06/08/13/18）；已完结方案移 `docs/plans/`（01/02/10~17/19）；版本记录移 `docs/releases/`（20/21/22）；`archive/`、`test-reports/` 不动。
- 全仓 317 处 `docs/N` 引用路径同步更新（含 06 历史条目——仅路径、内容零改动；代码仅注释/docstring）；`docs/13` 重写为分层目录指南，`README` 索引按层重组。
- 新引用规则：方案类 `docs/plans/N`、版本记录 `docs/releases/N`、活文档仍 `docs/N`（维护规则见 docs/13 §4）。

**兼容性说明**
- 纯文档/注释改动，零代码行为变化：后端 pytest 581 passed、前端 build 通过均不变；`git mv` 保留全部文件历史；docx 手册与 AGENTS.md 零改动。

**基线**：pytest **581 passed**（不变）；前端 build 通过（不变）；迁移 0016。

---

## 2026-12-04 · V1.0.0 收尾批次：P1-01~P1-04 + P2-01/P2-02 修复与版本文档整理

**修复（可信度收敛，规划见 `docs/plans/19`）**
- **P1-01 契约负向判定**：`contract_guard._is_negative` 不再仅凭断言字段名/JSONPath 判负向；只有断言**文档声明的业务错误码**才豁免必填校验，成功业务码/未声明错误码/其他字段一律按正向保守校验。
- **P1-02 金标准入**：`POST /evaluations/datasets` 仅接受本项目「已审核通过（approved）」且未删除、未失效的用例，不合格整批 400 并列出 ID；金标快照新增来源用例 ID/版本/项目/类型/审核状态（JSON 附加，零迁移）；前端候选列表只展示合格用例。
- **P1-03 评测数据边界**：`source_type=dataset` 评测强校验数据集项目/类型与任务一致，数据集内混入其他项目测试点、数据集不存在均 400；前端数据集下拉按评测类型过滤。
- **P1-04 金标对照增强**：`reference_match` 四档确定性判定（`verdict`：`exact_match`/`partial_coverage`/`critical_missing`/`conflict`）——功能对照前置条件/步骤内容/预期/规则关联，接口对照方法/路径/参数/关键头/请求体/断言；合理改写不误杀、语义漂移不放过；`contract_conformance` 补断言字段白名单；前端差异码中文标签。
- **P2-01 证据指标口径**：A3 指标改名「证据文本匹配度观测」，报告分节新增 `title/note/limitation`（明确文本相似度≠语义正确性评分）。
- **P2-02 领域守卫口径**：黑名单命中改为「疑似领域污染，请人工复核」，不再直接定性污染。

**文档**
- 新增 `docs/plans/19`（收尾规划原文）、`docs/releases/20`（当前任务与准出状态）、`docs/releases/21`（发布记录草稿）、`docs/releases/22`（准出验收报告草稿）、`docs/test-reports/V1.0.0-P1修复回归报告.md`、`docs/archive/README.md`（历史归档索引）；`docs/05/06/08/13`、`docs/plans/10/11/12`、`README.md` 同步（A3 口径/基线/索引）。

**兼容性说明**
- 零迁移（迁移基线 0016）、零端点增删、零历史数据改写；金标快照/评测样本新增字段均为 JSON 附加键，旧数据向后兼容。
- 行为收紧（向后兼容）：非法金标创建与跨项目/跨类型数据集引用从「看似成功」变为明确 400；金标对照口径更严格，历史评测任务重跑时部分「通过」样本可能变为「待复核/失败」（口径修正，属预期）。

**基线**：pytest **581 passed**（547 + 新增 34 条回归）；前端 `npm run build`（含 vue-tsc + 事件绑定检查）通过；干净库 `alembic upgrade head` 通过。

---

## 2026-12-04 · 用户手册 Word 化（docs/18：md → 详细 docx）

**新增**
- `docs/18-平台用户使用手册.docx`（Word 版，1.8MB）：11 章 + 附录覆盖整个系统——平台定位/核心概念/10 步快速开始/11 个页面逐页详解（定位+功能表+为什么这样设计+截图）/可信度体系与证据链/审核工作流/接口自动化链/需求迭代失效复核/数据备份/19 条 FAQ/术语表/.env 配置速查；15 张实测截图（新增 8 张：工作台/项目/文档/质量检查/评测/环境/执行/AI 配置）。
- 生成脚本 `docs/tools/gen_manual_docx.py`（可复现更新手册）；截图源 `docs/assets/screenshots/`（15 张）。

**删除/替换**：`docs/18-页面功能与设计图解.md` 删除（用户要求替换为 docx）；`docs/05/13` 指针改为指向 docx。

**兼容性说明**：纯文档产出，无代码/接口/数据变化；后端 547 passed、前端 build 通过不变。

---

## 2026-12-04 · 体验优化 C+D：证据可视化 + 连续审核流 + 截图版图文手册

**新增**
- **C 证据可视化**：需求详情顶部一句话可信度摘要（可信度 · 需求证据 N 条 · 规则 M/N 有原文引文）；业务规则表「证据」列（N 条原文引文悬停可读 / 未验证灰标）；用例详情「来源证据」时间线。后端：详情端点 `rules[].evidence` 下发规则级引文（`get_requirement` 新增 `rule_evidence` 映射，一次查询无 N+1）。
- **D 连续审核流**：需求/测试点/用例三页详情抽屉「通过并锁定 / 驳回」快捷按钮（需求/测试点新增，用例页扩展），审核后自动打开本页下一条待复核（当前列表范围内，处理完提示刷新；写审计）。
- **文档**：新增 `docs/18-页面功能与设计图解.md`——截图版用户手册（可信度分层体系、三页逐控件功能、为什么这样设计、机制对应表；`docs/assets/screenshots/` 7 张隔离库实测截图）；`docs/05`（页面操作详解同步 + v45）、`docs/plans/15`（新增 §3.8 界面设计四原则）、`docs/06/08/13` 同步。

**兼容性说明**：后端仅详情端点响应加 `rules[].evidence`（加性）；前端连续审核仅影响交互流程，无数据模型变化；生产库零写入（复验全部在隔离副本）。

**基线**：pytest **547 passed**（545 + 2）；前端 build（含 vue-tsc）通过；Chrome CDP 隔离环境复验 4/4 场景通过（含服务器日志级证据：GET 123 → PATCH 123 → 自动 GET 2584 的连续审核跳转）。

---

## 2026-12-03 · 体验优化 P0：统一可信度分层 + 默认减负视图（纯前端）

**新增**
- `labels.ts` 新增 `credibilityLevel`：统一「可信度」五层——已失效 / 待复核（hover=原因+下一步）/ 未知依据 / 推断 / 明确；需求/测试点/用例三页列表新增「可信度」列。
- 三页默认「仅看待复核」减负视图：默认 `review_status=needs_review` + 一键切换按钮 + 说明条；深链跳转（requirement_id/test_point_id）自动展示全部，避免刚生成的草稿被默认筛选遮挡。
- 生成前预期管理：需求页（单条/批量）与测试点页批量生成功能用例前，会话内首次弹「生成前说明」——无依据/推断内容将标「待复核」、生成不改需求审核状态；取消则不调用。

**兼容性说明**：纯前端改动（4 文件），无后端/接口变化；默认筛选行为变化仅影响页面初始视图（可一键切回全部；URL 显式带筛选参数时以 URL 为准）。

**基线**：后端 545 passed（无后端改动）；前端 build（含 vue-tsc）通过；Chrome CDP 复验 4/4 场景通过。

---

## 2026-12-03 · docs/plans/17 阶段四：歧义评审截断修复 + 拆分粒度 + Prompt 追溯

**修改**
- 文档歧义 LLM 评审分块化：60 条/块逐块评审（operation_id 含块内容指纹）、块失败隔离不拖垮其余块；上限 400 条显式计入未评审；响应新增 `total_requirements/reviewed_count/partial` 与 `llm.chunks/failed_chunks/reviewed_requirements`；状态 `ok/partial/unavailable`（partial = 部分完成）；确定性规则始终全量。
- **新增** `POST /api/requirements/{id}/granularity-feedback`（`too_coarse/too_fine/ok`）：写需求 `meta.granularity_feedback` + 澄清（kind=granularity，幂等）+ ReviewRecord 审计；too_coarse → 该文档重新分析时全文档细粒度抽取且不复用旧检查点（口径变化守卫）；too_fine → 测试点生成提示注入「合并碎片、避免过度拆分」。
- **Prompt 追溯**：需求 `meta.prompt_version` 回填并随 brief 下发；测试点（模板/LLM 路径）`prompt_version` 回填。
- 前端：文档中心行内「歧义评审」按钮（已评审 x/y + 部分完成/降级提示）；需求详情「拆解粒度反馈」下拉 + Prompt 版本/粒度反馈展示。

**兼容性说明**：无数据库迁移、无破坏性接口变化（响应均为加性字段）；粒度反馈为空时行为与旧版一致（不强制细粒度）；歧义评审 LLM 调用次数随需求数增加（60 条/块），单块失败不失败整体。

**基线**：pytest **545 passed**（535 + 10 新增）；前端 build（含 vue-tsc）通过。

---

## 2026-12-03 · docs/plans/17 阶段三：人工金标评测闭环

**新增**
- 评测支持功能 + 接口用例：`EvaluationRunIn.target_type`（默认 functional 兼容旧行为）；接口指标复用 `contract_guard`（`contract_conformance` 契约一致性——无 ApiSpec 标 skipped 不伪造 / `request_completeness` / `association` / `traceability`）。
- 金标数据集闭环（复用 Evaluation 四表，无迁移）：`POST/GET /evaluations/datasets[/{id}]`——人工确认用例快照为参考基准（含证据/规则关联/断言/请求，`is_verified=1`）；`source_type=dataset` 评测复用 run.dataset_id/dataset_version 做逐样本漂移对照（`reference_match`：功能比标题/步骤/预期，API 比方法/路径/断言集合）。
- LLM 评审（`judge.enabled` 开关）：findings 必须携带**逐字原文依据**（规范化空白后在快照原文中完整出现，非法引文丢弃）；结论存 `judge_results` 仅作复核建议——不自动批准、不改资产；LLM 不可用优雅降级不阻断评测。
- 评测快照补全 `rule_refs`/`evidence`（API 用例另含 `request`/`assertions`/`api_spec_id`）。
- 前端评测中心：创建任务加用例类型/数据集来源/LLM 评审开关；新增「金标数据集」页签；样本抽屉展示 LLM 复核建议。

**兼容性说明**：无数据库迁移（JSON 加性字段 + 既有列）；既有评测任务/接口行为不变（默认 functional）；样本 brief 新增 `judge_results`/`reference_results` 字段（加性兼容）；评测仍然只读，不修改正式用例。

**基线**：pytest **535 passed**（524 + 11 新增）；前端 build（含 vue-tsc）通过。

---

## 2026-12-03 · docs/plans/17 阶段二：API 用例生成前接口契约校验

**新增**
- `backend/app/casegen/contract_guard.py`：纯函数 `validate_case(api, request, assertions)`——请求方法/路径与契约一致（路径允许 `path_params` 渲染后的具体路径）、路径参数非空、必填 query/header/body 字段存在（**负向用例豁免**：断言 4xx/5xx/`status_not_in`/业务码时有意省略必填不误报）、`status_code` 期望码必须 ∈ 契约 responses（Word 文档「HTTP 200+业务码」约定豁免）、空断言标记不可直接执行；响应字段复用 C1 白名单。
- `generator._from_llm_point` 接线：契约问题 → `needs_review`（`review_reason=contract_unverified`）+ `quality_issues`，不静默丢弃；仅 C1 字段问题时保持 `assertion_field_unverified`（兼容历史）。

**兼容性说明**：无数据库迁移、无新端点、前端零改动；守卫只作用于**新生成**的 LLM 接口用例（规则/fuzz/schemathesis 用例由契约确定性推导，不重复校验）；生产库历史数据不动。

**基线**：pytest **524 passed**（508 + 16 新增）；前端 build 通过。

---

## 2026-12-03 · docs/plans/17 阶段一：规则证据链与虚假覆盖修复

**修复（docs/plans/17 阶段一，四阶段质量优化的第一环）**
- **规则证据链**：`ExtractedRule` 增加 `evidence`；抽取 prompt 的 rules schema 加 evidence 与纪律；`_persist_requirement` 复用 `_quote_ok` 校验规则引文并写入 `target_type='business_rule'` 证据（replace 模式）；无有效引文的规则保守降级（`is_explicit=false + needs_confirmation=true + reasoning` explicit→inferred）。读取端（测试点 `_rule_evidence`、用例生成上下文、用例 `evidence` 字段）原本已存在，写入端补齐后「分析→测试点→用例」证据可追溯闭环。
- **移除三处虚假覆盖兜底**：泛化主流程测试点 `rule_refs` 从全规则改为 `[]`（改挂需求级证据）；LLM 测试点精确匹配失败保持空关联；功能用例 `covered_rules` 为空保持空关联（`_case_row` 不再兜底全关联）。
- **覆盖计划三态化**：`stats.coverage_plan` 区分已验证（关联+规则级证据）/ 未验证关联（有关联无证据，另列 `unverified_dimensions`、不消除缺口、生成提示勿重复）/ 未覆盖；调用方一次查询注入 `evidence_rule_ids`。

**兼容性说明**
- 无数据库迁移（`Evidence` 表复用 `target_type='business_rule'`）、无新端点、前端零改动；响应仅 `stats` 增字段（`coverage_plan.unverified_count`、`rule_evidence` 等，加性兼容）。
- 抽取 prompt 文本变化 → `system_fp` 缓存键变化，旧抽取缓存自动不命中（无错配）；检查点 chunk_fp 不变，不触发生产库重分析。
- 历史规则无规则级证据 → 覆盖计划标「未验证」，不假装有证据；`rules_covered` 等数字会诚实下降（预期语义变化，非退化）。
- 既有测试断言按新语义更新（docs/plans/17 需求语义变化）：`test_b2_coverage_plan_before_and_after`（未验证不消除缺口）、`test_llm_inferred_point_links_rules_and_needs_review`（精确命中口径）、`test_tc005`/`test_e2e_flows` 抽取 mock 补规则引文、`test_coverage_plan` 三处补 `evidence_rule_ids`。

**基线**：pytest **508 passed**（498 + 10 新增）；前端 build 通过。

---

## 2026-12-03 · 表格行直采判分裁决（不并入主链）+ P2-⑤ 不排期

**裁决**
- 表格行确定性直采（`app/requirement/table_rows.py`，176 候选）经 30 行人工判分 + 全量 176 行机器复核：**LLM 对 167 个真实可测点覆盖率 100%**，直采增量价值为 0；**不并入主链**（直采误报 5.1% 集中在文档元数据表、颗粒度劣于 LLM 的 1 行 2–6 条单断言、省 token 动机不成立——实测 0 失败、最坏单块 10.5K tokens 距 26K 截断线 2.5× 裕度）。
- 直采模块**保留但改用途**：由「需求生成器」改为「表格覆盖度自检器」（输出未被任何需求覆盖的表格行清单，零 LLM 成本、零资产污染、可进 CI）。
- **P2-⑤ 文档级系数自适应不排期**：当前安全裕度已足，系数更准只会让块更多更慢，且运行时自适应会使块边界漂移、导致历史检查点整体失效。替代动作：`analyze_concurrency` 2→4（改 env，零代码，墙钟约 2×）+ 离线标定脚本（一次性 ~1h）。

**数据/文档**
- `backend/storage/pilot/table_row_pilot_doc6.md`：30 行「人工判定」列已填（✓29 / ✗D1 / ✗L0 / D+0），追加判分口径、汇总、全量核验、口径修正与裁决章节；同名 `.json` 增加 `judgment`/`covering_requirement_ids`/`citation_mismatch`/`judgment_summary`/`full_scan`。
- `docs/plans/16` 升 v2：新增 §3-Q4 裁决段与 §8 决策表。
- **口径修正**：试点原统计「LLM 证据引用命中 64 行（36%）」「表格来源需求 66 条」为测量伪影（整行 Markdown 匹配 vs 单元格级证据；漏计裸单元格引用），真实值 **231 条表格来源需求 / 真可测点覆盖率 100%**；30 行样本中 7/30 的引用匹配为误配。

**兼容性说明**：无业务代码、无 API、无数据库变更；仅文档与试点产物更新。`backend/storage/` 在 `.gitignore` 内，pilot 两文件不受 Git 跟踪，裁决结论同步写入 `docs/plans/16` 留痕。

**基线**：pytest 497 passed（不变）。

---

## 2026-12-03 · 判分裁决收口（直采改自检器 + 并发 2→4 + P2-⑤ 放弃）

**新增**
- `table_rows.table_coverage_report` 表格覆盖度自检器（单元格级匹配 + 元数据排除透明列出）+ CLI `python -m app.requirement.table_rows --document-id N`；doc6 实测 167/167 覆盖、0 未覆盖。
- `analyze_concurrency` 默认 2→**4**：一次性库 + 8 块实测 0 错误/0 429、延迟中位 36.6s（并发 2 基线 47.1s）无排队、墙钟/块 ≈2.8×。

**决策（docs/plans/16 §9）**
- Q4 直采不并入主链（LLM 覆盖 100%、直采误报 5.1%、颗粒度劣势）；模块改自检器。
- P2-⑤ 文档级系数自适应：同内容双标签不存在、自举不收敛 → **不可标定，放弃**。

**兼容性说明**：自检器为纯函数+CLI，不接主链路；并发默认值变更仅影响分析任务速度；无 DB 结构变化。

**基线**：pytest **498 passed**（497+1 回归）；服务已重启。

---

## 2026-12-03 · doc8（HR）重分析完成 + 标定回馈结论

**数据**
- HR v2 用新分块器重分析：46/46 块成功、0 失败；需求 dv9 1,602→2,259；95.6% explicit；最坏单块 49 条（旧 63）；质量门 15 告警 + 1 fine-retry（均非失败）。
- 标定回馈（doc6+doc8 双标签）：cells 系数稳定（0.383/0.382），items/sentences 文档风格差异大（2.697/0.879 vs 0.768/2.017）——doc6 系数在 HR 相对 MAE 46%，但零截断零失败。候选 P2-⑤ 文档级系数自适应。

**兼容性说明**：无代码变化；生产库 doc8 需求数据更新（重分析前已备份）。

**基线**：pytest 497 passed（不变）；服务已重启。

---

## 2026-12-03 · 分块预算补强（宽表单元格切分 + 单原子句/行切分）

**修改**
- `_table_chunks` 增加 `MAX_TABLE_CELLS=36` 单元格预算（宽表按列数约束，与 est 公式同口径）。
- 新增 `_split_atom_by_budget`：产出预算超限的单原子按句边界、再按行切分（含表格原子不切）。
- doc8（HR）v2 重分析启动（新分块器 46 块；生产库已备份 pre-doc8）。

**兼容性说明**：只影响 docx 有序路径切块；doc6 现有分析结果不回改。

**基线**：pytest **497 passed**（496+1）。

---

## 2026-12-03 · P3-④ 显式 max_tokens（截断显式化）

**新增**
- 配置 `ATP_LLM_MAX_OUTPUT_TOKENS`（默认 0 = provider 默认）；`call_structured` 在 >0 时显式传 `max_tokens`；LLM 缓存键纳入该值。

**兼容性说明**：默认 0 行为不变；无 DB/接口变化。

**基线**：pytest **496 passed**（493+3 新增）。

---

## 2026-12-03 · P2-③ 表格行确定性直采试点（不接主链，待人工判分）

**新增**
- `app/requirement/table_rows.py::extract_table_candidates`：表格数据行 → 候选需求（确定性、零 LLM；quote=行 Markdown 逐字原文；首列空行跳过）；docx ordered/legacy、pdf 支持。
- 试点报告 `storage/pilot/table_row_pilot_doc6.md`（30 行人工判分表）+ `.json`（全量数据）：doc6 v2 共 176 行候选，LLM 证据引用命中率 36%。

**兼容性说明**：纯新增模块，不落库、不改主链路、无 API/DB 变化。

**基线**：pytest **493 passed**（487+6 新增）。

---

## 2026-12-03 · P2-② 全局大纲确定性注入（开关默认关）

**新增**
- `chunker.build_document_outline`：确定性生成文档全局大纲（docx/markdown 章节树 + 术语/缩略语表，≤800 字符），零 LLM 成本。
- 抽取 user 提示可选注入「文档全局大纲（仅用于理解上下文，不得作为需求或证据来源）」；LLM 缓存键含大纲指纹。
- 配置开关 `ATP_ANALYSIS_OUTLINE_ENABLED`（默认 false）、`ATP_ANALYSIS_OUTLINE_MAX_CHARS`（800）；开关切换时旧检查点整体失效并全量重抽。

**兼容性说明**：默认关闭，现有行为不变；仅大纲非空时向抽取函数传参（不破坏既有调用签名）；无 DB/接口变化。

**基线**：pytest **487 passed**（480+7 新增）；前端 build 通过。

---

## 2026-12-03 · P2-① est 产出预估系数标定（job27 实证拟合）

**修改**
- 新增 `chunker.estimate_planned_output`：打包用产出预估 = 0.4×表格单元格数 + 2.7×列表条目数 + 0.9×句数（doc6 v2 的 17 块 632 条真实产出拟合，相对 MAE 29%，est×1.75 覆盖全部块）。
- `estimate_output_potential` 保留原公式，仅用于 too_coarse/too_fine 质量门（语义不变，回归测试绑定）。
- 常量：EST_SAFETY 1.5→1.75（EST_LIMIT≈14.3）、MAX_TABLE_ROWS 30→10、MAX_TABLE_CHARS 2400→800。

**兼容性说明**：只影响 docx 有序路径未来分析的切块预算；doc6 现有分析结果不回改（检查点 chunk_fp 守卫隔离新旧分块）。

**基线**：pytest **480 passed**（477+3 新增）。

---

## 2026-12-03 · 需求分析切块粒度修正 P0/P1（产出预算分块 + 检查点指纹守卫）

**新增**
- 产出预算动态分块（docx ordered 路径）：按确定性产出预估（表格行/列表条目/散文段落）合并小章节与小表组，est 限 ≈16.7 条、单块输入上限 12,000 字符；跨章节合并时正文前补章节标题；粒度常量重标定（CONTEXT_TAIL 200、MAX_TABLE_ROWS 30、MAX_TABLE_CHARS 2400）。
- 检查点内容指纹守卫：迁移 **0016** 给 analysis_chunk_checkpoint 加可空 chunk_fp 列；续跑复用前校验块文本指纹，分块逻辑演进后旧检查点不再误复用（存量 NULL 行不复用，一次性重抽）。
- `_is_too_coarse`/`_is_too_fine` 相对化重标定：以产出潜力为基准（est≥2 且 produced < max(2, 0.3×est) / 短块 produced > 2×est），替代 800 字符绝对阈值。

**修改**
- reparse 端点：文本类文档不再原地覆盖同版本 parsed，改为新建版本行（响应新增 `version` 字段；二进制仍 400）。
- 指纹函数单一来源：extractor 改用 chunker.chunk_fingerprint。

**数据**
- doc6（电商支付中心 PRD）用原 docx 重建解析版本 v2：ordered_blocks=293、23 张表格（9,278 字符）首次进入分析；新分块 17 块（旧 59 碎块）。生产库已备份（storage/backups/），迁移 0015→0016。

**兼容性说明**：无破坏性迁移（0016 加可空列，可 downgrade）；非 docx 格式分块行为不变；API 无破坏性变更（reparse 响应新增字段）。

**基线**：pytest **477 passed**（472+5 新增）；前端 build 通过。

---

## 2026-12-03 · 新增切块粒度修正方案（docs/plans/16）

**文档**
- 新增 `docs/plans/16-需求分析切块粒度修正方案.md`：对补充简报的逐条实证复核（否决"单次整篇"；修正 120s 超时墙、218/287/639s 数字）；新发现检查点内容指纹守卫缺失、reparse 端点拒二进制、2,100 条需求两代产物；Q1-Q8 逐条回答；五步修正方案 + 粒度常量清单。
- 索引同步：`docs/13`、`README.md`、`docs/plans/10`、`docs/08`。

**兼容性说明**：纯文档，无应用代码/接口/数据库变化。

**基线**：pytest 472 passed（不变）。

---

## 2026-12-03 · 核心逻辑通俗讲解升级 v2（docs/plans/15 深入浅出·函数级拆解）

**文档**
- `docs/plans/15-核心逻辑通俗讲解.md` v1→v2：新增代码地图（文件→函数）、核心表关系与通用字段、按真实执行顺序的 7 层拆解（每层含伪代码本质与"为什么这么设计"反例）、五个统一模式、从零实现心智模型、术语说人话表；简历素材与面试问答保留。
- 索引同步：`docs/13` §1 表、`docs/08` 快照。

**兼容性说明**：纯文档，无应用代码/接口/数据库变化。

**基线**：pytest 472 passed（不变）。

---

## 2026-12-03 · 新增核心逻辑通俗讲解（docs/plans/15）

**文档**
- 新增 `docs/plans/15-核心逻辑通俗讲解.md`：面向对外沟通与简历的通俗讲解——一句话定位/30 秒电梯陈述、痛点、架构图、核心三步逐链拆解、六条设计理念、简历素材（项目一句话 + bullet + 可聊数字）、5 个面试问答预演、30 秒记忆卡。
- 索引同步：`docs/13` §1/§5（v2）、`README.md`、`docs/plans/10` §12 导航、`docs/08` §0。

**兼容性说明**：纯文档，无应用代码/接口/数据库变化。

**基线**：pytest 472 passed（实测复验，不变）；95 端点 / 30 表口径复测一致。

---

## 2026-12-03 · 字段优化第一批（9 项展示/补全）

**修复（前端展示层，无状态机/接口/数据库变化）**
- 需求列表列宽重排，`下游` 测试点/用例计数不再被固定操作列遮挡。
- 测试点详情标签不再换行；测试点编辑补 `模块/描述/前置条件`（保存生效）。
- 用例详情补 `模块/保护状态`；列表列名改 `用例类型/测试场景`；导出按钮标注 `（已通过）`。
- 版本回滚原因由英文 `ui rollback` 改为 `回滚到 vN`。
- 澄清点按钮按状态显示（open：已解决/忽略；closed：重新打开）。
- 测试点/用例批量审核提示区分 `已通过/已驳回 N 条`。

**兼容性说明**：仅前端展示与既有编辑表单补字段；后端接口/数据库不变。批量提示文案变化，依赖旧文案的脚本需同步。

**基线**：pytest **472 passed**；`npm run build` 通过；隔离环境 8/8 字段复验通过。

---

## 2026-12-03 · 新增三页字段级产品走查报告（docs/test-reports）

**文档**
- 新增 `docs/test-reports/e2e/20261203-field-audit/report.md`：基于按钮级截图 + 模板/API/DB 交叉核对，整理 18 项字段与状态问题（P1 6 / P2 8 / P3 4），含逐项证据、字段清单与建议修复顺序。

**兼容性说明**：纯文档，无代码/接口/数据库变化。

**基线**：pytest 472 passed、前端构建基线不变（本轮未改代码）。

---

## 2026-12-03 · 三页按钮级覆盖（43 场景 / 60 按钮）+ 中文化修复

**修复**
- Element Plus 未设置 locale：确认框默认英文 `OK/Cancel`、分页 `20/page`，与全站中文不一致。`main.ts` 注册 `zhCn` locale。
- 单条用例删除确认框只传 `type`，未传中文按钮文案；补 `删除/取消`。

**验证**
- 三页 43 场景覆盖 60 个可见按钮（工具栏/行内/抽屉/编辑弹窗/随机抽验/分页/文档分析/澄清点），全部通过；含真实 LLM 批量/单条生成、AI 评审、上传 170B 小文档真实分析（6 条需求）。
- 证据：`docs/test-reports/e2e/20261203-buttons/`（43 张截图 + 4 份结果 JSON + 导出文件）。

**兼容性说明**：前端文案/默认按钮中文化，无接口/数据库变化；分页等 Element Plus 默认文案随 locale 变为中文。

**基线**：pytest **472 passed**；`npm run build` 通过；按钮级 E2E **43/43**。

---

## 2026-12-03 · 三页全量 E2E + 行内「生成用例」防重

**修复**
- 测试点页行内「生成用例」无防重：任务进行中再次点击会重复提交（第 2 个 job / LLM 调用），`test_case` 无 `(test_point_id, fingerprint)` 唯一约束，并发存在重复落库风险。`generateCases` 增加 in-flight guard，行内按钮绑定 `:disabled="generatingCases"`；双击由 2 次请求降为 1 次。

**验证**
- 隔离库副本 + 8011 + headless Chrome + 真实 LLM，三页 **27 场景（26 通过 / 1 失败）**：需求生成/批量生成/门禁 400/空态/500/幂等；测试点 5 条真实批量生成/资产保护/深链/禁用/失败提示/批量驳回；用例编辑版本+1/批量通过锁定/真实 Excel 导出/非法 JSON/批量软删。
- 报告与证据：`docs/test-reports/e2e/20261203-full/`（29 张截图 + 网络/console + 导出文件）。

**已知缺陷（未修，后端仅报告）**
- `POST /api/testcases/export-excel` 的 `output` 越出 `storage` 时返回 500（期望 400）；守卫有效、文件未写入。根因 `_safe_output` 的 `ValueError` 未被端点捕获。

**兼容性说明**：前端行为修正（生成中禁止再次点击），无 API/数据库变化；后端未改。构建门禁 `check:handlers + vue-tsc + vite build` 通过。

**基线**：pytest **472 passed**；E2E **26/27**（唯一失败为上述后端错误码）。

---

## 2026-12-03 · 新增 Chrome 端 E2E 自测 Agent 提示词（docs/plans/14）

**文档**
- 新增 `docs/plans/14-Chrome端E2E自测Agent提示词.md`：面向新对话的「零上下文可开测」流程契约——生产/隔离环境硬边界、三页（需求分析/测试点管理/用例管理）场景矩阵、已验证的 CDP 骨架与三页只读冒烟脚本、UI/网络/状态三一致协议、缺陷归属与分级、证据脱敏与报告模板、实测已知坑。
- 索引同步：`docs/13`、`README.md`、`docs/plans/10` §12 导航。

**兼容性说明**：纯文档，无应用代码/接口/数据库变化；不新增依赖（脚本用 Node 22 内置 WebSocket）。

**基线**：pytest 472 passed（不变）；三页只读冒烟在隔离副本 + 8011 实跑通过（3/3，0 未捕获异常/0 个 4xx/5xx）。

---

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
- 新增 `docs/13-文档目录与维护指南.md`：目录全景 / 单一事实来源映射 / 防漂移口径 / 维护规则；docs/plans/10 §12 导航归并至 13。

**基线**：pytest 472 passed（不变）；前端 build 通过。

---

## 2026-12-03 · 文档目录去重（docs/plans/10 指针化 + 数字漂移修正）

**修改（纯文档，无代码/数据库/接口变化）**
- `docs/plans/10` 瘦身：数据模型/API 总览/异步模型/不变量摘要改为「速记 + 权威指针」（权威=04/05/08），功能矩阵补可信度升级 A1/A2/A3/B2/C1/C2 落点。
- `docs/plans/01` §3 增加现状指针（实现矩阵见 10、V1.0 明细见 02）。
- 数字漂移修正（以代码为准）：表数 29→30、端点数 94→95、docs/plans/10 基线 400→472、迁移版本统一 0015。

**基线**：pytest 472 passed（不变）；前端 build 通过。

---

## 2026-12-03 · 验证轮：真实实例冒烟 + C1 合并吞点修复 + 目录精简与验证手册

**修复**
- **C1 集成缺陷（冒烟发现）**：接口测试点 `_merge` 按「spec+请求体」签名去重，业务错误码点与正向点请求相同被合并吞掉，真实路径业务码断言点生成为 0。最小修复：`category=business_error` 的点跳过合并去重；补 `generate_and_store` 真实编排路径回归断言。

**验证**
- 生产库快照副本 + 隔离端口 8011 真实实例冒烟 **25/25 通过**：老链路（列表/质量检查/待复核门禁/OpenAPI 接口链）零回归；新能力（`trace` 字段兼容、`evidence_support`、真实 LLM 下 `coverage_plan`、错误码结构化 + 业务码断言点）真实验证。脚本存档 `docs/test-reports/evidence/20261203-smoke-verify.py`。

**文档**
- 新增 `docs/plans/12-核心处理链路可信度升级-人工验证手册.md`（逐项人工验证清单 + 边验证边小修复协作约束）。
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

> 定位：**平台核心处理链路可信度升级**（非底层重构）。依据 `docs/plans/11` 方案二轮修订；原则：最小改动、局部增强、可验证、可回滚；不重构、不破坏性迁移、不改 Prompt 体系/分节评分算法。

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
- 文档：新增 `docs/plans/10-产品需求全景-现状版.md`（功能矩阵/主链路/数据模型/API/不变量/结构健康度/文档导航）；端点数 89→91 修正（实际 91 个端点）。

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
