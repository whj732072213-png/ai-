// 契约检查公共核心：CLI 参数解析与路径显示（语义与 A2 两检查器原实现一致）。
// 业务检查器传入自己的 usageError 与默认路径，不在此内置业务路径/提示文案。
import { relative, resolve } from "node:path";

/**
 * 解析契约检查通用参数：--contract / --source / --openapi / --help/-h。
 * defaults: { contract, source }；usageError(message) 由检查器提供（输出 USAGE 并 exit 2）。
 */
export function parseContractCli(argv, { defaults, usageError }) {
  const options = {
    contract: defaults.contract,
    source: defaults.source,
    openapi: null,
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--help" || arg === "-h") {
      options.help = true;
      continue;
    }
    if (arg === "--contract" || arg === "--source" || arg === "--openapi") {
      const value = argv[i + 1];
      if (value === undefined || value === "" || value.startsWith("--")) usageError(`参数 ${arg} 缺少路径`);
      i += 1;
      options[arg.slice(2)] = resolve(process.cwd(), value);
      continue;
    }
    usageError(`未知参数：${arg}`);
  }
  return options;
}

/** 相对 cwd 显示路径；跨目录/绝对路径时保持绝对路径（与 A2 原行为一致）。 */
export function displayPath(path) {
  const rel = relative(process.cwd(), path);
  return rel && !rel.startsWith("..") && !rel.startsWith("/") ? rel : path;
}
