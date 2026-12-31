// N0 夜间隔离保护：既有评测浏览器/演示脚本的目标守卫。
// 默认只允许 loopback、拒绝生产端口 8000；写操作脚本还必须显式设置 opt-in 环境变量。
// 目的：无人值守时即使误传 BASE/环境变量，也不会把写操作/演示打到正式平台。
export function assertLoopbackNonProductionTarget(base, { label = "脚本", optInEnv = null } = {}) {
  let url;
  try {
    url = new URL(String(base || ""));
  } catch {
    throw new Error(`${label} 拒绝运行：BASE 不是合法 URL：${JSON.stringify(base)}`);
  }
  const host = url.hostname;
  const allowedHosts = new Set(["127.0.0.1", "localhost", "::1"]);
  if (!allowedHosts.has(host)) {
    throw new Error(`${label} 拒绝运行：BASE 必须为 loopback（127.0.0.1/localhost/::1），实际 host=${host}`);
  }
  const port = url.port ? Number(url.port) : url.protocol === "https:" ? 443 : 80;
  if (port === 8000) {
    throw new Error(`${label} 拒绝运行：禁止指向正式平台端口 8000；请使用隔离沙箱/临时端口。`);
  }
  if (optInEnv && process.env[optInEnv] !== "1") {
    throw new Error(
      `${label} 拒绝运行：该脚本会写入数据/调用真实模型，必须显式设置 ${optInEnv}=1 并确认目标是隔离沙箱后再运行。`,
    );
  }
  return { url, port };
}

export function runGuarded(label, base, options, main) {
  try {
    assertLoopbackNonProductionTarget(base, { label, ...options });
  } catch (error) {
    console.error(String(error?.message || error));
    process.exit(2);
  }
  Promise.resolve(main()).catch((error) => {
    console.error(`${label} 执行失败：${error?.stack || error}`);
    process.exit(1);
  });
}
