# 三页全量 E2E 自测报告 · 2026-12-03

> 被测系统：AI 测试平台（本机 FastAPI + Vue3 + SQLite，单用户无鉴权）
> 被测基线：`316d913`（含批量生成 P0 修复）+ 本轮「行内生成用例防重」修复（随报告提交 `b0ae546`）
> 环境：生产库 SQLite 快照副本 + 隔离端口 **8011** + headless Chrome（CDP）；生产 `8000` / `autotest.db` **零写入**
> 真实 LLM：`deepseek-flash`（副本 DB 内 AI 配置）；仅在 A2 / B2 / B5 / B8 / A7 使用

---

## 0. 结论

**有条件放行。**

- 共执行 **27** 个场景：**26 通过 / 1 失败**。
- **P0 = 0**；**P1 = 1（本轮发现并已修复、已回归）**；**P2 = 1（后端错误码，仅报告未改）**；**观察项 1（LLM 输出稳定性，非确定性）**。
- 放行条件：修复 DEF-2（导出路径越界返回 500 → 400）；OBS-1 纳入观察，不阻断。
- 三页主链路（需求生成测试点、测试点批量生成用例、用例编辑/审核/导出）均真实跑通，含真实 LLM 落库与真实 Excel 文件。

---

## 1. 环境与数据处理

| 项 | 值 |
|---|---|
| 仓库 | `/Users/wanghongjian/Documents/autotest-platform` |
| 基线 | `316d913` + 本轮未提交前端修复（行内防重） |
| 后端 | 隔离实例 `127.0.0.1:8011`，`ATP_DATABASE_URL=sqlite:////.../.tmp/e2e-full/e2e.db` |
| 数据库 | 生产库 `sqlite3 .backup` 快照副本；所有写操作只落副本 |
| 浏览器 | Chrome Headless 158.0.8127.89，CDP，1440×900 |
| Node | v22.18.0（内置 WebSocket，无新增依赖） |
| 真实 LLM | deepseek-flash（DB 配置）；A2/B2/B5/B8/A7 真实调用 |
| 生产写入 | **无**；唯一例外：C4 导出需写 `storage` 内路径，写入 `storage/exports/e2e-20261203-full/` 后复制证据并删除该目录，未覆盖任何既有文件 |

主运行耗时 **202.9s**（A 22.0s / B 162.3s / C 18.6s），另加 B9/A7/B10/C10 补充场景。

---

## 2. 场景覆盖矩阵

