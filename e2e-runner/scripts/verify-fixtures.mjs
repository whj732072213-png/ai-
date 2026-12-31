// 113. Only use with the isolated server constructed by verify-change-review.py.
import assert from "node:assert/strict";
import {readFile,writeFile} from "node:fs/promises";
import {openReview} from "./review-browser.mjs";
const {origin,page,panel,click,input,proof,close}=await openReview();
const drawer=page.locator(".fixture-drawer:visible");
const button=name=>drawer.getByRole("button",{name,exact:true});
const history=()=>page.locator(".prep-entry").getByRole("button",{name:/数据记录/}).click();
const snap=(name,selector)=>proof(name,selector?drawer.locator(selector).first():null,drawer);
const data=drawer.locator(".samples article");
const counts={},ts=()=>performance.now();
const go=async pid=>page.goto(origin+"/requirements?project_id="+pid,{waitUntil:"networkidle"});
async function create(text) {
  await go(101);
  await page.getByRole("button",{name:"粘贴需求，生成准备单",exact:true}).click();
  await input("需求原文").fill(text);
  await click("生成测试准备单");
  await input("需求标题").waitFor();
  await click("保存准备单");
  await panel.getByRole("status").filter({hasText:"已保存"}).first().waitFor();
  await page.locator(".el-message").first().waitFor({state:"hidden"});
}
async function next(action,status) {
  const before=ts();
  const r=page.waitForResponse(r=>r.request().method()==="POST" && r.url().includes("/fixtures"));
  await button(action).click();
  const resp=await r;
  assert.equal(resp.status(),200,await resp.text());
  const payload=await resp.json();
  assert.equal(payload.status,status);
  await drawer.getByText("第 "+payload.revision+" 次记录",{exact:false}).first().waitFor();
  counts[action]=Math.round(ts()-before);
  return payload;
}
async function dismiss(loc) {
  await loc.locator(".el-drawer__close-btn").first().click();
  await loc.waitFor({state:"hidden"});
}
try{
  await create("针对订单内单张船票 / 单个床位的退订申请（如同行 4 人中 1 人临时取消）进行精细审核与库存释放。");
  const title=await input("需求标题").inputValue();
  assert(title.includes("库存释放") && !title.includes("4 人"));
  await proof("01-从真实原句准备数据");
  const start=ts();
  const created=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/fixtures"));
  await click("一键准备隔离数据");
  const first=await (await created).json();
  await data.last().waitFor();
  counts["一键准备"]=Math.round(ts()-start);
  assert.equal(await data.count(),5);
  assert.equal(first.recipe,"partial_4");
  const tickets=first.rows.map(row=>row.fields);
  assert.equal(new Set(tickets.map(t=>t.ticket_ref)).size,5);
  assert(tickets.slice(0,4).every(t=>t.order_ref===tickets[0].order_ref && t.inventory==="已占用"));
  assert.notEqual(tickets.at(-1).order_ref,tickets[0].order_ref);
  assert.match(await drawer.locator(".header h3").innerText(),/同单 4 张退 1 张.*他单对照 1 张/);
  await snap("02-同单对照和他单");
  const download=page.waitForEvent("download");
  await button("下载样本 JSON").click();
  const result=JSON.parse(await readFile(await (await download).path(),"utf8"));
  assert.deepEqual(result.rows,first.rows);
  assert(!JSON.stringify(result).includes(first.token));
  const failed=await next("模拟中断","interrupted");
  assert.equal(failed.count,5);
  assert.deepEqual(failed.rows.slice(1),first.rows.slice(1));
  assert.equal(await button("下载样本 JSON").count(),0);
  await snap("03-中断有残留");
  await go(101);
  await history();
  await drawer.locator(".batch").first().waitFor();
  assert((await drawer.locator(".batch").first().innerText()).includes(title));
  await snap("04-重开找回批次");
  await drawer.locator(".batch").first().click();
  const restored=await next("恢复初态","ready");
  assert.deepEqual(restored.rows,first.rows);
  const changed=await next("模拟退一项","changed");
  assert.equal(changed.rows[0].fields.inventory,"已释放");
  assert.deepEqual(changed.rows.slice(1),first.rows.slice(1));
  await snap("05-仅一项释放");
  const repeat=await next("重放同一事件","changed");
  assert.deepEqual(repeat.rows,changed.rows);
  await page.route("**/fixtures/*/actions",r=>r.abort(),{times:1});
  await button("仅清理本批").click();
  await drawer.locator(".error").waitFor();
  await snap("06-断网后核对批次");
  await button("刷新状态").click();
  await drawer.locator(".error").waitFor({state:"hidden"});
  const clean=await next("复位复测并清理","cleaned");
  assert.equal(clean.count,0);
  assert.deepEqual(clean.events.map(x=>x.action),["prepare","interrupt","restore","exercise","replay","restore","exercise","cleanup"]);
  await snap("07-复测清理与首次中断");
  if(process.env.ATP_SCREENSHOTS) {
    const evidence={initial:first.rows,interrupted:failed.rows,restored:restored.rows,changed:changed.rows,
      repeated:repeat.rows,cleaned:clean.rows,counts:clean.events.map(e=>[e.action,e.remaining])};
    await writeFile(process.env.ATP_SCREENSHOTS+"/同行退订核对.json",JSON.stringify(evidence,null,2));
  }
  await dismiss(drawer);
  await create("本期只把提示语改为“改签补差价不退款”。");
  await click("选择隔离数据");
  await drawer.getByText(/未找到明确适用/).waitFor();
  assert(await button("生成隔离样本").isDisabled());
  await snap("08-未匹配请人选择");
  await drawer.locator(".el-select").click();
  await page.getByRole("option",{name:"改签价差与原单",exact:true}).click();
  const one=await next("准备、模拟并清理","cleaned");
  assert.equal(one.status,"cleaned");assert.equal(one.count,0);
  await snap("09-一次模拟与回收");
  await dismiss(drawer);
  await create("入职登记需校验五项内容：入职日期不早于 Offer 确认日期；组织单元存在且状态为生效；岗位与职级组合在岗位目录中存在；薪资方案已配置且生效；证件号码未重复。任一校验不通过则阻断入职，并提示具体原因。");
  await click("一键准备隔离数据");
  await data.last().waitFor();
  assert.equal(await data.count(),4);
  await snap("10-入职日期四组对照");
  await next("仅清理本批","cleaned");
  await dismiss(drawer);
  await create("供船方计调人员代线下旅行社、重点大客户或内部渠道快速录入订单。系统自动带入所选分销商的签约价格政策、可用授信与账户余额，直接完成锁舱出单。");
  await click("一键准备隔离数据");
  await data.last().waitFor();
  assert.equal(await data.count(),3);
  const switchAccounts=await next("模拟切换分销商","changed");
  assert.deepEqual(switchAccounts.rows[0].fields,switchAccounts.rows[2].fields);
  await snap("12-切换分销商与签约条件");
  await next("仅清理本批","cleaned");
  await drawer.locator(".command summary").click();
  await button("复制命令").click();
  const command=await page.evaluate(()=>navigator.clipboard.readText());
  assert(command.startsWith("python3 scripts/fixture_session.py --project 101 --preparation "));
  assert(command.includes("--recipe distributor --snapshot "));
  assert(command.endsWith("--port "+new URL(origin).port));
  assert(!command.includes(switchAccounts.token));
  await page.locator(".el-message").first().waitFor({state:"hidden"});
  await snap("13-本机自动回收命令",".choose");
  await dismiss(drawer);
  await create("尾款不支持经销商主动退款");
  await click("一键准备隔离数据");
  await data.last().waitFor();
  const restricted=await next("模拟经销商退尾款被拦截","changed");
  assert.equal(restricted.rows[0].fields.refund,"0.00");
  await snap("14-经销商不得主动退尾款");
  await next("仅清理本批","cleaned");
  await dismiss(drawer);
  // 模板角色或总量不合时，只预览，不创建批次。服务端会复查未增加任何样本记录。
  for(const [name,source] of [
    ["15-角色不同不能判为经销商被拦","经销商可以主动办理尾款退款，平台不能替其退款。"],
    ["16-原文八间不默认生成十间","物理房量为八间，同一房型在所有库存池的间数之和不能超过物理房量。"],
    ["17-多人退订不套单人演练","同行 4 人中 2 人退订，释放相应库存。"]
  ]){
    await create(source);
    await click("选择隔离数据");
    await drawer.getByText(/请先对照原文核实角色和数量/).waitFor();
    const original=drawer.getByText(source,{exact:true});
    await original.waitFor();
    assert.equal(await original.innerText(),source);
    assert(await button("生成隔离样本").isDisabled());
    if(source.includes("八间")){
      await drawer.locator(".el-select").click();
      await page.getByRole("option",{name:"库存池与合计上限",exact:true}).click();
      await drawer.getByText(/固定样本上限 10，已分配 9/).waitFor();
    }
    assert.equal(await data.count(),0);
    await snap(name);
    await dismiss(drawer);
  }
  await go(102);
  await history();
  await drawer.locator(".batch").filter({hasText:"清单异常"}).first().click();
  await drawer.locator(".notice").waitFor();
  assert.equal(await button("仅清理本批").count(),0);
  assert.equal(await data.count(),0);
  await snap("11-异常批次拒绝清理");
  if(process.env.ATP_SCREENSHOTS)await writeFile(process.env.ATP_SCREENSHOTS+"/metrics.json",JSON.stringify(counts));
  console.log("PASS 113 · 造数、下载、中断、刷新恢复、重放、断网、复测回收、人工选模板、入职和异常保护",JSON.stringify(counts));
}catch(e){await close(e);}
await close();
