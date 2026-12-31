#!/usr/bin/env node
// 页面探测 + 单定位器验证（方案 58 · 迭代 2A）。
// 输入 task.json：{ baseUrl, allowOrigins, probe:{url, locators:[...], includeInventory}, config:{...} }
// 输出 result.json：页面清单 + 每个定位器的 verified/not_found/multiple/low_confidence。
// 只读探测：不点击、不填写、不执行场景、不修改步骤。
import { readFile, writeFile } from "node:fs/promises";
import { saveScreenshot } from "./artifacts.mjs";
import { chromium } from "playwright";
import { resolveLocator, resolveScopeContainer } from "./locator.mjs";
import { attachContextGuard, attachPageGuard, decideAllow } from "./guard.mjs";

function parseArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--task-file") args.taskFile = argv[++i];
    else if (argv[i] === "--result-file") args.resultFile = argv[++i];
  }
  return args;
}

function stdout(event) {
  process.stdout.write(JSON.stringify(event) + "\n");
}

// 仅用于定位修复。先核对响应，再交给禁用脚本的浏览器；错误页和重定向均不渲染。
// 页面脚本不能与关闭浏览器的时机竞争。普通场景探测继续使用既有的执行环境。
async function attachStaticReview(context, targetUrl, origin, timeout) {
  const assets = {
    stylesheet: /\.css$/i,
    image: /\.(?:avif|gif|ico|jpe?g|png|svg|webp)$/i,
    font: /\.(?:woff2?|ttf|otf)$/i,
  };
  const policy = "default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; " +
    "font-src 'self' data:; script-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'";
  let opened=false;
  let invalidStyle=false;
  await context.route("**/*", async route => {
    const request=route.request();
    const kind=request.resourceType();
    const url=new URL(request.url());
    const document=!opened && request.isNavigationRequest() && url.href===targetUrl;
    const block=async()=>{
      if (kind==="stylesheet") invalidStyle=true;
      await route.abort("blockedbyclient").catch(()=>{});
    };
    if (request.method()!=="GET" || url.origin!==origin || !decideAllow(url.href,[origin]).allowed ||
        url.username || url.password || (!document && !assets[kind]?.test(url.pathname))) return block();
    if (document) opened=true;
    let response;
    try {
      response=await route.fetch({maxRedirects:0,timeout});
      const type=response.headers()["content-type"] || "";
      if (response.status()!==200 || response.url()!==url.href ||
          (document && !/^text\/html(?:\s*;|$)/i.test(type)) ||
          (kind==="stylesheet" && !/^text\/css(?:\s*;|$)/i.test(type))) return block();
      // 仅传递内容与类型，避免页面使用服务端跳转、预加载或向外上报。
      await route.fulfill({status:200,body:await response.body(),contentType:type,
        headers:{"content-security-policy":policy,"x-content-type-options":"nosniff"}});
    } catch {
      await block();
    } finally {
      await response?.dispose().catch(()=>{});
    }
  });
  await context.routeWebSocket("**/*", socket=>socket.close());
  return async page => {
    const ready=await page.evaluate(()=>{
      if (document.querySelector("meta[http-equiv='refresh' i],base[href]")) return false;
      // 禁脚本才出现的替代控件或样式会改变正常运行时的可见性和唯一性。
      const alternative="button,a,input,select,textarea,[role],[id],[data-testid],style,link";
      if (Array.from(document.querySelectorAll("noscript")).some(node=>node.querySelector(alternative))) return false;
      return Array.from(document.querySelectorAll("link[rel~='stylesheet' i]")).every(link=>link.disabled || !!link.sheet);
    });
    if (!opened || invalidStyle || !ready || page.url()!==targetUrl) throw new Error("静态页面无法还原");
  };
}

