# 平台全模块冒烟 + 全 AI 链路自测 · DeepSeek 提示词（自包含，可直接整份转发）

> **用法**：把本文件**整份**发给 DeepSeek（它需要能执行 shell 命令）。本文件零上下文可用：路径、端口、接口契约、门禁规则、错误码、样本上限全部写明，不需要额外文档。
> **目标**：让平台用**自己的能力**测自己，两条主线并行：
> - **Part A · UI 冒烟（确定性、零 LLM 成本）**：用平台自己的 Web UI 自动化模块（环境 / 场景 / 套件 / 执行 / 证据）覆盖**全部 16 个页面**，每页只读冒烟 + 一条主链路交互。
> - **Part B · 全 AI 链路（真实 LLM、样本受限）**：文档 → AI 需求分析 → AI 测试点 → AI 功能用例 → AI E2E 场景草稿 → 审核 → 执行 → AI 失败分析，另加接口侧 AI 链路（接口测试点 / 接口用例 → 执行中心真实执行）。
> **口径**：Part A 覆盖前端 16 个菜单页面（`frontend/src/router/routes.ts`）；Part B 验证平台 AI 链路每一环都能真实跑通，不追求数据量。

---

## 0. 你的角色与硬边界

你是测试执行 Agent。你要**通过平台自己的 API 能力**去测平台自己，而不是自己写 Playwright / pytest 脚本。

**硬边界（违反任意一条即视为任务失败）**

1. **只操作沙箱实例 `http://127.0.0.1:8100`**。生产实例 `http://127.0.0.1:8000` 与生产库 `backend/storage/autotest.db` **零触碰**：不请求其写接口、不重启、不 kill、不改库。
2. **不修改任何代码与既有文档**。唯一允许新建的文件是本任务要求的报告目录（§7）与临时下载的 OpenAPI 文件。不执行 `git commit / checkout / reset / clean / push`。
3. **不重建前端**（`npm run build` 会改变生产 8000 正在使用的 `frontend/dist`）。怀疑 dist 过期时写进报告交给用户判断。
4. **LLM 调用必须走 §3 的样本上限与停机规则**。禁止清单（一次都不许调）：
   - 评测中心「执行评测 / LLM 评审」
   - AI 配置「测试 Embedding」「测试连接」
   - 需求「AI 评审需求」`/requirements/{id}/review`
   - 文档「一致性分析 / 歧义评审」`/documents/{id}/consistency-review`、`/ambiguity-review`
   - `analyze` 的 `skip_cache: true`（强制重抽，最贵）
   - `analyze` 的 `dry_run: true`（**仍会真实调用 LLM**，只是不落库，不能当预演用）
   - E2E「AI 失败分析」超过每个失败 run 1 次
5. **不做写操作业务链路**：Part A 全部场景必须 `requires_write=false`；Part B 的接口用例**只生成 GET**（不写库）；AI 生成的 E2E 草稿若含写步骤必须清理掉（§4.3）。
6. **不伪造结论**：没跑到的、跑不了的，写「未验证 + 原因」；不用「接口 200」冒充「页面通过」。
7. 同一错误连续 3 次即停止重试，保留现场并如实记录。

---

## 1. 环境事实（不要猜，按这个来）

| 项 | 值 |
|---|---|
| 仓库根 | `/Users/wanghongjian/Documents/autotest-platform` |
| 平台 | FastAPI + Vue3 + SQLite；**单用户、无鉴权**（不需要登录 / Token / Cookie） |
| 生产实例 | `http://127.0.0.1:8000`（**禁止触碰**） |
| 沙箱实例 | `http://127.0.0.1:8100`，由 `scripts/start-e2e-sandbox.sh` 启动 |
| 沙箱库 | `backend/storage/e2e-sandbox/autotest.db`（生产库副本，与生产完全隔离） |
| 沙箱证据目录 | `backend/storage/e2e-sandbox/e2e-runs/` |
| 前端产物 | `frontend/dist`（8000 与 8100 **共用**） |
| E2E Runner | `e2e-runner/`（Node ≥ 20 + Playwright 1.65.0 + `.pw-browsers` 已装） |
| 沙箱 AI 配置 | `provider=deepseek`、`model=deepseek-flash`、`has_key=true`（`GET /api/ai/config` 可自查） |
| 接口自描述 | `http://127.0.0.1:8100/openapi.json`（**拿不准字段先读它**，不要猜） |

