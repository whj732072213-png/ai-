# 三页按钮级覆盖报告 · 2026-12-03

> 目标：把三页上**能见到的按钮逐个点击并触发真实业务场景**，用「页面状态 + 网络请求 + 数据库状态」证明按钮可用。
> 环境：生产库 SQLite 快照副本 + 隔离端口 **8011** + headless Chrome/CDP；生产 `8000` / `autotest.db` 零写入。
> 真实 LLM：`deepseek-flash`，用于生成测试点/功能用例/AI 评审/文档分析（均只落副本库）。
> 代码基线：`db83f96` + 本轮两处前端一致性修复（见 §4）。

---

## 0. 结论

- **43 个场景覆盖 60 个按钮**（含弹窗/抽屉/分页/行内操作），**全部通过**。
- 期间发现并修复 **1 类前端一致性问题（P2）**：Element Plus 默认英文 locale（确认框 `OK/Cancel`、分页 `20/page`），以及单条用例删除确认框缺少中文按钮文案。
- 未发现新的功能性阻断缺陷；上一轮已报告的 **DEF-2（导出路径越界 500）** 不在按钮正常路径上，仍待后端修复。
- 无 LLM 空结果导致按钮失效：本轮真实生成全部落在数据上；薄描述测试点的波动见上一轮报告 OBS-1。

---

## 1. 覆盖统计

| 页面 | 场景 | 覆盖按钮（含弹窗） | 结果 |
|---|---|---|---|
| 需求分析（含文档分析） | 19（A01–A14 + D01–D05） | 26 | 19/19 ✅ |
| 测试点管理 | 11（B01–B11） | 17 | 11/11 ✅ |
| 测试用例管理 | 13（C01–C13） | 17 | 13/13 ✅ |
| **合计** | **43** | **60** | **43/43 ✅** |

按钮包含：工具栏、行内操作、详情抽屉、编辑弹窗、确认框、随机抽验弹窗、分页、文档分析/重试、澄清点处理。

---

## 2. 需求分析页（A + D）

| ID | 按钮 | 触发的业务场景 | 结果 | 证据 |
|---|---|---|---|---|
| A01 | 刷新 | 重新请求需求列表 | ✅ | [A01](screenshots/a/A01-refresh.png) |
| A02 | 上一页 / 下一页 | 翻到第 2 页再回第 1 页，页码/请求同步 | ✅ | [A02](screenshots/a/A02-pagination.png) |
| A03 | 随机抽验 / 换一批 / 查看详情 / 关闭 | 打开抽验、换一批重新请求、查看详情开抽屉、关闭弹窗 | ✅ | [A03](screenshots/a/A03-sample-detail.png) |
| A04 | 批量生成测试点 | 勾选 2 个需求 → 后台任务 → 完成框 → 测试点落库（17/10 条） | ✅ | [A04](screenshots/a/A04-bulk-generated.png) |
| A05 | 批量通过 | 勾选 2 个待复核 → 预演确认 → approved | ✅ | [A05](screenshots/a/A05-bulk-approve.png) |
| A06 | 批量驳回 | 勾选 2 个待复核 → 预演确认 → rejected | ✅ | [A06](screenshots/a/A06-bulk-reject.png) |
| A07 | 行内详情 / 抽屉「查看测试点」 | 开抽屉 → 跳测试点页并带 `requirement_id=165`（10 行） | ✅ | [A07](screenshots/a/A07-goto-testpoints.png) |
| A08 | 抽屉「查看用例」 | 需求 #39 → 跳用例页带 `requirement_id=39`（3 行） | ✅ | [A08](screenshots/a/A08-goto-testcases.png) |
| A09 | 抽屉「保存修改」 | 改标题 → 保存 → API 复核标题已更新 | ✅ | [A09](screenshots/a/A09-saved.png) |
| A10 | AI 评审需求 | 真实 LLM 评审 #165 → 新增质疑点 0→7 | ✅ | [A10](screenshots/a/A10-ai-review.png) |
| A11 | 行内「生成测试点」/「重新生成」 | 无点需求生成 → 按钮变重新生成 → 二次确认 → 再生成 | ✅ | [A11](screenshots/a/A11-regenerated.png) |
| A12 | 行内「通过」/「驳回」 | #136 通过、#135 驳回，状态落库 | ✅ | [A12](screenshots/a/A12-row-review.png) |
| A13 | 行内「删除」 | 确认框（整链软删除文案）→ 需求软删 | ✅ | [A13](screenshots/a/A13-deleted.png) |
| A14 | 批量删除 | 预演「影响测试点 10、用例 0」→ 确认 → 整链软删 | ✅ | [A14](screenshots/a/A14-bulk-confirm.png) |
| D01 | AI 分析文档（未选文档） | 点按钮 → 提示「请先选择文档」 | ✅ | [D01](screenshots/d/D01-analyze-guard.png) |
| D02 | 重试失败分块（未选文档） | 点按钮 → 提示「请先选择文档」 | ✅ | [D02](screenshots/d/D02-retry-guard.png) |
| D03 | AI 分析文档（真实分析） | 上传 170B 小文档 → 选中 → 后台分析 → 6 条需求、job succeeded | ✅ | [D03](screenshots/d/D03-analyzed.png) |
| D04 | 重试失败分块（无失败分块） | 成功分析后点重试 → 提示「没有可重试的失败分块」 | ✅ | [D04](screenshots/d/D04-retry-none.png) |
| D05 | 已解决 / 重新打开 / 忽略 | 澄清点 resolved → open → closed，三次状态落库 | ✅ | [D05](screenshots/d/D05-clarification.png) |

