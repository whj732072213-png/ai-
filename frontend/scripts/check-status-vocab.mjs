// 构建期静态检查（方案 60 §5.5 / F2 防复发门禁）：状态词汇与映射覆盖。
//
// 背景：方案 60 要求工作台「活跃/终态只消费 status_norm」，且后端新增 job 类型 /
// 审核 target_type / action 时，DashboardView 的映射必须同步覆盖，避免再次出现
// 「前端维护 raw terminal 集合」或「新任务类型落成英文码/错误路由」。
//
// 检查内容：
//   1) 从 backend/app 全量源码静态提取：
//      - job 类型：`job_type="..."`、`job_type == "..."`、`AiJob(type="...")`
//        （即 create_job 调用点 + _spawn_runner 分支 + requirement_analysis）；
//      - 审核词汇：只解析 `app.core.audit.record` 的调用点（record_review / audit_record 等别名），
//        提取 `target_type=` 与 `action=` 字面量；支持：
//          - 条件表达式（`"resplit_reopen" if ... else "resplit"`）→ 取全部字面量；
//          - `target_type=target_key` → 从全量 `target_key="..."` 调用点解析；
//          - `action=payload.action` / `action=action` → 从「approve/reject」校验元组解析；
//          - `target_type=f"e2e_{asset_type.rstrip('s')}"` → 从 `_OWNERSHIP_MODELS` 键解析。
//        只扫描 audit 调用点，避免把 Evidence.target_type、E2EDraftStep(action=...)、
//        argparse `action="store_true"` 等非 ReviewRecord 词汇误当审计词汇。
//   2) 断言 DashboardView.vue 的四个顶层常量块（与 fe-dashboard 约定，逐键一行）覆盖上述全集：
//      `JOB_TYPE_LABELS`、`JOB_TYPE_ROUTES`、`TARGET_TYPE_LABELS`、`ACTION_LABELS`；
//      仅从常量对象字面量提取 key（注释/正文里出现字符串不算通过），并要求映射值为非空
//      中文字面量（不能等于原码，避免 `foo: "foo"` 式空映射混过）。
//   3) 状态口径：`status_norm` 必须出现在 `frontend/src/api/jobs.ts` 与 `DashboardView.vue`；
//      DashboardView 不得再出现 raw 任务状态判定：
//        - `job.status` / `snap.status`（应读 `status_norm`）；
//        - `terminal*` 集合或含 raw 别名（succeeded / partial_succeeded / queued）的 `new Set`；
//        - 含 2 个以上终态规范值的 `new Set`（终态应「不在 ACTIVE_JOB_NORMS 且非 stalled」）；
//        - `ACTIVE_JOB_NORMS` 只允许 pending / running / retrying（快照里旧 Dashboard 用
//          `terminal.has(snap.status)` 对比 raw status，是本次要防的复发模式）。
//   4) 失败时打印缺失项并以非 0 退出；通过时打印覆盖数量。
//
// 用法（在 frontend/ 下）：
//   node scripts/check-status-vocab.mjs            # 构建期检查（npm run check:status-vocab）
//   node scripts/check-status-vocab.mjs --list     # 只打印从后端提取到的词汇全集（排查用）
//   node scripts/check-status-vocab.mjs --dashboard <path-to-DashboardView.vue>
//   node scripts/check-status-vocab.mjs --backend <path-to-backend/app>
//
// 负向自测（验证脚本确实会失败，不改动仓库文件）：
//   # 1) 删掉一个 job 类型映射 → 必须报「缺少 job 类型映射」并非 0 退出
//   grep -v '^[[:space:]]*e2e_case_draft:' src/views/DashboardView.vue > /tmp/DashboardView.neg.vue
//   node scripts/check-status-vocab.mjs --dashboard /tmp/DashboardView.neg.vue; echo "exit=$?"
//   # 2) 改回 raw terminal 集合 → 必须报「raw terminal / terminal 集合」并非 0 退出
//   sed 's/const ACTIVE_JOB_NORMS = new Set(\[/const terminal = new Set(["completed", "failed", /' \
//     src/views/DashboardView.vue > /tmp/DashboardView.neg3.vue
//   node scripts/check-status-vocab.mjs --dashboard /tmp/DashboardView.neg3.vue; echo "exit=$?"
//   # 3) 后端新增 job 类型但 Dashboard 未映射 → 用临时后端副本模拟（不碰真实后端）：
//   rm -rf /tmp/backend-neg && cp -R ../backend/app /tmp/backend-neg
//   printf '\n_neg_probe = dict(job_type="new_kind")\n' >> /tmp/backend-neg/api/routes.py
//   node scripts/check-status-vocab.mjs --backend /tmp/backend-neg; echo "exit=$?"
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const frontendRoot = resolve(import.meta.dirname, "..");
const repoRoot = resolve(frontendRoot, "..");