**沙箱启停**

```bash
cd /Users/wanghongjian/Documents/autotest-platform
scripts/start-e2e-sandbox.sh          # 已在运行会直接提示并退出 0
# 停止（任务结束时**不要**默认停止，保留给用户查看；只在报告里写明命令）：
# scripts/start-e2e-sandbox.sh stop
```

**沙箱现有资产（实测，2026-12-09）**

- 文档 5 份：`6` 电商支付 PRD(docx)、`8` 人资 PRD(docx)、`9` leave-prototype.html、`10` selfservice.zip、`11` axure-subset.zip。**没有 OpenAPI 文档**（接口侧需自己上传，见 B7）。
- 已有需求（如 `requirement #123`，属文档 6）——需求侧链路可以**复用已有需求**，不必重跑昂贵的需求分析。
- 已有 E2E 环境若干（`GET /api/e2e/environments`），**新建前先查重**，code 重复会 400。
- 接口环境为空（`GET /api/environments` → `[]`），接口执行前需自建。

---

## 2. Part A · 16 页 UI 冒烟（零 LLM 成本）

### A0 · 预检

```bash
curl -sf http://127.0.0.1:8100/health                       # 期望 {"status":"ok"}
curl -s  http://127.0.0.1:8100/openapi.json | head -c 400    # 接口自描述可用
curl -s  "http://127.0.0.1:8100/api/projects?page=1&size=5"  # 确认有数据
curl -s  http://127.0.0.1:8100/api/ai/config                 # 确认 AI 可用（Part B 要用）
```

任何一步失败 → 停止，报告「环境未就绪 + 失败命令与输出」，不要绕过。

### A1 · 证明「智能发现」可用（平台自身能力，**不调 LLM**）

```bash
curl -s -X POST http://127.0.0.1:8100/api/e2e/source/scan
curl -s "http://127.0.0.1:8100/api/e2e/source/candidates?scan_id=<scan_id>" | head -c 800
```

记录 `scan_id`、`commit`、候选总数、`requires_review` 数量。

> ⚠️ 智能发现是**纯正则静态解析**，不调 LLM，只给 `navigate + click` 骨架、**没有断言**。候选**不要**用 `/source/candidates/import` 导入当场景（过不了审核门禁），只作为「页面有哪些控件」的交叉参考。

### A2 · 建 E2E 测试环境（注意 `allow_origins`）

```bash
curl -s "http://127.0.0.1:8100/api/e2e/environments?page=1&size=50"   # 先查重
curl -s -X POST http://127.0.0.1:8100/api/e2e/environments \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "平台自测沙箱",
    "code": "platform-self-sandbox",
    "base_url": "http://127.0.0.1:8100",
    "auth_mode": "none",
    "allow_origins": ["http://127.0.0.1:8100"],
    "isolated": false,
    "enabled": true
  }'
curl -s -X POST http://127.0.0.1:8100/api/e2e/environments/<env_id>/test-connection   # 期望 ok:true
```

- **`allow_origins` 必须非空且包含 `base_url` 的 origin**，否则执行时 Runner 报 `E2E_011`。
- `code` 唯一；已存在就**复用其 `id`**（重复创建 → 400「标识 X 已被使用」）。

### A3 · 逐页建场景（16 个，每页 1 个）

每个场景固定四段式：① `navigate` ② `assert_visible`/`assert_text` 断言页面标题或标志性控件（同时充当 SPA 渲染完成的等待）③ **一条只读主链路交互** ④ 交互后的结果断言。

```bash
curl -s -X POST http://127.0.0.1:8100/api/e2e/scenarios \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "工作台 · 只读冒烟",
    "code": "smoke-01-dashboard",
    "module": "工作台",
    "priority": "P1",
    "steps": [
      {"action": "navigate", "url": "/"},
      {"action": "assert_visible", "target": {"type": "text", "name": "工作台"}},
      {"action": "click", "target": {"type": "role", "role": "link", "name": "文档中心", "exact": true}},
      {"action": "assert_visible", "target": {"type": "text", "name": "文档中心"}}
    ],
    "cleanup_steps": [],
    "source": "manual",
    "enabled": true
  }'
```

