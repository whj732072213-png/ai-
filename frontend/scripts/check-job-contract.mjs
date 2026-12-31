// 跨端任务响应契约检查（A1 批次）：OpenAPI components.schemas.JobBrief / JobRetryResponse
// ↔ frontend/src/api/jobs.ts 的 interface Job / JobRetryResponse。
//
// 背景：后端为任务相关端点引入 Pydantic 响应契约（GET /api/jobs → JobBrief[]、
// GET /api/jobs/{job_id} 与 POST /api/jobs/{job_id}/cancel → JobBrief、
// POST /api/jobs/{job_id}/retry → JobRetryResponse）。本脚本是轻量门禁，用于发现
// 「后端删字段 / 前端脑补字段 / 必填性漂移 / 类型或可空性不一致」；由 pytest 跨端测试调用，
// 也可手动运行。不依赖额外 npm 包，只使用仓库已有 typescript 编译器 API。
//
// 用法（在 frontend/ 下）：
//   node scripts/check-job-contract.mjs --openapi <path> [--source <path>]
//   --openapi  必填：后端导出的 OpenAPI JSON（如 app.openapi() 输出）
//   --source   可选：前端契约源码；默认 = 脚本所在目录的 ../src/api/jobs.ts（与 cwd 无关）
//   --help     打印用法
//   相对路径参数按当前工作目录（cwd）解析。
//   退出码：0 通过；1 契约不一致（含 schema 缺失/required 引用悬空）；2 用法错误、文件不可读
//   或源码语法错误。
//
// OpenAPI 解析（只读 components.schemas.JobBrief 与 components.schemas.JobRetryResponse）：
//   - schema 自身或字段可以是本地 `$ref`（#/...），自动解引用（带循环保护）；
//   - 可空性识别：`anyOf` / `oneOf` 中的 null 分支、`type: ["string", "null"]`、
//     `nullable: true`；`anyOf`/`oneOf` 只允许「1 个非 null 分支 + null」；
//   - 单元素 `allOf` 等价展开；多分支 `allOf`、多分支联合、array、固定对象等当前契约
//     未使用的形态，若出现在「前端已声明」的字段上会明确报失败（不静默放过）；
//     后端独有字段不解析类型，因此后端新增字段不会被脚本形态限制卡住。
//
// 前端解析：用 typescript 编译器 API 解析 interface Job / JobRetryResponse 的
//   PropertySignature（额外兜底支持 `type Job = { ... }` 字面量别名），只做语法级解析，
//   不加载 tsconfig、不做跨文件类型检查。`?` 与 `| undefined` 均视为「可选/允许 undefined」，
//   `| null` 视为 nullable。
//
// 兼容策略（核心规则）：
//   1. 两端都声明的字段，必须同时满足：
//      - 必填性一致：后端 required 包含该字段 ↔ 前端不得 `?` 且类型不含 undefined；
//        后端 required 不含该字段（响应可省略）↔ 前端必须 `?` 或类型含 undefined（如 reused）。
//      - 可空性一致：后端 nullable ↔ 前端类型必须包含 null；
//        后端非 nullable ↔ 前端类型不得包含 null。
//      - 类型一致（JobBrief 固定类型必须精确，不接受 any/unknown 糊弄）：
//          integer/number ↔ number
//          string ↔ string；format: date-time 在 OpenAPI/JSON 中也是 string ↔ string（拒绝 Date）
//          boolean ↔ boolean
//          object + additionalProperties（true、{} 或标量值类型）↔
//              Record<string, any> | Record<string, unknown>（或等价索引签名 { [key: string]: any }）；
//              未声明值类型的动态字典允许 any/unknown 等价；字段级裸 any/unknown 不算；
//          string enum ↔ string（前端更宽可安全消费）或覆盖全部枚举值的字面量联合
//          空 schema（Any，无类型约束）↔ any | unknown
//   2. 前端声明了、但后端 OpenAPI properties 中不存在的字段 → 失败
//      （防止后端删字段后前端未同步，或前端凭空脑补字段）。
//   3. 后端新增、前端未声明的字段 → 允许通过（向前兼容的加法变更），只在通过摘要中列出；
//      若前端也声明了该字段（成为共同字段），则按规则 1 严格校验类型。
//   4. interface 含 extends 继承、索引签名或非属性成员 → 显式失败（避免绕过字段比对）。
//   5. 只有后端独有字段不做类型解析；共同字段遇到脚本无法解析的后端 schema 形态一律报失败，
//      不静默通过。
//
// 自测（不修改仓库文件；先按下方命令导出真实 OpenAPI，或手工构造同结构 JSON）：
//   (cd ../backend && ./.venv/bin/python -c "import json; from app.main import app; print(json.dumps(app.openapi()))") > /tmp/openapi.json
//   node scripts/check-job-contract.mjs --openapi /tmp/openapi.json; echo "exit=$?"
//
//   # 变异验证（用 python3 从 /tmp/openapi.json 生成变异文件后再跑脚本）：
//   #   S = spec["components"]["schemas"]["JobBrief"]
//   #   S["properties"].pop("prompt_version")                    # 后端删字段 → 失败
//   #   S["properties"]["progress"] = {"type": "string"}         # 数字改字符串 → 失败
//   #   S["properties"]["stage"] = {"type": "string"}            # 去掉 nullable → 失败
//   #   S["required"].remove("prompt_version")                   # 必填改可选 → 失败
//   #   S["properties"]["future_field"] = {"type": "string"}
//   #   S["required"].append("future_field")                     # 后端兼容新增 → 通过
//   # 另可复制 jobs.ts 到 /tmp 后加字段 / 改类型，用 --source 验证「前端脑补字段 → 失败」。
import { readFileSync } from "node:fs";
import { relative, resolve } from "node:path";
import ts from "typescript";

