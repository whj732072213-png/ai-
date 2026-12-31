// 契约检查公共核心：TypeScript AST 解析与基线 Schema ↔ 前端类型比较。
//
// 依赖边界：仅 node 标准库、既有 typescript 依赖与本目录 openapi-schema.mjs；
// 不导入业务检查器/业务模块。schema 名称 → TS 类型名称映射由调用方通过 options 提供
// （默认同名），项目域映射保留在 check-project-contract.mjs。
import { readFileSync } from "node:fs";
import ts from "typescript";

import {
  expectedFromSchema,
  isPlainObject,
  requiredSet,
  resolveRef,
} from "./openapi-schema.mjs";

const identityTsName = (name) => name;

/** 读取前端契约源码并做语法校验（错误经调用方 fatal 输出，保持各检查器错误前缀）。 */
export function parseTypeScriptSource(sourcePath, fatal) {
  let sourceText;
  try {
    sourceText = readFileSync(sourcePath, "utf8");
  } catch (error) {
    fatal(`无法读取前端源码 ${sourcePath}（${error.message}）`);
  }
  const sourceFile = ts.createSourceFile(sourcePath, sourceText, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const transpile = ts.transpileModule(sourceText, {
    fileName: sourcePath,
    reportDiagnostics: true,
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext },
  });
  const syntaxErrors = (transpile.diagnostics ?? []).filter((d) => d.category === ts.DiagnosticCategory.Error);
  if (syntaxErrors.length > 0) {
    fatal(`前端源码存在语法错误：${syntaxErrors.map((d) => ts.flattenDiagnosticMessageText(d.messageText, " ")).join("；")}`);
  }
  return sourceFile;
}

export function findInterface(sourceFile, name) {
  for (const statement of sourceFile.statements) {
    if (ts.isInterfaceDeclaration(statement) && statement.name.text === name) return statement;
  }
  return null;
}

export function findTypeAlias(sourceFile, name) {
  for (const statement of sourceFile.statements) {
    if (ts.isTypeAliasDeclaration(statement) && statement.name.text === name) return statement;
  }
  return null;
}

export function findFunction(sourceFile, name) {
  for (const statement of sourceFile.statements) {
    if (ts.isFunctionDeclaration(statement) && statement.name?.text === name) return statement;
  }
  return null;
}

function unwrapParens(node) {
  let current = node;
  while (current && ts.isParenthesizedTypeNode(current)) current = current.type;
  return current;
}

export function flattenUnion(node) {
  const current = unwrapParens(node);
  if (current && ts.isUnionTypeNode(current)) return current.types.flatMap((item) => flattenUnion(item));
  return [current];
}

/** 把 TS 类型节点归一化为：{nullable, allowsUndefined, members[]}。 */
export function classifyTsType(node) {
  const members = [];
  let nullable = false;
  let allowsUndefined = false;
  for (const part of flattenUnion(node)) {
    if (!part) continue;
    if (ts.isLiteralTypeNode(part)) {
      const literal = part.literal;
      if (literal.kind === ts.SyntaxKind.NullKeyword) {
        nullable = true;
        continue;
      }
      if (literal.kind === ts.SyntaxKind.TrueKeyword) members.push({ kind: "literal", value: true });
      else if (literal.kind === ts.SyntaxKind.FalseKeyword) members.push({ kind: "literal", value: false });
      else if (ts.isStringLiteral(literal)) members.push({ kind: "literal", value: literal.text });
      else if (ts.isNumericLiteral(literal)) members.push({ kind: "literal", value: Number(literal.text) });
      else members.push({ kind: "other", raw: part.getText() });
      continue;
    }
    if (part.kind === ts.SyntaxKind.NumberKeyword) {
      members.push({ kind: "number" });
      continue;
    }
    if (part.kind === ts.SyntaxKind.StringKeyword) {
      members.push({ kind: "string" });
      continue;
    }
    if (part.kind === ts.SyntaxKind.BooleanKeyword) {
      members.push({ kind: "boolean" });
      continue;
    }
    if (part.kind === ts.SyntaxKind.AnyKeyword) {
      members.push({ kind: "any" });
      continue;
    }
    if (part.kind === ts.SyntaxKind.UnknownKeyword) {
      members.push({ kind: "unknown" });
      continue;
    }
    if (part.kind === ts.SyntaxKind.NullKeyword) {
      nullable = true;
      continue;
    }
    if (part.kind === ts.SyntaxKind.UndefinedKeyword) {
      allowsUndefined = true;
      continue;
    }
    if (ts.isArrayTypeNode(part)) {
      members.push({ kind: "array", element: classifyTsType(part.elementType) });
      continue;
    }
    if (ts.isTypeReferenceNode(part)) {
      const name = part.typeName.getText();
      const args = part.typeArguments || [];
      if (name === "Array" || name === "ReadonlyArray") {
        members.push({ kind: "array", element: args[0] ? classifyTsType(args[0]) : null });
        continue;
      }
      if (name === "Record") {
        members.push({ kind: "record", value: args[1] ? classifyTsType(args[1]) : null });
        continue;
      }
      if (name === "Date") {
        members.push({ kind: "date" });
        continue;
      }
      members.push({ kind: "ref", name });
      continue;
    }
    members.push({ kind: "other", raw: part.getText() });
  }
  return { nullable, allowsUndefined, members };
}