未覆盖（条件按钮）：
- **恢复分析 / 放弃并重新分析**：只在「分析中断/失败」异常态出现，正常数据下不可见；未构造异常态。
- **合并到目标需求**：只在存在 `duplicate` 澄清点时出现，当前数据无该类型。
- 「查看用例（0）」禁用态：在 #165 抽屉观察到禁用，未点击（禁用按钮无业务动作）。

---

## 3. 测试点管理页（B）

| ID | 按钮 | 触发的业务场景 | 结果 | 证据 |
|---|---|---|---|---|
| B01 | 刷新 | 重新请求测试点列表 | ✅ | [B01](screenshots/b/B01-refresh.png) |
| B02 | 上一页 / 下一页 | 33 条翻页，page=2/1 请求与页码同步 | ✅ | [B02](screenshots/b/B02-pagination.png) |
| B03 | 随机抽验 / 换一批 / 查看详情 / 关闭 | 抽验已通过测试点 → 换一批 → 开抽屉 → 关闭 | ✅ | [B03](screenshots/b/B03-sample-detail.png) |
| B04 | 批量生成功能用例 | 勾选 2 条 → 真实 LLM → 完成框 → 跳用例页（新增 7 条） | ✅ | [B04](screenshots/b/B04-generated.png) |
| B05 | 批量通过 | 待复核 #80 → 确认 → approved | ✅ | [B05](screenshots/b/B05-approve.png) |
| B06 | 批量驳回 | 待复核 #19 → 确认 → rejected | ✅ | [B06](screenshots/b/B06-reject.png) |
| B07 | 行内「详情」 | 打开测试点抽屉并关闭 | ✅ | [B07](screenshots/b/B07-detail.png) |
| B08 | 行内「生成用例」 | 真实 LLM 生成 1 条用例 | ✅ | [B08](screenshots/b/B08-single-generated.png) |
| B09 | 行内「编辑」/ 弹窗「保存」/「取消」 | 改标题保存（manual_edited）；再次修改点取消不落库 | ✅ | [B09](screenshots/b/B09-saved.png) |
| B10 | 批量删除 | 预演「影响用例 3」→ 确认 → 测试点+用例整链软删 | ✅ | [B10](screenshots/b/B10-confirm.png) |
| B11 | 行内「删除」 | 确认框（整链软删文案）→ 软删 | ✅ | [B11](screenshots/b/B11-deleted.png) |

---

## 4. 测试用例管理页（C）

