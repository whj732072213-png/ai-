import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { runScenario } from "../src/runner.mjs";

let baseUrl, server, rows, writes;
before(async () => {
  server = createServer((req, res) => {
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    if (req.url === "/create") { rows++; writes++; }
    if (req.url === "/remove") rows = 0;
    res.end(`<div class="note" hidden>隐藏</div><div class="note">可见</div>
      <a href="/create" id="submit">创建</a><div id="status">处理中</div><input type="password" value="Private-123">
      ${'<p class="order">A</p>'.repeat(rows)}`);
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  baseUrl = 'http://127.0.0.1:' + server.address().port;
});
after(() => server.close());
const nav = url => ({action:"navigate", url});
const css = name => ({type:"css",name});
const count = expected => ({action:"assert_count",target:css(".order"),expected});
function run(steps,cleanup_steps = []) {
  return runScenario({name:"local-only",steps,cleanup_steps},{baseUrl,headless:true});
}

test("同名元素首个隐藏、第二个可见，反向断言必须失败", async () => {
  rows=0;
  const r=await run([nav("/"),{action:"assert_hidden",target:css(".note")}]);
  assert.equal(r.status,"FAILED");
  assert.equal(r.steps[1].actual.observed,"visible");
});
test("条件不能把定位异常当作不可见，禁止误发写入", async () => {
  rows=writes=0;
  const r=await run([nav("/"),{action:"click",target:css("#submit"),when:{condition:"not_visible",target:css("[")}}]);
  assert.equal(writes,0);
  // 定位器或控件配置错误归为执行异常，动作本身失败，不是业务断言不匹配。
  assert.equal(r.status,"ERROR");
  assert.equal(r.error.code,"E2E_016");
  assert.equal(r.steps[1].status,"FAILED");
});
test("输入框读取异常不能等于空值", async () => {
  const r=await run([nav("/"),{action:"assert_value",target:css("#status"),expected:""}]);
  // 定位器或控件配置错误归为执行异常，动作本身失败，不是业务断言不匹配。
  assert.equal(r.status,"ERROR");
  assert.equal(r.error.code,"E2E_016");
  assert.equal(r.steps[1].status,"FAILED");
});
test("点击前的负条件检查全部匹配元素", async () => {
  rows=writes=0;
  const r=await run([nav("/"),{action:"click",target:css("#submit"),when:{condition:"not_visible",target:css(".note")}},count(0)]);
  assert.equal(writes,0);
  assert.equal(r.steps[1].status,"SKIPPED");
});
test("受控环境执行一次写入，业务失败仍清理并用独立页面回查", async () => {
  rows=writes=0;
  const r=await run([nav("/create"),count(2),nav("/create")],[nav("/remove"),count(0)]);
  assert.equal(r.status,"FAILED");
  assert.equal(writes,1);
  assert.equal(r.cleanup.status,"PASSED");
  assert.deepEqual(r.cleanup.steps[1].actual,{expected:0,observed:0,operator:"equals"});
  assert.equal((await run([nav("/"),count(0)])).status,"PASSED");
  assert.equal(r.steps[1].actual.observed,1);
  assert.equal(r.steps[1].actual.expected,2);
  assert.equal(r.steps[2].status,"NOT_EXECUTED");
});
test("首条清理模板无法解析也要记录并继续清理，不吞掉先前失败", async () => {
  rows=writes=0;
  const r=await run([nav("/create"),count(2)],[nav("/${missing}"),nav("/remove"),count(0)]);
  assert.equal(r.status,"FAILED");
  assert.equal(r.error.code,"E2E_006");
  assert.equal(r.cleanup.status,"FAILED");
  assert.deepEqual(r.cleanup.steps.map(s=>s.status),["FAILED","PASSED","PASSED"]);
  assert.equal(r.cleanup.steps[0].errorCode,"E2E_019");
  assert.equal(rows,0);
});
test("空字符串的包含断言不能证明页面文本", async () => {
  await assert.rejects(run([nav("/"),{action:"assert_text",target:css("#status"),expected:"  "}]),/空|expected/);
});
test("文本差异保留比较方式和可读值，输入值不泄露", async () => {
  const r=await run([nav("/"),{action:"assert_text",target:css("#status"),exact:true,expected:"已退款"}]);
  assert.equal(r.status,"FAILED");
  assert.equal(r.steps[1].actual.observed,"处理中");
  assert.equal(r.steps[1].actual.operator,"equals");
  assert.equal(r.steps[1].actual.expected,"已退款");
  const secret=await run([nav("/"),{action:"assert_value",target:css("input"),expected:"Private-456"}]);
  assert.equal(secret.status,"FAILED");
  assert.doesNotMatch(JSON.stringify(secret),/Private-/);
});
test("成功路径只创建一次，清理断言和独立页面均确认零残留", async () => {
  rows=writes=0;
  const r=await run([nav("/create"),count(1),nav("/"),count(1)],[nav("/remove"),count(0)]);
  assert.equal(r.status,"PASSED");
  assert.equal(writes,1);
  assert.equal(r.cleanup.status,"PASSED");
  assert.deepEqual(r.cleanup.steps[1].actual,{expected:0,observed:0,operator:"equals"});
  assert.equal((await run([nav("/"),count(0)])).status,"PASSED");
});

test("系统时间前跳不触发提前超时，耗时仍是实际经过时间",async () => {
  const now = Date.now;
  try {
    const r = await runScenario({name:"clock",steps:[nav("/"),count(0)]},{
      baseUrl, overallTimeoutMs:15000,
      onProgress(type){if(type==="scenario_started")Date.now=()=>now()+3600000;},
    });
    assert.equal(r.status,"PASSED");
    assert.ok(r.durationMs >= 0 && r.durationMs < 15000);
  } finally {Date.now=now;}
});

test("最后一个动作完成时收到取消，不能把场景判为通过", async () => {
  const cancelToken={cancelled:false,timeout:false,onCancel:null};
  const r=await runScenario({name:"cancel",steps:[nav("/"),count(0)]},{
    baseUrl,cancelToken,
    onProgress(type,payload){if(type==="step_done" && payload.index===1)cancelToken.cancelled=true;},
  });
  assert.equal(r.status,"CANCELLED");
  assert.equal(r.error.code,"E2E_014");
});

test("显式等待全部隐藏，不能因首个已隐藏而提前执行写入", async () => {
  rows=writes=0;
  const r=await run([nav("/"),{action:"wait_for",target:css(".note"),state:"hidden"},nav("/create"),count(1)]);
  assert.equal(writes,0);
  assert.equal(r.status,"FAILED");
  assert.equal(r.steps[1].status,"FAILED");
  assert.equal(r.steps[2].status,"NOT_EXECUTED");
});

test("清理内不支持循环，冒烟与回归均在主体写入前拒绝，保留原配置", async () => {
  const scenario = {
    name:"清理循环", steps:[nav("/create"),count(1)],
    cleanup_steps:[{action:"repeat",times:1,steps:[nav("/remove")]}],
  };
  const original = structuredClone(scenario);
  for (const executionMode of ["smoke","regression"]) {
    const before = writes;
    await assert.rejects(runScenario(scenario,{baseUrl,headless:true,executionMode}),
      err => err.code === "E2E_016" && /清理第 1 步.*循环/.test(err.message));
    assert.equal(writes,before);
    assert.deepEqual(scenario,original);
  }
});
