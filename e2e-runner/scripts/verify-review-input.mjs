// python scripts/verify-change-review.py --review-input
// 游轮手册 701、1477、1485、2270、2272 行（脱敏），其余为条件对照。
import assert from "node:assert/strict";
import {mkdir,readFile,writeFile} from "node:fs/promises";
import {chromium} from "playwright";

const port=Number(process.argv[2]), out=process.env.ATP_SCREENSHOTS;
assert(Number.isInteger(port) && port>1024 && port!==8000);
const origin="http://127.0.0.1:"+port;
if(out)await mkdir(out,{recursive:true});
const browser=await chromium.launch();
const page=await browser.newPage({viewport:{width:1440,height:990},permissions:["clipboard-read","clipboard-write"]});
const errors=[],events=[];
page.setDefaultTimeout(8000);
page.on("pageerror",e=>errors.push(e.message));
page.on("response",r=>{
  const path=new URL(r.url()).pathname;
  if(path.startsWith("/api/requirements/preparation"))events.push([path,r.request().method(),r.status()]);
});
await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
const drawer=page.locator(".prep-drawer:visible");
const button=name=>page.getByRole("button",{name,exact:true});
const input=name=>page.getByRole("textbox",{name,exact:true});
const click=name=>button(name).click();
const api="/api/requirements/preparation";
const path=origin+"/requirements?project_id=101";
const expect=(url,method="POST")=>page.waitForResponse(r=>r.url().split("?")[0]===origin+url && r.request().method()===method);
const paste=async text=>{
  const field=input("需求原文");
  await field.fill("");
  await page.evaluate(t=>navigator.clipboard.writeText(t),text);
  await field.focus();
  await page.keyboard.press(process.platform==="darwin"?"Meta+v":"Control+v");
  if(!await field.inputValue())await page.keyboard.press("Control+v");
  assert.equal(await field.inputValue(),text);
};
async function start(){
  await page.goto(path);
  await click("粘贴需求，生成准备单");
  await input("需求原文").waitFor();
}
async function generate(text){
  await paste(text);
  const req=expect(api+"/preview");
  await click("生成测试准备单");
  const response=await req;
  assert.equal(response.status(),200);
  await input("需求标题").waitFor();
  const obj=await response.json();
  assert.equal(obj.text,text);
  return obj;
}
async function save(){
  const req=expect(api);
  await click("保存准备单");
  const response=await req;
  assert.equal(response.status(),200,await response.text());
  const obj=await response.json();
  await button("保存修改").waitFor();
  assert.equal(obj.review_status,"needs_review");
  return obj;
}
async function reopen(row){
  await page.goto(path);
  await click("已存准备单");
  await input("查找需求").fill(String(row.id));
  const req=expect(api+"/"+row.id,"GET");
  await drawer.locator(".rows button").filter({hasText:"编号 "+row.id+" ·"}).click();
  const obj=await(await req).json();
  assert.equal((await input("需求标题").inputValue()),row.title);
  assert.equal(obj.text,row.text);
  assert.deepEqual(obj.sheet,row.sheet);
  return obj;
}
async function snap(name,selector){
  if(!["回包丢失自动回查","有值拦截"].includes(name)){
    await page.locator(".el-message:visible").last().waitFor({state:"hidden",timeout:5000});
  }
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:width>700?990:844});
    await page.waitForTimeout(320);
    const panel=drawer.locator(".el-drawer__body").first();
    const top=(await panel.boundingBox()).y;
    const y=selector?(await drawer.locator(selector).first().boundingBox()).y:null;
    await panel.evaluate((el,dy)=>{el.scrollTop=dy===null?0:el.scrollTop+dy-60;},y===null?null:y-top);
    for(const el of [drawer,panel,page.locator("body")]){
      assert(await el.evaluate(e=>e.scrollWidth-e.clientWidth<=1),name+" overflow "+width);
    }
    if(out)await drawer.screenshot({path:out+"/"+name+"-"+width+".png",animations:"disabled"});
  }
  await page.setViewportSize({width:1440,height:990});
}
async function copy(which="全文"){
  await page.evaluate(()=>navigator.clipboard.writeText(""));
  await click("复制"+which);
  await page.waitForFunction(()=>navigator.clipboard.readText().then(t=>!!t));
  return page.evaluate(()=>navigator.clipboard.readText());
}
const header="票号 | 状态 | 备注\n--- | --- | ---";
const longTable=["【本期改动】","1. 仅状态为 「待审批」 的申请单才显示操作列 「审批」 按钮（已通过/已驳回单据仅可查看详情）。",
  "1.1 审批通过后，系统自动流转执行对应退款/退票单并同步释放该订单所占用的库存池名额。",header,
  ...Array.from({length:125},(_,i)=>{const n=String(i+1).padStart(3,"0");return "LAB-"+n+" | 待核对 | 示例对照行 "+n+" · 不含旅客资料";}),
  "末行标记 α-125：驳回不得释放库存。"].join("\n");