- **不要传 `project_id`**（环境 / 套件 / 场景的 `project_id` 必须一致，全不传最安全；混用 → 400）。
- `code` 唯一，建议 `smoke-<两位序号>-<英文模块名>`。
- 建完**必须检查返回体的 `requires_write`**：为 `true` 说明步骤里有写操作定位器 → **改步骤**，不要靠补 `cleanup_steps` 硬过。

**16 页清单与建议主链路**（路径来自 `routes.ts`；**具体文案以 `frontend/src/views/*.vue` 源码为准**，拿不准就去读对应 `.vue`，不要凭猜写定位器）

| # | 页面 | 路径 | 建议的只读主链路 |
|---|---|---|---|
| 1 | 工作台 | `/` | 点数据链路某一步（如「文档」）跳转 → 断言目标页标题 |
| 2 | 项目管理 | `/projects` | 搜索框 `fill` 关键字 → 断言列表过滤结果 |
| 3 | 文档中心 | `/documents` | 打开某文档「版本 / 诊断」抽屉 → 断言抽屉内容可见 |
| 4 | AI 需求分析 | `/requirements` | 打开某需求详情抽屉 → 断言规则 / 证据区可见 |
| 5 | 测试点管理 | `/testpoints` | 打开某测试点详情抽屉 → 断言来源证据时间线可见 |
| 6 | 测试用例管理 | `/testcases` | 打开某用例详情 → 断言版本历史可见 |
| 7 | AI 评测中心 | `/evaluations` | 切换页签（任务列表 / 金标数据集）→ 断言对应区域可见 |
| 8 | 测试环境（E2E） | `/e2e/environments` | 列表可见（应能看到 A2 建的环境） |
| 9 | 测试场景 | `/e2e/scenarios` | 列表可见（应能看到你建的场景） |
| 10 | 智能发现 | `/e2e/source` | 列表可见（应能看到 A1 的扫描记录） |
| 11 | 测试套件 | `/e2e/suites` | 列表可见（执行前断言一次） |
| 12 | 执行记录 | `/e2e/runs` | 列表可见（**执行结束后**再断言一次，能看到本次 run） |
| 13 | 执行中心 | `/executions` | 列表 / 空态可见；**禁止点「执行」** |
| 14 | 质量检查 | `/quality` | 报告列表或空态可见 → 有报告则打开详情 |
| 15 | 环境管理（接口） | `/environments` | 列表可见 → 打开编辑弹窗后点「取消 / 关闭」 |
| 16 | AI 配置 | `/ai-config` | 表单可见 → 切「Prompt 管理 / 调用日志」页签；**禁止点「保存」「测试 Embedding」「测试连接」** |

**空数据页面不判失败**：只断言页面骨架（标题 / 工具栏 / 空态提示），报告注明「空态，未验证深层交互」。

### A4 · 校验 + 审核（两道门禁）

```bash
curl -s -X POST http://127.0.0.1:8100/api/e2e/scenarios/validate \
  -H 'Content-Type: application/json' \
  -d '{"steps": [...], "cleanup_steps": [], "requires_write": null}'
# → {"valid": bool, "errors": [...], "requires_write": bool}

curl -s -X POST http://127.0.0.1:8100/api/e2e/scenarios/<id>/approve \
  -H 'Content-Type: application/json' -d '{"reason": "平台自测冒烟，只读"}'
```

**审核门禁（会 400）**：① 必须含**至少一个断言步骤**；② 服务端重算写操作判定，判定为写而记录为只读 → 拒绝。

> ⚠️ 套件主体里**未审核的场景会被静默跳过**（不报错，只记 `scenario:skipped`），所以「没审核」不会失败，只会悄悄少测。执行后**必须核对 `total_count` 是否等于 16**。

### A5 · 建套件 + 一次执行

```bash
curl -s -X POST http://127.0.0.1:8100/api/e2e/suites \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "平台全模块冒烟",
    "description": "16 页面只读冒烟 + 每页一条主链路",
    "scenario_refs": [{"scenario_id": 1, "version": 1}],
    "config": {"flow": {"continue_on_failure": true}},
    "enabled": true
  }'

curl -s -X POST http://127.0.0.1:8100/api/e2e/runs \
  -H 'Content-Type: application/json' \
  -d '{"suite_id": <suite_id>, "environment_id": <env_id>, "config": {"headless": true}}'
```

