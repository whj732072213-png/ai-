# 浏览器真实点击 E2E · docs/plans/24 实施验证（commit 46ec37e）

**结论**：✅ **放行**。需求页 13/13 + 测试点/用例/执行页 16/16，全流程 **0 未捕获 JS 异常、0 console error、0 HTTP≥400**。文档中心/工作台 6 项（A1 改名、A3 置灰、A4 中断文案与刷新）同轮通过（第一段 full-run 证据）。

## 环境

| 项 | 值 |
|---|---|
| 被测版本 | `46ec37e`（后端含迁移 0020；前端 dist 含导出附件流修复） |
| 隔离实例 | `127.0.0.1:8011` + 生产库 WAL 备份副本 `.tmp/e2e/e2e-p24.db`（已 upgrade head） |
| LLM | 本地 mock（9778，从提示词解析原文块回填逐字引文），避免计费 |
| 浏览器 | Chrome 158 headless，CDP 9222，1440×900，禁缓存；真实点击（非接口直调） |
| 测试数据 | doc 9（plans24-e2e-prd.md）+ doc 10（空文档）+ 需求/测试点/用例/执行/任务种子 |

## 场景结果

### 文档中心 / 工作台（第一段 full-run）
| 项 | 结果 |
|---|---|
| A1 文档中心按钮已改名「一致性分析」（无「歧义评审」残留） | ✅ |
| A3 零需求文档「一致性分析」置灰 | ✅ |
| A1 历史 ambiguity_review 任务显示「歧义评审（旧版）」 | ✅ |
| A4 中断文案「检测到任务可能已中断」+ 按类型恢复说明（断点恢复） | ✅ |
| A4 任务面板手动「刷新」按钮 | ✅ |

### 需求页（req-results.json，13/13）
| 项 | 结果 | 证据 |
|---|---|---|
| 全部视图可见已锁定需求行 | ✅ | — |
| §2 受保护需求显示「重新开放并拆分」按钮 | ✅ | s2-protected.png |
| §2 预览弹窗含 2 条候选 | ✅ | s2-reopen-preview.png |
| §2 二次确认弹窗（确认重新开放拆分？原需求将失效） | ✅ | — |
| §2 提交成功 Toast「已重新开放并拆分」 | ✅ | s2-reopen-done.png |
| §2 抽屉显示原需求「已失效（被拆分/合并/替换）」 | ✅ | s2-reopen-done.png |
| B1 拆分后出现「查看子需求」入口 | ✅ | — |
| B1 子需求抽屉含两条子需求与失效标记 | ✅ | b1-children.png |
| 无证据需求点击后明确报错 | ✅ | noev-toast.png |
| 网络：reopen=true 请求 / 0 JS 异常 / 0 console error / 0 HTTP≥400 | ✅ | req-network.json、req-console.log |

### 测试点/用例/执行页（tc-results.json，16/16）
| 项 | 结果 | 证据 |
|---|---|---|
| B2 失效测试点勾选框禁用（仅可勾选有效条目，已选 1 条） | ✅ | b2-testpoints.png |
| B2 批量通过提示实际数「通过 1 条，跳过失效 0 条」 | ✅ | b2-testpoints.png |
| A7 列表显示「已锁定」标记 | ✅ | — |
| A7 单条审核确认文案「通过将锁定该用例…」 | ✅ | — |
| B4 导出范围确认弹窗（审核状态：已通过 + 始终排除已失效） | ✅ | b4-export-scope.png |
| B4 导出附件流成功提示「导出 1 条，跳过失效 1 条」 | ✅ | b4-export-done.png |
| C1 列表显示「已取消」+「执行范围」标题；取消执行详情状态已取消 | ✅ | — |
| C1 失败详情展示错误码/退出码/脱敏摘要（subprocess_failed 退出码 4 + collect error ***） | ✅ | c1-execution-error.png |
| C1 僵尸兜底详情展示 stalled 与中断说明 | ✅ | c1-execution-stalled.png |
| 网络：bulk-review / export-excel / 0 JS 异常 / 0 console error / 0 HTTP≥400 | ✅ | tc-network.json、tc-console.log |

## 三一致核对（副本库直查）

- §2 重开拆分：受保护需求 3634 → `stale=1 + split_into`、审计 `action=resplit_reopen`、子需求待复核（由后端单测 + 本次真实点击双覆盖；本副本由 mock LLM 驱动）。
- C1：取消执行 `status=cancelled + error_code=cancelled`；僵尸兜底 `stalled + 中断摘要`；失败 `subprocess_failed + return_code=4 + 脱敏摘要`。
- 导出：`X-Export-Count=1`、`X-Export-Skipped=1`（失效用例始终排除且跳过数同口径）。

## 过程中发现并修复（均为测试数据/脚本问题，非产品缺陷）

1. 需求页默认「待复核」视图过滤了 approved/draft 种子行 → 深链带 `review_status=` 空参切全部视图（A7 用例页同因：改用 `test_point_id` 深链）。
2. 二次确认与导出确认按钮文案为「确认重新开放拆分」/「导出」（zhCn 语义化文案）→ 脚本定位修正。
3. 种子用例 168 缺 project_id 导致列表不显示 → 种子数据修正。
4. 抽屉按钮渲染竞态 → 点击前加稳定等待。
5. 前端导出请求此前指向 `/exports` 而非 `/testcases/export-excel`（联调发现的产品代码缺陷）→ 已修复并重建（未提交，本轮一并提交）。

## 未验证项

- A2 生成任务互斥/页面重进挂接：依赖真实慢任务（mock LLM 秒级完成，抓不住运行中状态）；代码路径已由 vue-tsc + 逻辑走查覆盖，建议真实生成时顺带观察。
- 取消的 killpg 真实进程终止：单元测试以 fake 进程组覆盖；真实 pytest 进程组终止需在生产实例人工触发一次长批次验证。
- A6 Prompt 保存提示：纯文案，代码复核确认，未做页面点击（优先级低）。

## 清理

Chrome 9222 / 后端 8011 / mock 9778 已停止；`.tmp/e2e/` 不入库；生产库/8000 零写入；E2E 产生的导出文件已删除。