const scriptDir = import.meta.dirname;
const defaultSourcePath = resolve(scriptDir, "../src/api/jobs.ts");
const USAGE = "用法: node scripts/check-job-contract.mjs --openapi <path> [--source <path>]";

class ContractError extends Error {}

function usageError(message) {
  console.error(`${USAGE}\n错误：${message}`);
  process.exit(2);
}

function fatal(message) {
  console.error(`任务契约检查无法执行：${message}`);
  process.exit(2);
}

function parseCli(argv) {
  const options = { openapi: null, source: defaultSourcePath, help: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--help" || arg === "-h") {
      options.help = true;
      continue;
    }
    if (arg === "--openapi" || arg === "--source") {
      const value = argv[i + 1];
      if (value === undefined || value === "" || value.startsWith("--")) {
        usageError(`参数 ${arg} 缺少路径`);
      }
      i += 1;
      if (arg === "--openapi") options.openapi = resolve(process.cwd(), value);
      else options.source = resolve(process.cwd(), value);
      continue;
    }
    if (arg.startsWith("--openapi=")) {
      const value = arg.slice("--openapi=".length);
      if (!value) usageError("参数 --openapi 缺少路径");
      options.openapi = resolve(process.cwd(), value);
      continue;
    }
    if (arg.startsWith("--source=")) {
      const value = arg.slice("--source=".length);
      if (!value) usageError("参数 --source 缺少路径");
      options.source = resolve(process.cwd(), value);
      continue;
    }
    usageError(`未知参数：${arg}`);
  }
  if (!options.help && !options.openapi) usageError("缺少必填参数 --openapi <path>");
  return options;
}

function displayPath(path) {
  const rel = relative(process.cwd(), path);
  return rel && !rel.startsWith("..") && !rel.startsWith("/") ? rel : path;
}

// ---------------------------------------------------------------------------
// OpenAPI schema 工具
// ---------------------------------------------------------------------------

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function decodeJsonPointerSegment(segment) {
  return segment.replace(/~1/g, "/").replace(/~0/g, "~");
}

function resolveJsonPointer(root, pointer) {
  if (pointer === "#") return root;
  if (!pointer.startsWith("#/")) return undefined;
  const parts = pointer.slice(2).split("/").map(decodeJsonPointerSegment);
  let current = root;
  for (const part of parts) {
    if (current === null || typeof current !== "object" || !(part in current)) return undefined;
    current = current[part];
  }
  return current;
}

/** 解引用本地 `$ref`（允许 $ref 旁带 nullable 等兄弟字段，兄弟字段覆盖目标）。 */
function derefSchema(rawSchema, ctx, refStack = []) {
  if (!isPlainObject(rawSchema)) return rawSchema;
  if (typeof rawSchema.$ref !== "string") return rawSchema;
  const ref = rawSchema.$ref;
  if (!ref.startsWith("#/")) throw new ContractError(`不支持外部 $ref：${ref}`);
  if (refStack.includes(ref)) throw new ContractError(`循环 $ref：${[...refStack, ref].join(" -> ")}`);
  const target = resolveJsonPointer(ctx.openapi, ref);
  if (target === undefined) throw new ContractError(`无法解析 $ref：${ref}`);
  const resolved = derefSchema(target, ctx, [...refStack, ref]);
  if (!isPlainObject(resolved)) throw new ContractError(`$ref 指向的不是 schema 对象：${ref}`);
  const { $ref: _ignored, ...siblings } = rawSchema;
  return { ...resolved, ...siblings };
}

function isNullSchema(schema) {
  if (!isPlainObject(schema)) return false;
  if (schema.type === "null") return true;
  if (Array.isArray(schema.type) && schema.type.length === 1 && schema.type[0] === "null") return true;
  if (Array.isArray(schema.enum) && schema.enum.length === 1 && schema.enum[0] === null) return true;
  return false;
}

