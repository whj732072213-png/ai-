import { createMockServer } from "../src/mock-server.mjs";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";

// 浏览器统一从工程内 .pw-browsers 解析（不依赖全局缓存；见 docs/plans/35 轮次 1）
export const BROWSERS_PATH = fileURLToPath(new URL("../.pw-browsers", import.meta.url));
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH ?? BROWSERS_PATH;

export async function startMockServer() {
  const server = createMockServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return { server, baseUrl: `http://127.0.0.1:${server.address().port}` };
}

export async function stopMockServer(server) {
  await new Promise((resolve) => server.close(resolve));
}

/** 最小 WebSocket echo 服务（node:http upgrade + SHA1 握手，零依赖）。 */
export function createWsEchoServer() {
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

export async function startWsServer(server) {
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return server.address().port;
}
