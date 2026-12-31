// 参数化数据模板（docs/plans/49 阶段 1a T1.1 · 独立评审 P0-3/决策 1，2026-12-10 拍板）。
//
// 语义（与 backend/app/e2e/templates.py 双端一致，共享 case 表见 tests/fixtures/template-cases.json）：
// 1. 白名单函数模板 `${fn}` / `${fn:args}`：uuid / rand / date / seq / pad / upper / lower。
//    变量引用（`${name}`，合法变量名且不在函数白名单）优先查运行变量表。
// 2. **稳定函数**（uuid/rand/date/pad/upper/lower）：同一 Run 内同一表达式求值一次并缓存
//    （"创建合同名"与"查询/删除"引用同一值——数据闭环是 P0 硬需求）。
// 3. **不稳定函数 seq**：每次出现自增 1（从 1 开始）——批量编号用途，不缓存。
// 4. ${timestamp}/${random_string}/${chain_timestamp}/${chain_random_string} 维持现状
//    （Run 初始化一次性生成，不走模板）。
// 5. 不允许嵌套模板、不允许 eval/表达式/网络调用。
import { randomUUID } from "node:crypto";

export const TEMPLATE_FUNCTIONS = ["uuid", "rand", "date", "seq", "pad", "upper", "lower"];

// 变量名：字母/下划线开头，字母数字下划线（与 extract.as 规则一致）
export const VARIABLE_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;

const RAND_MAX_DIGITS = 12;
const PAD_MAX_LENGTH = 64;

export function parseTemplate(expr) {
  // 返回 { kind: "function"|"variable", fn, args, raw }；非法返回 null
  if (TEMPLATE_FUNCTIONS.includes(expr)) return { kind: "function", fn: expr, args: "" };
  const colon = expr.indexOf(":");
  if (colon > 0) {
    const fn = expr.slice(0, colon);
    if (!TEMPLATE_FUNCTIONS.includes(fn)) return null;
    return { kind: "function", fn, args: expr.slice(colon + 1) };
  }
  if (VARIABLE_PATTERN.test(expr)) return { kind: "variable", name: expr };
  return null;
}

/** 校验函数参数格式：合法返回 null，否则返回错误描述（中文）。 */
export function functionArgError(fn, args) {
  switch (fn) {
    case "uuid":
    case "seq":
      return args === "" ? null : `${fn} 不接受参数`;
    case "rand": {
      if (!/^\d+$/.test(args)) return "rand 参数必须是位数（如 rand:6）";
      const digits = Number(args);
      if (digits < 1 || digits > RAND_MAX_DIGITS) return `rand 位数必须在 1..${RAND_MAX_DIGITS}`;
      return null;
    }
    case "date": {
      if (args === "today") return null;
      if (/^[+-]\d+[DWMY]$/.test(args)) return null;
      return "date 参数必须是 today 或 ±N(D|W|M|Y)（如 date:+1M）";
    }
    case "pad": {
      const parts = args.split(",");
      if (parts.length < 2 || parts.length > 3) return "pad 参数必须是 value,length[,char]（如 pad:7,3,0）";
      const len = Number(parts[1]);
      if (!/^\d+$/.test(parts[1]) || len < 1 || len > PAD_MAX_LENGTH) return `pad 长度必须是 1..${PAD_MAX_LENGTH} 的整数`;
      if (parts.length === 3 && parts[2].length !== 1) return "pad 补位字符必须是单字符";
      return null;
    }
    case "upper":
    case "lower": {
      if (args === "") return `${fn} 需要参数（字面量或变量名）`;
      return null;
    }
    default:
      return `未知模板函数: ${fn}`;
  }
}

/** 文本中的模板语法校验：返回错误列表（空 = 通过）。变量引用只查语法、不查存在性（运行时决定）。 */
export function templateIssues(text) {
  const issues = [];
  if (typeof text !== "string") return issues;
  const pattern = /\$\{([^}]*)\}/g;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    const expr = match[1].trim();
    const parsed = parseTemplate(expr);
    if (!parsed) {
      issues.push(`模板语法非法: $${match[0]}（只支持白名单函数 ${TEMPLATE_FUNCTIONS.join("/")} 或变量名）`);
      continue;
    }
    if (parsed.kind === "function") {
      const error = functionArgError(parsed.fn, parsed.args);
      if (error) issues.push(`模板 ${parsed.fn} 参数非法: ${error}`);
    }
  }
  return issues;
}

// ---------------------------------------------------------------- 日期运算
// 月末 clamp（2026-01-31 +1M → 2026-02-28）、闰年、本地时区（面向被测系统业务日期）。
// 与 backend/app/e2e/templates.py apply_date_offset 同语义；共享 case 表锁定一致性。