/**
 * 把后端 OpenAPI 字段 schema 归一化为期望类型：
 *   { kind, nullable, desc, ... }
 * 仅对「前端已声明」的字段调用，因此不支持的 schema 形态只会影响需要严格校验的字段。
 */
function extractExpected(rawSchema, ctx, refStack = []) {
  const schema = derefSchema(rawSchema, ctx, refStack);
  if (!isPlainObject(schema)) throw new ContractError("schema 不是对象");

  // 单元素 allOf：常见于把 $ref 包一层的兼容写法，展开后继续归一化
  if (Array.isArray(schema.allOf)) {
    if (schema.allOf.length !== 1) {
      throw new ContractError(`不支持的 allOf（${schema.allOf.length} 个分支）`);
    }
    const { allOf, ...rest } = schema;
    return extractExpected({ ...allOf[0], ...rest }, ctx, refStack);
  }

  let nullable = schema.nullable === true;

  // anyOf / oneOf：只支持「1 个非 null 分支 + null」
  const unionKey = Array.isArray(schema.anyOf) ? "anyOf" : Array.isArray(schema.oneOf) ? "oneOf" : null;
  if (unionKey) {
    const nonNullBranches = [];
    for (const branch of schema[unionKey]) {
      const resolvedBranch = derefSchema(branch, ctx, refStack);
      if (isNullSchema(resolvedBranch)) {
        nullable = true;
        continue;
      }
      nonNullBranches.push(branch);
    }
    if (nonNullBranches.length === 0) return { kind: "null", nullable: true, desc: "null" };
    if (nonNullBranches.length > 1) {
      throw new ContractError(`不支持的联合类型（${unionKey} 含 ${nonNullBranches.length} 个非 null 分支）`);
    }
    const inner = extractExpected(nonNullBranches[0], ctx, refStack);
    return { ...inner, nullable: inner.nullable || nullable };
  }

  let typeName = schema.type;
  if (Array.isArray(typeName)) {
    if (typeName.includes("null")) nullable = true;
    const nonNullTypes = typeName.filter((item) => item !== "null");
    if (nonNullTypes.length === 0) return { kind: "null", nullable: true, desc: "null" };
    if (nonNullTypes.length > 1) {
      throw new ContractError(`不支持的联合类型：type=${JSON.stringify(typeName)}`);
    }
    typeName = nonNullTypes[0];
  }

  if (typeName === "integer" || typeName === "number") {
    return {
      kind: "number",
      openapiType: typeName,
      nullable,
      desc: typeName === "integer" ? "integer（TS number）" : "number（TS number）",
      shortLabel: typeName,
    };
  }
  if (typeName === "string") {
    if (Array.isArray(schema.enum) && schema.enum.every((item) => typeof item === "string")) {
      return {
        kind: "string-enum",
        values: [...schema.enum],
        nullable,
        desc: `string enum ${JSON.stringify(schema.enum)}`,
        shortLabel: "string enum",
      };
    }
    const isDateTime = schema.format === "date-time";
    return {
      kind: "string",
      format: schema.format ?? null,
      nullable,
      desc: isDateTime ? "string(date-time)（TS string）" : "string（TS string）",
      shortLabel: isDateTime ? "string(date-time)" : "string",
    };
  }
  if (typeName === "boolean") {
    return { kind: "boolean", nullable, desc: "boolean（TS boolean）", shortLabel: "boolean" };
  }
  if (typeName === undefined && Array.isArray(schema.enum) && schema.enum.every((item) => typeof item === "string")) {
    return {
      kind: "string-enum",
      values: [...schema.enum],
      nullable,
      desc: `string enum ${JSON.stringify(schema.enum)}`,
      shortLabel: "string enum",
    };
  }

  if (
    typeName === "object" ||
    (typeName === undefined && (schema.additionalProperties !== undefined || schema.properties !== undefined))
  ) {
    const additional = schema.additionalProperties;
    if (additional === false) {
      throw new ContractError("不支持 additionalProperties=false 的固定结构对象");
    }
    if (additional === undefined && schema.properties !== undefined) {
      throw new ContractError("不支持带固定 properties 的对象 schema（仅支持动态字典）");
    }
    if (
      additional === true ||
      additional === undefined ||
      (isPlainObject(additional) && Object.keys(additional).length === 0)
    ) {
      return {
        kind: "dynamic-object",
        valueKind: "any",
        nullable,
        desc: "object+additionalProperties（TS Record<string, any | unknown>）",
        shortLabel: "object+additionalProperties",
      };
    }
    if (isPlainObject(additional)) {
      const valueExpected = extractExpected(additional, ctx, refStack);
      if (valueExpected.kind === "any") {
        return {
          kind: "dynamic-object",
          valueKind: "any",
          nullable,
          desc: "object+additionalProperties（TS Record<string, any | unknown>）",
          shortLabel: "object+additionalProperties",
        };
      }
      if (["number", "string", "boolean"].includes(valueExpected.kind) && !valueExpected.nullable) {
        return {
          kind: "dynamic-object",
          valueKind: valueExpected.kind,
          nullable,
          desc: `object+additionalProperties:${valueExpected.kind}（TS Record<string, ${valueExpected.kind}>）`,
          shortLabel: `object+additionalProperties:${valueExpected.kind}`,
        };
      }
      throw new ContractError("不支持 additionalProperties 的复杂值类型（仅支持 any/string/number/boolean）");
    }
    throw new ContractError("不支持的 additionalProperties 形态");
  }
  if (typeName === "array") {
    throw new ContractError("暂不支持 array 字段的跨端类型匹配");
  }
  if (typeName === undefined) {
    return {
      kind: "any",
      nullable: true,
      desc: "Any（无类型约束，TS any/unknown）",
      shortLabel: "Any",
    };
  }
  throw new ContractError(`不支持的 OpenAPI 类型：${JSON.stringify(typeName)}`);
}