- `suite_id` 与 `scenario_ids` **二选一**，都传或都不传 → 400。
- **并发闸 = 1**：已有任务在跑 → **429**；等它结束再发。
- `continue_on_failure` 保持默认 `true`（一页失败不影响后面继续跑）。
- 链级总超时默认 30 分钟（`flow_overall_timeout_ms`），不够就在 `config` 里调大。

### A6 · 轮询 + 取结果

```bash
curl -s http://127.0.0.1:8100/api/e2e/runs/<run_id>/status    # 每 5 秒
curl -s http://127.0.0.1:8100/api/e2e/runs/<run_id>           # 场景快照 / 汇总
curl -s http://127.0.0.1:8100/api/e2e/runs/<run_id>/steps     # 步骤级结果
curl -s http://127.0.0.1:8100/api/e2e/runs/<run_id>/artifacts # 截图等证据
```

终态：`passed / failed / error / cancelled / interrupted`（非终态 `queued / preparing / running`）。
步骤级字段：`scenario_id / step_index / action / status / error_code / error_message / expected / actual / duration_ms`。

---

## 3. Part B · 全 AI 链路（真实 LLM，严格样本上限）

**成本现实（必须先读）**：读源码**不能**降低这条链路的成本——需求分析 / 测试点 / 用例生成的模型输入是**需求文档与需求条目**，不是源码。实测：需求分析累计 1,549,437 tokens、单条需求输出 ≈215 tokens、整篇 PRD 单次 ≈451,800 tokens。所以：

**样本上限（硬性）**

| 环节 | 上限 |
|---|---|
| AI 需求分析 | **1 篇文档**，且必须是**最小**的那篇；默认吃缓存（`skip_cache` 保持 `false`） |
| AI 测试点生成 | **≤ 3 条需求** |
| AI 功能用例生成 | **≤ 5 个测试点** |
| AI E2E 场景草稿 | **≤ 3 条需求** |
| AI 失败分析 | **每个失败 run 1 次** |
| 接口侧 AI 链路 | **只生成 GET，`limit ≤ 10`** |

**停机规则**：任一环节的实际调用数 / token / 成本超出上表，或出现连续 3 次失败 → **立即停止后续 AI 环节**，把已完成部分与实际消耗写进报告，不要硬撑。

**每步之后记录成本**（报告要汇总）：

```bash
curl -s "http://127.0.0.1:8100/api/ai/call-logs?page=1&size=50"
curl -s "http://127.0.0.1:8100/api/ai/call-logs?task_type=requirement_extraction&page=1&size=50"
```

### B1 · AI 需求分析（1 篇最小文档）

```bash
curl -s "http://127.0.0.1:8100/api/documents?page=1&size=30"            # 选最小文档
curl -s "http://127.0.0.1:8100/api/documents/<id>/analyze/preview"      # 唯一零成本闸门：不调 LLM
curl -s -X POST "http://127.0.0.1:8100/api/documents/<id>/analyze" \
  -H 'Content-Type: application/json' -d '{"wait": false}'              # 真跑，后台
curl -s "http://127.0.0.1:8100/api/documents/<id>/analyze/status"
curl -s "http://127.0.0.1:8100/api/jobs/<job_id>"
```

- **只用 `analyze/preview` 评估成本**（唯一零成本闸门，**不调 LLM**）：返回 `estimated_calls`（= 分块数 = 预估 LLM 调用次数）、`large`、`threshold`。`large=true` 或 `estimated_calls` 明显偏大（建议 > 20）就**换更小文档**，或**直接复用沙箱已有需求**（如文档 6 的 `#123`）跳过分析——两种选择都必须在报告里写明理由。
- ⛔ **不要用 `{"dry_run": true}` 做预演**：它**仍会逐块真实调用 LLM**（抽取照跑），只是最后 `db.rollback()` 不落库——等于白烧一遍钱。
- `AnalyzeIn` 可选键：`dry_run / wait / retry_failed / resume / restart / skip_cache`。**`skip_cache` 保持 `false`**（默认逐字命中缓存，重复分析不花钱）。
- OpenAPI 文档不参与需求分析（返回 `skipped`）。

### B2 · 需求人工审核（生成测试点的前置）

```bash
curl -s -X POST "http://127.0.0.1:8100/api/requirements/<id>/manual-review" \
  -H 'Content-Type: application/json' \
  -d '{"action": "approve", "reason": "自测链路验证", "reviewer": "deepseek"}'
# 批量：POST /api/requirements/bulk-review  {"ids":[...], "action":"approve", "reason":"", "reviewer":"deepseek", "dry_run":false}
```

