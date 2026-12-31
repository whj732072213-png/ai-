// Run via backend/.venv/bin/python scripts/verify-change-review.py --examples.
import assert from "node:assert/strict";
import {mkdir,readFile} from "node:fs/promises";
import {chromium} from "playwright";

const port=Number(process.argv[2]);
assert(Number.isInteger(port) && port>1024 && port!==8000);
const origin="http://127.0.0.1:"+port;
const out=process.env.ATP_SCREENSHOTS;
if(out)await mkdir(out,{recursive:true});
const browser=await chromium.launch({headless:true});
const page=await browser.newPage({permissions:["clipboard-read","clipboard-write"]});
page.setDefaultTimeout(6000);
const errors=[];
page.on("pageerror",e=>errors.push(e.message));
await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
const panel=page.locator(".prep-drawer");
const click=name=>page.getByRole("button",{name,exact:true}).click();
const input=name=>panel.getByLabel(name,{exact:true});
const copy=async()=>{await click("复制全文");await page.waitForFunction(()=>navigator.clipboard.readText().then(s=>s.includes("开发自测清单")));return page.evaluate(()=>navigator.clipboard.readText());};
async function show(name,section){
  for(const width of [1440,390,320]){
    await page.setViewportSize({width,height:width===1440?990:844});
    await page.waitForTimeout(250);
    const nav=panel.getByRole("navigation",{name:"准备单快速定位"});
    if(section)await nav.getByRole("button",{name:section}).click();
    else await panel.locator(".el-drawer__body").first().evaluate(e=>e.scrollTop=0);
    await page.waitForTimeout(200);
    const clipped=await panel.locator(".editor textarea").evaluateAll(els=>els.filter(e=>e.scrollHeight-e.clientHeight>2).map(e=>e.getAttribute("aria-label")));
    assert.deepEqual(clipped,[],name+" clipped "+width);
    if(out)await panel.screenshot({path:out+"/"+name+"-"+width+".png"});
    for(const e of [page.locator("body"),panel,panel.locator(".el-drawer__body").first(),nav])
      assert(await e.evaluate(el=>el.scrollWidth-el.clientWidth<=1),name+" overflow "+width);
    if(section){
      const heading=await panel.locator('[data-section="scenarios"]').boundingBox();
      const tabs=await nav.boundingBox();
      const body=panel.locator(".el-drawer__body").first();
      const atEnd=await body.evaluate(el=>el.scrollTop+el.clientHeight>=el.scrollHeight-1);
      const bounds=await body.boundingBox();
      assert(heading.y>=tabs.y+tabs.height+4 && heading.y+heading.height<bounds.y+bounds.height &&
        (atEnd || heading.y<tabs.y+tabs.height+100), name+" heading hidden "+width);
    }
  }
}
async function prepare(raw){
  await page.goto(origin+"/requirements?project_id=101");
  await click("粘贴需求，生成准备单");
  await input("需求原文").fill(raw);
  await click("生成测试准备单");
  await input("需求标题").waitFor();
}
try{
  await prepare("订单可进行改签（补差价不退款）");
  await show("01-改签初稿");
  await show("02-差价与迟到回执",/^场景/);
  const text=await copy();
  for(const phrase of ["0.01","同价","迟到","补差","未完成的改签","清理与回查"]) assert(text.includes(phrase));
  await click("自测");
  assert(await input("开发自测清单").isVisible());
  await prepare("入职登记需校验五项内容：入职日期不早于 Offer 确认日期；组织单元存在且状态为生效；岗位与职级组合在岗位目录中存在；薪资方案已配置且生效；证件号码未重复。任一校验不通过则阻断入职，并提示具体原因。");
  await show("03-入职逐项反例",/^场景/);
  await prepare("本期只把文案改为“改签补差价不退款”。");
  assert(!JSON.stringify(await panel.locator("textarea").evaluateAll(els=>els.map(el=>el.value))).includes("0.01"));
  await show("04-文案不触发改签",/^场景/);
  await prepare("开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。");
  await show("05-整点与一小时",/^场景/);
  if(process.env.ATP_REVIEW_EXAMPLES){
    const examples=JSON.parse(await readFile(process.env.ATP_REVIEW_EXAMPLES,"utf8"));
    for(const [i,s] of examples.entries()){
      assert(/^[\u4e00-\u9fa5]{2,18}$/u.test(s.name));
      await prepare(s.text);
      const rendered=await panel.locator("textarea").evaluateAll(els=>els.map(el=>el.value).join("\\n"));
      assert(s.include.every(x=>rendered.includes(x)) && !s.exclude.some(x=>rendered.includes(x)),s.name);
      await show(String(11+i)+"-"+s.name,/^场景/);
    }
  }
  assert.deepEqual(errors,[]);
  console.log("PASS 112 · 普通粘贴、导航、复制、改签、人资、文案排除、同步周期和三种屏宽");
} catch(e) {
  if(out)await page.screenshot({path:out+"/debug.png"});
  throw e;
} finally {await browser.close();}