// ---------------------------------------------------------------------------
// 前端 TypeScript 解析（compiler API）
// ---------------------------------------------------------------------------

function unwrapParen(node) {
  let current = node;
  while (current && ts.isParenthesizedTypeNode(current)) current = current.type;
  return current;
}

function collectUnionMembers(node, out = []) {
  const current = unwrapParen(node);
  if (current && ts.isUnionTypeNode(current)) {
    for (const part of current.types) collectUnionMembers(part, out);
  } else if (current) {
    out.push(current);
  }
  return out;
}

function classifyTsType(node, sourceFile) {
  const current = unwrapParen(node);
  if (!current) return { kind: "missing", raw: "(missing)" };
  const raw = current.getText(sourceFile);

  switch (current.kind) {
    case ts.SyntaxKind.AnyKeyword:
      return { kind: "any", raw };
    case ts.SyntaxKind.UnknownKeyword:
      return { kind: "unknown", raw };
    case ts.SyntaxKind.StringKeyword:
      return { kind: "string", raw };
    case ts.SyntaxKind.NumberKeyword:
      return { kind: "number", raw };
    case ts.SyntaxKind.BooleanKeyword:
      return { kind: "boolean", raw };
    case ts.SyntaxKind.NullKeyword:
      return { kind: "null", raw };
    case ts.SyntaxKind.UndefinedKeyword:
      return { kind: "undefined", raw };
    case ts.SyntaxKind.ObjectKeyword:
      return { kind: "object", raw };
    case ts.SyntaxKind.NeverKeyword:
      return { kind: "never", raw };
    case ts.SyntaxKind.BigIntKeyword:
      return { kind: "bigint", raw };
    case ts.SyntaxKind.VoidKeyword:
      return { kind: "void", raw };
    case ts.SyntaxKind.SymbolKeyword:
      return { kind: "symbol", raw };
    default:
      break;
  }

  if (ts.isLiteralTypeNode(current)) {
    const literal = current.literal;
    if (literal.kind === ts.SyntaxKind.NullKeyword) return { kind: "null", raw };
    if (ts.isStringLiteral(literal)) return { kind: "string-literal", value: literal.text, raw };
    if (ts.isNumericLiteral(literal)) return { kind: "number-literal", value: literal.text, raw };
    if (literal.kind === ts.SyntaxKind.TrueKeyword || literal.kind === ts.SyntaxKind.FalseKeyword) {
      return { kind: "boolean-literal", value: literal.kind === ts.SyntaxKind.TrueKeyword, raw };
    }
    if (ts.isPrefixUnaryExpression(literal) && ts.isNumericLiteral(literal.operand)) {
      return { kind: "number-literal", value: `-${literal.operand.text}`, raw };
    }
    return { kind: "other", raw };
  }

  if (ts.isTypeReferenceNode(current)) {
    const typeName = current.typeName.getText(sourceFile);
    const args = current.typeArguments ?? [];
    if (typeName === "Record") {
      if (args.length !== 2) return { kind: "other", raw, note: "Record 需要两个类型参数" };
      return {
        kind: "record",
        keyType: classifyTsType(args[0], sourceFile),
        valueType: classifyTsType(args[1], sourceFile),
        raw,
      };
    }
    if (typeName === "Array" || typeName === "ReadonlyArray") {
      return { kind: "array", elementType: args[0] ? classifyTsType(args[0], sourceFile) : null, raw };
    }
    if (typeName === "Date") return { kind: "date", raw };
    if (typeName === "String" || typeName === "Number" || typeName === "Boolean") return { kind: "boxed", raw };
    return { kind: "other", raw, note: `不支持的引用类型 ${typeName}` };
  }

  if (ts.isArrayTypeNode(current)) {
    return { kind: "array", elementType: classifyTsType(current.elementType, sourceFile), raw };
  }

  if (ts.isTypeLiteralNode(current)) {
    // { [key: string]: any } 视为与 Record<string, any> 等价
    const indexSignatures = current.members.filter((member) => ts.isIndexSignatureDeclaration(member));
    if (indexSignatures.length === 1 && current.members.length === 1) {
      const signature = indexSignatures[0];
      const keyNode = signature.parameters[0]?.type;
      return {
        kind: "record",
        keyType: keyNode ? classifyTsType(keyNode, sourceFile) : { kind: "missing", raw: "" },
        valueType: signature.type ? classifyTsType(signature.type, sourceFile) : { kind: "any", raw: "any" },
        raw,
      };
    }
    return { kind: "object-literal", raw };
  }

  if (ts.isIntersectionTypeNode(current)) return { kind: "intersection", raw };
  if (ts.isTypeOperatorNode(current)) return { kind: "other", raw, note: "不支持的类型运算符" };
  return { kind: "other", raw };
}