**前置门禁**：`needs_review` 的需求生成测试点 → **400**；`stale`（已失效）→ **409**。必须先审核通过。

### B3 · AI 需求测试点（≤ 3 条需求）

```bash
curl -s -X POST "http://127.0.0.1:8100/api/requirements/<id>/testpoints/generate" \
  -H 'Content-Type: application/json' -d '{"wait": false}'
curl -s "http://127.0.0.1:8100/api/jobs/<job_id>"        # 轮询进度 / ETA
# 批量（上限 5）：POST /api/requirements/testpoints/generate-bulk {"requirement_ids":[...], "wait": false}
```

### B4 · AI 功能用例（≤ 5 个测试点）

```bash
curl -s -X POST "http://127.0.0.1:8100/api/testpoints/generate-cases" \
  -H 'Content-Type: application/json' \
  -d '{"test_point_ids": [...], "use_llm": true, "wait": false}'
curl -s "http://127.0.0.1:8100/api/jobs/<job_id>"
curl -s -X POST "http://127.0.0.1:8100/api/testcases/bulk-review" \
  -H 'Content-Type: application/json' -d '{"ids": [...], "action": "approve", "reason": "自测"}'
```

> ⚠️ **功能用例不可执行**——执行中心只跑 `case_type=api`（或 NULL）的用例。功能用例只能审核 / 导出 Excel / 进评测。报告里要写清这一点，不要因为「执行中心没跑它」判失败。

### B5 · AI E2E 场景草稿（≤ 3 条需求）→ 校对 → 入库 → 审核 → 执行

```bash
curl -s -X POST "http://127.0.0.1:8100/api/e2e/ai/generate-draft" \
  -H 'Content-Type: application/json' -d '{"requirement_id": <id>}'
```

返回 `name / module / description / priority / steps / cleanup_steps / requires_write / uncertainties / degraded / source`——**只返回素材，不落库、不审核、不执行**。

处理规则：
1. `degraded: true` 表示**没调到 LLM**（无 key / 调用失败 / 输出非法 → 走了规则模板）。**如实记录**，不要当成 AI 成功。
2. 步骤上限 20（`E2E_DRAFT_MAX_STEPS`）。
3. **必须人工校对**：按 §4 规则改定位器、删掉写操作步骤、补断言。AI 给的按钮文案常是推断值，直接用大概率 `E2E_001`。
4. 校对后 `POST /api/e2e/scenarios`（`source` 填 `"ai"`）→ `POST /scenarios/{id}/approve` → 加入 Part A 的套件一起执行（**或**单独 `POST /runs` 传 `scenario_ids` 试跑）。
5. 需求里含「登录」等语义时可改用 `POST /api/e2e/ai/generate-chain-draft`（前置/主体/清理三件套）——**本次默认不用**，超出预算。

### B6 · AI 失败分析（每个失败 run 1 次）

```bash
curl -s -X POST "http://127.0.0.1:8100/api/e2e/runs/<run_id>/analyze-failure"
```

- 仅对**非** `passed / queued / preparing / running` 的 run 有效，否则 400。
- 输入是步骤结果 + 浏览器事件摘要（console / pageErrors / network / 守卫拦截），**不含截图、不含凭证**。
- 结果写入 `e2e_run.analysis`，**不改变 run 原始状态**；`degraded: true` 表示 AI 不可用。
- **每个失败 run 只调 1 次**。

### B7 · 接口侧 AI 链路 + 真实执行（只读 GET）

平台没有现成 OpenAPI 文档 → **用平台自己的 `openapi.json` 当被测接口文档**（自测自证）：