export function parseInterfaceFields(sourceFile, interfaceNode, problems, label) {
  const fields = new Map();
  for (const member of interfaceNode.members) {
    if (ts.isIndexSignatureDeclaration(member)) {
      problems.push(`前端 ${label} 含索引签名（不允许用宽泛索引绕过依赖字段校验）`);
      continue;
    }
    if (!ts.isPropertySignature(member)) {
      problems.push(`前端 ${label} 含非属性成员 ${member.getText(sourceFile).slice(0, 60)}`);
      continue;
    }
    let name;
    if (ts.isIdentifier(member.name) || ts.isStringLiteral(member.name) || ts.isNumericLiteral(member.name)) {
      name = member.name.text;
    } else {
      problems.push(`前端 ${label} 含不支持的计算属性名 ${member.name.getText(sourceFile)}`);
      continue;
    }
    if (!member.type) {
      problems.push(`前端 ${label}.${name} 缺少类型注解`);
      continue;
    }
    const classified = classifyTsType(member.type);
    fields.set(name, {
      name,
      optional: Boolean(member.questionToken) || classified.allowsUndefined,
      nullable: classified.nullable,
      members: classified.members,
      rawType: member.type.getText(sourceFile),
    });
  }
  return fields;
}

function describeTsMember(member) {
  if (!member) return "?";
  if (member.kind === "literal") return JSON.stringify(member.value);
  if (member.kind === "ref") return member.name;
  if (member.kind === "array") return `${describeTsMember(member.element?.members?.[0])}[]`;
  if (member.kind === "record") return `Record<string, ${describeTsMember(member.value?.members?.[0])}>`;
  return member.kind;
}

function describeMapValue(expectedValue) {
  if (!expectedValue || expectedValue.kind === "any") return "any";
  if (expectedValue.kind === "map") return `Record<string, ${describeMapValue(expectedValue.value)}>`;
  return expectedValue.kind;
}

/** 动态对象值比较：支持 any/标量（原行为）与嵌套 map（A2-3A 新增）；其他形态明确失败。
 * `baseline` 为顶层完整基线形态（如 Record<string, Record<string, number>>），递归时保持不变，
 * 使任意深度的值类型错误都定位到完整基线（既有 any/标量 map 文案逐字不变）。 */
function compareMapValue(expectedValue, tsValueMembers, { label, rawType, baseline, problems }) {
  const expectedKind = expectedValue?.kind;
  const mismatch = () => {
    problems.push(`${label}：动态对象值类型不一致（基线 ${baseline}，前端 ${rawType}）`);
  };
  if (expectedKind === "any" || expectedKind === undefined) {
    if (!(tsValueMembers.length === 1 && ["any", "unknown"].includes(tsValueMembers[0].kind))) mismatch();
    return;
  }
  if (expectedKind === "map") {
    if (tsValueMembers.length !== 1 || tsValueMembers[0].kind !== "record") {
      mismatch();
      return;
    }
    compareMapValue(expectedValue.value, tsValueMembers[0].value?.members || [], { label, rawType, baseline, problems });
    return;
  }
  if (expectedKind === "number" || expectedKind === "string" || expectedKind === "boolean") {
    if (!(tsValueMembers.length === 1 && tsValueMembers[0].kind === expectedKind)) mismatch();
    return;
  }
  mismatch();
}