try{
  for(const [name,text] of [
    ["退款金额和分支","下半区维护 「核准扣费/退票费 (¥)」、必填的 「最终核准退款金额 (¥)」（系统自动计算并提示与申请额差异）以及 「审核备注与意见」；\n根据审核结论点击底部 「驳回退款申请」 或 「同意并退款」。"],
    ["只查不办","本期仅支持按航次查询退款单，不提供提交申请、办理或打款功能。"],
    ["互斥权限","仅值班调度员可以确认改签。非值班调度员也可以确认改签。"],
    ["船舶必填","必填校验：若左侧已选中具体游轮，弹窗将自动带出当前船舶；若左侧停留在「全部船舶」，则须在弹窗内手动必选 「 船舶」；填写必填的 「 船舱名称」（建议标明楼层便于辨识，如 \x60豪华阳台标准舱\x60、\x60行政套房舱\x60）；"],
    ["航次快照","按航段独立维护当前选中航次的领队/全陪导游票价，保存后作为本航次独立价格快照（不受后续模板改动影响）。"],
    ["生效范围","预期结果：在「维护配额」或「价格政策」点击 「保存」 后，修改仅对当前选中航次即时生效，分销端及代客下单立即可见最新可售余房与报价。"],
  ]){
    await start();
    await generate(text);
    const d=await reopen(await save());
    const all=await copy();
    assert(all.endsWith(text));
    if(name==="互斥权限"){
      assert.equal(d.analysis.rules.length,0);
      assert.match(all,/冲突待确认/);
    }else assert(d.analysis.rules.length>0);
    if(name==="退款金额和分支")assert.match(await copy("自测"),/留空.*阻止.*差异[\s\S]*驳回.*同意.*出款/);
    if(name==="只查不办"){
      assert.doesNotMatch(all,/模拟退款申请|操作前余额/);
      assert.match(d.sheet.scenarios[0].expected,/航次.*入口.*写入/);
    }
    await snap(name,["只查不办","退款金额和分支"].includes(name)?'[data-section="scenarios"]':'.editor');
    console.log(name,d.id,d.title);
  }
  for(const text of [header,longTable]){
    await start();
    await generate(text);
    const full=await copy(), wait=page.waitForEvent("download");
    await click("下载文本");
    const file=await wait;
    const downloaded=await readFile(await file.path(),"utf8");
    assert(full.endsWith(text));
    assert.equal(downloaded,full);
    const name=text===header?"空表头":"125行示例";
    if(out)await writeFile(out+"/"+name+".txt",downloaded);
    await snap(name,".editor");
    console.log(name,text.length,downloaded.length);
  }
  await start();
  await generate("核销前必须验证。");
  await input("答复 1").fill("票号 | X7700");
  await page.evaluate(()=>navigator.clipboard.writeText("未复制"));
  await click("复制全文");
  await page.getByText(/请移除个人信息/).first().waitFor();
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),"未复制");
  await snap("有值拦截",".editor");

  for(const n of [5999,6000,6001]){
    await start();
    const prefix=n===5999?"🚢🚢":"🎫";
    const text=prefix+"测".repeat(n-Array.from(prefix).length);
    await paste(text);
    await drawer.getByText(n+" / 6000 字",{exact:true}).waitFor();
    assert.equal(await button("生成测试准备单").isDisabled(),n>6000);
    if(n!==5999)await snap(n+"字");
    if(n<=6000){
      const req=expect(api+"/preview");
      await click("生成测试准备单");
      assert.equal((await(await req).json()).text,text);
    }
  }
  for(const [name,old,next] of [
    ["标题与权限反转","已支付订单允许取消。","已支付订单禁止取消。"],
    ["回执时限","同一审核员提交审批回执后，超过 7 分钟必须告警。","同一审核员提交审批回执后，超过 4 分钟必须告警。"],
    ["可退张数","单次最多可退 7 张船票。","单次最多可退 4 张船票。"],
  ]){
    await start();
    await generate(old);
    const parent=await save();
    await click("补充或改版");
    await click("完整改版");
    await generate(next);
    const latest=await reopen(await save());
    assert.equal(latest.source.id,parent.id);
    assert.equal(await drawer.locator(".diff strong").first().innerText(),"本版 · "+latest.title);
    assert.equal(latest.changes.comparisons.length,1);
    const full=await copy();
    if(old.includes("允许")){
      for(const note of [full,await copy("自测"),await copy("问题")]){
        assert.match(note.split("\n")[0],/禁止取消/);
        assert.doesNotMatch(note.split("\n")[0],/允许取消/);
      }
    }else assert.match(full,old.includes("分钟")?/300 秒.*旧条件 不满足.*新条件 满足/:/5 张.*旧条件 满足.*新条件 不满足/);
    await snap(name,".diff");
    await reopen(parent);
    console.log(name,parent.id,latest.id);
  }

  await start();
  await generate("未出票前禁止核销。");
  const saved=await save();
  const url=api+"/"+saved.id;
  const message="在隔离环境核对未出票单据。";
  await input("答复 1").fill(message);
  let committed;
  await page.route(origin+url,async route=>{
    const response=await route.fetch();
    assert.equal(response.status(),200);
    committed=await response.json();
    await route.abort("failed");
  },{times:1});
  const confirmed=expect(url,"GET");
  await click("保存修改");
  assert.equal((await confirmed).status(),200);
  await drawer.getByText(/准备单第 2 版/).waitFor();
  assert.equal(committed.revision,2);
  assert.equal(await input("答复 1").inputValue(),message);
  await snap("回包丢失自动回查");
  await reopen(committed);
  const other=await page.request.put(origin+url,{data:{project_id:101,title:committed.title+"（复核）",sheet:committed.sheet,edit_token:committed.edit_token}});
  assert.equal(other.status(),200);
  await input("答复 1").fill("本地不同的编辑要保留");
  await click("保存修改");
  await drawer.getByText(/准备单版本已变化/).waitFor();
  assert.equal(await input("答复 1").inputValue(),"本地不同的编辑要保留");
  await snap("真实冲突保留输入");
  await reopen(await other.json());
  assert.deepEqual(errors,[]);
  console.log("准备单回查通过",events.length,"次接口响应");
}catch(e){
  if(out)await page.screenshot({path:out+"/中断.png"});
  throw e;
}finally{
  if(out)await writeFile(out+"/requests.json",JSON.stringify({events,errors},null,2));
  await browser.close();
}