function parseTsProperty(member, sourceFile) {
  const optional = Boolean(member.questionToken);
  if (!member.type) {
    return {
      optional,
      rawType: "(missing)",
      nullable: false,
      allowsUndefined: optional,
      members: [],
      parseError: "属性缺少类型注解",
    };
  }
  const rawType = member.type.getText(sourceFile);
  let nullable = false;
  let allowsUndefined = optional;
  const members = [];
  for (const node of collectUnionMembers(member.type)) {
    const info = classifyTsType(node, sourceFile);
    if (info.kind === "null") {
      nullable = true;
      continue;
    }
    if (info.kind === "undefined") {
      allowsUndefined = true;
      continue;
    }
    members.push(info);
  }
  return { optional, rawType, nullable, allowsUndefined, members };
}

function memberKindLabel(member) {
  switch (member.kind) {
    case "string":
      return "string";
    case "number":
      return "number";
    case "boolean":
      return "boolean";
    case "any":
      return "any";
    case "unknown":
      return "unknown";
    case "string-literal":
      return JSON.stringify(member.value);
    case "number-literal":
      return String(member.value);
    case "boolean-literal":
      return String(member.value);
    case "record":
      return `Record<string, ${member.valueType ? member.valueType.raw : "?"}>`;
    case "date":
      return "Date";
    case "array":
      return "数组";
    case "object":
      return "object";
    case "object-literal":
      return "对象字面量";
    case "boxed":
      return member.raw;
    default:
      return member.raw || member.kind;
  }
}

function findTypeDeclaration(sourceFile, name) {
  for (const statement of sourceFile.statements) {
    if (ts.isInterfaceDeclaration(statement) && statement.name.text === name) {
      return { kind: "interface", node: statement };
    }
    if (ts.isTypeAliasDeclaration(statement) && statement.name.text === name) {
      const literal = unwrapParen(statement.type);
      if (ts.isTypeLiteralNode(literal)) return { kind: "type-literal", node: literal };
    }
  }
  return null;
}

function propertyName(nameNode, sourceFile) {
  if (ts.isIdentifier(nameNode) || ts.isStringLiteral(nameNode) || ts.isNumericLiteral(nameNode)) {
    return { name: nameNode.text };
  }
  return { error: `不支持的计算属性名：${nameNode.getText(sourceFile)}` };
}

function extractTsFields(declaration, sourceFile, label, problems) {
  const fields = new Map();
  let members;
  if (declaration.kind === "interface") {
    if (declaration.node.heritageClauses?.length) {
      problems.push(`前端 interface ${label} 使用 extends 继承，脚本不支持；请展平字段后再校验`);
    }
    members = declaration.node.members;
  } else {
    members = declaration.node.members;
  }

  for (const member of members) {
    if (ts.isIndexSignatureDeclaration(member)) {
      problems.push(`前端 ${label} 含索引签名 ${member.getText(sourceFile)}（会绕过字段契约校验，不允许）`);
      continue;
    }
    if (!ts.isPropertySignature(member)) {
      problems.push(`前端 ${label} 含非属性成员 ${member.getText(sourceFile).slice(0, 80)}（契约接口只允许字段声明）`);
      continue;
    }
    const nameInfo = propertyName(member.name, sourceFile);
    if (nameInfo.error) {
      problems.push(`前端 ${label}：${nameInfo.error}`);
      continue;
    }
    if (fields.has(nameInfo.name)) {
      problems.push(`前端 ${label}.${nameInfo.name} 重复声明`);
      continue;
    }
    fields.set(nameInfo.name, parseTsProperty(member, sourceFile));
  }
  return fields;
}

