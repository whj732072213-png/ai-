import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { runScenario } from "../src/runner.mjs";
import { startMockServer, stopMockServer } from "./helpers.mjs";

let server;
let baseUrl;

before(async () => {
  ({ server, baseUrl } = await startMockServer());
});

after(async () => {
  await stopMockServer(server);
});

function run(steps, name = "case") {
  return runScenario({ name, steps }, { baseUrl, headless: true });
}

test("登录冒烟：填充 + 点击 + 文本断言", async () => {
  const result = await run([
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "label", name: "用户名" }, value: "tester" },
    { action: "fill", target: { type: "label", name: "密码" }, value: "secret" },
    { action: "click", target: { type: "role", role: "button", name: "登录" } },
    { action: "assert_text", target: { type: "text", name: "登录成功" }, expected: "登录成功" },
  ]);
  assert.equal(result.status, "PASSED");
  assert.equal(result.steps.length, 5);
  assert.ok(result.steps.every((step) => step.status === "PASSED"));
});

test("弹窗冒烟：点击后交互断言（dialog 可见）", async () => {
  const result = await run([
    { action: "navigate", url: "/dialog" },
    { action: "click", target: { type: "role", role: "button", name: "新增" } },
    { action: "assert_visible", target: { type: "role", role: "dialog" } },
  ]);
  assert.equal(result.status, "PASSED");
});

test("新增员工冒烟：业务断言 + 持久化断言（刷新后仍在）", async () => {
  const result = await run([
    { action: "navigate", url: "/form" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "E2E张三" },
    { action: "select_option", target: { type: "label", name: "部门" }, value: "研发部" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "assert_text", target: { type: "text", name: "保存成功" }, expected: "保存成功" },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "E2E张三 - 研发部" }, expected: "E2E张三 - 研发部" },
    { action: "reload" },
    { action: "assert_text", target: { type: "text", name: "E2E张三 - 研发部" }, expected: "E2E张三 - 研发部" },
  ]);
  assert.equal(result.status, "PASSED");
  assert.equal(result.steps.length, 9);
});

