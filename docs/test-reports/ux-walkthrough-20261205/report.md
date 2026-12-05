# 浏览器交互式 UX 走查（2026-12-05）

## 方法
- 无头 Chrome 158（CDP 9222，`--no-sandbox`）+ Node 原生 WebSocket 脚本驱动；真实点击、真实看字段，不只看接口。
- 隔离环境：数据库副本（真实数据，0 写入生产库）+ 独立后端 `127.0.0.1:8012`（当前代码 + 最新 dist）。
- 三轮脚本：`walk.mjs`（11 页主流程 49 步）、`walk2.mjs`（换项目/批量确认/编辑/空态 32 步）、`walk3.mjs`（修复项定向复验 8 步）；脚本在 `.tmp/`（gitignore）。
- 每步采集：截图、表单字段 label/宽度/是否换行/placeholder/提示、按钮列表与禁用态、Toast、控制台异常、HTTP>=400、表格横向溢出。

## 覆盖
工作台 / 项目管理 / 文档中心 / AI 需求分析 / 测试点管理 / 测试用例管理 / 执行中心 / 质量检查 / AI 评测中心 / AI 配置 / 环境管理，共 11 页。

真实点击：页签切换、筛选下拉、分页、翻页尺寸、详情抽屉、版本抽屉、新建/编辑弹窗、行内审核确认框、批量通过/批量删除预演确认框、回滚确认框、随机抽验弹窗、创建评测任务弹窗（含换项目重载批次）、创建金标数据集弹窗、新建/编辑环境、同名环境覆盖确认、非法 URL 校验、测试连接、测试 Embedding、Prompt 弹窗、质量检查「定位」跳转、执行中心「开始执行」（0 用例路径）等。

未自动化点击（有副作用/需文件选择）：删除确认的最终提交、真实执行请求、LLM 生成、Excel/pytest 导出、上传文件选择、保存覆盖配置；均只走到确认框后取消。

## 结果
- 三轮走查：JS 异常 0、console error 0、HTTP>=400 0、白屏 0。
- 修复验证：
  - 测试点表格：修复 fixed 操作列压住来源列 / 操作按钮折行 → 行高 55px→32px，7+3 列全部可见（前后截图 `testpoints-before/after.png`）。
  - 文档中心：`自动识别` 默认值、7 列全可见、「重新解析」按类型隐藏、生成 popover 参数补可见 label（`documents-popover-before/after.png`）。
  - 环境管理：字段说明与 2.0 MB 可读展示、同名覆盖确认、非法 URL 提示（`environments-dialog-after.png`、`environments-duplicate-confirm.png`）。
  - 评测中心：概览空态直达创建、金标空态引导、换项目批次重载（`evaluations-overview-cta.png`、`evaluations-datasets-empty.png`）。
  - 执行中心：0 可执行用例改用 warning 明确提示（`executions-zero-warning.png`）。
  - 批量操作确认框、回滚确认框均正常（`requirements-batch-confirm.png`、`testcases-batch-confirm.png`）。
