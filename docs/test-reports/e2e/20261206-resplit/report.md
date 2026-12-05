# E2E 自测报告 · 2026-12-06 · 需求「拆得更细」单条重拆（commit df5c602）

**结论**：✅ **放行**（P0=0，P1=0，P2=0；16/16 场景通过）

## 环境

| 项 | 值 |
|---|---|
| 被测版本 | commit `df5c602`（resplit 后端 + 前端 dist 已 build） |
| 隔离实例 | `127.0.0.1:8011` + 生产库 WAL 备份副本 `.tmp/e2e/e2e.db`（`ATP_DATABASE_URL`） |
| LLM | 本地 OpenAI 兼容 mock（`127.0.0.1:9778`，从提示词中解析「原文块」并回填逐字引文）——真实 LLM 计费验证见「未验证项」 |
| 浏览器 | Chrome 158.0.8127.108 headless=new，CDP 9222，1440×900，禁缓存 |
| 测试数据 | 副本库 doc 10「e2e-resplit-prd2.md」：3639（成功）/3640（已锁定）/3641（无证据）；生产库/8000 **零写入**（生产 `requirement.document_id=10` 计数=0） |

## 场景覆盖（全部真实点击，非接口直调）

| # | 场景 | 结果 | 证据 |
|---|---|---|---|
| S1 | 需求列表加载（深链 `?project_id=1&document_id=10`） | ✅ | s1-drawer.png |
| S2 | 点击行「详情」打开抽屉（固定列按钮命中） | ✅ | s1-drawer.png |
| S3 | 抽屉含「拆得更细」按钮 | ✅ | s1-drawer.png |
| S4 | 点击「拆得更细」→ 预览弹窗 2 条候选 | ✅ | s2-preview.png |
| S5 | 预览弹窗含下游失效影响提示（原需求失效/1 规则/1 测试点/1 用例） | ✅ | s2-preview.png |
| S6 | 点击「确认拆分」→ 成功 Toast「已拆分为 2 条子需求」 | ✅ | s3-done.png |
| S7 | 抽屉自动刷新，原需求显示「已失效（被合并/替换）」 | ✅ | s3-done.png |
| S8 | 列表出现 2 条子需求（待复核） | ✅ | s4-list.png |
| S9 | 已锁定需求（approved+locked）「拆得更细」**置灰**（disabled=true） | ✅ | s5-locked.png |
| S10 | 无证据需求点击「拆得更细」→ 明确报错「该需求没有逐字证据引文」，页面不崩溃 | ✅ | s6-noev.png |
| N1 | 网络：3 次 resplit 请求（2 次预览 + 1 次提交） | ✅ | network.json |
| N2 | 预览请求 `POST /resplit?wait=true`，body `{"dry_run":true}` | ✅ | network.json |
| N3 | 提交请求 `POST /resplit?wait=false`，body `{"dry_run":false}` + `GET /api/jobs/{id}` 轮询 | ✅ | network.json |
| N4 | 0 未捕获 JS 异常 | ✅ | console.log |
| N5 | 0 console error | ✅ | console.log |
| N6 | 0 HTTP ≥ 400 | ✅ | network.json |

## 三一致核对（UI ↔ 网络 ↔ DB，副本库 sqlite 直查）

- 原需求 3639：`stale=1`，`meta.split_into=[3642,3643]` ✅
- 子需求 3642/3643：`review_status=needs_review`、`meta.split_from=3639`、未删除 ✅
- 下游链：规则 5542 `stale=1`、测试点 83 `stale=1`、用例 170 `stale=1` ✅
- 审计：`review_record.action=resplit`（reviewer=user）✅
- 生产库：`requirement.document_id=10` 计数 0（零污染）✅

## 缺陷

无。测试过程中发现的两处失败均为**测试环境问题**而非产品缺陷：
1. 首轮脚本只查主表 body，未命中 `fixed="right"` 操作列的「详情」按钮 → 脚本修正后通过。
2. 复用同一 mock 标题导致第二轮候选与第一轮子需求指纹冲突被过滤（「已足够细」）——这恰好验证了**指纹冲突防重复**保护按设计工作；换干净文档后全绿。

## 未验证项

- **真实 LLM 拆分质量**：本轮用 mock LLM 验证完整接线（预览→确认→异步 job→落库→下游失效→审计）；窄 prompt 在真实模型下的拆分语义质量未做金标评测，需计费验证（记录在迭代记录「遗留」）。
- 生产实例 8000 尚未重启，新后端逻辑待用户重启后生效（前端 dist 已更新，刷新即生效）。

## 清理

- 8011 / 9778 / Chrome 9222 已停止；`.tmp/e2e/`（gitignore）不入库；生产库零写入；证据保留于本目录。