test("状态切换冒烟：前置状态快照 + 业务断言", async () => {
  const result = await run([
    { action: "navigate", url: "/status" },
    { action: "assert_text", target: { type: "css", name: "#state" }, expected: "启用" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_text", target: { type: "css", name: "#state" }, expected: "禁用" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("缺陷检出：点击无效（click-noop）→ 业务断言 FAILED，错误分类 E2E_006", async () => {
  const result = await run([
    { action: "navigate", url: "/status?fault=click-noop" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_text", target: { type: "css", name: "#state" }, expected: "禁用" },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_006");
  assert.equal(result.steps[2].status, "FAILED");
  assert.equal(result.steps[2].errorCode, "E2E_006");
});

test("缺陷检出：提示成功但未保存（toast-no-save）→ 业务断言 FAILED，UI 断言通过", async () => {
  const result = await run([
    { action: "navigate", url: "/form?fault=toast-no-save" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "E2E李四" },
    { action: "select_option", target: { type: "label", name: "部门" }, value: "销售部" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "assert_text", target: { type: "text", name: "保存成功" }, expected: "保存成功" },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "E2E李四 - 销售部" }, expected: "E2E李四 - 销售部" },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[4].status, "PASSED", "toast 断言必须通过（证明缺陷不在 UI 反馈）");
  assert.equal(result.steps[6].status, "FAILED", "业务断言必须失败（证明缺陷在保存）");
  assert.equal(result.error.code, "E2E_006");
});

test("定位歧义：交互多匹配报 E2E_002，断言多匹配任一处命中即通过", async () => {
  // 交互（点击）多匹配：不盲目点第一个，报歧义
  const ambiguity = await run([
    { action: "navigate", url: "/faults" },
    { action: "click", target: { type: "css", name: "a" } },
  ]);
  assert.equal(ambiguity.status, "FAILED");
  assert.equal(ambiguity.error.code, "E2E_002");

  // 断言（验证文本）多匹配：点击后按钮与状态文本都包含「禁用」，任一处命中即通过
  const anyMatch = await run([
    { action: "navigate", url: "/status" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_text", target: { type: "text", name: "禁用" }, expected: "禁用" },
  ]);
  assert.equal(anyMatch.status, "PASSED");
  assert.equal(anyMatch.steps[2].status, "PASSED");
});

test("元素不存在 → E2E_001，返回明确错误", async () => {
  const result = await run([
    { action: "navigate", url: "/login" },
    { action: "click", target: { type: "role", role: "button", name: "不存在的按钮" } },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_001");
});

test("SPA 时序：操作步骤自动等待元素挂载（navigate 完成 ≠ 组件渲染完成）", async () => {
  const result = await run([
    { action: "navigate", url: "/delayed" },
    // 按钮在 600ms 后才渲染：click 的定位等待应自动等到它出现
    { action: "click", target: { type: "role", role: "button", name: "延迟按钮" } },
  ]);
  assert.equal(result.status, "PASSED");
});

test("wait_for：显式同步点（等待元素可见后再断言）", async () => {
  const result = await run([
    { action: "navigate", url: "/delayed" },
    { action: "wait_for", target: { type: "text", name: "页面已加载" }, state: "visible" },
    { action: "wait_for", target: { type: "role", role: "button", name: "延迟按钮" }, state: "attached" },
    { action: "assert_count", target: { type: "role", role: "button", name: "延迟按钮" }, expected: 1 },
  ]);
  assert.equal(result.status, "PASSED");
});

test("清理步骤：场景结束后执行，结果单独记录", async () => {
  const result = await runScenario(
    {
      name: "清理执行",
      steps: [
        { action: "navigate", url: "/form" },
        { action: "fill", target: { type: "label", name: "员工姓名" }, value: "E2E清理" },
        { action: "click", target: { type: "role", role: "button", name: "保存" } },
      ],
      cleanup_steps: [
        { action: "navigate", url: "/list" },
        { action: "assert_text", target: { type: "text", name: "E2E清理 - 研发部" }, expected: "E2E清理 - 研发部" },
      ],
    },
    { baseUrl, headless: true },
  );
  assert.equal(result.status, "PASSED");
  assert.equal(result.cleanup.executed, true);
  assert.equal(result.cleanup.status, "PASSED");
  assert.equal(result.cleanup.steps.length, 2);
});

test("清理失败不覆盖原始场景结果（单独记录）", async () => {
  const result = await runScenario(
    {
      name: "清理失败隔离",
      steps: [{ action: "navigate", url: "/login" }],
      cleanup_steps: [
        { action: "click", target: { type: "role", role: "button", name: "不存在的清理按钮" } },
      ],
    },
    { baseUrl, headless: true },
  );
  assert.equal(result.status, "PASSED", "清理失败不得改变场景原始结果");
  assert.equal(result.cleanup.status, "FAILED");
  assert.equal(result.cleanup.steps[0].errorCode, "E2E_001");
});

test("取消前未执行任何步骤：cleanup 明确 NOT_EXECUTED", async () => {
  const token = { cancelled: true, timeout: false, onCancel: null };
  const result = await runScenario(
    {
      name: "取消未执行",
      steps: [{ action: "navigate", url: "/login" }],
      cleanup_steps: [{ action: "navigate", url: "/list" }],
    },
    { baseUrl, headless: true, cancelToken: token },
  );
  assert.equal(result.status, "CANCELLED");
  assert.equal(result.cleanup.executed, false);
  assert.equal(result.cleanup.status, "NOT_EXECUTED");
  assert.equal(result.cleanup.reason, "cancelled_before_any_step");
});

test("取消后页面已关闭：context 仍存活时新开页面执行受控清理", async () => {
  const token = { cancelled: false, timeout: false, onCancel: null };
  let progressed = false;
  const result = await runScenario(
    {
      name: "取消清理",
      steps: [
        { action: "navigate", url: "/login" },
        { action: "click", target: { type: "role", role: "button", name: "登录" } },
      ],
      cleanup_steps: [
        { action: "navigate", url: "/list" },
        { action: "assert_text", target: { type: "text", name: "员工列表" }, expected: "员工列表" },
      ],
    },
    {
      baseUrl,
      headless: true,
      cancelToken: token,
      onProgress: (type, payload) => {
        if (!progressed && type === "step_done" && payload.index === 0) {
          progressed = true;
          token.cancelled = true;
          token.onCancel?.(); // 模拟取消时关闭当前页（context/browser 仍存活）
        }
      },
    },
  );
  assert.equal(result.status, "CANCELLED");
  assert.equal(result.cleanup.executed, true);
  assert.equal(result.cleanup.status, "PASSED");
  assert.equal(result.cleanup.steps.length, 2);
});

test("取消后 cleanup 失败：原始 CANCELLED 不被覆盖", async () => {
  const token = { cancelled: false, timeout: false, onCancel: null };
  let progressed = false;
  const result = await runScenario(
    {
      name: "取消清理失败",
      steps: [
        { action: "navigate", url: "/login" },
        { action: "click", target: { type: "role", role: "button", name: "登录" } },
      ],
      cleanup_steps: [{ action: "click", target: { type: "role", role: "button", name: "不存在清理按钮" } }],
    },
    {
      baseUrl,
      headless: true,
      cancelToken: token,
      onProgress: (type, payload) => {
        if (!progressed && type === "step_done" && payload.index === 0) {
          progressed = true;
          token.cancelled = true;
        }
      },
    },
  );
  assert.equal(result.status, "CANCELLED");
  assert.equal(result.cleanup.executed, true);
  assert.equal(result.cleanup.status, "FAILED");
});

test("稳定性：状态切换场景连续 5 次执行全部通过", async () => {
  for (let i = 0; i < 5; i += 1) {
    const result = await run([
      { action: "navigate", url: "/status" },
      { action: "click", target: { type: "role", role: "button", name: "禁用" } },
      { action: "assert_text", target: { type: "css", name: "#state" }, expected: "禁用" },
    ]);
    assert.equal(result.status, "PASSED", `第 ${i + 1} 次执行失败`);
  }
});

test("T1.1 参数化闭环：创建/查询引用同一 ${uuid}（稳定函数同 Run 缓存）", async () => {
  const result = await run([
    { action: "navigate", url: "/form" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "员工_${uuid}" },
    { action: "select_option", target: { type: "label", name: "部门" }, value: "研发部" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "assert_text", target: { type: "text", name: "保存成功" }, expected: "保存成功" },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "员工_${uuid}" }, expected: "员工_${uuid}" },
  ]);
  assert.equal(result.status, "PASSED");
  // 断言步骤也解析同一个 ${uuid}，与 fill 同值（否则列表断言不可能命中）
  assert.equal(result.steps[1].action, "fill");
  assert.ok(result.steps.every((step) => step.status === "PASSED"));
});

test("T1.1 seq：同一步骤内多次出现逐次自增（批量编号）", async () => {
  const result = await run([
    { action: "navigate", url: "/form" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "第${seq}项-${seq}" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "第1项-2" }, expected: "第1项-2" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.1 rand/date：动态日期与随机编号可用（格式断言）", async () => {
  const result = await run([
    { action: "navigate", url: "/form" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "日期${date:today}_单${rand:6}" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "日期${date:today}_单${rand:6}" }, expected: "日期${date:today}_单${rand:6}" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.1 非法模板在任务开始前被拒绝（E2E_016）", async () => {
  // validateScenario 在 runScenario 入口同步抛错（fail-fast，CLI 层收敛为 exit 3）
  await assert.rejects(
    () =>
      run([
        { action: "navigate", url: "/form" },
        { action: "fill", target: { type: "label", name: "员工姓名" }, value: "${bad_fn:1}" },
      ]),
    (error) => error.code === "E2E_016",
  );
});

// ---------------------------------------------------------------- T1.2 Scope/Match

test("T1.2 同名按钮：默认 unique 匹配多个 → E2E_002 保留", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "新增" } },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[1].errorCode, "E2E_002");
});

test("T1.2 同名按钮：match=first 显式取第一个（页头工具栏）", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "新增" }, match: "first" },
    { action: "assert_text", target: { type: "text", name: "toolbar-add 被点击" }, expected: "toolbar-add 被点击" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.2 同名按钮：scope=card 区分卡片内「新增」", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "新增" },
      scope: { type: "card", locator: { type: "css", name: '[aria-label="功能卡片"]' } },
    },
    { action: "assert_text", target: { type: "text", name: "card-add 被点击" }, expected: "card-add 被点击" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.2 行内操作：scope=row 定位指定行的「删除」", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "删除" },
      scope: { type: "row", locator: { type: "text", name: "数据行 2" } },
    },
    { action: "assert_text", target: { type: "text", name: "删除行 2" }, expected: "删除行 2" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.2 行内操作：match=nth 取第 3 个「删除」（index=2，从 0 起）", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 2 },
    { action: "assert_text", target: { type: "text", name: "删除行 3" }, expected: "删除行 3" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.2 nth 越界 → E2E_021（明确错误，不静默点第一个）", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 9 },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[1].errorCode, "E2E_021");
});

test("T1.2 双弹窗：scope=modal 区分弹窗内/外「确认」", async () => {
  const result = await run([
    { action: "navigate", url: "/dialogs" },
    { action: "click", target: { type: "role", role: "button", name: "选择政策包" } },
    {
      action: "click",
      target: { type: "role", role: "button", name: "确认" },
      scope: { type: "modal", locator: { type: "text", name: "选择政策包" } },
    },
    { action: "assert_text", target: { type: "text", name: "确认信息" }, expected: "确认信息" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "确认" },
      scope: { type: "modal", locator: { type: "text", name: "确认信息" } },
    },
    { action: "assert_text", target: { type: "text", name: "流程完成" }, expected: "流程完成" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.2 卡片嵌套：scope=card 只操作指定卡片内的输入框/按钮", async () => {
  const result = await run([
    { action: "navigate", url: "/cards" },
    {
      action: "fill",
      target: { type: "placeholder", name: "卡片内输入" },
      value: "卡片2数据",
      scope: { type: "card", locator: { type: "css", name: '[aria-label="卡片 2"]' } },
    },
    {
      action: "click",
      target: { type: "role", role: "button", name: "提交" },
      scope: { type: "card", locator: { type: "css", name: '[aria-label="卡片 2"]' } },
    },
    { action: "assert_text", target: { type: "text", name: "已提交：卡片2数据" }, expected: "已提交：卡片2数据" },
  ]);
  assert.equal(result.status, "PASSED");
});

// ---------------------------------------------------------------- T1.3 表格/弹窗动作

test("T1.3 check_table_row：按行内容勾选指定行（默认行内 checkbox）", async () => {
  const result = await run([
    { action: "navigate", url: "/table" },
    { action: "check_table_row", row: { type: "text", name: "张三" } },
    { action: "assert_text", target: { type: "text", name: "已勾选：张三" }, expected: "已勾选：张三" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.3 click_table_row：点击指定行的行内「删除」按钮（固定列镜像 DOM 重复下 first() 容错）", async () => {
  const result = await run([
    { action: "navigate", url: "/table" },
    { action: "click_table_row", target: { type: "role", role: "button", name: "删除" }, row: { type: "text", name: "李四" } },
    { action: "assert_text", target: { type: "text", name: "删除行 李四" }, expected: "删除行 李四" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.3 check_all_visible：批量勾选可见行（css 指定行勾选框）", async () => {
  const result = await run([
    { action: "navigate", url: "/table" },
    { action: "check_all_visible", target: { type: "css", name: ".row-check" } },
    { action: "assert_text", target: { type: "css", name: "#checked-info" }, expected: "已勾选：张三、李四、王五、赵六、钱七" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.3 check/uncheck：基础勾选/取消勾选（全选框）", async () => {
  const result = await run([
    { action: "navigate", url: "/table" },
    { action: "check", target: { type: "role", role: "checkbox", name: "全选" } },
    { action: "assert_text", target: { type: "text", name: "已勾选：张三" }, expected: "已勾选：张三" },
    { action: "uncheck", target: { type: "role", role: "checkbox", name: "全选" } },
    { action: "assert_text", target: { type: "text", name: "未勾选任何行" }, expected: "未勾选任何行" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.3 select_modal_row：弹窗中选择指定行（modal 标志区分弹窗）", async () => {
  const result = await run([
    { action: "navigate", url: "/dialogs" },
    { action: "click", target: { type: "role", role: "button", name: "选择政策包" } },
    { action: "select_modal_row", target: { type: "text", name: "政策包 B" }, modal: { type: "text", name: "选择政策包" } },
    { action: "assert_text", target: { type: "text", name: "已选择 政策包 B" }, expected: "已选择 政策包 B" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("T1.3 行容器未找到 → E2E_001（明确错误）", async () => {
  const result = await run([
    { action: "navigate", url: "/table" },
    { action: "check_table_row", row: { type: "text", name: "不存在的人" } },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[1].errorCode, "E2E_001");
});

// ---------------------------------------------------------------- T2.1 条件执行

test("T2.1 条件不成立：可选弹窗未出现 → skipped 独立状态（场景仍 PASSED）", async () => {
  const result = await run([
    { action: "navigate", url: "/conditional-dialog" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "确认" },
      when: { condition: "visible", target: { type: "role", role: "dialog", name: "可选确认" } },
    },
    { action: "assert_visible", target: { type: "role", role: "button", name: "保存" } },
  ]);
  assert.equal(result.status, "PASSED");
  assert.equal(result.steps[1].status, "SKIPPED");
  assert.match(result.steps[1].skipReason, /visible=false/);
});

test("T2.1 条件成立：可选弹窗出现 → 执行点击并断言", async () => {
  const result = await run([
    { action: "navigate", url: "/conditional-dialog?show=1" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "确认" },
      when: { condition: "visible", target: { type: "role", role: "dialog", name: "可选确认" } },
    },
    { action: "assert_text", target: { type: "text", name: "可选弹窗已确认" }, expected: "可选弹窗已确认" },
  ]);
  assert.equal(result.status, "PASSED");
  assert.equal(result.steps[1].status, "PASSED");
});

test("T2.1 not_visible：弹窗未出现时执行（出现时跳过）", async () => {
  const absent = await run([
    { action: "navigate", url: "/conditional-dialog" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "保存" },
      when: { condition: "not_visible", target: { type: "role", role: "dialog", name: "可选确认" } },
    },
    { action: "assert_text", target: { type: "text", name: "已保存" }, expected: "已保存" },
  ]);
  assert.equal(absent.status, "PASSED");

  const present = await run([
    { action: "navigate", url: "/conditional-dialog?show=1" },
    {
      action: "click",
      target: { type: "role", role: "button", name: "保存" },
      when: { condition: "not_visible", target: { type: "role", role: "dialog", name: "可选确认" } },
    },
  ]);
  assert.equal(present.steps[1].status, "SKIPPED");
});

test("T2.1 count 条件：count_eq 命中执行 / 不命中 skipped", async () => {
  const hit = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "删除" }, when: { condition: "count_eq", count: 3 }, match: "nth", index: 0 },
    { action: "assert_text", target: { type: "text", name: "删除行 1" }, expected: "删除行 1" },
  ]);
  assert.equal(hit.status, "PASSED");

  const miss = await run([
    { action: "navigate", url: "/buttons" },
    { action: "click", target: { type: "role", role: "button", name: "删除" }, when: { condition: "count_gt", count: 99 } },
  ]);
  assert.equal(miss.steps[1].status, "SKIPPED");
  assert.match(miss.steps[1].skipReason, /count=3/);
});

// ---------------------------------------------------------------- T2.2 固定次数循环
// 注意：默认执行模式为 smoke（T2.3），smoke 会跳过 repeat——循环语义测试必须显式 regression。

test("T2.2 repeat：固定次数循环每轮独立结果（round 落库结构）", async () => {
  const result = await runScenario(
    {
      name: "repeat-rounds",
      steps: [
        { action: "navigate", url: "/buttons" },
        {
          action: "repeat",
          times: 3,
          steps: [{ action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 0 }],
        },
        { action: "assert_text", target: { type: "text", name: "删除行 1" }, expected: "删除行 1" },
      ],
    },
    { baseUrl, headless: true, executionMode: "regression" },
  );
  assert.equal(result.status, "PASSED");
  // 3 轮 × (1 子步骤 + 1 轮摘要) + 1 循环总摘要
  const subSteps = result.steps.filter((s) => s.subIndex === 0 && s.round >= 1);
  const roundSummaries = result.steps.filter((s) => s.action === "repeat:round");
  const repeatSummary = result.steps.filter((s) => s.action === "repeat");
  assert.equal(subSteps.length, 3);
  assert.equal(roundSummaries.length, 3);
  assert.ok(subSteps.every((s) => s.status === "PASSED" && s.round >= 1 && s.round <= 3));
  assert.equal(repeatSummary.length, 1);
  assert.equal(repeatSummary[0].actual.rounds, 3);
});

test("T2.2 repeat：子步骤失败中断循环，repeat 记为 FAILED，后续步骤 NOT_EXECUTED", async () => {
  const result = await runScenario(
    {
      name: "repeat-fail",
      steps: [
        { action: "navigate", url: "/buttons" },
        {
          action: "repeat",
          times: 3,
          steps: [
            { action: "click", target: { type: "text", name: "不存在的按钮" } },
          ],
        },
        { action: "assert_visible", target: { type: "role", role: "button", name: "新增" } },
      ],
    },
    { baseUrl, headless: true, executionMode: "regression" },
  );
  assert.equal(result.status, "FAILED");
  const failedSub = result.steps.find((s) => s.round === 1 && s.subIndex === 0);
  assert.equal(failedSub.status, "FAILED");
  const repeatRow = result.steps.find((s) => s.action === "repeat" && s.round === undefined);
  assert.equal(repeatRow.status, "FAILED");
  const last = result.steps[result.steps.length - 1];
  assert.equal(last.status, "NOT_EXECUTED");
});

test("T2.2 repeat：循环内 when 条件不成立 → 子步骤 skipped（不影响循环）", async () => {
  const result = await runScenario(
    {
      name: "repeat-when-skip",
      steps: [
        { action: "navigate", url: "/conditional-dialog" },
        {
          action: "repeat",
          times: 2,
          steps: [
            {
              action: "click",
              target: { type: "role", role: "button", name: "确认" },
              when: { condition: "visible", target: { type: "role", role: "dialog", name: "可选确认" } },
            },
          ],
        },
      ],
    },
    { baseUrl, headless: true, executionMode: "regression" },
  );
  assert.equal(result.status, "PASSED");
  const skipped = result.steps.filter((s) => s.status === "SKIPPED" && s.round >= 1);
  assert.equal(skipped.length, 2);
});

// ---------------------------------------------------------------- T2.3 Smoke/Regression 双模式

test("T2.3 smoke 模式：repeat 步骤跳过（快速路径）", async () => {
  const result = await runScenario(
    {
      name: "smoke-skip-repeat",
      steps: [
        { action: "navigate", url: "/buttons" },
        {
          action: "repeat",
          times: 3,
          steps: [{ action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 0 }],
        },
        { action: "assert_visible", target: { type: "role", role: "button", name: "新增" } },
      ],
    },
    { baseUrl, headless: true, executionMode: "smoke" },
  );
  assert.equal(result.status, "PASSED");
  const repeatRow = result.steps.find((s) => s.action === "repeat");
  assert.equal(repeatRow.status, "SKIPPED");
  assert.match(repeatRow.skipReason, /smoke 模式不执行循环/);
});

test("T2.3 regression 模式：repeat 完整执行", async () => {
  const result = await runScenario(
    {
      name: "regression-run-repeat",
      steps: [
        { action: "navigate", url: "/buttons" },
        {
          action: "repeat",
          times: 2,
          steps: [{ action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 0 }],
        },
      ],
    },
    { baseUrl, headless: true, executionMode: "regression" },
  );
  assert.equal(result.status, "PASSED");
  const subSteps = result.steps.filter((s) => s.subIndex === 0 && s.round >= 1);
  assert.equal(subSteps.length, 2);
  const repeatRow = result.steps.find((s) => s.action === "repeat" && s.round === 0);
  assert.equal(repeatRow.status, "PASSED");
});

test("T2.3 默认模式（未下发 executionMode）= smoke（存量兼容）", async () => {
  const result = await runScenario(
    {
      name: "default-mode",
      steps: [
        { action: "navigate", url: "/buttons" },
        { action: "repeat", times: 1, steps: [{ action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 0 }] },
      ],
    },
    { baseUrl, headless: true },
  );
  assert.equal(result.status, "PASSED");
  assert.equal(result.steps.find((s) => s.action === "repeat").status, "SKIPPED");
});

test("T4a assert_hidden：隐藏元素通过 / 可见元素失败（E2E_006）", async () => {
  const hiddenPass = await run([
    { action: "navigate", url: "/dialog" },
    { action: "assert_hidden", target: { type: "role", role: "dialog", name: "新增记录" } },
  ]);
  assert.equal(hiddenPass.status, "PASSED");

  const visibleFail = await run([
    { action: "navigate", url: "/login" },
    { action: "assert_hidden", target: { type: "role", role: "button", name: "登录" } },
  ]);
  assert.equal(visibleFail.status, "FAILED");
  assert.equal(visibleFail.steps[1].errorCode, "E2E_006");
});

test("T4b hover：悬停元素不报错", async () => {
  const result = await run([
    { action: "navigate", url: "/buttons" },
    { action: "hover", target: { type: "test_id", value: "toolbar-add" } },
    { action: "assert_visible", target: { type: "test_id", value: "toolbar-add" } },
  ]);
  assert.equal(result.status, "PASSED");
});

test("外部验证引擎兜底：自定义下拉组件 select_option（非原生 select）", async () => {
  const result = await run([
    { action: "navigate", url: "/fallbacks" },
    { action: "select_option", target: { type: "css", name: "#custom" }, value: "Beta" },
    { action: "assert_text", target: { type: "text", name: "picked Beta" }, expected: "picked Beta" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("未定义变量：E2E_019 报错带「可用变量」提示（方便用户排查变量名）", async () => {
  const result = await run([
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "css", name: "#username" }, value: "${not_defined_var}" },
  ]);
  assert.equal(result.status, "FAILED");
  const failed = result.steps.find((step) => step.errorCode);
  assert.equal(failed.errorCode, "E2E_019");
  assert.match(failed.errorMessage, /可用变量/);
});

test("断言输入值 assert_value：普通输入框精确匹配 + 包含匹配 + 失败归类 E2E_006", async () => {
  const passed = await run([
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "css", name: "#username" }, value: "tester" },
    { action: "assert_value", target: { type: "css", name: "#username" }, expected: "tester" },
  ]);
  assert.equal(passed.status, "PASSED");

  const contains = await run([
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "css", name: "#username" }, value: "tester-01" },
    { action: "assert_value", target: { type: "css", name: "#username" }, expected: "tester", exact: false },
  ]);
  assert.equal(contains.status, "PASSED");

  const failed = await run([
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "css", name: "#username" }, value: "tester" },
    { action: "assert_value", target: { type: "css", name: "#username" }, expected: "other" },
  ]);
  assert.equal(failed.status, "FAILED");
  assert.equal(failed.steps[2].errorCode, "E2E_006");
});

test("XPath 定位：按 xpath 表达式找到元素并点击（兼容裸表达式与 xpath= 前缀）", async () => {
  const result = await run([
    { action: "navigate", url: "/fallbacks" },
    { action: "click", target: { type: "xpath", name: "//*[@id='covered-btn']" } },
    { action: "assert_text", target: { type: "text", name: "covered clicked" }, expected: "covered clicked" },
  ]);
  assert.equal(result.status, "PASSED");

  const prefixed = await run([
    { action: "navigate", url: "/fallbacks" },
    { action: "click", target: { type: "xpath", name: "xpath=//button[@id='covered-btn']" } },
    { action: "assert_text", target: { type: "text", name: "covered clicked" }, expected: "covered clicked" },
  ]);
  assert.equal(prefixed.status, "PASSED");
});

test("外部验证引擎兜底：被遮罩拦截的按钮点击 → 键盘兜底（焦点+Enter）", async () => {
  const result = await run([
    { action: "navigate", url: "/fallbacks" },
    { action: "click", target: { type: "css", name: "#covered-btn" } },
    { action: "assert_text", target: { type: "text", name: "covered clicked" }, expected: "covered clicked" },
  ]);
  assert.equal(result.status, "PASSED");
});

test("外部验证引擎兜底：只读输入框 fill 键盘兜底（日期控件）", async () => {
  const result = await run([
    { action: "navigate", url: "/fallbacks" },
    { action: "fill", target: { type: "css", name: "#ro-date" }, value: "2026-12-01" },
    { action: "assert_text", target: { type: "text", name: "date set 2026-12-01" }, expected: "date set 2026-12-01" },
  ]);
  assert.equal(result.status, "PASSED");
});
