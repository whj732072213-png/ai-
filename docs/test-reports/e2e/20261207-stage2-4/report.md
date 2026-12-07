# 方案 29 阶段 2–4 · 隔离端到端回归报告（2026-12-07）

> 范围：自动评测（分析/测试点 finalize 触发）、每周抽样与抽检、评审器校准门禁、缺陷回灌与命中检查。
> 环境：隔离实例 `127.0.0.1:8012`（生产库副本 `.tmp/e2e-stage24/stage24.db`，迁移 0023）+ mock LLM `127.0.0.1:9778`；Chrome headless（CDP 9227，`--no-sandbox`）。
> 方式：**API 级断言 + 真实 DOM 断言**；生产 8000 未参与本轮数据写入。

## 1. 结论

| 层 | 结果 |
|---|---|
| API 断言 | **全部通过**（自动需求/测试点评测、报告口径块、回灌命中/未命中、抽样幂等、抽检耗时、校准计数） |
| 浏览器 DOM | **11/11 通过**（新页签、四类对象创建弹窗、抽样/回灌控件、点击生成抽样任务成功提示） |
| 迁移 | 0023 真实库副本 upgrade/downgrade 往返通过 |
| 自动化测试 | 全量 **686 passed, 1 warning**；前端 `npm run build` 通过 |

说明：headless Chrome 本机 `Page.captureScreenshot` 未返回图像数据（DOM 断言不受影响），截图留待常规浏览器验收补拍。

## 2. API 断言明细（api-results.json）

| 断言 | 实测 |
|---|---|
| 分析完成后自动创建需求链评测 | run id=1，status=completed |
| 需求链指标（结构/证据/状态一致性） | structure 分母 2；evidence_traceable 1/2（推断需求无证据，符合口径）；state_consistency 2/2 |
| 报告含校准与回归块 | `judge_calibration.calibrated=false`；`regression_summary` 存在 |
| 回灌 must_include（命中） | `last_check_status=passed` |
| 回灌 must_not（命中即失败） | `last_check_status=failed`；check 汇总 checked=2, passed=1, failed=1 |
| 测试点生成后自动测试点链评测 | run id=2，status=completed |
| 每周抽样计划 | 4 条：随机 2 + 风险 1 + 盲区 1；用例链 0（标注「本周期样本不足」，不伪造） |
| 抽样任务物化 + 幂等 | run id=3，4 样本；同周再次物化复用同一 run |
| 抽检（四选一 + 实测耗时） | 结论 approved、`duration_minutes=3` 落库 |
| 校准门禁 | `reviewed=1 < 20` → `calibrated=false`，提示「仅作筛查、不进入汇总」 |

## 3. 浏览器 DOM 断言明细（browser-results.json）

1. 页签含「抽样与回归」「评测报告」；
2. 创建评测弹窗含「需求分析」「需求测试点」「生成批次」；
3. 「抽样与回归」页签含「生成本周抽样任务」「抽样任务与抽检」「缺陷回灌」「执行命中检查」「抽样类型」列；
4. 点击「生成本周抽样任务」→ 提示「本周抽样任务已生成：4 条样本」，页面正常。

## 4. 覆盖与未覆盖

- 已覆盖：自动评测触发与幂等、抽样计划确定性、抽检结论与耗时、校准门禁计数、回灌命中/未命中、前端新页签与控件、报告新块。
- 未覆盖（诚实标注）：A/B 版本盲评（暂缓，需前后版本快照）；真实 LLM 评审器质量（本轮 mock，仅验证门禁与引用校验路径）；「资产详情页一键回灌」入口（当前入口在评测中心）；连续 4 周抽样观察（需真实使用期）。

## 5. 复现方式

```bash
# 1) 启动 mock LLM（9778）
nohup backend/.venv/bin/python .tmp/e2e-stage1/mock_llm.py > .tmp/e2e-stage24/mock.log 2>&1 &
# 2) 重建隔离实例并跑种子（8012）
bash .tmp/e2e-stage24/reset_and_seed.sh
# 3) DOM 检查（Chrome headless + CDP 9227）
node .tmp/e2e-stage24/browser_check.mjs
```
