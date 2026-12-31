import assert from "node:assert/strict";
import {readFile,writeFile} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import {execFileSync} from "node:child_process";

export async function verifyCi({drawer,advice,page,click,reports,snapshot,chosen}){
  const ci=advice.locator(".ci-handoff");
  const build=ci.getByLabel("CI 构建编号");
  const file=ci.getByLabel("CI 回执文件");
  const snap=name=>snapshot(name,ci);
  async function open(){
    await reports();
    await ci.locator("summary").first().click();
    await build.waitFor();
    await ci.getByText(/正在核对来源/).waitFor({state:"hidden"});
  }
  async function download(label){
    const pending=page.waitForEvent("download");
    await click(label);
    const result=await pending;
    return {name:result.suggestedFilename(),text:await readFile(await result.path(),"utf8")};
  }
  async function send(data,code=200){
    const done=page.waitForResponse(r=>r.url().endsWith("/impact/ci/receipt"));
    await file.setInputFiles({name:"check.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(data))});
    const response=await done;
    assert.equal(response.status(),code,await response.text());
    await ci.getByText(/正在核对来源/).waitFor({state:"hidden"});
    return response.json();
  }
  await open();
  await build.fill("3501");
  await ci.locator(".preview summary").click();
  await snap("08-构建计划与交接范围");
  const planned=await download("导出 CI 计划");
  const p=JSON.parse(planned.text);
  assert.deepEqual(p.cases.map(x=>x.id),[1,4,6,9]);
  assert.equal(p.deferred_count,2);
  assert.equal(p.manual_count,3);
  assert.equal(await chosen(),0);
  assert(!/redemption|credits|receipt|ticket|历史|原文|token|auth-|http:|hidden/.test(planned.text));
  await ci.locator(".preview summary").click();
  await ci.locator(".guide summary").click();
  await click("复制选测命令");
  const cmd=await page.evaluate(()=>navigator.clipboard.readText());
  assert(cmd.includes(planned.name) && cmd.includes('$ATP_BUILD_ID') && cmd.includes("--atp-attempt 1"));
  const template=await download("下载映射模板");
  assert(cmd.endsWith(template.name));
  assert.equal(template.text.match(/pytest.skip/g).length,4);
  assert(!/redemption|ticket|token|hidden/.test(template.text));
  await page.locator(".el-message").first().waitFor({state:"hidden"});
  await snapshot("09-命令映射与待回执",ci.locator(".guide"));
  assert.equal((await download("重新下载计划")).text,planned.text);
  const script=fileURLToPath(new URL("../../scripts/verify_ci_run.py",import.meta.url));
  const runs=JSON.parse(execFileSync(process.env.ATP_TEST_PYTHON,[script],{input:planned.text,timeout:95000,encoding:"utf8"}));
  const stats=runs.map(({mode,calls,code,ms})=>({mode,calls,code,ms}));
  if(process.env.ATP_SCREENSHOTS)await writeFile(process.env.ATP_SCREENSHOTS+"/metrics.json",JSON.stringify(stats));
  await ci.locator(".guide summary").click();
  await build.fill("3502");
  await download("导出 CI 计划");
  await send(runs[1].receipt,409);
  await ci.getByRole("alert").filter({hasText:"当前选中"}).waitFor();
  await snap("10-错误计划拒收");
  await ci.locator(".selected .el-select").click();
  await page.getByRole("option",{name:/构建 3501/}).click();
  const bad=await send(runs[1].receipt);
  assert.deepEqual(bad.entry.latest.failed,[9]);
  await snap("11-回执报告失败");
  assert((await send(runs[1].receipt)).duplicate);
  await ci.getByText(/未重复登记/).waitFor();
  await snap("12-幂等无重复");
  const partial=await send(runs[2].receipt);
  assert.deepEqual(partial.entry.latest.skipped,[6]);
  assert.equal(partial.entry.latest.status,"incomplete");
  await snap("13-跳过不能通过");
  await page.route("**/impact/ci/receipt",r=>r.abort(),{times:1});
  await file.setInputFiles({name:"third.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(runs[3].receipt))});
  await ci.getByRole("alert").waitFor();
  await snap("14-网络异常保留失败");
  const good=await send(runs[3].receipt);
  assert.equal(good.entry.latest.status,"reported_passed");
  assert.equal(good.entry.verified,false);
  assert.deepEqual(good.entry.first_failure.failed,[9]);
  await snap("15-复测保留首次失败");
  await open();
  await ci.locator(".selected .el-select").click();
  await page.getByRole("option",{name:/构建 3501/}).click();
  await ci.getByText(/第 3 次 · 申报全过/).waitFor();
  assert.equal(await chosen(),0);
  await ci.locator(".previous summary").click();
  await ci.locator(".previous").getByText(/第 2 次 · 覆盖不完整/).waitFor();
  await snap("16-重新打开未转为正式执行");
  await click("首次失败定位接口 9");
  assert(await drawer.locator('[data-candidate="api-9"] a').first().evaluate(el=>el===document.activeElement));
  console.log("PASS 114 · 实际 pytest、本机 HTTP、拒收错构建、保留失败、跳过、断网与复测",JSON.stringify(stats));
}
