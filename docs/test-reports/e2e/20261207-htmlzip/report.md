# E2E 自测报告 · 2026-12-07 · HTML/ZIP 原型摄取浏览器走查

**结论**：**放行**（12/12 场景通过；P0=0，P1=0，P2=0）

## 环境
- 隔离库副本 + 8011（`ATP_DATABASE_URL` 指向 `.tmp/e2e/e2e.db`，生产库 `autotest.db`/8000 零写入）；走查后隔离实例与 Chrome 已停止。
- 应用代码：HEAD `68f5aae`（方案 31 阶段 A+B）；Chrome 158.0.8127.108（headless，CDP 9222）；Node 22 内置 WebSocket（无新依赖）。
- 测试数据：项目「HTML 原型验收」（id=3）既有 3 份真实文档（单 HTML / 自造 3 页包 / 真实 Axure 包）；本轮新增「员工打卡」2 页 ZIP 包（doc_id=12）、「访客申请」单 HTML、`.rp` 源文件包（逆向）。

## 场景覆盖（真实按钮触发，三校验：UI/网络/业务状态）

| # | 页面 | 场景 | 结果 | 证据 |
|---|---|---|---|---|
| A1 | 文档中心 | 列表加载，类型标签「HTML 原型」「HTML 原型包」可见（3 行） | ✅ | screenshots/1-documents-types.png |
| A2 | 文档中心 | 点「上传文档」→ 选 ZIP（员工打卡 2 页）→「上传成功。是否现在进行 AI 需求分析？」引导弹窗 | ✅ | screenshots/2-upload-success.png |
| A2b | 后端 | 落库校验：doc_type=html_zip、诊断 page_count=2 | ✅ | GET /api/documents |
| A3 | 文档中心 | 引导「确定」→ 跳转需求页并带出文档 | ✅ | screenshots/3-requirements-before.png |
| A4 | 需求分析 | 点「AI 分析文档」→ 真实 LLM 异步分析（3/3 块，0 错误） | ✅ | 请求体 `{"dry_run":false,"wait":false,…}` |
| A5 | 需求分析 | 分析完成：3/3 块、11 需求、证据 16/17 | ✅ | screenshots/4-analysis-done.png |
| A6 | 需求分析 | 列表出现需求行 | ✅ | 同上 |
| A7 | 需求分析 | 行内「详情」→ 抽屉展示证据/引文 | ✅ | screenshots/5-requirements-evidence.png |
| A8 | 文档中心 | 行内「重新解析」→ 确认框 → 新版本（v2，旧版本保留） | ✅ | screenshots/6-reparse-confirm.png、7-reparse-done.png |
| A9 | 文档中心 | 行内「版本」→ 抽屉 → 「查看」→ 诊断 JSON 含 page_count/页面清单 | ✅ | screenshots/8-zip-diagnosis.png |
| A10 | 文档中心 | 上传单 HTML（访客申请）成功，类型标签正确 | ✅ | screenshots/9-html-upload.png |
| A11 | 文档中心 | 逆向：上传 `.rp` 源文件包 → 明确拒绝并提示「请先在 Axure 中『发布→生成 HTML 文件』」 | ✅ | screenshots/10-rp-rejected.png |

## 运行时质量
- 未捕获 JS 异常：**0**；console error：1（即 A11 的预期业务 400）；HTTP ≥400：1（同上）。
- 请求审计：`POST /api/documents/12/analyze` 请求体字段正确（dry_run/wait/retry_failed/resume/restart）；上传走 `POST /api/documents/upload`。
- 截图：1440×900 真实页面截图 10 张（其中 6 张已入用户手册 v1.8：文档中心类型标签、上传引导、分析完成、需求证据抽屉、版本诊断、.rp 拒绝提示）。

## 缺陷
无。A11 的 400 为设计内业务拒绝（逆向场景），非缺陷。

## 未验证项
- 原型「在线预览」：产品拍板不做，页面无此按钮（设计如此）。
- 生产实例 8000 写路径：按契约不触碰（只读），本轮所有写操作均在 8011 隔离副本。

## 清理
- 8011 实例与 headless Chrome 已停止；`.tmp/e2e/` 未入库；证据目录 `docs/test-reports/e2e/20261207-htmlzip/` 保留。