export function toDateString(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function parseDateString(text) {
  const [y, m, d] = text.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function applyDateOffset(baseDate, expr) {
  const [amount, unit] = [Number(expr.slice(0, -1)), expr.slice(-1)];
  const result = new Date(baseDate.getFullYear(), baseDate.getMonth(), baseDate.getDate());
  const setDay = (year, month, day) => {
    // 一次性 setFullYear(y, m, d) 避免分步 set 的中间态进位（如 1-31 setMonth(+1) 会先进位到 3 月）
    const daysInTarget = new Date(year, month + 1, 0).getDate();
    result.setFullYear(year, month, Math.min(day, daysInTarget));
  };
  switch (unit) {
    case "D":
      result.setDate(result.getDate() + amount);
      break;
    case "W":
      result.setDate(result.getDate() + amount * 7);
      break;
    case "M": {
      const total = result.getMonth() + amount;
      setDay(result.getFullYear() + Math.floor(total / 12), ((total % 12) + 12) % 12, result.getDate());
      break;
    }
    case "Y": {
      const year = result.getFullYear() + amount;
      setDay(year, result.getMonth(), result.getDate());
      break;
    }
    default:
      throw new Error(`日期偏移单位不支持: ${unit}`);
  }
  return result;
}

// ---------------------------------------------------------------- 求值

/** 稳定函数求值（同 Run 内缓存由调用方保证）。fnArgs = { fn, args }，vars = 运行变量表。 */
export function evalStableFunction(fn, args, vars, today) {
  switch (fn) {
    case "uuid":
      return randomUUID().replace(/-/g, "").slice(0, 8);
    case "rand": {
      const digits = Number(args);
      let text = "";
      for (let i = 0; i < digits; i += 1) text += Math.floor(Math.random() * 10);
      return text;
    }
    case "date": {
      if (args === "today") return toDateString(today);
      return toDateString(applyDateOffset(today, args));
    }
    case "pad": {
      const parts = args.split(",");
      const char = parts.length === 3 ? parts[2] : "0";
      const value = lookupArg(parts[0], vars);
      if (value === undefined) throw new Error(`pad 引用的变量未定义: ${parts[0]}`);
      return String(value).padStart(Number(parts[1]), char);
    }
    case "upper":
    case "lower": {
      const value = lookupArg(args, vars);
      if (value === undefined) throw new Error(`${fn} 引用的变量未定义: ${args}`);
      return fn === "upper" ? String(value).toUpperCase() : String(value).toLowerCase();
    }
    default:
      throw new Error(`未知模板函数: ${fn}`);
  }
}

function lookupArg(arg, vars) {
  // 参数为变量名语法 → 必须从运行变量表解析，未定义即报错（防拼写错误静默产生错误测试数据）；
  // 非变量名语法（如 pad 的数字/补位符）→ 按字面量。
  if (VARIABLE_PATTERN.test(arg)) {
    if (arg in vars) return vars[arg];
    throw new Error(`模板引用的变量未定义: ${arg}`);
  }
  return arg;
}

/**
 * Run 级模板上下文：稳定函数缓存 + seq 计数器。
 * resolve(text)：对文本执行完整模板解析（变量引用 + 函数模板）。
 * 未定义变量保持原样（由调用方按 E2E_019 fail-fast）。
 */
export function createTemplateContext(vars) {
  const stableCache = new Map();
  let seqCounter = 0;
  const today = new Date(); // 本地时区基准日
  return {
    resolve(text) {
      if (typeof text !== "string" || !text.includes("${")) return text;
      return text.replace(/\$\{([^}]*)\}/g, (match, rawExpr) => {
        const expr = rawExpr.trim();
        const parsed = parseTemplate(expr);
        if (!parsed) return match; // 调用方负责 fail-fast
        if (parsed.kind === "variable") return vars[parsed.name] === undefined ? match : vars[parsed.name];
        const key = parsed.args === "" ? parsed.fn : `${parsed.fn}:${parsed.args}`;
        if (parsed.fn === "seq") {
          seqCounter += 1;
          return String(seqCounter);
        }
        if (!stableCache.has(key)) stableCache.set(key, evalStableFunction(parsed.fn, parsed.args, vars, today));
        return stableCache.get(key);
      });
    },
    resolveAll(obj) {
      // 深拷贝并解析对象内全部字符串字段（步骤参数解析入口）
      return JSON.parse(this.resolve(JSON.stringify(obj)));
    },
    get seqValue() {
      return seqCounter;
    },
  };
}