```bash
# 1) 取平台自身 OpenAPI 并上传为接口文档
curl -s http://127.0.0.1:8100/openapi.json -o /tmp/platform-openapi.json
curl -s -X POST "http://127.0.0.1:8100/api/documents/upload" \
  -F "file=@/tmp/platform-openapi.json" -F "doc_type_hint=api"

# 2) 接口测试点（只 GET、限量）
curl -s -X POST "http://127.0.0.1:8100/api/documents/<doc_id>/points" \
  -H 'Content-Type: application/json' \
  -d '{"method": "GET", "limit": 10, "use_llm": true, "wait": false}'

# 3) 接口用例（只 GET、限量）
curl -s -X POST "http://127.0.0.1:8100/api/documents/<doc_id>/cases" \
  -H 'Content-Type: application/json' \
  -d '{"method": "GET", "limit": 10, "use_llm": true, "wait": false}'

# 4) 审核通过（执行只跑 approved）
curl -s -X POST "http://127.0.0.1:8100/api/testcases/bulk-review" \
  -H 'Content-Type: application/json' -d '{"ids": [...], "action": "approve", "reason": "自测"}'

# 5) 建接口环境（allow_hosts 必须含 127.0.0.1，否则执行报「安全校验失败」）
curl -s -X POST "http://127.0.0.1:8100/api/environments" \
  -H 'Content-Type: application/json' \
  -d '{"name": "沙箱自测", "base_url": "http://127.0.0.1:8100", "token": "",
       "allow_hosts": ["127.0.0.1"], "timeout": 30, "max_response_bytes": 2000000}'

# 6) 执行（后台）+ 轮询
curl -s -X POST "http://127.0.0.1:8100/api/executions" \
  -H 'Content-Type: application/json' \
  -d '{"environment_id": <env_id>, "statuses": ["approved"], "wait": false}'
curl -s "http://127.0.0.1:8100/api/executions/<execution_id>?page=1&size=50"
```

要点：
- 执行筛选条件：`status=approved`、未删除、未失效、**无未解决冲突**、`case_type=api`（或 NULL）。功能用例不会进执行。
- 用例 URL = **环境 `base_url` + 用例 path**；path 传绝对 URL 会被安全校验拒绝。
- **`allow_hosts` 必须包含 `127.0.0.1`**，否则 loopback 被 url_guard 拦成「安全校验失败」。
- 执行并发有闸（超限 429），不要并发重试。
- **只生成 GET**：避免用例对沙箱发写请求（即便沙箱可丢弃，也不要制造噪声）。

---

## 4. 场景编写规则（写错会直接跑不起来或被门禁拦）

### 4.1 动作白名单

`navigate` / `click` / `fill` / `select_option` / `reload` / `wait_for` / `assert_visible` / `assert_text` / `assert_count` / `assert_url`

- `navigate`：`url` 可为相对路径（按 `base_url` 解析）；目标 origin 必须在 `allow_origins` 内，否则 `E2E_011`。
- `reload`：无需 `target`。
- `assert_url`：`expected` 与**当前完整 href 全等**（含 query）。**默认不要用**，容易假失败；用 `assert_text` / `assert_visible` 代替。
- `assert_count`：严格相等，只有数量确定稳定时才用。
- `assert_text`：元素可见且 `innerText` **包含** `expected`（`exact: true` 才全等）。
- `assert_visible`：等待元素可见（SPA 渲染完成的确定性等待，**优先用它代替 sleep**）。
- `wait_for`：`state` ∈ `visible / attached / hidden / detached`，默认 `visible`。

### 4.2 定位器

| type | 必填字段 | 说明 |
|---|---|---|
| `role` | `role`（`name` 可选） | 走 Playwright `getByRole`，语义最稳，**优先用** |
| `text` | `name` | `getByText` |
| `label` / `placeholder` | `name` | 表单控件 |
| `test_id` | `value` | `getByTestId` |
| `css` | `name`（选择器） | **慎用**，见 4.3 |

可选 `exact: true/false`（布尔）。

**唯一性规则（关键）**：
- `click` / `fill` / `select_option` 要求定位器**恰好匹配 1 个元素**：0 个 → `E2E_001`，多个 → `E2E_002`（不会盲点第一个）。
- `assert_*` 与 `wait_for` **容忍多匹配**（取第一个），所以「页面标题」这类可能重复出现的文案可以放心断言。
- 交互目标不唯一时：加 `exact: true`、换更具体的 `name`，或**退化为只读加载冒烟**并在报告注明。

### 4.3 写操作判定（服务端最终裁定，客户端无法降级）

命中以下任一条 → 场景被判为**写操作**（`requires_write=true`）；写场景只能在 `isolated` 环境跑，且必须配 `cleanup_steps` 才能审核通过 —— **Part A 一律不允许**：

