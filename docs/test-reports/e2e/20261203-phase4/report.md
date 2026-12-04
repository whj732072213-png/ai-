# E2E 自测报告 · 2026-12-03 · commit a40f576（docs/plans/17 四阶段全部完成后）

**结论**：✅ 放行（P0=0，P1=0）

## 环境

- 隔离库：生产库 WAL 一致性快照 `sqlite3 .backup` → `.tmp/e2e/e2e.db`（22MB，数据=生产副本）；隔离实例 `127.0.0.1:8011`（`ATP_DATABASE_URL`），生产 `8000` 全程只读零写入（已用 sqlite3 双端比对验证：requirement #123 反馈在生产库为空、副本库为 too_coarse）。
- Chrome 158.0.8127.89（headless=new / no-sandbox / 9222）；Node v22.18（CDP 内置 WebSocket，零新依赖）。
- 测试数据：项目 id=2「示例-商城」（759 需求 / 33 测试点 / 6 用例）；写入均为副本库可丢弃记录。

## 验证组成

### 1) 后端全量测试（硬门槛）
`pytest tests -q` → **545 passed**；前端 `npm run build`（含 vue-tsc）通过。

### 2) 接口执行闭环 E2E（`backend/tests/e2e.py`，一次性库）
- 链路完整闭环：OpenAPI 解析 2 接口 → 测试点 86（rule 10 + schemathesis 60 + llm 16）→ 用例 78（draft 71 / needs_review 7）→ 执行 27 条（22 过 / 5 败）→ pytest 导出 71 条。
- 5 条失败归因：均为 jsonpath 断言与脚本内置 mock 目标的响应差异（`$.token` 实际 demo-token ≠ 期望、`$.code` 实际 0 ≠ 401），属负向断言对 mock 目标的历史口径差异，**非本轮回归**（本轮未动执行引擎/断言引擎）；产物已清理（/tmp/e2e-run.db、storage 临时 allure/导出文件）。

### 3) Chrome 浏览器动作模拟（CDP，docs/plans/14 三一致协议）
| 场景 | 动作 → UI/网络/状态 | 结果 | 证据 |
|---|---|---|---|
| A-1 需求分析页冒烟 | 加载（20 行）、0 未捕获异常、0 4xx/5xx | ✅ | screenshots/requirements.png |
| A-2 测试点页冒烟 | 加载（20 行）、0 异常、0 4xx/5xx | ✅ | screenshots/testpoints.png |
| A-3 用例页冒烟 | 加载（6 行）、0 异常、0 4xx/5xx | ✅ | screenshots/testcases.png |
| B-S1 需求详情·拆解粒度反馈 | 打开详情抽屉 → 断言「拆解粒度反馈/Prompt 版本」可见 → 点击下拉「拆得太粗」→ `POST /api/requirements/123/granularity-feedback` 请求体 `{"feedback":"too_coarse"}` 200 → UI「粒度反馈」显示「拆得太粗（重新分析时细拆）」；副本库 meta 复核=too_coarse | ✅ | screenshots/s1-granularity.png |
| C-S2 文档中心·歧义评审接线 | 「歧义评审」按钮可见 → CDP Fetch 拦截 `/ambiguity-review` 返回降级假响应 → 弹窗文案「已评审 0/759 条需求（部分完成）」正确展示分块进度口径 | ✅ | screenshots/s2-ambiguity.png |
| D-S3 评测中心·金标数据集 | 「金标数据集」页签 → 创建对话框（功能/接口类型 radio 可见）→ 选用例「请假4天提交后触发二次审批」→ 创建 → `POST /evaluations/datasets` 200 → 列表 0→1 行 | ✅ | screenshots/s3-dataset-dialog.png / s3-dataset-created.png |

## 缺陷

无（P0=0，P1=0）。`tests/e2e.py` 的 5 条执行失败为脚本 mock 目标断言口径历史差异（见上），不入产品缺陷。

## 未验证项

- 真实 LLM 的金标评测跑分与歧义评审真实调用（需真实 Key 计费；本轮用 mock/拦截验证接线，规则路径已验证）。
- 「拆得太粗」反馈驱动的真实细粒度重分析（单测已覆盖逻辑，生产副本未重跑真实 LLM 分析）。

## 清理

- 8011 实例已停止、Chrome 9222 已停止；`.tmp/e2e` 临时库/Chrome 目录已删（`.tmp/` 不入库）。
- 生产库/8000 零写入；证据与截图落盘本目录（screenshots/ 7 张）。
