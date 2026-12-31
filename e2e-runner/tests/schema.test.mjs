import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { validateScenario, E2EError } from "../src/schema.mjs";

test("合法场景通过校验并原样返回", () => {
  const scenario = {
    name: "登录冒烟",
    steps: [
      { action: "navigate", url: "/login" },
      { action: "click", target: { type: "role", role: "button", name: "登录" } },
    ],
  };
  assert.equal(validateScenario(scenario), scenario);
});

test("未知 action 被白名单拒绝（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "eval" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("空步骤列表被拒绝（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("assert_value：带 expected 合法，缺 expected 被拒绝（E2E_016）", () => {
  assert.equal(
    validateScenario({ steps: [{ action: "assert_value", target: { type: "css", name: "#email" }, expected: "a@b.c" }] }).steps.length,
    1,
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "assert_value", target: { type: "css", name: "#email" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("xpath 定位器：带表达式合法（含 xpath= 前缀）", () => {
  assert.equal(
    validateScenario({ steps: [{ action: "click", target: { type: "xpath", name: "//button[@id='save']" } }] }).steps.length,
    1,
  );
  assert.equal(
    validateScenario({ steps: [{ action: "click", target: { type: "xpath", name: "xpath=//div[@class='row']" } }] }).steps.length,
    1,
  );
});

test("xpath 定位器缺少表达式被拒绝（E2E_001）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "xpath", name: "" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

test("role 定位器缺少 role 被拒绝（E2E_001）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "role", name: "登录" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

test("fill 缺 value 被拒绝（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "fill", target: { type: "label", name: "用户名" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("assert_count 的 expected 必须是非负整数（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "assert_count", target: { type: "text", name: "x" }, expected: -1 }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("navigate 缺 url 被拒绝（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "navigate" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("定位器 exact 非布尔被拒绝（E2E_001）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "保存", exact: "yes" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

// ---------------------------------------------------------------- T1.2 Scope/Match

test("T1.2：scope 结构合法（modal/row/card/container）", () => {
  for (const type of ["modal", "row", "card", "container"]) {
    validateScenario({
      steps: [
        { action: "click", target: { type: "text", name: "确认" }, scope: { type, locator: { type: "text", name: "标志" } } },
      ],
    });
  }
});

test("T1.2：match 合法值（unique/first/last/nth+index）", () => {
  validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "first" }] });
  validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "last" }] });
  validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "nth", index: 0 }] });
  validateScenario({ steps: [{ action: "fill", target: { type: "label", name: "x" }, value: "v", match: "unique" }] });
});

