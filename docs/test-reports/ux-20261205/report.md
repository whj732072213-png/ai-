# 易用性体检 · 浏览器回归证据（2026-12-05）

- 环境：macOS · Chrome 158 headless（CDP 9222，`--no-sandbox`）· 后端当前代码 `127.0.0.1:8000`（真实库，仅只读浏览）
- 覆盖页面：工作台/项目管理/文档中心/需求分析/测试点/用例/执行中心/质量检查/评测中心/AI 配置/环境管理 共 11 页
- 结果：JS exception=0，console error=0，HTTP ≥400=0；11/11 页标题标记命中（无白屏）
- 重点验证：
  - AI 配置页 Embedding 模型说明为「用途 / 怎么填 / 常用示例」三段，label 不再换行，含「测试 Embedding」按钮；Prompt 管理标注「预留能力」；说明见截图 `ai-config-top.png`。
  - 调用日志实测：`共 1057 条 · 20 条/页 · 页码 1..53`，表格每页 20 行，任务类型/状态筛选与刷新可用；说明见截图 `ai-config-calllogs.png`。
  - 质量检查页进入后自动展示最新报告（示例截图 `quality.png`）。
- 脚本：`.tmp/e2e/ux20261205/smoke.mjs`（`.tmp/` 已 gitignore，不随交付包）；`verify_logs.mjs` 单独校验日志分页。
- 说明：本轮同时修复测试隔离缺陷（3 个测试补 `llm_client._log` mock），pytest 全量不再向真实库 `llm_call_log` 写记录。
