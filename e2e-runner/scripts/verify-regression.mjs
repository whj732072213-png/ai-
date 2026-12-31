// Isolated --regression and --ci modes of scripts/verify-change-review.py only.
import assert from "node:assert/strict";
import {verifyCi} from "./verify-ci.mjs";
import {openReview} from "./review-browser.mjs";
const {origin,page,panel,proof,close}=await openReview();
const drawer=page.locator(".change-drawer:visible");
const advice=drawer.locator(".advice");
const impact=drawer.locator(".regression-impact");
const button=name=>drawer.getByRole("button",{name,exact:typeof name==="string"});
const click=async name=>button(name).click();
const snapshot=(name,anchor=advice)=>proof(name,anchor,drawer);
const chosen=()=>impact.locator("input:checked").count();
const pid=Number(process.env.ATP_DELIVERY_PROJECT),rid=Number(process.env.ATP_DELIVERY_REQUIREMENT);
async function reports(){
  await page.goto(origin+"/reports?project_id=101",{waitUntil:"networkidle"});
  await page.getByRole("button",{name:"变更回归",exact:true}).click();
  await drawer.getByRole("tab",{name:"变更选例"}).click();
  await drawer.getByLabel("需求编号",{exact:true}).fill("1");
  await click("分析影响");
  await click("生成回归建议");
  await advice.locator(".plan").waitFor();
}
try{
  await page.goto(origin+"/requirements?project_id="+pid+"&requirement_id="+rid,{waitUntil:"networkidle"});
  await page.getByRole("button",{name:"打开准备单",exact:true}).last().click();
  await panel.getByRole("button",{name:"分析回归范围",exact:true}).click();
  await advice.locator(".plan").waitFor();
  assert.equal(await chosen(),0);
  assert((await advice.innerText()).includes("没有可交接的接口"));
  await snapshot("01-实际需求与功能用例");
  if(process.env.ATP_REVIEW_FIXTURE){
    await click("只看待澄清");
    assert((await advice.innerText()).includes("风险假设"));
    assert((await advice.innerText()).includes("乙票回执"));
    await snapshot("02-待澄清单独查看");
    await click("查看全部建议");
  }
  await click(/引用人工优先项/);
  await advice.getByText(/已引用 [1-9]/).waitFor();
  const manual=await chosen();
  assert(manual>=1);
  await snapshot("03-仅引用设计");
  await reports();
  assert.equal(await chosen(),0);
  assert.match(await advice.innerText(),/建议选入 4 \/ 6 项/);
  await snapshot("04-已保留失败和不同检查");
  await click("查看相同检查");
  assert.equal(await advice.locator(".suggestion").count(),2);
  assert.match(await advice.innerText(),/已保留接口用例 4/);
  assert.match(await advice.innerText(),/已保留接口用例 6/);
  await snapshot("05-相同检查仍可选");
  await impact.getByRole("checkbox",{name:"选择接口用例编号 5",exact:true}).check();
  assert.equal(await chosen(),1);
  await click("选入推荐接口（4）");
  await advice.getByText(/当前已选接口 5 项/).waitFor();
  assert.equal(await chosen(),5);
  await snapshot("06-保留手工额外勾选");
  await click("查看已选");
  for(const cid of [1,4,5,6,9]){
    assert(await impact.getByRole("checkbox",{name:"选择接口用例编号 "+cid,exact:true}).isChecked());
  }
  await click("清空接口选择");
  assert.equal(await chosen(),0);
  await page.route("**/impact/advice",r=>r.fulfill({status:409,json:{detail:"example"}}),{times:1});
  await click(/选入推荐接口/);
  await advice.getByRole("alert").waitFor();
  assert.equal(await chosen(),0);
  await snapshot("07-推荐过期未选入");
  if(process.env.ATP_CI_MODE==="1")await verifyCi({drawer,advice,page,click,reports,snapshot,chosen});
  console.log("PASS 114 · 真实需求人工优先引用 "+manual+" 项，6 项接口保留 4 项，手选 1 项保留，过期停止");
}catch(e){await close(e);}
await close();
