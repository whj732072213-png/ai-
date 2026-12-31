# 项目协作规范（AI 必读，先读再动手）

> **最高行为规范**：`docs/00-AI开发工程规范.md`（用户指定，2026-12-02 生效，与本文件冲突时以它为准；其第十条=文档治理长期原则）。
> 个人 AI 自动化测试平台。单用户、SQLite、本地运行。后端 FastAPI，前端 Vue3+Vite。

## 常用命令

```bash
# 后端测试（全量，硬门槛）
cd backend && ./.venv/bin/python -m pytest tests -q    # 基线以 docs/08 §0 实测为准

# 前端构建（硬门槛）
cd frontend && npm run build

# 启动（单端口，固定绑定 127.0.0.1，平台无鉴权不可暴露到局域网）
cd frontend && npm run build
cd ../backend && ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 迁移
cd backend && ./.venv/bin/python -m alembic upgrade head
```

## 文档导航（按需读取，不要全读）

- 每次开工必读：本文件（自动加载）→ `docs/00` → `docs/08` §0（当前状态与基线）。
- 找「**现在该按哪份方案执行**」：`docs/09-执行依据与文档导航.md`（唯一执行依据登记处；未登记的方案不得作为开工依据）。
- 找「哪份文档是什么、在哪」：`docs/13-文档目录与维护指南.md`。
- 历史迭代/历史方案：`docs/06` / `docs/plans` / `docs/archive` —— **只在被 docs/09 或当前依据文档引用时才读**。
- 基线数字只维护在 `docs/08` §0，其余文档一律引用，不复制。

## 硬约束（违反任何一条 = 迭代失败）

1. **测试必须全绿**：改动后跑全量 pytest，基线以 `docs/08` §0 实测为准；新逻辑必须配测试（单测或 `tests/test_e2e_flows.py` 业务流）。
2. **前端构建必须通过**：`npm run build` 无错误。
3. **迁移规范**：数据库结构变更走 alembic（SQLite 用 `batch_alter_table` 或显式重建表），必须可 downgrade、数据不丢；改 `app/models` 必须同步写迁移；上线前用真实库副本验证。
4. **平台不变量不可破坏**：
   - 稳定指纹（`app/core/fingerprint.py`）：同内容跨批次同指纹，不含 batch/time。
   - 人工资产保护：`locked/manual_edited/approved(rejected)` 资产不被重新生成覆盖（testpoint/casegen/requirement 三个 service 均适用）。
   - 软删除：删除只置 `deleted_at`，列表/统计/导出/执行全部过滤；用户显式删除是整链软删，保护机制只针对自动重新生成。
   - 证据校验：AI 证据 quote 必须在原文中出现（`requirement/service.py` 的 `_quote_ok`），否则丢弃并降级。
   - 审核审计：人工编辑/审核写 ReviewRecord；用例内容修改必须版本 +1 并写 TestCaseVersion。
   - AI Key 不回传前端、不落日志；请求快照脱敏。
   - LLM 必须优雅降级：无 key / 调用失败时规则路径可用（模板测试点、接口规则点），不能整链崩。
5. **API 变更同步文档**：新增/修改端点必须更新 `docs/05-平台使用说明.md`「主要 API 一览」章节。
6. **迭代记录**：每轮迭代结束追加 `docs/06-迭代记录.md` 一条（做了什么/为什么/文件/测试结果），并更新 `docs/08` §0 快照（进度/基线/执行依据指针）。
7. **Git 与 CHANGELOG**：仓库根=项目根；开发前看 `git status`/`git log`，不得覆盖未提交修改；每个独立需求闭环后形成清晰 Commit（提交前确认无 .env/storage/.venv/node_modules/dist 等入库）；同步更新 `CHANGELOG.md`（新增/修改/修复/兼容性）；禁止 reset --hard/clean/强推。
8. **不随便改既有测试断言**：除非需求语义变化，并在迭代记录里说明理由。
9. **不加依赖**：非必要不新增 pip/npm 依赖。
10. **不引入架构级复杂度**：单用户、SQLite、无队列/消息中间件/缓存服务——按 PRD 约束；后台线程（threading）任务允许（如需求分析异步）。
11. **文档治理（docs/00 第十条）**：讨论发散、执行依据唯一——方案立项/拍板/实施/取代时必更新 `docs/09`；数字只更新 `docs/08` §0；禁止把历史方案塞进本文件。

## 代码地图（权威详细版 `docs/04-程序员交接文档.md`；速查 `docs/08` §4）

后端模块：`app/models`（数据模型）→ `app/ingest`（摄取）→ `app/requirement`（需求分析）→ `app/testpoint`（测试点）→ `app/casegen`（用例/导出）→ `app/runner`（接口执行）→ `app/e2e`（Web E2E）+ `e2e-runner/`（Node Runner）→ `app/evaluation`（评测中心）→ `app/consistency`（一致性分析）→ `app/core`（LLM/指纹/安全/任务治理）。API：`app/api/routes.py` + `app/api/e2e.py`。前端：`frontend/src/api/*.ts` + `frontend/src/views/*.vue`。业务流测试：`backend/tests/test_e2e_flows.py`。

## 六条主链路（不要破坏）

1. 文档摄取：ingest/service.py → parsers/openapi.py / ingest/extractors.py → Document+DocumentVersion
2. 需求分析：requirement/chunker.py → extractor.py → service.py → Requirement/Rule/Evidence/Clarification
3. 需求测试点：testpoint/requirement_rules.py（模板点 + LLM 业务点）→ TestPoint + RequirementTestPoint
4. 功能用例：casegen/functional.py（LLM）→ TestCase(case_type=functional) + TestCaseVersion
5. 接口测试点/用例：testpoint/service.py + rules.py → casegen/service.py
6. 执行与导出：runner/* ；casegen/exporter.py / excel_export.py

## 每次迭代的标准动作（DOD）

1. 明确验收标准（用户给的需求或 PRD 对应条目），并查 `docs/09` 确认当前执行依据（唯一）。
2. 测试先行：写失败的测试或用 `test_e2e_flows.py` 固化业务流。
3. 实现 → 全量 pytest 全绿 + 前端 build 通过（若涉及）。
4. **自动重启平台服务**（用户 2026-12-07 授权）：修复完成后重启 127.0.0.1:8000 使新代码生效，无需逐次确认；重启前先确认无运行中的分析/生成/执行任务——**若有活动任务，先告知用户、不要中断**；重启后验证 /health、/api/ping 与前端最新构建，并写入 `backend/storage/platform.pid`。
5. 更新文档：使用说明（功能/API/FAQ）、审计指南（新文件/基线数字）、迭代记录；方案状态变化同步 `docs/09`。
6. 输出迭代记录条目：日期、内容、改动文件、测试结果、遗留。
7. **轻量工程维护检查（六问，见 docs/00 第九条）**：临时/缓存/无用构建产物？重复文档/临时说明？被替代的旧代码/废弃文件？README/需求文档/版本记录更新？重复配置/不必要依赖？文件放错目录/职责不清？——小型清理直接处理；业务代码迁移、目录重构、文件删除等高风险操作必须先说明原因并获确认。

## 文档防漂移

- 基线数字（测试数量、迁移版本号、表数量、端点数）**只在 `docs/08` §0 维护**，其余文档只写指针「以 docs/08 §0 实测为准」。
- 方案状态与执行依据**只在 `docs/09` 维护**；文档自身状态行滞后时以 09 为准。
- 每轮迭代必须修正文档中的过时描述；发现文档与代码不一致时，以代码为准并顺手更新唯一维护处。
