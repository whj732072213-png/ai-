// 仓库级 Node 版本预检（唯一 Node 版本策略入口）：
// - 前端构建：Vite 6 / vue-tsc / scripts（check-job/project/execution-contract、check-ui-terms、
//   check-status-vocab 等）使用 import.meta.dirname；该 API 自 Node 20.11.0 起可用（Node 21.2.0 亦有，
//   但 Node 21 非 LTS 且 Vite 6 不支持，故最低支持范围定为 20.11+（20.x）或 ≥22.0.0）。
// - e2e-runner：Playwright >=20；`node --test-concurrency` 自 Node 20.10.0 起可用。
// - 后端契约测试/质量入口：通过 `--json` 复用本脚本的版本判定。
// - npm：frontend lockfile v3、e2e-runner lockfile v2（npm 10 兼容），脚本按 npm >=10 验证；Node 20.11 自带 npm 10.2.4。
//
// 约束：本脚本自身必须能在 Node 16 上运行——不使用 import.meta.dirname、顶层 await、
// String.replaceAll、Array.prototype.at 等较新 API（import.meta.url 可用）。
// 版本注入：测试可用 CHECK_NODE_VERSION_FORCE=vX.Y.Z 覆盖 process.version，仅用于验证策略/提示。
import { fileURLToPath } from "node:url";

export const MIN_MAJOR = 20;
export const MIN_MINOR = 11;
export const MIN_PATCH = 0;
export const MIN_VERSION = `${MIN_MAJOR}.${MIN_MINOR}.${MIN_PATCH}`;
export const NODE_RANGE = "^20.11.0 || >=22.0.0";
export const MIN_RULE = "Node 20.11+（20.x）或 ≥22.0.0；Node 21 非 LTS 且 Vite 6 不支持";

const REMEDY =
  "请切换到 Node 20.11+（20.x）或 22+ LTS，并确保 node 与 npm 来自同一套安装：" +
  "例如 `nvm use 22`，或把 Node 22 的 bin 目录放到 PATH 前面（如 `export PATH=\"<node22-bin>:$PATH\"`）；" +
  "然后运行 `node --version`、`npm --version` 与 `backend/.venv/bin/python scripts/check-runtime-env.py` 复验。" +
  "不要混用不同版本的 Node/npm。";

const USAGE =
  "用法: node scripts/check-node-version.mjs [--json] [--help]\n" +
  "  --json   输出机器可读 JSON（含 current/minimum/range/nodePath/reason/remedy/message）\n" +
  "  --help   显示本用法\n" +
  "环境变量 CHECK_NODE_VERSION_FORCE 仅用于测试版本策略（不用于日常运行）。";

/** 解析 "v16.20.2" / "20.11" / "22.18.0" → {major,minor,patch,raw}；失败返回 null。 */
export function parseNodeVersion(version) {
  const raw = String(version ?? "").trim();
  const match = /^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?/.exec(raw);
  if (!match) return null;
  return {
    major: Number(match[1]),
    minor: Number(match[2] ?? 0),
    patch: Number(match[3] ?? 0),
    raw,
  };
}

/** 解析 "v16.20.2" / "16.20.2" → 16；解析失败返回 null。（保留旧导出，兼容既有调用） */
export function parseNodeMajor(version) {
  const parsed = parseNodeVersion(version);
  return parsed ? parsed.major : null;
}

/** 版本策略：20.11+（20.x）或 ≥22.0.0；Node 21 明确拒绝。 */
export function isSupportedNodeVersion(version) {
  const parsed = parseNodeVersion(version);
  if (!parsed) return false;
  if (parsed.major === 20) return parsed.minor >= MIN_MINOR;
  return parsed.major >= 22;
}

/** 返回 { ok, current, minimum, range, rule, nodePath, reason, remedy, message }。 */
export function checkNodeVersion(currentVersion = process.version) {
  const display = String(currentVersion ?? "").trim() || "未知";
  const parsed = parseNodeVersion(currentVersion);
  const base = {
    current: display,
    minimum: MIN_VERSION,
    range: NODE_RANGE,
    rule: MIN_RULE,
    nodePath: process.execPath,
  };
  if (!parsed) {
    const reason = `无法解析当前 Node 版本「${display}」。`;
    return {
      ...base,
      ok: false,
      reason,
      remedy: REMEDY,
      message: `当前 Node 版本无法解析（${display}），最低要求 Node ≥ ${MIN_VERSION}（${MIN_RULE}）。${reason}${REMEDY}`,
    };
  }
  if (isSupportedNodeVersion(currentVersion)) {
    return { ...base, ok: true, reason: "", remedy: "", message: "" };
  }
  let reason;
  if (parsed.major < MIN_MAJOR) {
    reason =
      `当前 Node ${display} 低于最低要求；契约检查器/前端脚本使用 import.meta.dirname（Node 20.11.0 起可用），` +
      "e2e-runner 使用 --test-concurrency（Node 20.10.0 起可用）。";
  } else if (parsed.major === 20) {
    reason =
      `当前 Node ${display} 低于 20.11.0；契约检查器与前端脚本使用 import.meta.dirname（Node 20.11.0 起可用）。`;
  } else if (parsed.major === 21) {
    reason = `当前 Node ${display} 为非 LTS 的 Node 21；Vite 6/Playwright 工具链不支持，且 Node 21.0/21.1 仍缺 import.meta.dirname。`;
  } else {
    reason = `当前 Node ${display} 不在支持范围（${NODE_RANGE}）。`;
  }
  return {
    ...base,
    ok: false,
    reason,
    remedy: REMEDY,
    message:
      `当前 Node 版本为 ${display}（解析路径：${process.execPath}），最低要求 Node ≥ ${MIN_VERSION}（${MIN_RULE}）。` +
      `${reason}${REMEDY}`,
  };
}

function parseCli(argv) {
  const options = { json: false, help: false };
  for (const arg of argv) {
    if (arg === "--json") {
      options.json = true;
    } else if (arg === "--help" || arg === "-h") {
      options.help = true;
    } else {
      console.error(`${USAGE}\n错误：未知参数 ${arg}`);
      process.exit(2);
    }
  }
  return options;
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1];

if (isMain) {
  const options = parseCli(process.argv.slice(2));
  if (options.help) {
    console.log(USAGE);
    process.exit(0);
  }
  const version = process.env.CHECK_NODE_VERSION_FORCE ?? process.version;
  const result = checkNodeVersion(version);
  if (options.json) {
    console.log(JSON.stringify(result));
    process.exit(result.ok ? 0 : 1);
  }
  if (!result.ok) {
    console.error("[Node 版本预检失败]");
    console.error(`当前：${result.current}`);
    console.error(`解析路径：${process.execPath}`);
    console.error(`最低要求：Node ≥ ${MIN_VERSION}（${MIN_RULE}）`);
    console.error(`原因：${result.reason}`);
    console.error(`解决办法：${result.remedy}`);
    process.exit(1);
  }
  console.error(`[Node 版本预检通过] ${process.version}（解析路径：${process.execPath}；最低要求 Node ≥ ${MIN_VERSION}）`);
}