async function collectInventory(page, repairReview=false) {
  return page.evaluate((review) => {
    const seen = new Set();
    const items = [];
    const nodes = Array.from(document.querySelectorAll("a,button,input,select,textarea,[role],[data-testid],[id]"));
    for (const el of nodes) {
      if (items.length >= 200) break;
      const tag = el.tagName.toLowerCase();
      const role = el.getAttribute("role") || "";
      const text = (el.innerText || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 120);
      const ariaLabel = el.getAttribute("aria-label") || "";
      const placeholder = el.getAttribute("placeholder") || "";
      const name = el.getAttribute("name") || "";
      const id = el.id || "";
      const dataTestId = el.getAttribute("data-testid") || "";
      const type = el.getAttribute("type") || "";
      const href = el.getAttribute("href") || "";
      const rect = el.getBoundingClientRect();
      const visible = rect.width > 0 && rect.height > 0 && getComputedStyle(el).visibility !== "hidden";
      if (review) {
        if (!visible || el.disabled || el.getAttribute("aria-disabled")==="true" ||
            ["password", "hidden", "file"].includes(type.toLowerCase())) continue;
        // 仅使用控件可访问名称。不采集链接地址、表单值、页面正文和容器内文本。
        const label = ["button","a"].includes(tag) || ["button","link","tab","option","menuitem"].includes(role)
          ? text : "";
        items.push({ tag, role, text:label, aria_label:ariaLabel, placeholder, id, data_testid:dataTestId,
          type, visible:true, disabled:false });
        continue;
      }
      const key = [tag, role, text, ariaLabel, placeholder, name, id, dataTestId, type, href].join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      items.push({ tag, role, text, aria_label: ariaLabel, placeholder, name, id, data_testid: dataTestId, type, href, visible, disabled: Boolean(el.disabled) });
    }
    return { title: review ? "" : document.title || "", url: location.href, elements: items };
  }, repairReview);
}