| ID | 按钮 | 触发的业务场景 | 结果 | 证据 |
|---|---|---|---|---|
| C01 | 刷新 | 重新请求用例列表 | ✅ | [C01](screenshots/c/C01-refresh.png) |
| C02 | 批量通过 | 待复核 #8 → 确认 → approved + locked | ✅ | [C02](screenshots/c/C02-approve.png) |
| C03 | 批量驳回 | 待复核 #10 → 确认 → rejected | ✅ | [C03](screenshots/c/C03-reject.png) |
| C04 | 抽屉「保存修改」 | 改标题 → 保存 → 版本 1→2、版本记录 +1 | ✅ | [C04](screenshots/c/C04-saved.png) |
| C05 | 抽屉「回滚」 | 回滚到 v1 → 标题还原、版本 2→3、版本记录 3 条 | ✅ | [C05](screenshots/c/C05-rolled-back.png) |
| C06 | 抽屉「通过并锁定」 | draft → approved + locked | ✅ | [C06](screenshots/c/C06-approved.png) |
| C07 | 抽屉「驳回」 | #167 → rejected | ✅ | [C07](screenshots/c/C07-rejected.png) |
| C08 | 行内「详情」 | 打开用例抽屉（含质量提示/版本历史） | ✅ | [C08](screenshots/c/C08-detail.png) |
| C09 | 批量删除 | 预演「将删除 1 条用例」→ 确认 → 软删 | ✅ | [C09](screenshots/c/C09-confirm.png) |
| C10 | 行内「删除」 | 确认框（中文「删除/取消」）→ 软删 | ✅ | [C10](screenshots/c/C10-deleted.png) |
| C11 | 导出 Excel | 真实文件、2 条已通过 → Excel 行数=2 | ✅ | [C11](screenshots/c/C11-exported.png) |
| C12 | 随机抽验 / 换一批 / 查看详情 / 关闭 | 抽验已通过用例 → 换一批 → 开抽屉 → 关闭 | ✅ | [C12](screenshots/c/C12-sample-detail.png) |
| C13 | 上一页 / 下一页 | 补数据到 23 条后翻页，page=2/1 同步 | ✅ | [C13](screenshots/c/C13-pagination.png) |

---

## 5. 本轮修复（按钮验证中发现）

### BUG-1（P2，已修复）确认框/分页默认英文

- **现象**：单条用例删除的确认框按钮显示 `OK / Cancel`；分页显示 `20/page`。其余确认框因显式传了中文而正常，属于「部分中文、部分英文」的不一致。
- **根因**：`main.ts` 注册 Element Plus 时未指定 locale，默认英文；`TestcasesView.remove()` 的确认框只传了 `type`，未传 `confirmButtonText/cancelButtonText`。
- **修复**：
  1. `frontend/src/main.ts`：`app.use(ElementPlus, { locale: zhCn })`（`element-plus/es/locale/lang/zh-cn`）。
  2. `frontend/src/views/TestcasesView.vue`：删除确认框补 `confirmButtonText: "删除"`、`cancelButtonText: "取消"`，与全站删除文案一致。
- **验证**：C10 重新执行，确认框显示中文「删除/取消」并可正常删除；C13 分页照常；其余 42 场景回归通过。
- **说明**：修复前截图未保留（当时按脚本问题排查，修复后覆盖了现场），以代码 diff + 修复后 C10 为准。

---

## 6. 证据

```
docs/test-reports/e2e/20261203-buttons/
├── report.md
├── a-results.json / b-results.json / c-results.json / d-results.json
├── testcases.xlsx                 # C11 真实导出文件
└── screenshots/{a,b,c,d}/         # 43 张，按场景 ID 命名
```

- 断言口径：按钮点击后，至少同时校验 **UI 文案/状态**、**API 请求或响应**、**DB/再次 GET 状态** 之一组；破坏性操作额外校验落库字段。
- 所有写操作只落副本库；导出写入 `storage/exports/btn-coverage/` 后复制证据并删除；`8011`/Chrome 已停止。

---

## 7. 限制与未覆盖

1. 条件按钮（恢复分析/放弃并重新分析、合并重复需求）未构造异常/重复数据，未点击。
2. 随机抽验空态（无已通过条目）在 B03 首轮观察到，但未作为正式断言；已通过数据下的主路径已覆盖。
3. 只验证 Chrome 1440×900；未做移动端/多浏览器。
4. 真实 LLM 结果存在波动（B04 本轮新增 7 条、C13 补数据阶段新增 19 条），不影响按钮可用性判断。
5. 后端 DEF-2（导出路径越界 500）不在按钮正常路径，未重测；见上一轮全量报告。
