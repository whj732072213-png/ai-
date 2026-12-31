// 证据采集：Console / PageError / 网络失败与 ≥400 响应 / 守卫拦截事件。
// 脱敏：网络事件只记录 URL/状态/失败原因，不记录请求头；如需记录头，先经 scrubHeaders。
const MAX_EVENTS = 200;

export function createEvents() {
  return { console: [], pageErrors: [], network: [], guardBlocks: [] };
}

function push(bucket, value) {
  if (bucket.length < MAX_EVENTS) bucket.push(value);
}

/** 敏感头脱敏（Authorization/Cookie 等整值替换），纯函数便于单测。 */
export function scrubHeaders(headers = {}) {
  const out = {};
  for (const [key, value] of Object.entries(headers)) {
    const lower = key.toLowerCase();
    if (
      lower === "authorization" ||
      lower === "cookie" ||
      lower === "set-cookie" ||
      lower === "x-api-key" ||
      lower.includes("token") ||
      lower.includes("secret") ||
      lower.includes("password")
    ) {
      out[key] = "***";
    } else {
      out[key] = value;
    }
  }
  return out;
}

/** 挂到 Page：采集 console/pageerror/requestfailed/response>=400。 */
export function attachEventCollectors(page, events) {
  page.on("console", (message) => {
    push(events.console, { type: message.type(), text: message.text() });
  });
  page.on("pageerror", (error) => {
    push(events.pageErrors, String(error?.stack ?? error));
  });
  page.on("requestfailed", (request) => {
    push(events.network, {
      kind: "request_failed",
      url: request.url(),
      failure: request.failure()?.errorText ?? "",
    });
  });
  page.on("response", (response) => {
    if (response.status() >= 400) {
      push(events.network, { kind: "http_error", status: response.status(), url: response.url() });
    }
  });
}