// ---------------------------------------------------------------------------
// 对比规则
// ---------------------------------------------------------------------------

function reasonFor(member, base) {
  if (member.kind === "any" || member.kind === "unknown") {
    return `${base}；前端使用 ${member.raw} 会绕过类型检查`;
  }
  return `${base}；实际为 ${member.raw}`;
}

function matchRecordValue(recordMember, expected) {
  const value = recordMember.valueType;
  if (!value) return { ok: false, reason: "Record 缺少值类型参数" };
  if (expected.valueKind === "any") {
    if (value.kind === "any" || value.kind === "unknown") return { ok: true };
    return {
      ok: false,
      reason: `后端 additionalProperties 未约束值类型（Any），Record 的值类型应为 any 或 unknown；实际为 ${value.raw}`,
    };
  }
  if (value.kind === expected.valueKind) return { ok: true };
  return { ok: false, reason: `后端 additionalProperties 值类型为 ${expected.valueKind}，前端 Record 值类型为 ${value.raw}` };
}

function matchExpectedType(expected, tsField) {
  if (tsField.parseError) return { ok: false, reason: tsField.parseError };
  const members = tsField.members;
  const raw = tsField.rawType;

  // 枚举字段：允许 string（更宽、可安全消费）或覆盖全部枚举值的字面量联合
  if (expected.kind === "string-enum") {
    if (members.length === 1 && members[0].kind === "string") return { ok: true };
    if (members.length > 0 && members.every((member) => member.kind === "string-literal")) {
      const missing = expected.values.filter((value) => !members.some((member) => member.value === value));
      if (missing.length === 0) return { ok: true };
      return { ok: false, reason: `字面量联合缺少后端枚举值：${missing.join(", ")}` };
    }
    return {
      ok: false,
      reason: `后端为 ${expected.desc}，前端应为 string 或覆盖全部枚举值的字面量联合；实际为 ${raw}`,
    };
  }

  // 后端无类型约束（Any）：前端必须 any / unknown，不能收窄成具体类型
  if (expected.kind === "any") {
    if (members.length === 1 && (members[0].kind === "any" || members[0].kind === "unknown")) {
      return { ok: true };
    }
    return {
      ok: false,
      reason: `后端为 Any（无类型约束），前端应为 any 或 unknown；实际为 ${raw}`,
    };
  }

  if (members.length === 0) {
    return { ok: false, reason: `类型 ${raw} 不含有效类型（只含 null/undefined）` };
  }
  if (members.length > 1) {
    return {
      ok: false,
      reason: `类型 ${raw} 是联合类型（${members.map(memberKindLabel).join(" | ")}），与后端字段类型不匹配`,
    };
  }
  const member = members[0];

  switch (expected.kind) {
    case "number":
      if (member.kind === "number") return { ok: true };
      return { ok: false, reason: reasonFor(member, "后端 integer/number 只能对应 TS number") };
    case "string":
      if (member.kind === "string") return { ok: true };
      if (member.kind === "date") {
        return { ok: false, reason: "OpenAPI date-time 在 JSON 中是字符串，前端应声明 string 而不是 Date" };
      }
      if (member.kind === "string-literal") {
        return { ok: false, reason: "前端把 string 收窄成了字面量类型；后端未约束枚举，应为 string" };
      }
      return { ok: false, reason: reasonFor(member, "后端 string 只能对应 TS string（不接受 any/unknown）") };
    case "boolean":
      if (member.kind === "boolean") return { ok: true };
      return { ok: false, reason: reasonFor(member, "后端 boolean 只能对应 TS boolean") };
    case "dynamic-object":
      if (member.kind === "record") {
        if (!member.keyType || member.keyType.kind !== "string") {
          return {
            ok: false,
            reason: `Record 的键类型应为 string（后端为 dict[str, ...]）；实际为 ${member.keyType ? member.keyType.raw : "缺失"}`,
          };
        }
        return matchRecordValue(member, expected);
      }
      if (member.kind === "object") {
        return {
          ok: false,
          reason: "后端是动态字典，前端应声明 Record<string, any | unknown>；object 无法按键读取值",
        };
      }
      if (member.kind === "object-literal") {
        return {
          ok: false,
          reason: "后端是动态字典，前端应声明 Record<string, any | unknown>；固定结构对象字面量不匹配",
        };
      }
      return {
        ok: false,
        reason: reasonFor(member, "后端为动态字典（object+additionalProperties），前端应为 Record<string, any> 或 Record<string, unknown>"),
      };
    default:
      return { ok: false, reason: `脚本不支持比对后端类型 ${expected.kind}` };
  }
}