function argValue(flag, fallback) {
  const idx = process.argv.indexOf(flag);
  if (idx < 0) return fallback;
  const raw = process.argv[idx + 1];
  if (!raw) {
    console.error(`参数 ${flag} 缺少路径`);
    process.exit(2);
  }
  return resolve(process.cwd(), raw);
}

const listOnly = process.argv.includes("--list");
const backendDir = argValue("--backend", join(repoRoot, "backend", "app"));
const dashboardFile = argValue("--dashboard", join(frontendRoot, "src", "views", "DashboardView.vue"));
const jobsApiFile = join(frontendRoot, "src", "api", "jobs.ts");

// 规范活跃状态（与 backend/app/core/jobs.py CANONICAL_STATUSES 对应；终态不在此集合）
const ACTIVE_JOB_NORMS = new Set(["pending", "running", "retrying"]);
// 旧 raw 任务状态别名（jobs.py _STATUS_ALIASES）——前端不应该再拿它们做状态判定
const RAW_JOB_ALIASES = new Set(["succeeded", "partial_succeeded", "queued"]);
// 规范终态（用于识别「疑似终态集合」；正常实现只用活跃集合 + 非活跃即终态）
const TERMINAL_JOB_NORMS = new Set(["completed", "partial_success", "failed", "cancelled", "stalled"]);

// ---------------------------------------------------------------------------
// 通用工具
// ---------------------------------------------------------------------------

function walkFiles(dir, ext) {
  const out = [];
  const visit = (current) => {
    for (const name of readdirSync(current).sort()) {
      const full = join(current, name);
      if (statSync(full).isDirectory()) visit(full);
      else if (name.endsWith(ext)) out.push(full);
    }
  };
  visit(dir);
  return out;
}

function lineOf(source, index) {
  return source.slice(0, index).split("\n").length;
}

