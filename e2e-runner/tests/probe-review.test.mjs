// 登记 123：使用真正的隔离浏览器。只读检查与原有场景探测分别验证。
import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { execFile } from "node:child_process";
import { promisify } from "node:util";

const probe = fileURLToPath(new URL("../src/probe.mjs", import.meta.url));
const check = (id, index) => ({action:"click", index, target:{type:"test_id", value:id}});
const secret = "PRIVATE-CONTENT-42";

async function fixture(t) {
  const folder = await mkdtemp(join(tmpdir(), "atp-probe-test-"));
  const observed = [];
  const host = createServer((req, res) => {
    observed.push(req.method+" "+req.url);
    if (req.url==="/static/site.css") {
      res.writeHead(200,{"Content-Type":"text/css"});
      return res.end('[data-testid="save-now"] { display:none }');
    }
    if (req.url==="/styles-broken.css" || req.url==="/moved") {
      res.writeHead(302,{Location:req.url==="/moved" ? "/inspect" : "/static/site.css"});
      return res.end();
    }
    if (req.url==="/app.js") {
      res.writeHead(200,{"Content-Type":"text/javascript"});
      return res.end('document.querySelector("button").dataset.testid="rendered";');
    }
    res.writeHead(req.url==="/error" ? 503 : 200, {"Content-Type":"text/html; charset=utf-8"});
    if(req.url==="/error") res.write('<link rel="stylesheet" href="/static/site.css">');
    if(req.url==="/static") res.write('<link rel="stylesheet" href="/static/site.css">');
    if(req.url==="/alternative") res.write('<body><noscript><button data-testid="save-now">备用保存</button></noscript>');
    if(req.url==="/incomplete") res.write('<link rel="stylesheet" href="/styles-broken.css">');
    res.end(`<title>${secret}</title>
      <main id="account">${secret}</main>
      <input type="password" placeholder="${secret}" data-testid="save-hidden" value="${secret}">
      <a href="/details?key=${secret}">链接</a>
      <button data-testid="save-now" onclick="fetch('/clicked')">保存</button>
      <button hidden data-testid="save-later">保存草稿</button>
      <span data-testid="double">甲</span><span data-testid="double">乙</span>
      ${req.url==="/dynamic"?'<script src="/app.js"></script>':""}
      <script>
        const generated = document.createElement("button");
        generated.dataset.testid = "script-only";
        document.body.append(generated);
        fetch('/write',{method:'POST'}).catch(()=>{});
        fetch('/query').catch(()=>{});
        navigator.sendBeacon('/job','start');
        new WebSocket('ws://'+location.host+'/events');
      </script>`);
  });
  host.on("upgrade", (req, sock)=>{observed.push("WS "+req.url);sock.end();});
  await new Promise(resolve=>host.listen(0, "127.0.0.1", resolve));
  t.after(async()=>{
    host.closeAllConnections();
    await new Promise(resolve=>host.close(resolve));
    await rm(folder, {recursive:true, force:true});
  });
  const baseUrl = "http://127.0.0.1:"+host.address().port;
  async function run(path, repairReview) {
    const url = baseUrl+path;
    const locators = [check("save",0),check("save-now",1),check("save-later",2),check("double",3)];
    const task = { baseUrl, allowOrigins:[baseUrl], config:{timeoutMs:200}, artifactDir:folder,
      probe:{url, locators, repairReview} };
    const input = join(folder, "task.json"), output = join(folder, "result.json");
    await writeFile(input, JSON.stringify(task));
    await promisify(execFile)(process.execPath, [probe,"--task-file",input,"--result-file",output], {timeout:30000});
    return JSON.parse(await readFile(output, "utf8"));
  }
  return {run, observed, folder};
}

test("定位修复只核对可见性和唯一性，不发页面主动请求、保留正文、密码或截图", async t=>{
  const {run, observed, folder} = await fixture(t);
  const result = await run("/inspect", true);
  assert.equal(result.status,"FAILED");
  assert.deepEqual(result.checks.map(c=>c.status), ["not_found","verified","low_confidence","multiple"]);
  assert.deepEqual(observed, ["GET /inspect"]);
  assert.equal(result.screenshot_path,"");
  assert.equal(result.dom_excerpt,"");
  assert.ok(!JSON.stringify(result).includes(secret));
  assert.ok(!JSON.stringify(result).includes("save-hidden"));
  assert.ok(!JSON.stringify(result).includes("script-only"));
  assert.deepEqual((await readdir(folder)).sort(),["result.json","task.json"]);
});

test("定位修复拒绝 HTTP 错误页面，不把其中的按钮作为候选", async t=>{
  const {run, observed} = await fixture(t);
  const result = await run("/error", true);
  assert.equal(result.status,"ERROR");
  assert.equal(result.checks.length,0);
  assert.equal(result.page.elements.length,0);
  assert.equal(result.screenshot_path,"");
  assert.ok(!JSON.stringify(result).includes(secret));
  assert.deepEqual(observed, ["GET /error"]);
});

test("定位核对只读原始 DOM，不运行站点脚本或加载脚本资源",async t=>{
  const {run,observed}=await fixture(t);
  const result=await run("/dynamic",true);
  assert.equal(result.checks[1].status,"verified");
  assert.ok(!JSON.stringify(result).includes("script-only"));
  assert.deepEqual(observed,["GET /dynamic"]);
});

test("同源静态样式决定控件是否可见",async t=>{
  const {run,observed}=await fixture(t);
  const result=await run("/static",true);
  assert.equal(result.checks[1].status,"low_confidence");
  assert.ok(!result.page.elements.some(el=>el.data_testid==="save-now"));
  assert.deepEqual(observed,["GET /static","GET /static/site.css"]);
});

test("核对不跟随页面或样式跳转，样式无法还原时不提供候选",async t=>{
  const {run,observed}=await fixture(t);
  for (const path of ["/moved","/incomplete"]) {
    const result=await run(path,true);
    assert.equal(result.status,"ERROR");
    assert.deepEqual(result.page.elements,[]);
    assert.deepEqual(result.checks,[]);
  }
  assert.deepEqual(observed,["GET /moved","GET /incomplete","GET /styles-broken.css"]);
});

test("无脚本时才显示的替代控件不能用于正常浏览器修复",async t=>{
  const {run,observed}=await fixture(t);
  const result=await run("/alternative",true);
  assert.equal(result.status,"ERROR");
  assert.deepEqual(result.checks,[]);
  assert.deepEqual(result.page.elements,[]);
  assert.deepEqual(observed,["GET /alternative"]);
});

test("普通场景探测仍按原规则提供截图和页面清单",async t=>{
  const {run, folder} = await fixture(t);
  const result = await run("/inspect", false);
  assert.equal(result.status,"FAILED");
  assert.ok(result.dom_excerpt.includes(secret));
  assert.equal(result.page.title,secret);
  assert.ok(result.page.elements.some(el=>el.data_testid==="script-only"));
  assert.equal(result.screenshot_path, join(folder, "probe-failure.png"));
  assert.equal((await readFile(result.screenshot_path)).subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
});

test("截图无法落盘时保留探测结论，不登记无效证据路径", async t => {
  const {run, folder} = await fixture(t);
  await mkdir(join(folder, "probe-failure.png"));
  const result = await run("/inspect", false);
  assert.equal(result.status, "FAILED");
  assert.ok(result.checks.length);
  assert.equal(result.screenshot_path, "");
});