function compareDeclaredField({ schemaName, fieldName, expected, tsField, problems }) {
  const where = `${schemaName}.${fieldName}`;

  // 1) 必填性（双向一致）
  if (expected.required && tsField.allowsUndefined) {
    problems.push(
      `${where}：必填性不一致——后端 OpenAPI required 包含该字段（必填），前端必须必填且类型不含 undefined；` +
        `当前为可选 ${tsField.rawType}${tsField.optional ? "（带 ?）" : "（含 undefined）"}`,
    );
  }
  if (!expected.required && !tsField.allowsUndefined) {
    problems.push(
      `${where}：必填性不一致——后端未将该字段列入 required（可选，响应可省略/允许 undefined），` +
        `前端必须声明为可选（? 或 | undefined）；当前为必填 ${tsField.rawType}`,
    );
  }

  // 2) 可空性（双向一致；Any 天然包含 null，跳过）
  if (expected.kind !== "any") {
    if (expected.nullable && !tsField.nullable) {
      problems.push(
        `${where}：可空性不一致——后端为 nullable（${expected.desc}），前端类型必须包含 null；当前为 ${tsField.rawType}`,
      );
    }
    if (!expected.nullable && tsField.nullable) {
      problems.push(
        `${where}：可空性不一致——后端非 nullable（${expected.desc}），前端类型不应包含 null；当前为 ${tsField.rawType}`,
      );
    }
  }

  // 3) 类型一致
  const typeMatch = matchExpectedType(expected, tsField);
  if (!typeMatch.ok) {
    problems.push(
      `${where}：类型不一致——后端为 ${expected.desc}，前端为 ${tsField.rawType}；${typeMatch.reason}`,
    );
  }
}

// ---------------------------------------------------------------------------
// 主流程
// ---------------------------------------------------------------------------