/**
 * 比较单字段期望与前端字段。
 * tsNameForSchema：schema 名称 → 前端 TS 类型名解析器（默认同名；项目域传入 ProjectBrief→Project 映射）。
 * 保持原有错误定位/文案（`模块.字段：...`）与检查严格度不变。
 */
export function compareFieldToExpected({
  schemaName,
  fieldName,
  expected,
  tsField,
  required = true,
  problems,
  tsNameForSchema = identityTsName,
}) {
  const label = `${schemaName}.${fieldName}`;
  if (!tsField) {
    problems.push(`${label}：前端未声明基线依赖字段（删除/漏声明前端依赖字段）`);
    return;
  }
  if (required && tsField.optional) {
    problems.push(`${label}：必填性不一致（基线 required，但前端为可选/允许 undefined）`);
  }
  if (!required && !tsField.optional) {
    problems.push(`${label}：必填性不一致（基线可省略/非必填，但前端声明为必填）`);
  }
  if (expected.nullable) {
    if (!tsField.nullable) problems.push(`${label}：可空性不一致（基线允许 null，前端未声明 null）`);
  } else if (tsField.nullable) {
    problems.push(`${label}：可空性不一致（基线非空，但前端允许 null）`);
  }
  const members = tsField.members;
  if (expected.kind === "number" || expected.kind === "string" || expected.kind === "boolean") {
    if (members.length !== 1 || members[0].kind !== expected.kind) {
      problems.push(`${label}：类型不一致（基线 ${expected.kind}，前端 ${tsField.rawType}）`);
    }
    return;
  }
  if (expected.kind === "literal") {
    if (members.length !== 1 || members[0].kind !== "literal" || members[0].value !== expected.value) {
      problems.push(`${label}：字面量不一致（基线 ${JSON.stringify(expected.value)}，前端 ${tsField.rawType}）`);
    }
    return;
  }
  if (expected.kind === "enum") {
    const expectedKeys = expected.values.map((value) => JSON.stringify(value)).sort();
    const actualKeys = members.map((member) => (member.kind === "literal" ? JSON.stringify(member.value) : `non-literal:${member.kind}`)).sort();
    if (JSON.stringify(actualKeys) !== JSON.stringify(expectedKeys)) {
      problems.push(`${label}：枚举/字面量联合不一致（基线 ${JSON.stringify(expected.values)}，前端 ${tsField.rawType}）`);
    }
    return;
  }
  if (expected.kind === "map") {
    if (members.length !== 1 || members[0].kind !== "record") {
      // A2-3A 最小扩展：嵌套 map（如 Record<string, Record<string, number>>）给出真实基线形态；
      // 既有 any/标量 map 的文案保持不变（A2 Golden/契约测试不受影响）。
      const baseline = expected.value?.kind === "map"
        ? `Record<string, ${describeMapValue(expected.value)}>`
        : "Record<string, any|unknown>";
      problems.push(`${label}：动态对象类型不一致（基线 ${baseline}，前端 ${tsField.rawType}）`);
      return;
    }
    const valueMembers = members[0].value?.members || [];
    const baseline = `Record<string, ${describeMapValue(expected.value)}>`;
    compareMapValue(expected.value, valueMembers, { label, rawType: tsField.rawType, baseline, problems });
    return;
  }
  if (expected.kind === "ref") {
    const expectedTsName = tsNameForSchema(expected.name);
    if (members.length !== 1 || members[0].kind !== "ref" || members[0].name !== expectedTsName) {
      problems.push(`${label}：引用类型不一致（基线 ${expected.name}（前端应为 ${expectedTsName}），前端 ${tsField.rawType}）`);
    }
    return;
  }
  if (expected.kind === "array") {
    if (members.length !== 1 || members[0].kind !== "array") {
      problems.push(`${label}：数组类型不一致（基线数组，前端 ${tsField.rawType}）`);
      return;
    }
    const element = members[0].element;
    const elMembers = element?.members || [];
    if (expected.item.kind === "ref") {
      const expectedTsName = tsNameForSchema(expected.item.name);
      if (elMembers.length !== 1 || elMembers[0].kind !== "ref" || elMembers[0].name !== expectedTsName) {
        problems.push(`${label}：数组元素类型不一致（基线 ${expected.item.name}[]（前端应为 ${expectedTsName}[]），前端 ${tsField.rawType}）`);
      }
    } else if (expected.item.kind === "number" || expected.item.kind === "string" || expected.item.kind === "boolean") {
      if (elMembers.length !== 1 || elMembers[0].kind !== expected.item.kind) {
        problems.push(`${label}：数组元素类型不一致（基线 ${expected.item.kind}[]，前端 ${tsField.rawType}）`);
      }
    } else if (expected.item.kind === "map") {
      // A2-3B 最小扩展：动态对象数组（如抽样计划 items: Record<string, any>[]）。
      const baseline = `Record<string, ${describeMapValue(expected.item.value)}>[]`;
      if (elMembers.length !== 1 || elMembers[0].kind !== "record") {
        problems.push(`${label}：数组元素类型不一致（基线 ${baseline}，前端 ${tsField.rawType}）`);
      } else {
        compareMapValue(expected.item.value, elMembers[0].value?.members || [], {
          label,
          rawType: tsField.rawType,
          baseline,
          problems,
        });
      }
    } else {
      problems.push(`${label}：不支持的数组元素基线/前端组合`);
    }
    return;
  }
  problems.push(`${label}：暂不支持的基线字段形态 kind=${expected.kind}`);
}

