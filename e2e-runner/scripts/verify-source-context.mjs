/**
 * 仅使用前端构建产物与合成数据。所有请求均拦截，不读取仓库、不发起真实扫描或导入。
 * cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH="$PWD/.pw-browsers" node scripts/verify-source-context.mjs
 */
import assert from "node:assert/strict";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const dist = resolve(process.env.ATP_BROWSER_TEST_DIST || fileURLToPath(new URL("../../frontend/dist", import.meta.url)));
const origin = "http://127.0.0.1:55013";
const projects = ["内置示例", "订货演示", "退货演示"].map((name, index) => ({
  id: index + 1, name, is_builtin: index === 0, status: "active",
}));
const config = id => ({
  project_id: id, id, repo_root: "/demo/" + id, routes_file: "routes.ts",
  backend_route_files: [{ file: "routes.py", prefix: null }, { file: "other.py" }],
});
const records = id => ({
  project_id: id, scan_id: 30 + id, commit: "12345678", warnings: [],
  candidates: ["首页", "查询"].map(action => ({
    name: projects[id - 1].name + action, api: { method: "GET", path: "/example", backend_match: true },
    source_refs: [], requires_review: false, imported_scenario_id: null,
  })),
});

const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ locale: "zh-CN", serviceWorkers: "block" });
  page.setDefaultTimeout(4000);
  const errors = [], calls = [];
  const next = new Map();
  const intercept = (key, response) => next.set(key, async () => response);
  const delay = (key, response) => {
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    next.set(key, async () => { await gate; return response; });
    return async () => {
      const done = page.waitForEvent("requestfinished", req => keyOf(req) === key);
      release();
      await done;
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    };
  };
  function keyOf(req) {
    const url = new URL(req.url());
    const body = req.postData() ? req.postDataJSON() : {};
    const id = url.searchParams.get("project_id") ?? body.project_id ?? body.scan_id;
    return [req.method(), url.pathname.split("/").at(-1), id].join(" ");
  }
  page.on("pageerror", err => errors.push(err.message));
  await page.route("**/*", async route => {
    const req = route.request();
    const { origin: site, pathname } = new URL(req.url());
    if (site === origin) {
      if (pathname === "/e2e/source") return route.fulfill({ path: join(dist, "index.html") });
      if (/^\/assets\/[\w.-]+$/.test(pathname)) return route.fulfill({ path: join(dist, pathname) });
      if (pathname === "/api/projects") return route.fulfill({ json: { items: projects, total: projects.length, page: 1, size: 500 } });
      if (pathname.startsWith("/api/e2e/source/")) {
        const key = keyOf(req);
        calls.push(key);
        const resolver = next.get(key);
        if (resolver) {
          next.delete(key);
          return route.fulfill(await resolver());
        }
        const id = Number(new URL(req.url()).searchParams.get("project_id"));
        if (key === "GET config " + id && id > 1) return route.fulfill({ json: config(id) });
        if (key === "GET candidates " + id && id > 0) return route.fulfill({ json: records(id) });
      }
    }
    errors.push(req.method() + " " + pathname);
    return route.abort();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const visible = text => page.getByText(text, { exact: false }).first().waitFor();
  const absent = async text => assert.ok(!(await page.locator("body").innerText()).includes(text), text + " 不应出现");
  const select = async id => {
    await page.locator(".toolbar .el-select").click();
    await page.getByRole("option", { name: projects[id - 1].name }).click();
    await page.waitForURL("**/e2e/source?project_id=" + id);
  };
  const onRequest = key => page.waitForRequest(req => keyOf(req) === key);
  const filter = page.getByPlaceholder("过滤候选（名称 / 接口路径）");
  const read = async id => page.goto(origin + "/e2e/source?project_id=" + id, { waitUntil: "networkidle" });
  await read(2);
  assert.deepEqual(calls, ["GET config 2", "GET candidates 2"], "深链进入时等待配置并自动读取一次候选");
  await visible("订货演示查询");
  console.log("PASS 选定项目自动加载一次候选");

  const resumeConfig = delay("GET config 3", { json: config(3) });
  await filter.fill("暂不显示");
  await Promise.all([onRequest("GET config 3"), select(3)]);
  await absent("当前项目未配置");
  await select(2);
  await visible("订货演示查询");
  await resumeConfig();
  assert.equal(await filter.inputValue(), "");
  await absent("/demo/3");
  assert.equal(calls.filter(key => key === "GET candidates 3").length, 0);

  const resumeRows = delay("GET candidates 2", { json: { ...records(2), scan_id: 99 } });
  await Promise.all([onRequest("GET candidates 2"), button("刷新候选").click()]);
  await select(1);
  await visible("内置示例查询");
  await select(2);
  await visible("订货演示查询");
  await resumeRows();
  await absent("上次扫描 #99");
  await visible("上次扫描 #32");
  console.log("PASS 延迟配置、过滤重置和切回原项目后的旧响应");

  for (const [key, status, title] of [["config", 403, "源码配置读取失败"], ["candidates", 500, "候选读取失败"], ["candidates", 404, "候选读取失败"]]) {
    intercept("GET " + key + " 3", { status, json: { detail: "内部调试串切勿展示" } });
    await select(3);
    await visible(title);
    await visible("HTTP " + status);
    for (const text of ["内部调试串", "还没有扫描结果", "未配置源码自动发现", "订货演示查询"]) await absent(text);
    assert.ok(await button("开始扫描源码").first().isDisabled());
    await button("重试").click();
    await visible("退货演示查询");
    await select(2);
    await visible("订货演示查询");
  }
  console.log("PASS 区分 403、500、未知 404，重试恢复且不误导写操作");

  intercept("GET config 3", { status: 404, json: { detail: "该项目未配置源码自动发现" } });
  await select(3);
  await visible("当前项目未配置源码自动发现");
  await absent("读取失败");
  intercept("GET candidates 1", { status: 404, json: { detail: "该项目没有源码扫描记录（请先执行扫描）" } });
  await select(1);
  await visible("还没有扫描结果");
  await absent("读取失败");
  const resumeScan = delay("POST scan 1", { json: { project_id: 1, scan_id: 91, candidate_count: 2 } });
  await Promise.all([onRequest("POST scan 1"), button("开始扫描源码").first().click()]);
  assert.equal(await button("开始扫描源码").last().isDisabled(), true);
  await select(2);
  await visible("订货演示查询");
  const count = calls.length;
  await resumeScan();
  await absent("扫描完成");
  assert.equal(calls.length, count);
  console.log("PASS 约定空态、阻止重复提交和跨项目的完成提示");

  for (const [name, json] of [["config", config(2)], ["candidates", records(2)]]) {
    intercept("GET " + name + " 3", { json });
    await select(3);
    await visible("项目不一致");
    await absent("/demo/2");
    await absent("订货演示查询");
    assert.equal(await button("导入为草稿").count(), 0);
    await select(2);
    await visible("订货演示查询");
  }
  await filter.fill("查询");
  const resumeImport = delay("POST import 32", { json: { id: 88, project_id: 2 } });
  const [request] = await Promise.all([onRequest("POST import 32"), button("导入为草稿").click()]);
  assert.deepEqual(request.postDataJSON(), { scan_id: 32, candidate_index: 1 });
  assert.ok(await button("导入为草稿").isDisabled());
  await select(3);
  await visible("退货演示查询");
  await resumeImport();
  await absent("已导入为草稿场景");
  intercept("GET candidates 2", { json: { ...records(2), candidates: [] } });
  await select(2);
  await visible("上次扫描未发现候选");
  await absent("还没有扫描结果");
  for (const candidates of [null, [null], [{ ...records(2).candidates[0], api: null }]]) {
    intercept("GET candidates 2", { json: { ...records(2), candidates } });
    await button("刷新候选").click();
    await visible("返回数据不完整");
    assert.equal(await button("导入为草稿").count(), 0);
    await button("重试").click();
    await visible("订货演示查询");
  }
  intercept("GET config 3", { json: { project_id: 3 } });
  await select(3);
  await visible("返回数据不完整");
  assert.ok(await button("开始扫描源码").first().isDisabled());
  await select(2);
  await visible("订货演示查询");
  await button("重新配置源码位置").click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  assert.equal(await dialog.locator("input").first().inputValue(), "/demo/2");
  intercept("PUT config 2", { json: config(2) });
  await Promise.all([onRequest("PUT config 2"), onRequest("GET candidates 2"), button("保存配置").click()]);
  await visible("订货演示查询");
  console.log("PASS 区分零候选与无记录，数据不完整可重试，保存后回读当前项目");
  await read(999);
  await visible("请选择");
  assert.equal(await button("导入为草稿").count(), 0);
  assert.equal(next.size, 0);
  assert.deepEqual(errors, []);
  console.log("PASS 拒绝错项目数据和失效深链，导入保留原下标，屏蔽过时回执");
} finally {
  await browser.close();
}
