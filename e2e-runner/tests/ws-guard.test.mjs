// H6 验证：routeWebSocket 在当前稳定版（1.65.x）的可用性与拦截能力。
// 无第三方依赖的最小 WS 服务（node:http upgrade + SHA1 握手）用于实测。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { chromium } from "playwright";
import { startMockServer, stopMockServer } from "./helpers.mjs";

function createWsEchoServer() {
  const server = createServer();
  server.on("upgrade", (request, socket) => {
    const key = request.headers["sec-websocket-key"] ?? "";
    const accept = createHash("sha1")
      .update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`)
      .digest("base64");
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n" +
        "Upgrade: websocket\r\nConnection: Upgrade\r\n" +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
    );
    socket.on("data", (data) => socket.write(data));
  });
  return server;
}

let mock;
let wsServer;
let wsPort;
let browser;

before(async () => {
  mock = await startMockServer();
  wsServer = createWsEchoServer();
  await new Promise((resolve) => wsServer.listen(0, "127.0.0.1", resolve));
  wsPort = wsServer.address().port;
  browser = await chromium.launch({ headless: true, channel: "chromium" });
});

after(async () => {
  await browser?.close();
  await new Promise((resolve) => wsServer.close(resolve));
  await stopMockServer(mock.server);
});

test("routeWebSocket：页面发起的 WS 连接可被拦截", async () => {
  assert.equal(typeof browser.newPage, "function");
  const page = await browser.newPage();
  let intercepted = 0;
  await page.routeWebSocket(`ws://127.0.0.1:${wsPort}/**`, (route) => {
    intercepted += 1;
    route.close().catch(() => {});
  });

  await page.goto(`${mock.baseUrl}/login`);
  const outcome = await page.evaluate(
    (url) =>
      new Promise((resolve) => {
        const socket = new WebSocket(url);
        socket.onopen = () => {
          socket.close();
          resolve("opened");
        };
        socket.onerror = () => resolve("error");
        socket.onclose = () => resolve("closed");
      }),
    `ws://127.0.0.1:${wsPort}/`,
  );
  assert.equal(intercepted, 1, "routeWebSocket 应拦截页面发起的 WS 连接");
  assert.notEqual(outcome, undefined);
  await page.close();
});
