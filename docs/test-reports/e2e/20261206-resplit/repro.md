# 复现步骤（resplit 浏览器 E2E）

## 环境准备（一次性）

```bash
cd /Users/wanghongjian/Documents/autotest-platform
mkdir -p .tmp/e2e/home .tmp/e2e/shots
sqlite3 backend/storage/autotest.db ".backup '.tmp/e2e/e2e.db'"

# 后端隔离实例（副本库，端口 8011）
cd backend
ATP_DATABASE_URL="sqlite:////Users/wanghongjian/Documents/autotest-platform/.tmp/e2e/e2e.db" \
  ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8011

# mock LLM（9778）
./.venv/bin/python ../.tmp/e2e/llm_mock.py

# 无头 Chrome（9222）
HOME="$PWD/../.tmp/e2e/home" "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --no-sandbox --disable-gpu --disable-crash-reporter \
  --remote-debugging-port=9222 --user-data-dir="$PWD/../.tmp/e2e/chrome" \
  --no-first-run --no-default-browser-check about:blank
```

## 数据准备（副本库内）

1. `POST /api/documents/raw` 创建 markdown 文档（本项目为 doc 10「e2e-resplit-prd2.md」）。
2. 播种 3 条需求（脚本 `.tmp/e2e/seed_requirements3.py`，`ATP_DATABASE_URL` 指向副本）：
   - 3639 成功拆分：`needs_review` + 2 条 Evidence + 规则 + 测试点 + 用例；
   - 3640 已锁定：`approved` + `locked=1` + Evidence；
   - 3641 无证据：`needs_review`、无 Evidence。
3. AI 配置已指向 mock：`AIModelConfig.base_url=http://127.0.0.1:9778`（`.tmp/e2e/patch_and_select.py`）。

## 浏览器点击流程（脚本 `.tmp/e2e/resplit_e2e.mjs`，`node` 执行）

1. 导航 `/requirements?project_id=1&document_id=10` → 等列表行出现 + 1.2s。
2. 点击「E2E3-员工入职审批流程」行「详情」→ 抽屉打开（断言含规则名）。
3. 点击「拆得更细」→ 断言预览弹窗含 2 条候选 + 下游失效提示。
4. 点击「确认拆分（原需求将失效）」→ 断言 Toast「已拆分为 2 条子需求」+ 抽屉出现「已失效（被合并/替换）」。
5. 关抽屉 → 断言列表出现「子需求A（E2E）」与「子需求B（E2E）」。
6. 切「查看全部」→ 打开 3640 抽屉 → 断言「拆得更细」按钮 `disabled=true`。
7. 打开 3641 抽屉 → 点击「拆得更细」→ 断言 Toast「该需求没有逐字证据引文」。

## 验证数据 id

- 源需求 3639 → 子需求 3642/3643；规则 5542、测试点 83、用例 170（全部 stale=1）。
- 锁定需求 3640；无证据需求 3641；文档 10（副本库）。
