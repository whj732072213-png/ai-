// 契约检查公共核心：路径响应引用、联合响应、前端联合别名与 API 返回类型校验。
//
// 依赖边界：仅既有 typescript 依赖与本目录 openapi-schema/typescript-contract；
// 不导入业务检查器/业务模块。路径、响应引用表、联合分支、API 返回表与提示文案由调用方配置。
import ts from "typescript";

import { isPlainObject, refName } from "./openapi-schema.mjs";
import {
  findFunction,
  findTypeAlias,
  flattenUnion,
  promiseReturnTypeNames,
} from "./typescript-contract.mjs";

export function responseSchema(spec, path, method, code) {
  return spec?.paths?.[path]?.[method]?.responses?.[code]?.content?.["application/json"]?.schema;
}

/**
 * 收集响应 schema 中的 $ref 名称。
 * 支持直接 $ref、anyOf/oneOf、以及数组 items / 对象 properties / additionalProperties 中的引用，
 * 以便未来模块能对「顶层数组响应」（不强制包成对象）做响应引用校验。
 */
export function refsInSchema(schema) {
  const out = [];
  if (!isPlainObject(schema)) return out;
  if (typeof schema.$ref === "string") {
    const name = refName(schema.$ref);
    if (name) out.push(name);
  }
  for (const key of ["anyOf", "oneOf"]) {
    if (Array.isArray(schema[key])) {
      for (const branch of schema[key]) out.push(...refsInSchema(branch));
    }
  }
  if (Array.isArray(schema.items)) {
    for (const item of schema.items) out.push(...refsInSchema(item));
  } else if (schema.items !== undefined) {
    out.push(...refsInSchema(schema.items));
  }
  if (isPlainObject(schema.properties)) {
    for (const property of Object.values(schema.properties)) out.push(...refsInSchema(property));
  }
  if (isPlainObject(schema.additionalProperties)) {
    out.push(...refsInSchema(schema.additionalProperties));
  }
  return out;
}

/**
 * 校验路径响应引用与联合分支。
 * - expectedResponseRefs 由调用方提供（含 path/method/code/refs）；
 * - expectedUnions 由调用方提供（含 path/method/code/branches）；
 * 不内置任何业务域常量（项目/执行各自的表保留在 check-*.mjs）。
 */
export function validateResponseRefs(
  spec,
  label,
  problems,
  expectedResponseRefs = [],
  expectedUnions = [],
) {
  for (const expected of expectedResponseRefs) {
    const schema = responseSchema(spec, expected.path, expected.method, expected.code);
    if (!isPlainObject(schema)) {
      problems.push(`${label}：${expected.method.toUpperCase()} ${expected.path} 的 ${expected.code} 响应 schema 缺失/为空`);
      continue;
    }
    const refs = refsInSchema(schema);
    if (!expected.refs.every((name) => refs.includes(name))) {
      problems.push(`${label}：${expected.method.toUpperCase()} ${expected.path} ${expected.code} 应引用 ${expected.refs.join("/")}，实际 ${refs.join(",") || "无 $ref"}`);
    }
  }
  for (const expectedUnion of expectedUnions) {
    const unionSchema = responseSchema(spec, expectedUnion.path, expectedUnion.method, expectedUnion.code);
    const routeLabel = `${expectedUnion.method.toUpperCase()} ${expectedUnion.path} ${expectedUnion.code}`;
    if (!isPlainObject(unionSchema)) {
      problems.push(`${label}：${routeLabel} 响应 schema 缺失`);
      continue;
    }
    const branches = unionSchema.anyOf || unionSchema.oneOf;
    if (!Array.isArray(branches)) {
      problems.push(`${label}：${routeLabel} 应声明联合响应（anyOf/oneOf）`);
      continue;
    }
    const names = [];
    for (const branch of branches) {
      const name = isPlainObject(branch) ? refName(branch.$ref) : null;
      if (!name) {
        problems.push(`${label}：${routeLabel} 联合分支必须是 $ref（发现未契约化内联/非引用分支）`);
        continue;
      }
      names.push(name);
    }
    for (const branch of expectedUnion.branches) {
      if (!names.includes(branch)) {
        problems.push(`${label}：${routeLabel} 缺少联合分支 ${branch}`);
      }
    }
    const unexpected = names.filter((name) => !expectedUnion.branches.includes(name));
    if (unexpected.length > 0) {
      problems.push(`${label}：${routeLabel} 出现未契约化联合分支 ${unexpected.join(", ")}`);
    }
    const unique = new Set(names);
    if (unique.size !== expectedUnion.branches.length || names.length !== unique.size) {
      problems.push(`${label}：${routeLabel} 联合分支应恰好为 ${expectedUnion.branches.join(" | ")}，实际 ${names.join(" | ")}`);
    }
  }
}

