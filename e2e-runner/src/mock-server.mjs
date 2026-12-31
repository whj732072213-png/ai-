import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const SITE = join(HERE, "mock-site");
const PAGES = new Set([
  "login", "form", "list", "dialog", "status", "faults", "js-error", "ws-page", "api-fetch",
  "subresource", "popup", "delayed", "secure",
  // 阶段 1 基准页（docs/plans/49 T1.0 / 独立评审 §8.1）：同名按钮/双弹窗/多行表格/卡片嵌套/条件弹窗/动态列表
  "buttons", "dialogs", "table", "cards", "conditional-dialog", "dynamic-list",
  // 外部验证引擎兜底基准页（自定义下拉组件 + 遮罩拦截按钮）
  "fallbacks",
]);

export function createMockServer() {
  return createServer(async (request, response) => {
    const pathname = new URL(request.url ?? "/", "http://127.0.0.1").pathname;

    // 故障注入用动态路由
    if (pathname === "/api/data") {
      response.writeHead(500, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
      response.end(JSON.stringify({ code: 500, message: "mock internal error" }));
      return;
    }
    if (pathname === "/hang") {
      // 永不响应（导航/步骤超时注入）；socket 关闭时不再处理
      request.socket.on("close", () => {});
      return;
    }
    if (pathname === "/redirect-evil") {
      response.writeHead(302, { location: "http://example.com/evil" });
      response.end();
      return;
    }

    const page = pathname === "/" ? "index" : pathname.slice(1);
    if (page !== "index" && !PAGES.has(page)) {
      response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
      response.end("Not found");
      return;
    }
    try {
      const body = await readFile(join(SITE, `${page}.html`));
      response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      response.end(body);
    } catch (error) {
      response.writeHead(500, { "content-type": "text/plain; charset=utf-8" });
      response.end(error.message);
    }
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const port = Number(process.env.E2E_MOCK_PORT ?? 4173);
  const server = createMockServer();
  server.listen(port, "127.0.0.1", () => process.stdout.write(`Mock site: http://127.0.0.1:${port}\n`));
  const close = () => server.close(() => process.exit(0));
  process.on("SIGINT", close);
  process.on("SIGTERM", close);
}