/** 去掉 Python 注释（保留字符串与换行，行号不变），避免注释里的 record_review(...) 被当成调用。 */
function stripPythonComments(source) {
  let out = "";
  let i = 0;
  let quote = null;
  while (i < source.length) {
    const ch = source[i];
    if (quote) {
      if (ch === "\\") {
        out += ch + (source[i + 1] ?? "");
        i += 2;
        continue;
      }
      if (source.startsWith(quote, i)) {
        out += quote;
        i += quote.length;
        quote = null;
        continue;
      }
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "#") {
      while (i < source.length && source[i] !== "\n") i += 1;
      continue;
    }
    if (source.startsWith('"""', i) || source.startsWith("'''", i)) {
      quote = source.slice(i, i + 3);
      out += quote;
      i += 3;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      out += ch;
      i += 1;
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

/** 从 open（指向 '('）开始找到配对的 ')'，跳过字符串内的括号；失败返回 -1。 */
function findMatchingParen(source, open) {
  let depth = 0;
  let quote = null;
  for (let i = open; i < source.length; i += 1) {
    const ch = source[i];
    if (quote) {
      if (ch === "\\") {
        i += 1;
        continue;
      }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === "(") depth += 1;
    else if (ch === ")") {
      depth -= 1;
      if (depth === 0) return i;
    }
  }
  return -1;
}

/** 按顶层逗号切分函数参数（跳过字符串与嵌套括号）。 */
function splitTopLevelArgs(raw) {
  const parts = [];
  let depth = 0;
  let quote = null;
  let current = "";
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (quote) {
      current += ch;
      if (ch === "\\") {
        current += raw[i + 1] ?? "";
        i += 1;
      } else if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      current += ch;
      continue;
    }
    if (ch === "(" || ch === "[" || ch === "{") depth += 1;
    else if (ch === ")" || ch === "]" || ch === "}") depth -= 1;
    if (ch === "," && depth === 0) {
      parts.push(current);
      current = "";
      continue;
    }
    current += ch;
  }
  if (current.trim()) parts.push(current);
  return parts;
}

/** 解析关键字参数：{ name: expression }（忽略位置参数）。 */
function keywordArgs(raw) {
  const map = new Map();
  for (const part of splitTopLevelArgs(raw)) {
    const match = part.match(/^\s*([A-Za-z_]\w*)\s*=\s*([\s\S]+?)\s*$/);
    if (match) map.set(match[1], match[2]);
  }
  return map;
}

/** 找出某个调用名（已转义正则）的全部调用参数文本。 */
function findCalls(source, callRegex) {
  const calls = [];
  callRegex.lastIndex = 0;
  let match;
  while ((match = callRegex.exec(source)) !== null) {
    const open = source.indexOf("(", match.index + match[0].length - 1);
    if (open < 0) continue;
    const close = findMatchingParen(source, open);
    if (close < 0) continue;
    calls.push({
      index: match.index,
      line: lineOf(source, match.index),
      args: keywordArgs(source.slice(open + 1, close)),
    });
  }
  return calls;
}

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** 提取表达式中所有字符串字面量（非 f-string 场景）。 */
function stringLiterals(expr) {
  return [...expr.matchAll(/"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'/g)].map((m) => m[0].slice(1, -1));
}

function addLocation(map, value, rel, line, kind) {
  if (!map.has(value)) map.set(value, []);
  map.get(value).push(`${rel}:${line}${kind ? ` (${kind})` : ""}`);
}

// ---------------------------------------------------------------------------
// 1) 扫描后端：job 类型与 ReviewRecord 词汇
// ---------------------------------------------------------------------------

const backendFiles = walkFiles(backendDir, ".py").map((file) => ({
  file,
  rel: relative(repoRoot, file),
  source: stripPythonComments(readFileSync(file, "utf8")),
}));

const jobTypes = new Map();
const targetTypes = new Map();
const actionTypes = new Map();
const unresolved = [];

// 1a) 上下文常量：target_key 调用点、approve/reject 校验元组、_OWNERSHIP_MODELS 键
const targetKeyLiterals = new Set();
const reviewActionValidations = new Set();
const ownershipModels = new Set();
for (const { source } of backendFiles) {
  for (const m of source.matchAll(/\btarget_key\s*=\s*["']([a-z][a-z0-9_]*)["']/g)) {
    targetKeyLiterals.add(m[1]);
  }
  for (const m of source.matchAll(/(?:payload\.)?action\s+(?:not\s+)?in\s*\(([^)]*)\)/g)) {
    const lits = stringLiterals(m[1]);
    // 只认「approve/reject 复核动作」校验元组，避免 e2e 步骤 action 等无关集合混入
    if (lits.includes("approve") && lits.includes("reject")) {
      for (const lit of lits) reviewActionValidations.add(lit);
    }
  }
  for (const m of source.matchAll(/_OWNERSHIP_MODELS\s*=\s*\{([\s\S]*?)\n\}/g)) {
    for (const key of m[1].matchAll(/["']([a-z_]+)["']\s*:/g)) ownershipModels.add(key[1]);
  }
}

// 1b) job 类型：job_type="..." / job_type == "..." / AiJob(type="...")
// 提取规则自检计数：若某类规则一条都没命中，说明后端写法变了、脚本需同步适配（不维护第二份手写清单）
const extractStats = { jobCreation: 0, jobSpawnBranch: 0, aiJobCreation: 0, auditCalls: 0 };
for (const { rel, source } of backendFiles) {
  for (const m of source.matchAll(/\bjob_type\s*=\s*["']([a-z][a-z0-9_]*)["']/g)) {
    extractStats.jobCreation += 1;
    addLocation(jobTypes, m[1], rel, lineOf(source, m.index), "job_type=");
  }
  for (const m of source.matchAll(/\bjob_type\s*==\s*["']([a-z][a-z0-9_]*)["']/g)) {
    extractStats.jobSpawnBranch += 1;
    addLocation(jobTypes, m[1], rel, lineOf(source, m.index), "spawn 分支");
  }
  const aiJobCalls = findCalls(source, /\bAiJob\s*\(/g);
  for (const call of aiJobCalls) {
    const typeExpr = call.args.get("type");
    if (!typeExpr) continue;
    const lits = stringLiterals(typeExpr);
    if (lits.length > 0) extractStats.aiJobCreation += 1;
    for (const lit of lits) addLocation(jobTypes, lit, rel, call.line, "AiJob(type=)");
  }
}

// 1c) ReviewRecord 词汇：仅解析 app.core.audit.record 的调用点
function resolveAuditExpr(expr) {
  const e = expr.trim();
  // f-string：支持 `f"e2e_{asset_type.rstrip('s')}"`（归属批量审计），其余动态 f-string 需显式报错
  if (/^f["']/.test(e)) {
    const bodyMatch = e.match(/^f(["'])([\s\S]*)\1$/);
    if (!bodyMatch) return { values: [], unresolved: e };
    const body = bodyMatch[2];
    if (!/\{[^}]*\}/.test(body)) return { values: [body] };
    const ownerMatch = body.match(/^e2e_\{(\w+)\.rstrip\(['"]s['"]\)\}$/);
    if (ownerMatch && ownershipModels.size > 0) {
      return { values: [...ownershipModels].map((key) => `e2e_${key.replace(/s+$/, "")}`) };
    }
    return { values: [], unresolved: e };
  }
  const lits = stringLiterals(e);
  if (lits.length > 0) return { values: lits }; // 含条件表达式：取全部字面量
  if (/^target_key$/.test(e)) return { values: [...targetKeyLiterals] };
  if (/^(?:payload\.)?action$/.test(e)) return { values: [...reviewActionValidations] };
  return { values: [], unresolved: e };
}

for (const { rel, source } of backendFiles) {
  // 识别 `from app.core.audit import record [as alias]` 以及模块导入形式
  const callNames = [];
  for (const m of source.matchAll(/^\s*from\s+app\.core\.audit\s+import\s+record(?:\s+as\s+([A-Za-z_]\w*))?/gm)) {
    callNames.push(m[1] || "record");
  }
  for (const m of source.matchAll(/^\s*import\s+app\.core\.audit(?:\s+as\s+([A-Za-z_]\w*))?/gm)) {
    callNames.push(`${m[1] || "app.core.audit"}.record`);
  }
  if (callNames.length === 0) continue;

  for (const name of callNames) {
    const callRegex = new RegExp(`(?<![\\w.])${escapeRegExp(name)}\\s*\\(`, "g");
    for (const call of findCalls(source, callRegex)) {
      // 跳过 `def record(` 之类的定义行（理论上别名不会命中）
      const before = source.slice(Math.max(0, call.index - 8), call.index);
      if (/\bdef\s+$/.test(before)) continue;
      extractStats.auditCalls += 1;
      for (const field of ["target_type", "action"]) {
        const expr = call.args.get(field);
        if (!expr) {
          unresolved.push(`${rel}:${call.line} 审核调用缺少 ${field}= 参数`);
          continue;
        }
        const { values, unresolved: badExpr } = resolveAuditExpr(expr);
        if (badExpr || values.length === 0) {
          unresolved.push(`${rel}:${call.line} 无法静态解析 ${field}=${expr}`);
          continue;
        }
        for (const value of values) {
          addLocation(field === "target_type" ? targetTypes : actionTypes, value, rel, call.line, field);
        }
      }
    }
  }
}

if (listOnly) {
  console.log("后端提取词汇（--list）：");
  console.log(`- job 类型（${jobTypes.size}）：${[...jobTypes.keys()].sort().join(", ")}`);
  console.log(`- target_type（${targetTypes.size}）：${[...targetTypes.keys()].sort().join(", ")}`);
  console.log(`- action（${actionTypes.size}）：${[...actionTypes.keys()].sort().join(", ")}`);
  if (unresolved.length) console.log(`- 未解析：\n  - ${unresolved.join("\n  - ")}`);
  process.exit(0);
}

// ---------------------------------------------------------------------------
// 2) DashboardView 映射常量块提取与覆盖断言
// ---------------------------------------------------------------------------

const problems = [];
for (const item of unresolved) problems.push(`后端词汇提取失败：${item}`);

// 提取规则自检：任何一类规则零命中都说明后端写法已变化、脚本会静默漏检，必须显式失败
if (jobTypes.size === 0) {
  problems.push("未能从后端源码提取任何 job 类型（job_type=/AiJob 提取规则可能失效）");
} else {
  if (extractStats.jobCreation === 0) {
    problems.push('未发现任何 `job_type="..."` 创建点（静态提取规则可能失效，请同步脚本）');
  }
  if (extractStats.jobSpawnBranch === 0) {
    problems.push('未发现任何 `job_type == "..."` 分支（_spawn_runner 提取规则可能失效，请同步脚本）');
  }
  if (extractStats.aiJobCreation === 0) {
    problems.push('未发现任何 `AiJob(type="...")` 创建点（requirement_analysis 可能漏检，请同步脚本）');
  }
}
if (extractStats.auditCalls === 0) {
  problems.push("未解析到任何 audit_record/record_review 调用（审核词汇提取规则可能失效，请同步脚本）");
}
if (targetTypes.size === 0 || actionTypes.size === 0) {
  problems.push("未能从审核调用点提取 target_type/action 词汇（静态提取规则可能失效，请同步脚本）");
}

let dashboardSource = "";
try {
  dashboardSource = readFileSync(dashboardFile, "utf8");
} catch (error) {
  problems.push(`无法读取 DashboardView：${dashboardFile}（${error.message}）`);
}

function readDashboardRel() {
  const rel = relative(repoRoot, dashboardFile);
  return rel.startsWith("..") ? dashboardFile : rel;
}

const dashboardRel = readDashboardRel();

/** 提取 `const NAME... = { ... }` 顶层对象字面量的键与值（仅字面量，忽略注释）。 */
function extractObjectEntries(source, constName) {
  const header = new RegExp(`(?:^|\\n)\\s*(?:export\\s+)?const\\s+${constName}\\b[^=]*=\\s*\\{`);
  const match = header.exec(source);
  if (!match) return null;
  // 匹配串以对象字面量的 `{` 结尾（类型注解 `Record<string, string>` 不含花括号）
  const braceStart = match.index + match[0].lastIndexOf("{");
  let depth = 0;
  let quote = null;
  let close = -1;
  for (let i = braceStart; i < source.length; i += 1) {
    const ch = source[i];
    if (quote) {
      if (ch === "\\") {
        i += 1;
        continue;
      }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
      continue;
    }
    if (ch === "{") depth += 1;
    else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        close = i;
        break;
      }
    }
  }
  if (close < 0) return null;
  const block = source.slice(braceStart + 1, close).replace(/\/\*[\s\S]*?\*\//g, "");
  const entries = new Map();
  for (const line of block.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("//")) continue;
    const m = trimmed.match(/^(?:"([^"]+)"|'([^']+)'|([A-Za-z_$][\w$]*))\s*:\s*(.*)$/);
    if (!m) continue;
    const key = m[1] || m[2] || m[3];
    const rawValue = m[4] || "";
    const valueMatch = rawValue.match(/^(["'`])((?:\\.|(?!\1).)*)\1/);
    entries.set(key, { value: valueMatch ? valueMatch[2] : null, rawValue });
  }
  return entries;
}

const dashboardBlocks = {
  JOB_TYPE_LABELS: extractObjectEntries(dashboardSource, "JOB_TYPE_LABELS"),
  JOB_TYPE_ROUTES: extractObjectEntries(dashboardSource, "JOB_TYPE_ROUTES"),
  TARGET_TYPE_LABELS: extractObjectEntries(dashboardSource, "TARGET_TYPE_LABELS"),
  ACTION_LABELS: extractObjectEntries(dashboardSource, "ACTION_LABELS"),
};
const expectedBlocks = ["JOB_TYPE_LABELS", "JOB_TYPE_ROUTES", "TARGET_TYPE_LABELS", "ACTION_LABELS"];
for (const name of expectedBlocks) {
  if (!dashboardBlocks[name]) {
    problems.push(
      `${dashboardRel} 缺少顶层常量块 ${name}（与 fe-dashboard 约定：四个顶层 const 对象字面量，逐键一行）`,
    );
  }
}

function checkMapping(blockName, vocab, kindLabel, valueField = "labels") {
  const entries = dashboardBlocks[blockName];
  if (!entries) return;
  const missing = [...vocab.keys()].filter((key) => !entries.has(key)).sort();
  if (missing.length > 0) {
    problems.push(
      `${dashboardRel} 的 ${blockName} 缺少 ${kindLabel} 映射：${missing
        .map((key) => `${key}（${vocab.get(key)[0]}）`)
        .join("、")}`,
    );
  }
  for (const [key, info] of entries) {
    if (valueField === "routes") {
      if (!/^\/[A-Za-z0-9/_?=&.-]*$/.test(info.value || "")) {
        problems.push(`${dashboardRel} 的 ${blockName} 键「${key}」映射值不是有效路由字面量：${info.rawValue}`);
      }
    } else {
      if (!info.value) {
        problems.push(`${dashboardRel} 的 ${blockName} 键「${key}」映射值不是字符串字面量：${info.rawValue}`);
      } else if (info.value === key) {
        problems.push(`${dashboardRel} 的 ${blockName} 键「${key}」映射值仍为原码，页面会直出英文`);
      } else if (!/[\u4e00-\u9fff]/.test(info.value)) {
        problems.push(`${dashboardRel} 的 ${blockName} 键「${key}」映射值应含中文说明：${info.value}`);
      }
    }
  }
}

if (dashboardSource) {
  checkMapping("JOB_TYPE_LABELS", jobTypes, "job 类型");
  checkMapping("JOB_TYPE_ROUTES", jobTypes, "job 类型路由", "routes");
  checkMapping("TARGET_TYPE_LABELS", targetTypes, "target_type");
  checkMapping("ACTION_LABELS", actionTypes, "action");

  if (dashboardBlocks.JOB_TYPE_LABELS && dashboardBlocks.JOB_TYPE_ROUTES) {
    const labelKeys = [...dashboardBlocks.JOB_TYPE_LABELS.keys()].sort();
    const routeKeys = [...dashboardBlocks.JOB_TYPE_ROUTES.keys()].sort();
    if (labelKeys.join(",") !== routeKeys.join(",")) {
      problems.push(
        `${dashboardRel} 的 JOB_TYPE_LABELS 与 JOB_TYPE_ROUTES 键集合不一致：` +
          `仅 LABELS 有 [${labelKeys.filter((k) => !routeKeys.includes(k)).join(", ")}]，` +
          `仅 ROUTES 有 [${routeKeys.filter((k) => !labelKeys.includes(k)).join(", ")}]`,
      );
    }
  }
}

// ---------------------------------------------------------------------------
// 3) 状态口径：status_norm 消费 + 禁止 raw terminal 集合
// ---------------------------------------------------------------------------

let jobsApiSource = "";
try {
  jobsApiSource = readFileSync(jobsApiFile, "utf8");
} catch (error) {
  problems.push(`无法读取 api/jobs.ts：${jobsApiFile}（${error.message}）`);
}
if (jobsApiSource && !/\bstatus_norm\b/.test(jobsApiSource)) {
  problems.push("frontend/src/api/jobs.ts 未声明 status_norm 字段（Job 接口需补 status_norm）");
}

if (dashboardSource) {
  const statusNormCount = (dashboardSource.match(/\bstatus_norm\b/g) || []).length;
  if (statusNormCount === 0) {
    problems.push(`${dashboardRel} 未消费 status_norm（任务活跃/终态判定必须只读 status_norm）`);
  }

  // 旧实现特征一：直接读 raw 任务状态字段（旧代码：snap.status / job.status）
  for (const m of dashboardSource.matchAll(/\b(?:job|snap|jobSnap|jobSnapshot)\??\.status\b(?!_norm)/g)) {
    problems.push(
      `${dashboardRel}:${lineOf(dashboardSource, m.index)} 仍直接读取 raw 任务状态「${m[0]}」（应只读 status_norm）`,
    );
  }

  // 旧实现特征二：terminal 集合（旧代码：const terminal = new Set(["completed", "partial_success", ...])）
  const terminalVar = dashboardSource.match(/\bconst\s+terminal\w*\s*=\s*new\s+Set\s*\(([^)]*)\)/);
  if (terminalVar) {
    problems.push(
      `${dashboardRel}:${lineOf(dashboardSource, terminalVar.index)} 仍维护 terminal 集合（终态判定应基于 status_norm + 活跃集合，不保留 raw terminal 集合）`,
    );
  }

  // 旧实现特征三：任何 new Set 字面量若含 raw 别名或 ≥2 个终态规范值，视为疑似状态集合
  for (const m of dashboardSource.matchAll(/new\s+Set\s*\(([^)]*)\)/g)) {
    const values = stringLiterals(m[1]);
    if (values.length === 0) continue;
    const rawHits = values.filter((v) => RAW_JOB_ALIASES.has(v));
    if (rawHits.length > 0) {
      problems.push(
        `${dashboardRel}:${lineOf(dashboardSource, m.index)} 的状态集合包含 raw 任务状态：${rawHits.join(", ")}（应为 status_norm 规范值）`,
      );
    }
    const terminalHits = values.filter((v) => TERMINAL_JOB_NORMS.has(v));
    if (terminalHits.length >= 2) {
      problems.push(
        `${dashboardRel}:${lineOf(dashboardSource, m.index)} 出现疑似终态集合（${terminalHits.join(", ")}）：终态判定不应维护 terminal 集合，仅允许 ACTIVE_JOB_NORMS 活跃集合`,
      );
    }
  }

  // 旧实现特征四：用 raw 状态字面量直接比较
  for (const m of dashboardSource.matchAll(
    /\bstatus(?:_norm)?\s*(?:===?|!==?)\s*["'](succeeded|partial_succeeded|queued)["']/g,
  )) {
    problems.push(
      `${dashboardRel}:${lineOf(dashboardSource, m.index)} 直接用 raw 任务状态「${m[1]}」做判定（应比较 status_norm 规范值）`,
    );
  }

  // 活跃集合必须是唯一状态集合：只允许 pending / running / retrying
  const activeSet = dashboardSource.match(/\bconst\s+ACTIVE_JOB_NORMS\s*=\s*new\s+Set\s*\(([^)]*)\)/);
  if (activeSet) {
    const norms = stringLiterals(activeSet[1]);
    const bad = norms.filter((n) => !ACTIVE_JOB_NORMS.has(n));
    if (norms.length === 0) {
      problems.push(`${dashboardRel}:${lineOf(dashboardSource, activeSet.index)} 的 ACTIVE_JOB_NORMS 为空`);
    } else if (bad.length > 0) {
      problems.push(
        `${dashboardRel}:${lineOf(dashboardSource, activeSet.index)} 的 ACTIVE_JOB_NORMS 只应包含活跃规范状态（pending/running/retrying），发现：${bad.join(", ")}`,
      );
    }
    if (!/ACTIVE_JOB_NORMS\s*\.\s*has\s*\(/.test(dashboardSource)) {
      problems.push(`${dashboardRel} 定义了 ACTIVE_JOB_NORMS 但未用于活跃判定（应检查是否被绕过）`);
    }
  } else {
    problems.push(
      `${dashboardRel} 缺少 ACTIVE_JOB_NORMS 活跃集合（与 fe-dashboard 约定：只维护活跃集合，终态 = 非活跃且非 stalled）`,
    );
  }

  // 必须存在基于 status_norm 的活跃/终态判定（防止只声明字段不消费）
  const consumesStatusNorm =
    /\b(?:job|item|snap|snapshot)\??\.status_norm\b/.test(dashboardSource) ||
    /status_norm\s*[:=]/.test(dashboardSource);
  if (statusNormCount > 0 && !consumesStatusNorm) {
    problems.push(`${dashboardRel} 出现 status_norm 但未发现实际读取/快照使用（活跃/终态判定必须消费 status_norm）`);
  }
}

// ---------------------------------------------------------------------------
// 汇总输出
// ---------------------------------------------------------------------------

if (problems.length > 0) {
  console.error("状态词汇/映射检查失败：\n- " + [...new Set(problems)].join("\n- "));
  process.exit(1);
}

console.log(
  `状态词汇/映射检查通过：job 类型 ${jobTypes.size} 个、target_type ${targetTypes.size} 个、action ${actionTypes.size} 个均已映射；` +
    "DashboardView 已消费 status_norm 且无 raw terminal 集合。",
);