| ID | 页面 | 场景 | 类型 | 结果 | 关键证据 |
|---|---|---|---|---|---|
| A1 | 需求分析 | 列表加载 + 审核状态筛选（待复核→已通过，URL/请求同步） | 正向 | ✅ | [A1](screenshots/A1-filter-approved.png) |
| A2 | 需求分析 | 单需求生成测试点（真实 LLM，确认框/落库/任务状态） | 正向（写） | ✅ | [A2](screenshots/A2-generated.png) |
| A3 | 需求分析 | 待复核需求门禁：UI 禁用 + 直调 API 400 + 不建任务 | 越权/逆向 | ✅ | [A3](screenshots/A3-guard.png) |
| A4 | 需求分析 | 空筛选结果（空态、0 行） | 边界 | ✅ | [A4](screenshots/A4-empty.png) |
| A5 | 需求分析 | 生成接口 500：错误可见、按钮恢复、无脏数据 | 中断 | ✅ | [A5](screenshots/A5-recovered.png) |
| A6 | 需求分析 | 生成按钮双击只发 1 次请求 | 幂等 | ✅ | [A6](screenshots/A6-idempotent.png) |
| A7 | 需求分析 | 批量生成测试点（2 需求，真实 LLM，bulk job） | 正向（写） | ✅ | [A7](screenshots/A7-bulk-done.png) |
| B1 | 测试点管理 | 多需求深链 `requirement_ids=160,159` 过滤一致 | 正向 | ✅ | [B1](screenshots/B1-deeplink.png) |
| B2 | 测试点管理 | 勾选 5 条 → 批量生成功能用例（真实 LLM）→ 进度/完成框/跳转用例页 | 正向（写） | ✅ | [选择](screenshots/B2-selected.png) / [完成](screenshots/B2-done.png) |
| B3 | 测试点管理 | 未选择时批量生成/通过/驳回/删除全部禁用 | 逆向 | ✅ | [B3](screenshots/B3-disabled.png) |
| B4 | 测试点管理 | 行内「生成用例」双击只发 1 次请求（本轮修复回归） | 幂等 | ✅ | [B4](screenshots/B4-idempotent.png) |
| B5 | 测试点管理 | 已审核用例保护：直调重新生成命中 `skipped_protected=1`，内容/版本不变 | 越权 | ✅ | [B5](screenshots/B5-protected.png) |
| B6 | 测试点管理 | 生成接口 500：错误可见、无脏数据 | 中断 | ✅ | [B6](screenshots/B6-recovered.png) |
| B7 | 测试点管理 | 空筛选结果（无已通过测试点） | 边界 | ✅ | [B7](screenshots/B7-empty.png) |
| B8 | 测试点管理 | 薄描述测试点生成：成功框/失败提示至少出现一个 | 降级观察 | ✅ | [B8](screenshots/B8-visible.png) |
| B9 | 测试点管理 | 任务 failed 时界面提示「用例生成失败：…」（mock job，确定性） | 中断/异常 | ✅ | [B9](screenshots/B9-failed-path.png) |
| B10 | 测试点管理 | 批量驳回：二次确认 → `rejected` 状态流转 | 逆向（写） | ✅ | [B10](screenshots/B10-confirm.png) |
| C1 | 用例管理 | 按需求深链过滤（requirement_id）行数/接口一致 | 正向 | ✅ | [C1](screenshots/C1-deeplink.png) |
| C2 | 用例管理 | 编辑保存：版本 +1、TestCaseVersion +1、manual_edited | 正向（写） | ✅ | [C2](screenshots/C2-edited.png) |
| C3 | 用例管理 | 批量通过：二次确认 → approved + locked | 正向（写） | ✅ | [C3](screenshots/C3-approved.png) |
| C4 | 用例管理 | 导出 Excel：真实文件、行数=提示数、路径重定向隔离 | 正向（写） | ✅ | [C4](screenshots/C4-exported.png) |
| C5 | 用例管理 | 保存接口 500：错误可见、版本不变、抽屉保留 | 中断 | ✅ | [C5](screenshots/C5-recovered.png) |
| C6 | 用例管理 | 保存双击只发 1 次 PATCH | 幂等 | ✅ | [C6](screenshots/C6-idempotent.png) |
| C7 | 用例管理 | 已通过筛选：行数与接口一致、无非已通过行 | 边界 | ✅ | [C7](screenshots/C7-approved-filter.png) |
| C8 | 用例管理 | 测试数据非法 JSON：前端拦截、0 个 PATCH、版本不变 | 逆向 | ✅ | [C8](screenshots/C8-invalid-json.png) |
| C9 | 用例管理 | 导出路径越界（`/tmp`）：守卫未写入，但返回 500（期望 400） | 越权/安全 | ❌ **DEF-2** | [C9](DEF-2-export-guard.txt) |
| C10 | 用例管理 | 批量删除：预演文案 → 软删除、列表计数 -1 | 逆向（写） | ✅ | [C10](screenshots/C10-confirm.png) |

六类覆盖：每页均覆盖正向、逆向、边界、异常中断、越权（UI 门禁绕过）、幂等重复提交；C 页越权由 C9（导出路径守卫）覆盖。

---

## 3. 缺陷

### DEF-1（P1，已修复并回归）行内「生成用例」双击重复提交

- **现象**：测试点页行内「生成用例」在任务进行中可再次点击；双击发出 **2 个** `POST /api/testpoints/generate-cases`，产生 2 个后台 job 与 2 次 LLM 调用。
- **影响**：重复计费/耗时；`test_case` 无 `(test_point_id, fingerprint)` 唯一约束（`models/__init__.py` 仅普通索引），两个 job 并发时存在重复落库风险。
- **根因**：`generateCases` 无 in-flight 防重；行内按钮未绑定 `generatingCases`（批量按钮有 `:loading`，行内按钮没有）。
- **修复**（`frontend/src/views/TestpointsView.vue`）：
  1. `generateCases` 入口 `if (generatingCases.value) return;`
  2. 行内按钮 `:disabled="generatingCases"`。
- **验证**：修复前 CDP 双击捕获 2 次请求；修复后 B4 捕获 **1** 次。A6（需求生成）、C6（用例保存）同类防重均为 1 次。`npm run build`（含 `check:handlers` + vue-tsc）通过。
- **回归**：三页 27 场景重跑，除 C9 外全部通过。

