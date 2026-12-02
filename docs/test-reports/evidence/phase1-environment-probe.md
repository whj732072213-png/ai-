# Phase 1 环境探针记录（准备阶段，不产生业务结论）

时间：2026-12-02 20:02 ~ 20:08（Asia/Shanghai）
执行人：测试负责人（AI 代理）
目的：验证"独立实例 + 独立数据库"隔离方案可用；验证 docx 摄取行为；验证浏览器自动化通道。
约束：未调用 LLM；未写入 `backend/storage/autotest.db`；探针库用完即删。

## 1. 独立实例 + 空库

命令（摘要）：

```bash
cd backend
ATP_DATABASE_URL="sqlite:////Users/wanghongjian/Documents/autotest-platform/backend/storage/e2e-sandbox.db" \
  ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

结果：

- `GET http://127.0.0.1:8010/health` → `{"status":"ok"}`
- `GET http://127.0.0.1:8010/api/projects` → 仅 `默认项目`（id=1），证明未读取生产库
- `GET http://127.0.0.1:8010/` → HTTP 200（复用 `frontend/dist`）
- 启动日志：alembic `0010 → 0015` 全部成功
- 关闭实例后删除 `e2e-sandbox.db*`

结论：**隔离实例方案可行**；迁移使用 `migrations/env.py` 中的 `settings.database_url`，`ATP_DATABASE_URL` 覆盖生效。

## 2. 接口 docx 摄取探针

在同一独立空库创建 `PREP-仅环境验证` 项目，上传两份 docx（`doc_type_hint=api`），观察：

| 文档 | 上传参数 | 返回 doc_type | specs | diagnosis |
|---|---|---|---:|---|
| 人力资源数字化平台接口文档V1.0.docx | project_id=2, doc_type_hint=api | `docx` | **0** | `{"paragraphs":324,"tables":39}` |
| 人力资源数字化平台产品需求文档V1.3.docx | project_id=2 | `docx` | 0 | `{"paragraphs":273,"tables":20}` |

解析结构（`document_version.parsed`）：

| 文档 | ordered_blocks | 表格块 | 段落块 | 最大表行数 |
|---|---:|---:|---:|---:|
| HR-API | 363 | 39 | 324 | 31 |
| HR-PRD | 293 | 20 | 273 | 27 |

结论：

1. **Word 接口文档不会进入接口解析流程**：`detect_doc_type` 对 `.docx` 固定返回 `docx`；`doc_type_hint=api` 仅在 `markdown/text` 时转 `api_markdown`。UI 的"生成测试点/生成用例"只对 `openapi/api_markdown` 显示。
2. PRD docx 的表格完整保留在 `parsed.ordered_blocks`，可被需求分析的分块器使用；但 `document.raw` 只包含段落文本（不含表格），UI"原文"查看会缺失表格内容——后续作为可追溯性问题核查。
3. 探针库已删除，未产生 LLM 调用。

## 3. 浏览器自动化通道

- Chrome 158 headless + `--remote-debugging-port=9223 --remote-allow-origins=*`
- 通过 CDP `Page.navigate` 打开 `http://127.0.0.1:8000/`，`Runtime.evaluate` 读取：
  - `document.title` = `工作台 · AI 自动化测试平台`
  - `document.querySelectorAll("body *").length` = 275
- 结论：后续可用 CDP 做真实页面点击、文件上传、刷新、截图，不必安装 Playwright。

## 4. 生产库现状快照（只读）

- `git status` 干净，HEAD `78f3c29`。
- `autotest.db`：31 张表；active 文档 2 份（doc 6 PAY-PRD、doc 8 HR-PRD）；active 需求 2228 条；active 测试点 54；active 用例 157。
- 历史分析：doc 6 128 条需求，doc 8 2100 条需求（1800 个不同标题），说明两份 PRD 此前已跑过，且 HR-PRD 需求数量异常膨胀。本次测试不使用这些结果，在隔离库新项目中独立复跑。
- AI 配置：`deepseek` / `deepseek-flash` / temperature 0 / key 已配置（未读取密钥值）。

## 5. 未执行项

- 未执行需求分析、测试点生成、用例生成（Phase 2 起）。
- 未执行并发/破坏性测试。
- 未修改任何业务代码、Prompt、模型配置、生产数据。