1. `click` / `select_option` 的目标文案命中写词：保存、提交、新增、创建、删除、禁用、启用、恢复、确认、通过、驳回、拆分、合并、重新生成、生成、审核、发布、审批、锁定、执行、导入、上传、重置、清空、撤销（英文按词边界：save/submit/create/add/delete/remove/update/disable/enable/restore/confirm/approve/reject/split/merge/generate/review/publish/lock/run/execute/import/upload/reset/clear）。
2. `click` 且定位器是 `css` / `test_id`，且文案没有导航语义（菜单、列表、详情、返回、首页、导航、查看、刷新、取消、关闭）→ **保守判写**。
3. `fill` 本身不判写；`select_option` 仅在文案命中写词时判写。

**实操建议**：交互一律用 `role` / `text` 定位器；只点「查看 / 详情 / 页签 / 分页 / 取消 / 关闭」这类导航语义控件。AI 草稿（`source=ai`）尤其容易踩这条，**入库前必须逐条检查 `requires_write`**。

---

## 5. 错误码速查（失败归因用）

| 码 | 含义 | 常见原因 |
|---|---|---|
| `E2E_001` | 元素未找到（等待超时） | 文案 / role 写错、页面未渲染、页面空态 |
| `E2E_002` | 定位器匹配到多个元素 | 交互目标不唯一 → 加 `exact` 或换定位器 |
| `E2E_004` | 元素不稳定 | 动画 / 表格重绘 |
| `E2E_005` | 动作超时 | 点击 / 输入超时 |
| `E2E_006` | **断言失败** | 文本 / 可见性 / 数量 / URL 与预期不符（**真实缺陷信号**） |
| `E2E_007` | 导航失败 | 路径不存在、路由 404 |
| `E2E_008` | 网络失败或被网络守卫拦截 | 目标不在 `allow_origins` |
| `E2E_010` | 浏览器 / Runner 崩溃 | 环境问题，非业务缺陷 |
| `E2E_011` | 环境配置错误 | `allow_origins` 为空或不包含目标 origin |
| `E2E_016` | 步骤结构非法 | 动作 / 定位器字段不合规 |

**归因原则**：`E2E_001 / 002 / 011 / 016` 多半是**场景写错**（改场景重跑，不算缺陷）；`E2E_006 / 007` 且手工可复现 → **真实缺陷**；`E2E_010` 记为环境问题。

---

## 6. 已知坑（实测，别再踩）

1. `allow_origins` 留空 → 执行必报 `E2E_011`。
2. 场景忘 approve → 套件执行**静默跳过**，run 还可能显示 passed。**执行后必须核对 `total_count = 16`**。
3. `assert_url` 是完整 href 全等，带 query 的页面极易假失败。
4. `click` 用 `css` 定位器 → 大概率被判写操作 → 审核 400。
5. 环境 / 套件 / 场景的 `project_id` 混用不同值 → 执行 400「项目归属不一致」。
6. E2E 并发闸 = 1：连发两个 run → 429；执行中心另有并发闸，同样会 429。
7. 沙箱与生产共用 `frontend/dist`：不要重建前端。
8. 首次导航可能较慢（SPA 冷启动），用 `assert_visible` / `wait_for` 而不是固定 sleep。
9. **AI 草稿的按钮文案是推断值**（来自 handler 名），直接用大概率 `E2E_001`；必须对照 `.vue` 源码校对。
10. `degraded: true` ≠ 成功：AI 草稿 / 失败分析在无 key 或调用失败时会**静默走规则模板**，必须如实记录。
11. 需求 `needs_review` 生成测试点 → 400；`stale` → 409；生成前先审核。
12. 执行中心**不跑功能用例**；别把「功能用例没被执行」当缺陷。
13. 接口用例执行前，`allow_hosts` 不含 `127.0.0.1` → 「安全校验失败」。
14. **平台没有「页面 → AI 场景」端点**：AI 写脚本是**需求驱动**的（入参 `requirement_id`）。16 页 UI 冒烟的步骤只能由你依源码编写，AI 草稿用于需求侧场景。
15. **`dry_run: true` 不是预演**：它仍会逐块真实调用 LLM，只在最后 `db.rollback()` 不落库。零成本评估只能用 `GET /api/documents/{id}/analyze/preview`（返回 `estimated_calls` / `large` / `threshold`）。

---

## 7. 报告（必须落盘）

写入 `docs/test-reports/e2e/<YYYYMMDD-HHMM>-platform-smoke/report.md`（目录不存在就创建），模板：