### DEF-2（P2，未修复，后端）导出路径越界返回 500 而非 400

- **现象**：`POST /api/testcases/export-excel`，`output` 指向 `storage` 之外（如 `/tmp/e2e-evil.xlsx`）→ **HTTP 500 Internal Server Error**。
- **守卫本身有效**：`/tmp/e2e-evil.xlsx` 未被创建。
- **根因**：`backend/app/casegen/exporter.py:21` 的 `_safe_output` 抛 `ValueError`，`backend/app/api/routes.py:2587` 的端点未捕获，FastAPI 返回 500。
- **建议**：端点内 `try/except ValueError` → `HTTPException(400, "导出路径必须位于 storage 目录内")`，并补一条 API 测试。
- **处置**：按约定「后端缺陷只报不改」，本轮未改代码/数据。
- **复现**：
  ```bash
  curl -s -o /tmp/r.json -w '%{http_code}\n' -X POST http://127.0.0.1:8011/api/testcases/export-excel \
    -H 'Content-Type: application/json' \
    -d '{"project_id":2,"output":"/tmp/e2e-evil.xlsx","statuses":["approved"],"case_type":"functional"}'
  # 实际 500；期望 400；/tmp/e2e-evil.xlsx 不存在
  ```
- **证据**：[DEF-2-export-guard.txt](DEF-2-export-guard.txt)（HTTP 500 + 文件未创建）；`results.json` 中 C9 条目。

### OBS-1（观察项，非确定性）薄描述测试点的 LLM 空结果

- 测试点 #81「关键监控指标与告警阈值」描述仅一句「正常业务主流程：关键监控指标与告警阈值」。
- 本轮多次尝试：前三次均 `no_cases`（job `failed`，error「模型未返回有效用例」），后续运行成功生成 1 条。
- 失败路径可感知：B9 用 mock failed job 确定性验证，界面出现「用例生成失败：模型未返回有效用例」toast（无完成框）。
- 批量场景下表现为 `partial_succeeded`，完成框如实提示「部分测试点失败」。
- **建议**：薄描述测试点增加模板/规则兜底，或在生成前提示补充描述；持续统计 `no_cases` 比率。**不判定为确定性缺陷**。

---

## 4. 未验证 / 限制

1. **权限模型**：系统单用户无登录，不存在多角色越权；只验证了 UI 门禁绕过与导出路径守卫。
2. **并发/压测**：未做多用户并发、性能压测；LLM 并发只覆盖默认配置。
3. **文档中心 → 需求分析**：本轮聚焦三页，未重跑文档上传/全量需求分析（使用既有需求数据）。
4. **批量删除测试点**：只验证了禁用态与批量驳回，未实际执行测试点删除（避免误删扩散）。
5. **用例回滚**：C2 只验证版本 +1 与版本记录，未执行「回滚到旧版本」。
6. **浏览器矩阵**：仅 Chrome Headless；未覆盖移动端/多浏览器。
7. **真实 LLM 稳定性**：样本小（A2/B2/B5/B8/A7 各 1 轮），OBS-1 说明存在波动。

---

## 5. 证据与清理

```
docs/test-reports/e2e/20261203-full/
├── report.md                 # 本报告
├── results.json              # 主运行 23 场景结果（含每场景 API 请求/响应）
├── network.json              # 主运行逐场景 API 网络记录 + console error
├── extra.json                # 补充 A7/B10/C10
├── B9.json                   # 补充 B9（mock failed job）
├── screenshots/              # 27 张（各场景操作后现场）
├── DEF-2-export-guard.txt    # C9 导出路径越界证据（HTTP 500 / 文件未写入）
└── exports/testcases.xlsx    # C4 真实导出文件（2 条已通过用例）
```

- 隔离实例 `8011` 与 Chrome 已停止；`.tmp/e2e-full/` 未入库；生产 `8000`/`autotest.db` 零写入。
- C4 导出临时目录 `backend/storage/exports/e2e-20261203-full/` 已删除，仅保留证据副本。
- 控制台错误仅来自刻意注入的 500/ERR_FAILED（A5/A6/B4/B6/C5/C6），无未预期异常。

---

## 6. 报告口径

- 「通过」= 页面 UI 断言 + 网络请求/响应断言 + 业务状态（API 复核/只读 DB）三者一致；不以「接口 200」单独判定。
- 数字以 `results.json` / `extra.json` / `B9.json` 为准；本报告未手工放大。