/**
 * 校验前端联合类型别名成员：必须恰好为 expectedBranches 中的引用成员（不允许额外/非引用）。
 * missingMessage/expectedDescription 由业务检查器传入以保持既有诊断文案不变。
 */
export function validateUnionAlias(
  sourceFile,
  { aliasName, expectedBranches, problems, missingMessage, expectedDescription = "" },
) {
  const alias = findTypeAlias(sourceFile, aliasName);
  if (!alias) {
    problems.push(missingMessage ?? `前端缺少 ${aliasName} 联合类型`);
    return;
  }
  const rawParts = flattenUnion(alias.type);
  const names = rawParts.map((part) => (ts.isTypeReferenceNode(part) ? part.typeName.getText() : null));
  if (
    names.some((name) => !name) ||
    names.length !== expectedBranches.length ||
    !expectedBranches.every((name) => names.includes(name))
  ) {
    const expectedDisplay = expectedDescription
      ? `${expectedDescription} ${expectedBranches.join(" | ")}`
      : ` ${expectedBranches.join(" | ")}`;
    problems.push(
      `${aliasName}：联合成员应恰好为${expectedDisplay}（不允许额外/非引用成员），实际 ${rawParts.map((part) => part.getText(sourceFile)).join(" | ") || "非联合"}`,
    );
  }
}

/** 校验前端 API 函数的精确返回类型（Promise<expected>）。 */
export function validateExactApiReturns(sourceFile, specs, problems) {
  for (const spec of specs) {
    const fn = findFunction(sourceFile, spec.name);
    if (!fn) {
      problems.push(`前端缺少 ${spec.name} 函数`);
      continue;
    }
    const names = promiseReturnTypeNames(fn.type);
    if (!(Array.isArray(names) && names.length === 1 && names[0] === spec.expected)) {
      problems.push(`${spec.name} 返回类型应为 Promise<${spec.expected}>，实际 ${fn.type ? fn.type.getText(sourceFile) : "未声明"}`);
    }
  }
}

/**
 * 校验前端 API 函数返回「联合别名或直接联合」：Promise<aliasName> 或 Promise<branch1 | branch2 ...>。
 * description 用于保留业务域既有诊断（如「（归档预览/确认联合）」）。
 */
export function validateAliasOrUnionApiReturn(
  sourceFile,
  { functionName, aliasName, expectedBranches, problems, description = "" },
) {
  const fn = findFunction(sourceFile, functionName);
  if (!fn) {
    problems.push(`前端缺少 ${functionName} 函数`);
    return;
  }
  const names = promiseReturnTypeNames(fn.type);
  const aliasOk = Array.isArray(names) && names.length === 1 && names[0] === aliasName;
  const unionOk =
    Array.isArray(names) &&
    names.every(Boolean) &&
    names.length === expectedBranches.length &&
    expectedBranches.every((name) => names.includes(name));
  if (!aliasOk && !unionOk) {
    problems.push(
      `${functionName} 返回类型应为 Promise<${aliasName}>${description}，实际 ${fn.type ? fn.type.getText(sourceFile) : "未声明"}`,
    );
  }
}