```markdown
# 平台自测报告（UI 冒烟 + 全 AI 链路）· <日期时间> · commit <git rev-parse --short HEAD>

**结论**：放行 / 有条件放行 / 阻塞（P0=N，P1=N，P2=N）

## 环境
- 沙箱 8100（独立库），生产 8000 零触碰
- E2E 环境 id / 套件 id / run id；接口环境 id / execution id
- AI 配置：provider / model（来自 /api/ai/config）
- 智能发现：scan_id、commit、候选数（requires_review 数）

## Part A · 16 页 UI 冒烟
| # | 页面 | 场景 code | 主链路 | 结果 | 失败步骤 / 错误码 | 证据 |
|---|---|---|---|---|---|---|
| 1 | 工作台 | smoke-01-dashboard | 数据链路跳转 | ✅ | - | artifacts/xxx.png |

- run 状态 / total_count（**必须 = 16**）/ passed / failed / error / skipped
- total_count ≠ 16 时：说明哪些场景未审核或被跳过

## Part B · 全 AI 链路
| 环节 | 端点 | 样本 | 结果 | degraded | 产物 |
|---|---|---|---|---|---|
| AI 需求分析 | /documents/{id}/analyze | 文档 #N | ✅ | - | 新增需求 N 条 |
| 需求审核 | /requirements/{id}/manual-review | 3 条 | ✅ | - | approved |
| AI 测试点 | /requirements/{id}/testpoints/generate | 3 条需求 | ✅ | - | 测试点 N 条 |
| AI 功能用例 | /testpoints/generate-cases | 5 个测试点 | ✅ | - | 用例 N 条（不可执行） |
| AI E2E 草稿 | /e2e/ai/generate-draft | 3 条需求 | ✅ | false | 场景 code xxx |
| 接口测试点 | /documents/{id}/points | GET limit=10 | ✅ | - | N 条 |
| 接口用例 | /documents/{id}/cases | GET limit=10 | ✅ | - | N 条 |
| 接口执行 | /executions | approved | ✅ | - | passed/failed |
| AI 失败分析 | /runs/{id}/analyze-failure | N 个失败 run | ✅ | false | failure_category |

## AI 成本账本（必须填）
| task_type | 调用次数 | token（prompt/completion） | 成本 |
|---|---|---|---|
（数据来自 /api/ai/call-logs；超上限的环节要写明是否触发了停机规则）

## 缺陷
### DEF-1（P0/P1/P2）标题
- 页面 / 场景 code / 步骤序号 / 错误码 / error_message
- 期望 vs 实际（expected / actual）
- 证据（artifact 相对路径）
- 归因：场景写错 / 前端 / 后端 / AI 生成质量问题

## 未验证项
- 项 + 原因（空态 / 成本上限 / 超出样本上限 / 需写操作 / 平台无此能力）

## 清理与后续
- 沙箱保持运行（停止命令：scripts/start-e2e-sandbox.sh stop）
- 生产实例与生产库未触碰；未修改任何代码
```

---

## 8. 完成定义（DOD）

- [ ] 预检通过（`/health`、`/openapi.json`、数据接口、`/api/ai/config`）
- [ ] 智能发现扫描已执行并记录 scan_id / 候选数
- [ ] E2E 环境已建且 `test-connection` 返回 `ok: true`
- [ ] 16 个场景全部创建、`requires_write=false`、全部 `review_status=approved`
- [ ] 套件执行完成，`total_count = 16`，无场景被静默跳过
- [ ] AI 链路每一环都有真实结论（含 `degraded` 标记），样本未超上限
- [ ] AI 成本账本已填（调用次数 / token / 成本）
- [ ] 每个失败都有：页面或环节、场景 code、步骤序号、错误码、error_message、证据、归因
- [ ] 报告已落盘 `docs/test-reports/e2e/<ts>-platform-smoke/report.md`，结论明确
- [ ] 生产 8000 / 生产库零触碰；未改代码；未调用禁止清单里的任何端点

---

## 9. 遇到这些情况立刻停下来报告，不要自己绕

- 沙箱启动失败，或 `/health` 不通
- 执行反复 `E2E_010`（Runner / 浏览器崩溃）
- AI 环节成本或调用数超出 §3 上限
- 需要重建前端、需要改代码、需要动生产实例才能继续
- 需要调用禁止清单里的端点才能验证某条链路
- 发现疑似数据损坏或生产库被写入的迹象
