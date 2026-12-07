# 项目协作规范（AI 必读，先读再动手）

> **最高行为规范**：`docs/00-AI开发工程规范.md`（用户指定，2026-12-02 生效，与本文件冲突时以它为准）。
> 个人 AI 自动化测试平台。单用户、SQLite、本地运行。后端 FastAPI，前端 Vue3+Vite。

## 常用命令

```bash
# 后端测试（全量，硬门槛）
cd backend && ./.venv/bin/python -m pytest tests -q    # 当前基线 728 passed（以 docs/08 §0 实测为准）

# 前端构建（硬门槛）
cd frontend && npm run build

# 启动（单端口，固定绑定 127.0.0.1，平台无鉴权不可暴露到局域网）
cd frontend && npm run build
cd ../backend && ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 迁移
cd backend && ./.venv/bin/python -m alembic upgrade head
```

## 硬约束（违反任何一条 = 迭代失败）

1. **测试必须全绿**：改动后跑全量 pytest，当前基线 728 必须全过（以 docs/08 §0 实测为准）；新逻辑必须配测试（单测或 `tests/test_e2e_flows.py` 业务流）。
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
6. **迭代记录**：每轮迭代结束追加 `docs/06-迭代记录.md` 一条（做了什么/为什么/文件/测试结果），并更新 `docs/08-新对话启动上下文.md` 快照（进度/基线/决策）。
7. **Git 与 CHANGELOG**：仓库根=项目根；开发前看 `git status`/`git log`，不得覆盖未提交修改；每个独立需求闭环后形成清晰 Commit（提交前确认无 .env/storage/.venv/node_modules/dist 等入库）；同步更新 `CHANGELOG.md`（新增/修改/修复/兼容性）；禁止 reset --hard/clean/强推。
8. **不随便改既有测试断言**：除非需求语义变化，并在迭代记录里说明理由。
9. **不加依赖**：非必要不新增 pip/npm 依赖。
10. **不引入架构级复杂度**：单用户、SQLite、无队列/消息中间件/缓存服务——按 PRD 约束；后台线程（threading）任务允许（如需求分析异步）。

## 代码地图（改哪里先看哪）

| 功能 | 入口 |
|---|---|
| 数据模型 | `backend/app/models/__init__.py`（33 表） |
| 迁移 | `backend/migrations/versions/0001..0023` |
| 全部 API | `backend/app/api/routes.py` |
| 文档摄取/版本/去重 | `backend/app/ingest/service.py` |
| OpenAPI 解析 | `backend/app/parsers/openapi.py` |
| 需求分析（分块/抽取/编排/断点续跑检查点） | `backend/app/requirement/{chunker,extractor,service}.py` |
| 需求测试点（模板+LLM） | `backend/app/testpoint/requirement_rules.py` |
| 接口测试点（规则/fuzz/LLM） | `backend/app/testpoint/{rules,service,schemathesis_gen,llm_semantic,mutation}.py` |
| 用例生成（接口/功能） | `backend/app/casegen/{service,generator,functional}.py` |
| 导出（pytest/Excel） | `backend/app/casegen/{exporter,excel_export}.py` |
| 执行与断言 | `backend/app/runner/{service,executor,test_engine}.py` |
| AI 评测中心 | `backend/app/evaluation/{service,metrics,schemas}.py`（只读评测：功能/接口规则指标、需求/测试点硬检查、自动评测、每周抽样、评审器校准门禁、缺陷回灌回归约束、报告、人工复核） |
| LLM 封装/缓存/日志 | `backend/app/core/llm_client.py`、`app/ai/config_service.py` |
| 后台任务治理（状态映射/幂等/取消/心跳/并发闸） | `backend/app/core/jobs.py`、`routes.py` `/jobs*` |
| 需求一致性分析（Fact/候选召回/LLM 精审/归并） | `backend/app/consistency/`、`POST /documents/{id}/consistency-review` |
| 指纹/加密/安全 | `backend/app/core/{fingerprint,crypto,url_guard}.py` |
| Prompt 模板 | `backend/app/core/prompt.py` |
| 前端 API 层 | `frontend/src/api/*.ts` |
| 前端页面 | `frontend/src/views/*.vue` |
| 端到端业务流测试 | `backend/tests/test_e2e_flows.py`（mock LLM，覆盖主链路与耦合场景） |

## 六条主链路（不要破坏）

1. 文档摄取：ingest/service.py → parsers/openapi.py / ingest/extractors.py → Document+DocumentVersion
2. 需求分析：requirement/chunker.py → extractor.py → service.py → Requirement/Rule/Evidence/Clarification
3. 需求测试点：testpoint/requirement_rules.py（模板点 + LLM 业务点）→ TestPoint + RequirementTestPoint
4. 功能用例：casegen/functional.py（LLM）→ TestCase(case_type=functional) + TestCaseVersion
5. 接口测试点/用例：testpoint/service.py + rules.py → casegen/service.py
6. 执行与导出：runner/* ；casegen/exporter.py / excel_export.py

## 每次迭代的标准动作（DOD）

1. 明确验收标准（用户给的需求或 PRD 对应条目）。
2. 测试先行：写失败的测试或用 `test_e2e_flows.py` 固化业务流。
3. 实现 → 全量 pytest 全绿 + 前端 build 通过（若涉及）。
4. **自动重启平台服务**（用户 2026-12-07 授权）：修复完成后重启 127.0.0.1:8000 使新代码生效，无需逐次确认；重启前先确认无运行中的分析/生成/执行任务——**若有活动任务，先告知用户、不要中断**；重启后验证 /health、/api/ping 与前端最新构建，并写入 `backend/storage/platform.pid`。
5. 更新文档：使用说明（功能/API/FAQ）、审计指南（新文件/基线数字）、迭代记录。
6. 输出迭代记录条目：日期、内容、改动文件、测试结果、遗留。
7. **轻量工程维护检查（六问，见 docs/00 第九条）**：临时/缓存/无用构建产物？重复文档/临时说明？被替代的旧代码/废弃文件？README/需求文档/版本记录更新？重复配置/不必要依赖？文件放错目录/职责不清？——小型清理直接处理；业务代码迁移、目录重构、文件删除等高风险操作必须先说明原因并获确认。

## 文档防漂移

文档中的数字（测试数量、迁移版本号、表数量）以实际命令输出为准；**每轮迭代必须修正文档中的过时数字与描述**。发现文档与代码不一致时，以代码为准并顺手更新文档。