test("T1.2：match 非法值/缺 index/负 index 被拒绝", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "all" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "nth" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "nth", index: -1 }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, match: "nth", index: 1.5 }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("T1.2：scope/match 只允许操作类动作", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "assert_visible", target: { type: "text", name: "x" }, match: "first" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "wait_for", target: { type: "text", name: "x" }, scope: { type: "row", locator: { type: "text", name: "y" } } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("T1.2：scope 结构非法被拒绝", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, scope: { type: "bogus", locator: { type: "text", name: "y" } } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, scope: { type: "row" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

// ---------------------------------------------------------------- T1.3 表格/弹窗动作

test("T1.3：新动作白名单合法结构通过", () => {
  validateScenario({ steps: [{ action: "check", target: { type: "role", role: "checkbox", name: "全选" } }] });
  validateScenario({ steps: [{ action: "uncheck", target: { type: "role", role: "checkbox", name: "全选" } }] });
  validateScenario({ steps: [{ action: "check_table_row", row: { type: "text", name: "张三" } }] });
  validateScenario({
    steps: [{ action: "check_table_row", row: { type: "text", name: "张三" }, target: { type: "css", name: ".row-check" } }],
  });
  validateScenario({
    steps: [{ action: "click_table_row", row: { type: "text", name: "张三" }, target: { type: "role", role: "button", name: "删除" } }],
  });
  validateScenario({ steps: [{ action: "select_modal_row", target: { type: "text", name: "政策包 B" } }] });
  validateScenario({
    steps: [{ action: "select_modal_row", target: { type: "text", name: "政策包 B" }, modal: { type: "text", name: "选择政策包" } }],
  });
  validateScenario({ steps: [{ action: "check_all_visible" }] });
  validateScenario({
    steps: [{ action: "check_all_visible", target: { type: "css", name: ".row-check" }, scope: { type: "container", locator: { type: "css", name: "table" } } }],
  });
});

test("T1.3：新动作非法结构被拒绝", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "check_table_row", target: { type: "text", name: "x" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click_table_row", row: { type: "text", name: "x" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "select_modal_row", modal: { type: "text", name: "x" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "check_all_visible", match: "first" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "check_table_row", row: { type: "text", name: "x" }, match: "nth", index: 0 }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

// ---------------------------------------------------------------- T2.1 条件执行

test("T2.1：when 五种条件合法结构通过", () => {
  for (const condition of ["visible", "not_visible", "exists", "count_gt", "count_eq"]) {
    const step = { action: "click", target: { type: "text", name: "确认" }, when: { condition } };
    if (condition === "count_gt" || condition === "count_eq") step.when.count = 1;
    validateScenario({ steps: [step] });
  }
  validateScenario({
    steps: [
      {
        action: "click",
        target: { type: "text", name: "确认" },
        when: { condition: "visible", target: { type: "role", role: "dialog", name: "可选确认" } },
      },
    ],
  });
});

test("T2.1：when 非法结构被拒绝", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, when: { condition: "bogus" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, when: { condition: "count_gt" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "x" }, when: { condition: "count_eq", count: -1 } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "assert_visible", target: { type: "text", name: "x" }, when: { condition: "visible" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

// ---------------------------------------------------------------- T2.2 固定次数循环

test("T2.2：repeat 合法结构通过（含子步骤 scope/match/when）", () => {
  validateScenario({
    steps: [
      {
        action: "repeat",
        times: 3,
        steps: [
          { action: "click", target: { type: "role", role: "button", name: "删除" }, match: "nth", index: 0 },
          {
            action: "click",
            target: { type: "role", role: "button", name: "确认" },
            when: { condition: "visible", target: { type: "role", role: "dialog", name: "可选确认" } },
          },
        ],
      },
    ],
  });
});

test("T2.2：repeat 非法结构被拒绝（times 越界/空子步骤/嵌套/多余字段）", () => {
  const click = () => [{ action: "click", target: { type: "text", name: "x" } }];
  assert.throws(
    () => validateScenario({ steps: [{ action: "repeat", times: 0, steps: click() }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "repeat", times: 21, steps: click() }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "repeat", times: 3, steps: [] }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "repeat", times: 2, steps: [{ action: "repeat", times: 1, steps: click() }] }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "repeat", times: 2, steps: click(), target: { type: "text", name: "x" } }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("T4a/T4b：assert_hidden 与 hover 合法结构通过", () => {
  const scenario = {
    steps: [
      { action: "navigate", url: "/x" },
      { action: "assert_hidden", target: { type: "text", name: "加载中" } },
      { action: "hover", target: { type: "role", role: "menuitem", name: "更多" } },
    ],
  };
  assert.equal(validateScenario(scenario), scenario);
});

test("T4a：assert_hidden 不接受 expected（E2E_016）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "assert_hidden", target: { type: "text", name: "x" }, expected: "y" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("T4b：hover 缺定位器被拒绝（E2E_001）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "hover" }] }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

// ---------------------------------------------------------------- 阶段一 T2：DSL 三层契约

test("T2：assert_value 支持 extract.from=value（与后端/前端三层一致）", () => {
  const scenario = {
    steps: [
      {
        action: "assert_value",
        target: { type: "css", name: ".status-input" },
        expected: "已生效",
        exact: true,
        extract: { from: "value", as: "savedValue" },
      },
    ],
  };
  assert.equal(validateScenario(scenario), scenario);
});

test("T2：assert_value 的 extract.from 非 value 被拒绝（E2E_016）", () => {
  assert.throws(
    () =>
      validateScenario({
        steps: [
          {
            action: "assert_value",
            target: { type: "css", name: ".status-input" },
            expected: "x",
            extract: { from: "text", as: "savedValue" },
          },
        ],
      }),
    (error) => error instanceof E2EError && error.code === "E2E_016",
  );
});

test("T2：普通 action 未知字段被拒绝（E2E_016，信息含步骤序号与字段名）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "click", target: { type: "text", name: "确认" }, foo: "bar" }] }),
    (error) =>
      error instanceof E2EError &&
      error.code === "E2E_016" &&
      /场景第 1 步/.test(error.message) &&
      /foo/.test(error.message),
  );
});

test("T2：未知字段拒绝覆盖主要动作（fill/wait_for/assert_text/repeat 专属报错保留）", () => {
  assert.throws(
    () => validateScenario({ steps: [{ action: "fill", target: { type: "label", name: "x" }, value: "v", bogus: 1 }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016" && /bogus/.test(error.message),
  );
  assert.throws(
    () => validateScenario({ steps: [{ action: "wait_for", target: { type: "text", name: "x" }, extra: true }] }),
    (error) => error instanceof E2EError && error.code === "E2E_016" && /extra/.test(error.message),
  );
  // repeat 的未知字段保持原有专属报错
  assert.throws(
    () =>
      validateScenario({
        steps: [
          {
            action: "repeat",
            times: 2,
            steps: [{ action: "click", target: { type: "text", name: "x" } }],
            foo: 1,
          },
        ],
      }),
    (error) => error instanceof E2EError && error.code === "E2E_016" && /repeat 步骤不允许字段: foo/.test(error.message),
  );
});

test("T2：跨层 fixture 与后端同源判定（合法接受 / 未知字段拒绝）", () => {
  const fixture = JSON.parse(readFileSync(new URL("./fixtures/stage1-contract.json", import.meta.url), "utf8"));
  assert.equal(validateScenario(fixture.valid_scenario), fixture.valid_scenario);
  assert.throws(
    () => validateScenario(fixture.invalid_unknown_field),
    (error) =>
      error instanceof E2EError &&
      error.code === "E2E_016" &&
      /场景第 1 步/.test(error.message) &&
      /foo/.test(error.message),
  );
});

test("网址提取可用，错误来源、错误名称和非断言提取与服务端同时拒绝", () => {
  const valid = { action:"assert_url",expected:"/ready",extract:{from:"url",as:"page_url"} };
  validateScenario({steps:[valid]});
  for (const invalid of [
    {...valid,extract:{from:"value",as:"url"}}, {...valid,extract:{from:"url",as:"9bad"}}, {...valid,extract:null},
    {action:"navigate",url:"/ready",extract:valid.extract}, {action:"reload",extract:valid.extract},
    {action:"check_all_visible",extract:valid.extract},
    {action:"check_table_row",row:{type:"text",name:"订单"},extract:valid.extract},
  ]) {
    for (const row of [invalid,{action:"repeat",times:2,steps:[valid,invalid]}]) {
      assert.throws(() => validateScenario({steps:[row]}),
        e => e instanceof E2EError && e.code === "E2E_016" && e.message.includes("extract"));
    }
  }
});

test("次数、匹配位置和数量拒绝布尔值与超出精度的数，主体、子步、清理一致",()=>{
  const click={action:"click",target:{type:"text",name:"查看"}};
  for(const value of [false,true,null,"1",-1,0.5,0,1,20,21,2**53]){
    const valid=Number.isSafeInteger(value)&&value>=0;
    for(const [step, ok] of [
      [{action:"repeat",times:value,steps:[click]},valid && value>0 && value<=20],
      [{...click,match:"nth",index:value},valid],
      [{...click,when:{condition:"count_eq",count:value}},valid],
      [{...click,when:{condition:"count_gt",count:value}},valid],
      [{...click,action:"assert_count",expected:value},valid],
    ]){
      const cases=[{steps:[step]}];
      const cleanup={steps:[click],cleanup_steps:[step]};
      if(step.action==="repeat") {
        assert.throws(()=>validateScenario(cleanup), e=>e.code==="E2E_016" &&
          (ok ? /清理第 1 步.*循环/ : /times/).test(e.message));
      } else {
        cases.push(cleanup, {steps:[{action:"repeat",times:1,steps:[click,step]}]});
      }
      for(const scenario of cases){
        if(ok) assert.equal(validateScenario(scenario),scenario);
        else assert.throws(()=>validateScenario(scenario),e=>e instanceof E2EError && e.code==="E2E_016");
      }
    }
  }
});