function main() {
  const options = parseCli(process.argv.slice(2));
  if (options.help) {
    console.log(USAGE);
    console.log("检查 OpenAPI components.schemas.JobBrief / JobRetryResponse 与 jobs.ts 类型契约是否一致。");
    process.exit(0);
  }

  let openapiText;
  try {
    openapiText = readFileSync(options.openapi, "utf8");
  } catch (error) {
    fatal(`无法读取 OpenAPI 文件 ${options.openapi}（${error.message}）`);
  }
  let openapi;
  try {
    openapi = JSON.parse(openapiText);
  } catch (error) {
    fatal(`OpenAPI 文件不是合法 JSON：${options.openapi}（${error.message}）`);
  }
  if (!isPlainObject(openapi)) fatal(`OpenAPI 文件顶层应为 JSON 对象：${options.openapi}`);

  let sourceText;
  try {
    sourceText = readFileSync(options.source, "utf8");
  } catch (error) {
    fatal(`无法读取前端源码 ${options.source}（${error.message}）`);
  }

  const sourceFile = ts.createSourceFile(
    options.source,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TS,
  );
  const transpile = ts.transpileModule(sourceText, {
    fileName: options.source,
    reportDiagnostics: true,
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext },
  });
  const syntaxErrors = (transpile.diagnostics ?? []).filter(
    (diagnostic) => diagnostic.category === ts.DiagnosticCategory.Error,
  );
  if (syntaxErrors.length > 0) {
    const details = syntaxErrors.map((diagnostic) => {
      let location = "";
      if (diagnostic.file && typeof diagnostic.start === "number") {
        const { line, character } = diagnostic.file.getLineAndCharacterOfPosition(diagnostic.start);
        location = `:${line + 1}:${character + 1}`;
      }
      return `${displayPath(options.source)}${location} ${ts.flattenDiagnosticMessageText(diagnostic.messageText, " ")}`;
    });
    fatal(`前端源码存在语法错误：\n  - ${details.join("\n  - ")}`);
  }

  const problems = [];
  const compatAdditions = [];

  // 1) 读取后端 schema
  const backendSchemas = new Map();
  const schemasRoot = openapi?.components?.schemas;
  for (const schemaName of ["JobBrief", "JobRetryResponse"]) {
    try {
      if (!isPlainObject(schemasRoot)) {
        throw new ContractError("OpenAPI 缺少 components.schemas（不是有效的 FastAPI OpenAPI JSON？）");
      }
      if (!(schemaName in schemasRoot)) {
        throw new ContractError(`OpenAPI 缺少 components.schemas.${schemaName}`);
      }
      const resolved = derefSchema(schemasRoot[schemaName], { openapi });
      if (!isPlainObject(resolved)) {
        throw new ContractError(`components.schemas.${schemaName} 解析后不是对象`);
      }
      if (!isPlainObject(resolved.properties)) {
        throw new ContractError(`components.schemas.${schemaName} 缺少 properties`);
      }
      const required = new Set(Array.isArray(resolved.required) ? resolved.required : []);
      for (const requiredName of required) {
        if (!(requiredName in resolved.properties)) {
          problems.push(
            `OpenAPI ${schemaName}.required 引用了不存在的属性 ${requiredName}（后端 schema 不自洽）`,
          );
        }
      }
      backendSchemas.set(schemaName, { resolved, properties: resolved.properties, required });
    } catch (error) {
      problems.push(`读取 OpenAPI ${schemaName} 失败：${error.message}`);
    }
  }

  // 2) 读取前端 interface
  const frontendDecls = new Map();
  for (const tsName of ["Job", "JobRetryResponse"]) {
    const declaration = findTypeDeclaration(sourceFile, tsName);
    if (!declaration) {
      problems.push(
        `前端 ${displayPath(options.source)} 未找到 interface ${tsName}（脚本需要该契约声明；请确认名称/导出未改动）`,
      );
      continue;
    }
    const fields = extractTsFields(declaration, sourceFile, tsName, problems);
    frontendDecls.set(tsName, { declaration, fields });
  }

  // 3) 逐字段比对
  const pairs = [
    { schemaName: "JobBrief", tsName: "Job" },
    { schemaName: "JobRetryResponse", tsName: "JobRetryResponse" },
  ];
  const stats = [];
  for (const { schemaName, tsName } of pairs) {
    const backend = backendSchemas.get(schemaName);
    const frontend = frontendDecls.get(tsName);
    if (!backend || !frontend) continue;

    let commonCount = 0;
    for (const [fieldName, tsField] of frontend.fields) {
      if (!(fieldName in backend.properties)) {
        const hint =
          schemaName === "JobRetryResponse" && fieldName === "reused"
            ? "（reused 必须由后端 JobRetryResponse 声明为可选字段；若响应模型未声明该字段，请先对齐后端契约）"
            : "（后端已删除该字段或前端脑补字段，需对齐后再合并）";
        problems.push(
          `${schemaName}.${fieldName}：前端 interface ${tsName} 声明了该字段，但后端 OpenAPI ${schemaName}.properties 中不存在${hint}`,
        );
        continue;
      }
      let expected;
      try {
        expected = {
          ...extractExpected(backend.properties[fieldName], { openapi }),
          required: backend.required.has(fieldName),
        };
      } catch (error) {
        problems.push(
          `${schemaName}.${fieldName}：无法解析后端 schema，无法确认跨端契约（${error.message}）`,
        );
        continue;
      }
      commonCount += 1;
      compareDeclaredField({ schemaName, fieldName, expected, tsField, problems });
    }

    // 后端新增字段（前端未声明）→ 允许通过，仅记录
    const addedFields = [];
    for (const [fieldName, rawProperty] of Object.entries(backend.properties)) {
      if (frontend.fields.has(fieldName)) continue;
      const required = backend.required.has(fieldName);
      let typeLabel = "未知类型";
      try {
        typeLabel = extractExpected(rawProperty, { openapi }).shortLabel;
      } catch {
        typeLabel = "脚本未支持的 schema 形态";
      }
      const entry = { schemaName, tsName, fieldName, required, typeLabel };
      addedFields.push(entry);
      compatAdditions.push(entry);
    }
    stats.push({ schemaName, tsName, commonCount, declaredCount: frontend.fields.size, addedFields });
  }

  // 4) 汇总输出
  if (problems.length > 0) {
    console.error(`任务契约检查失败（${problems.length} 项）：`);
    for (const problem of problems) console.error(`- ${problem}`);
    console.error(
      `  OpenAPI：${displayPath(options.openapi)}；前端源码：${displayPath(options.source)}`,
    );
    process.exit(1);
  }

  const pairSummaries = stats.map(
    (item) => `${item.schemaName} ↔ ${item.tsName}（${item.commonCount} 个共同字段）`,
  );
  console.log(`任务契约检查通过：${pairSummaries.join("、")}的必填性、类型与可空性一致。`);
  for (const item of stats) {
    console.log(
      `  - ${item.schemaName} ↔ ${item.tsName}：已比对共同字段 ${item.commonCount} 个，前端声明字段 ${item.declaredCount} 个`,
    );
  }
  if (compatAdditions.length === 0) {
    console.log("  - 后端兼容新增字段（前端未声明，按策略允许）：无");
  } else {
    const labels = compatAdditions.map(
      (item) =>
        `${item.schemaName}.${item.fieldName}（${item.typeLabel}，${item.required ? "required" : "optional"}）`,
    );
    console.log(`  - 后端兼容新增字段（前端未声明，按策略允许）：${labels.join("、")}`);
  }
  console.log(`  - OpenAPI：${displayPath(options.openapi)}`);
  console.log(`  - 前端源码：${displayPath(options.source)}`);
}

main();
