// 网络守卫：浏览器层全流量拦截（镜像 backend/app/core/url_guard.py 的策略常量）。
// 覆盖：导航/重定向（context.route 对每条请求生效，重定向链的每一跳都会重新进入）、
// 子资源、弹窗（新 page 直接关闭）、WebSocket（page.routeWebSocket）。
// 策略：环境显式 allowlist（origin 级）；云元数据主机无条件封禁；不开全局私网开关。
import { E2EError } from "./schema.mjs";

// 与 url_guard.py METADATA_HOSTS 保持一致
export const METADATA_HOSTS = new Set([
  "169.254.169.254",
  "metadata.google.internal",
  "metadata",
  "100.100.100.200",
]);

function safeUrl(raw) {
  try {
    return new URL(raw);
  } catch {
    return null;
  }
}

function allowedHostPorts(allowOrigins) {
  const set = new Set();
  for (const origin of allowOrigins) {
    const url = safeUrl(origin);
    if (!url) continue;
    const port = url.port || (url.protocol === "https:" || url.protocol === "wss:" ? "443" : "80");
    set.add(`${url.hostname.toLowerCase()}:${port}`);
  }
  return set;
}

/** 纯函数：判断一个 URL 是否被允许（便于单测）。 */
export function decideAllow(rawUrl, allowOrigins) {
  const url = safeUrl(rawUrl);
  if (!url) return { allowed: false, reason: "invalid_url" };
  const protocol = url.protocol;
  if (protocol === "about:" || protocol === "data:" || protocol === "blob:") {
    return { allowed: true };
  }
  if (protocol !== "http:" && protocol !== "https:" && protocol !== "ws:" && protocol !== "wss:") {
    return { allowed: false, reason: "unsupported_protocol" };
  }
  if (METADATA_HOSTS.has(url.hostname.toLowerCase())) {
    return { allowed: false, reason: "metadata_host" };
  }
  if (protocol === "ws:" || protocol === "wss:") {
    // WebSocket 按 host:port 匹配（协议族不同，origin 不相等）
    const port = url.port || (protocol === "wss:" ? "443" : "80");
    if (allowedHostPorts(allowOrigins).has(`${url.hostname.toLowerCase()}:${port}`)) {
      return { allowed: true };
    }
    return { allowed: false, reason: "origin_not_allowed", origin: url.origin };
  }
  if (allowOrigins.includes(url.origin)) {
    return { allowed: true };
  }
  return { allowed: false, reason: "origin_not_allowed", origin: url.origin };
}

/** 挂到 BrowserContext：拦截 http/https 请求 + 关闭未经允许的弹窗。 */
export async function attachContextGuard(context, { allowOrigins, onBlock } = {}) {
  const record = (kind, url, reason) => {
    if (typeof onBlock === "function") onBlock({ kind, url, reason });
  };

  // 注意：route.continue() 之后的服务端重定向不会再次进入路由（实测：302 到未授权域会穿透，
  // 仅子资源被拦），因此这里用 route.fetch({ maxRedirects: 0 }) 显式检查 3xx Location：
  // - 重定向目标未授权：导航请求直接中止（goto 抛错 → E2E_008），子资源返回 403 占位；
  // - 重定向目标授权：原样 fulfill 302，浏览器继续跟随，下一跳请求会重新进入路由。
  const handleRoute = async (route) => {
    try {
      const request = route.request();
      const decision = decideAllow(request.url(), allowOrigins);
      if (!decision.allowed) {
        record("request", request.url(), decision.reason);
        return await route.abort("blockedbyclient");
      }
      let response;
      try {
        response = await route.fetch({ maxRedirects: 0 });
      } catch {
        return await route.abort();
      }
      const status = response.status();
      if (status >= 300 && status < 400) {
        const location = response.headers()["location"];
        if (location) {
          const target = new URL(location, request.url()).href;
          const targetDecision = decideAllow(target, allowOrigins);
          if (!targetDecision.allowed) {
            record("redirect", target, targetDecision.reason);
            if (request.isNavigationRequest()) return await route.abort("blockedbyclient");
            return await route.fulfill({ status: 403, contentType: "text/plain; charset=utf-8", body: "Blocked by network guard" });
          }
        }
      }
      return await route.fulfill({ response });
    } catch {
      // 浏览器关闭瞬间的竞态：吞掉，避免未处理拒绝拖垮 Runner 进程
      try {
        await route.abort();
      } catch {
        /* ignore */
      }
    }
  };

  // 注册是异步的（高负载下偶发拒绝）：await + 三次退避重试；仍失败则 fail-closed（抛 E2E_010）。
  // 安全组件不允许静默降级为「无守卫执行」。
  let lastError = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await context.route("**/*", handleRoute);
      lastError = null;
      break;
    } catch (error) {
      lastError = error;
      if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, 300));
    }
  }
  if (lastError) throw new E2EError("E2E_010", `网络守卫挂载失败（context.route）: ${lastError.message}`);

  // 弹窗/新标签：一律关闭并记录（M0 不支持多页执行）。
  // 受控清理需要内部新开页面：通过 allowNextPage() 放行一次，避免被弹窗守卫误关。
  let allowNextPage = false;
  context.on("page", (page) => {
    if (allowNextPage) {
      allowNextPage = false;
      return;
    }
    record("popup", page.url(), "popup_blocked");
    page.close().catch(() => {});
  });
  return {
    allowNextPage() {
      allowNextPage = true;
    },
    cancelAllowNextPage() {
      allowNextPage = false;
    },
  };
}

/** 挂到 Page：拦截 WebSocket + 采集（采集器由调用方传入）。 */
export async function attachPageGuard(page, { allowOrigins, onBlock } = {}) {
  const record = (kind, url, reason) => {
    if (typeof onBlock === "function") onBlock({ kind, url, reason });
  };

  let lastError = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.routeWebSocket(/^ws/, (wsRoute) => {
        const decision = decideAllow(wsRoute.url(), allowOrigins);
        if (decision.allowed) return wsRoute.connectToServer();
        record("websocket", wsRoute.url(), decision.reason);
        return wsRoute.close().catch(() => {});
      });
      lastError = null;
      break;
    } catch (error) {
      lastError = error;
      if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, 300));
    }
  }
  if (lastError) throw new E2EError("E2E_010", `网络守卫挂载失败（routeWebSocket）: ${lastError.message}`);
}

/** 校验 allowOrigins 配置合法（环境配置层预校验的兜底）。 */
export function validateAllowOrigins(allowOrigins) {
  if (!Array.isArray(allowOrigins) || allowOrigins.length === 0) {
    throw new E2EError("E2E_011", "缺少网络 allowlist（allowOrigins 不能为空）");
  }
  for (const origin of allowOrigins) {
    const url = safeUrl(origin);
    if (!url || (url.protocol !== "http:" && url.protocol !== "https:")) {
      throw new E2EError("E2E_011", `非法 allowlist 条目: ${origin}`);
    }
  }
}
