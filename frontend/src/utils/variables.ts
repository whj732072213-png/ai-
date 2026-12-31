// Web E2E 变量注册表（前端 UI 的唯一来源）：分组、可读说明、插入模板、变量名解析与未定义检查。
// 执行引擎（e2e-runner/src/templates.mjs）是解析能力的唯一事实来源；这里只负责"让用户看得懂、点得动"。
// 新增变量/函数时：先加引擎能力，再在这里登记分组与示例，最后补 node 测试。

export interface VariableItem {
  /** 插入到输入框的写法（含 ${}） */
  syntax: string;
  /** 用户可读说明 */
  label: string;
  /** 可选：示例或取值说明 */
  example?: string;
}

export interface VariableGroup {
  key: string;
  label: string;
  description: string;
  items: VariableItem[];
}

export const VARIABLE_GROUPS: VariableGroup[] = [
  {
    key: "env",
    label: "环境凭证",
    description: "取自「测试环境」的表单登录配置，执行时注入，不需要在场景里写明文",
    items: [
      { syntax: "${auth_username}", label: "登录账号", example: "环境里的表单登录账号" },
      { syntax: "${auth_password}", label: "登录密码", example: "环境里的表单登录密码（加密保存）" },
    ],
  },
  {
    key: "chain",
    label: "业务链变量",
    description: "执行时生成，整条业务链内共享同一份值",
    items: [
      { syntax: "${timestamp}", label: "本次执行时间戳（毫秒）" },
      { syntax: "${chain_timestamp}", label: "整条链共享的时间戳（毫秒）" },
      { syntax: "${chain_random_string}", label: "整条链共享的随机串（8 位）" },
    ],
  },
  {
    key: "fn",
    label: "动态数据函数",
    description: "同一场景内同表达式取同值（创建与删除用同一个编号），${seq} 每次出现自增",
    items: [
      { syntax: "${uuid}", label: "随机 UUID" },
      { syntax: "${seq}", label: "递增序号（每次出现 +1）" },
      { syntax: "${rand:6}", label: "N 位随机数字", example: "rand:6 → 6 位；rand:8 → 8 位" },
      { syntax: "${date:today}", label: "日期（今天）", example: "date:+1M 一个月后；date:-7D 一周前" },
      { syntax: "${pad:7,3,0}", label: "补零编号", example: "pad:7,3,0 → 007" },
      { syntax: "${upper:abc}", label: "转大写" },
      { syntax: "${lower:ABC}", label: "转小写" },
    ],
  },
];

/** 内置函数名（与引擎 templates.mjs 的 TEMPLATE_FUNCTIONS 一致） */
export const BUILTIN_FUNCTION_NAMES = new Set(["uuid", "rand", "date", "seq", "pad", "upper", "lower"]);

/** 内置变量名（执行时生成） */
export const BUILTIN_VARIABLE_NAMES = new Set([
  "auth_username",
  "auth_password",
  "timestamp",
  "chain_timestamp",
  "chain_random_string",
]);

const VAR_PATTERN = /\$\{([^}]*)\}/g;

/** 从文本中提取所有变量引用名（`${fn:args}` 取函数名；`${name}` 取变量名）。 */
export function extractVariableRefs(text: string | undefined | null): string[] {
  if (typeof text !== "string") return [];
  const out: string[] = [];
  for (const match of text.matchAll(VAR_PATTERN)) {
    const expr = (match[1] ?? "").trim();
    if (!expr) continue;
    const head = expr.split(":")[0].trim();
    if (head) out.push(head);
  }
  return out;
}

/** 是否是已知的内置变量/函数名 */
export function isKnownVariable(name: string): boolean {
  return BUILTIN_VARIABLE_NAMES.has(name) || BUILTIN_FUNCTION_NAMES.has(name);
}

/**
 * 未定义变量检查：返回问题文案（空数组 = 通过）。
 * available：场景内已提取的变量名（来自断言步骤「提取为变量」）。
 */
export function undefinedVariableIssues(text: string | undefined | null, available: Set<string>): string[] {
  if (typeof text !== "string" || !text.includes("${")) return [];
  const issues: string[] = [];
  const seen = new Set<string>();
  for (const name of extractVariableRefs(text)) {
    if (seen.has(name)) continue;
    seen.add(name);
    if (isKnownVariable(name) || available.has(name)) continue;
    issues.push(`变量 ${"${" + name + "}"} 未定义（可用变量：环境凭证/动态函数/业务链变量，或前序断言步骤「提取为变量」）`);
  }
  return issues;
}
