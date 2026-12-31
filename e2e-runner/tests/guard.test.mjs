import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { decideAllow, METADATA_HOSTS, validateAllowOrigins } from "../src/guard.mjs";
import { runScenario } from "../src/runner.mjs";
import { startMockServer, stopMockServer, createWsEchoServer, startWsServer } from "./helpers.mjs";
import { E2EError } from "../src/schema.mjs";

// ---------- 纯函数：allow 决策 ----------

test("decideAllow：allowlist 内 origin 放行", () => {
  assert.deepEqual(decideAllow("http://127.0.0.1:4173/login", ["http://127.0.0.1:4173"]).allowed, true);
});

test("decideAllow：未授权 origin 拒绝并给出原因", () => {
  const decision = decideAllow("http://example.com/x", ["http://127.0.0.1:4173"]);
  assert.equal(decision.allowed, false);
  assert.equal(decision.reason, "origin_not_allowed");
});

test("decideAllow：云元数据主机无条件拒绝（即使显式 allow）", () => {
  const decision = decideAllow("http://169.254.169.254/latest/meta-data", ["http://169.254.169.254"]);
  assert.equal(decision.allowed, false);
  assert.equal(decision.reason, "metadata_host");
  assert.ok(METADATA_HOSTS.has("metadata.google.internal"));
});

test("decideAllow：about:/data:/blob: 放行（子资源内部协议）", () => {
  assert.equal(decideAllow("about:blank", []).allowed, true);
  assert.equal(decideAllow("data:text/html,x", []).allowed, true);
});

test("decideAllow：ws/wss 与 http(s) 同规则", () => {
  assert.equal(decideAllow("ws://127.0.0.1:4173/socket", ["http://127.0.0.1:4173"]).allowed, true);
  assert.equal(decideAllow("ws://evil.com/socket", ["http://127.0.0.1:4173"]).allowed, false);
});

test("decideAllow：非 http/https/ws 协议拒绝", () => {
  assert.equal(decideAllow("file:///etc/passwd", []).allowed, false);
  assert.equal(decideAllow("ftp://x/", []).allowed, false);
});

test("validateAllowOrigins：空/非法条目 → E2E_011", () => {
  assert.throws(() => validateAllowOrigins([]), (e) => e instanceof E2EError && e.code === "E2E_011");
  assert.throws(() => validateAllowOrigins(["not-a-url"]), (e) => e instanceof E2EError && e.code === "E2E_011");
  assert.doesNotThrow(() => validateAllowOrigins(["http://127.0.0.1:4173"]));
});

// ---------- 集成：守卫在真实浏览器中生效 ----------

let server;
let baseUrl;
let wsServer;
let wsPort;

before(async () => {
  ({ server, baseUrl } = await startMockServer());
  wsServer = createWsEchoServer();
  wsPort = await startWsServer(wsServer);
});

after(async () => {
  await new Promise((resolve) => wsServer.close(resolve));
  await stopMockServer(server);
});

test("重定向到未授权域名被拦截（导航失败 E2E_008 + guardBlocks 记录）", async () => {
  const result = await runScenario(
    { name: "redirect-block", steps: [{ action: "navigate", url: "/redirect-evil" }] },
    { baseUrl, headless: true, allowOrigins: [baseUrl] },
  );
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_008");
  assert.ok(result.events.guardBlocks.some((b) => b.url.includes("example.com") && b.reason === "origin_not_allowed"));
});

test("子资源请求到未授权域名被拦截（页面照常加载，guardBlocks 记录）", async () => {
  const result = await runScenario(
    {
      name: "subresource-block",
      steps: [
        { action: "navigate", url: "/subresource" },
        { action: "assert_text", target: { type: "text", name: "页面已加载" }, expected: "页面已加载" },
      ],
    },
    { baseUrl, headless: true, allowOrigins: [baseUrl] },
  );
  assert.equal(result.status, "PASSED");
  assert.ok(
    result.events.guardBlocks.some((b) => b.kind === "request" && b.url.includes("example.com") && b.reason === "origin_not_allowed"),
    "应记录被拦截的未授权子资源请求",
  );
});

test("弹窗（window.open 新页）被关闭并记录", async () => {
  const result = await runScenario(
    {
      name: "popup-block",
      steps: [
        { action: "navigate", url: "/popup" },
        { action: "click", target: { type: "role", role: "button", name: "打开弹窗" } },
        { action: "assert_text", target: { type: "text", name: "页面已加载" }, expected: "页面已加载" },
      ],
    },
    { baseUrl, headless: true, allowOrigins: [baseUrl] },
  );
  assert.equal(result.status, "PASSED");
  assert.ok(result.events.guardBlocks.some((b) => b.kind === "popup" && b.reason === "popup_blocked"), "应记录被关闭的弹窗");
});

test("未授权 WebSocket 被拦截（guardBlocks 记录 websocket 事件）", async () => {
  const result = await runScenario(
    {
      name: "ws-block",
      steps: [
        { action: "navigate", url: `/ws-page?target=ws%3A%2F%2F127.0.0.1%3A${wsPort}%2Fsocket` },
        { action: "assert_text", target: { type: "text", name: "页面已加载" }, expected: "页面已加载" },
      ],
    },
    { baseUrl, headless: true, allowOrigins: [baseUrl] },
  );
  assert.equal(result.status, "PASSED");
  assert.ok(
    result.events.guardBlocks.some((b) => b.kind === "websocket" && b.reason === "origin_not_allowed"),
    "应记录被拦截的 WS 事件",
  );
});

test("导航到 allowlist 外目标被步骤层拒绝（E2E_011）", async () => {
  const result = await runScenario(
    { name: "nav-outside", steps: [{ action: "navigate", url: "http://example.com/" }] },
    { baseUrl, headless: true, allowOrigins: [baseUrl] },
  );
  assert.equal(result.status, "ERROR");
  assert.equal(result.error.code, "E2E_011");
});