async function validateLocators(page, locators, timeoutMs, repairReview=false) {
  const checks = [];
  for (const item of locators || []) {
    const target = item?.target;
    if (!target || typeof target !== "object" || !target.type) continue;
    const check = {
      phase: item.phase || "main",
      index: Number(item.index ?? 0),
      action: item.action || "",
      locator: target,
      status: "not_found",
      match_count: 0,
      visible: false,
    };
    try {
      const match = item.match ?? "unique";
      const index = Number(item.index ?? 0);
      check.match = match;
      check.scope = item.scope || null;
      let locator = resolveLocator(page, target);
      if (item.scope) {
        try {
          const container = await resolveScopeContainer(page, item.scope);
          check.scope_status = "verified";
          locator = container.locator(locator);
        } catch (scopeError) {
          check.scope_status = scopeError?.code === "E2E_002" ? "multiple" : "not_found";
          check.status = check.scope_status;
          check.error = String(scopeError?.message ?? scopeError).slice(0, 300);
          checks.push(check);
          continue;
        }
      }
      try {
        await locator.first().waitFor({ state: "attached", timeout: Math.min(timeoutMs ?? 3000, 3000) });
      } catch {
        // 找不到也继续 count，避免把「超时」误当唯一失败原因
      }
      const count = await locator.count();
      check.match_count = count;
      if (count === 0) {
        check.status = "not_found";
      } else if (match === "unique" && count > 1) {
        check.status = "multiple";
      } else if (match === "nth" && count <= index) {
        check.status = "not_found";
        check.error = `索引越界：共 ${count} 个匹配，index=${index}`;
      } else {
        const chosen = match === "first" ? locator.first() : match === "last" ? locator.last() : match === "nth" ? locator.nth(index) : locator.first();
        const visible = await chosen.isVisible().catch(() => false);
        check.visible = Boolean(visible);
        check.status = visible ? "verified" : "low_confidence";
        if (visible && !repairReview) {
          check.text = await chosen.innerText({ timeout: 1000 }).catch(() => "");
        }
      }
    } catch (error) {
      check.status = "not_found";
      check.error = String(error?.message ?? error).slice(0, 300);
    }
    checks.push(check);
  }
  return checks;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.taskFile) {
    console.error("用法: node probe.mjs --task-file <path> [--result-file <path>]");
    process.exit(2);
  }
  let task;
  try {
    task = JSON.parse(await readFile(args.taskFile, "utf8"));
  } catch (error) {
    console.error(`task 读取失败: ${error.message}`);
    process.exit(2);
  }
  const probe = task.probe || {};
  const config = task.config || {};
  const baseUrl = task.baseUrl;
  if (!baseUrl) {
    console.error("task 缺少 baseUrl");
    process.exit(2);
  }
  const allowOrigins = Array.isArray(task.allowOrigins) && task.allowOrigins.length ? task.allowOrigins : [new URL(baseUrl).origin];
  const resultFile = args.resultFile ?? `${args.taskFile}.result.json`;
  const artifactDir = probe.repairReview ? null : task.artifactDir || null;
  const startedMs = Date.now();
  const result = {
    status: "ERROR",
    page: { url: "", title: "", elements: [], element_count: 0 },
    checks: [],
    screenshot_path: "",
    dom_excerpt: "",
    error: null,
    duration_ms: 0,
  };
  let browser = null;
  let context = null;
  let page = null;
  try {
    const launchOptions = { headless: config.headless ?? true };
    if (launchOptions.headless) launchOptions.channel = config.channel ?? "chromium";
    browser = await chromium.launch(launchOptions);
    context = await browser.newContext({ viewport: config.viewport ?? { width: 1440, height: 900 },
      ...(probe.repairReview ? {javaScriptEnabled:false, serviceWorkers:"block", acceptDownloads:false} : {}) });
    page = await context.newPage();
    const targetUrl = probe.url ? new URL(probe.url, baseUrl).href : baseUrl;
    const origin = new URL(baseUrl).origin;
    if (probe.repairReview && (new URL(targetUrl).origin !== origin || !allowOrigins.includes(origin))) {
      throw new Error("定位检查仅支持原环境页面");
    }
    await attachContextGuard(context, { allowOrigins: probe.repairReview ? [origin] : allowOrigins });
    const staticReview = probe.repairReview
      ? await attachStaticReview(context,targetUrl,origin,config.navigationTimeoutMs ?? 10000)
      : null;
    if (!staticReview) await attachPageGuard(page, { allowOrigins });
    page.setDefaultTimeout(config.timeoutMs ?? 5000);
    page.setDefaultNavigationTimeout(config.navigationTimeoutMs ?? 10000);
    stdout({ type: "probe_started", url: probe.repairReview ? "" : probe.url || "/" });
    const response = await page.goto(targetUrl, { waitUntil: probe.repairReview ? "load" : "domcontentloaded" });
    if (probe.repairReview && (!response?.ok() || response.url()!==targetUrl || response.request().redirectedFrom())) {
      throw new Error("页面不可用或发生跳转");
    }
    if (staticReview) await staticReview(page);
    else await page.waitForTimeout(250);
    const inventory = await collectInventory(page, probe.repairReview);
    result.page = { ...inventory, element_count: inventory.elements.length };
    result.checks = await validateLocators(page, probe.locators || [], config.timeoutMs ?? 5000, probe.repairReview);
    if (staticReview) await staticReview(page);
    const failed = result.checks.some((check) => check.status !== "verified");
    result.status = failed ? "FAILED" : "PASSED";
    if (!probe.repairReview) result.dom_excerpt = await page.evaluate(() => (document.body?.innerText || "").slice(0, 4000)).catch(() => "");
    if (failed && artifactDir) result.screenshot_path = await saveScreenshot(page, artifactDir, "probe-failure.png");
  } catch (error) {
    result.status = "ERROR";
    result.error = probe.repairReview ? "页面检查未完成" : String(error?.message ?? error).slice(0, 500);
    if (probe.repairReview) {
      result.page = { url: "", title: "", elements: [], element_count: 0 };
      result.checks = [];
    } else if (page) {
      result.page.url = page.url();
      result.page.title = await page.title().catch(() => "");
      if (!probe.repairReview) result.dom_excerpt = await page.evaluate(() => (document.body?.innerText || "").slice(0, 4000)).catch(() => "");
      if (artifactDir) result.screenshot_path = await saveScreenshot(page, artifactDir, "probe-error.png");
    }
  } finally {
    try { if (context) await context.close(); } catch { /* ignore */ }
    try { if (browser) await browser.close(); } catch { /* ignore */ }
  }
  result.duration_ms = Date.now() - startedMs;
  await writeFile(resultFile, JSON.stringify(result, null, 2));
  stdout({ type: "probe_done", status: result.status, checked: result.checks.length, resultFile });
  process.exitCode = 0;
}

main();