/**
 * 基线对象 schema ↔ 前端接口字段比较。
 * options.tsNameForSchema：schema 名称 → 前端 TS 类型名解析器（默认同名）。
 */
export function compareBaselineSchemaToFrontend(schemaName, schemaRoot, tsFields, problems, options = {}) {
  const tsNameForSchema =
    typeof options?.tsNameForSchema === "function" ? options.tsNameForSchema : identityTsName;
  const raw = schemaRoot?.components?.schemas?.[schemaName];
  if (!isPlainObject(raw)) {
    problems.push(`基线工件缺少 schema ${schemaName}`);
    return 0;
  }
  const schema = resolveRef(raw, schemaRoot);
  if (!isPlainObject(schema) || !isPlainObject(schema.properties)) {
    problems.push(`基线 schema ${schemaName} 不是对象契约`);
    return 0;
  }
  const required = requiredSet(schema);
  let compared = 0;
  for (const [fieldName, propertySchema] of Object.entries(schema.properties)) {
    const isRequired = required.has(fieldName);
    const tsField = tsFields.get(fieldName);
    let expected;
    try {
      expected = expectedFromSchema(propertySchema, schemaRoot);
    } catch (error) {
      problems.push(`${schemaName}.${fieldName}：无法解析基线 schema（${error.message}）`);
      continue;
    }
    // 基线声明过的全部字段（含可省略字段）都要求前端声明，且必填性/可空性/类型一致。
    compareFieldToExpected({ schemaName, fieldName, expected, tsField, required: isRequired, problems, tsNameForSchema });
    compared += 1;
  }
  for (const fieldName of tsFields.keys()) {
    if (!(fieldName in schema.properties)) {
      problems.push(`${schemaName}.${fieldName}：前端声明了基线契约外字段；如为新增依赖字段，请更新基线工件/契约`);
    }
  }
  return compared;
}

export function promiseReturnTypeNames(retNode) {
  if (!retNode || !ts.isTypeReferenceNode(retNode) || retNode.typeName.getText() !== "Promise") return null;
  const inner = retNode.typeArguments?.[0];
  if (!inner) return null;
  return flattenUnion(inner).map((part) => {
    // A2-3B 最小扩展：顶层数组返回 `Promise<EvaluationBatch[]>`（保持 JSON 顶层数组，不强迫包装成对象）。
    // 仅支持单元素类型引用数组；既有对象/联合/别名的返回类型解析逐字不变。
    if (ts.isArrayTypeNode(part)) {
      return ts.isTypeReferenceNode(part.elementType) ? `${part.elementType.typeName.getText()}[]` : null;
    }
    return ts.isTypeReferenceNode(part) ? part.typeName.getText() : null;
  });
}
