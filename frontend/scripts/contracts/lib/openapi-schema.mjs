// 契约检查公共核心：OpenAPI 工件读取与 Schema 解析/归一化/基线↔live 比较。
//
// 依赖边界：仅 node 标准库；不导入任何业务检查器、业务模块或前端源码。
// 业务域常量（schema pairs、路径响应引用、联合分支、API 返回表、错误文案前缀）
// 必须保留在对应检查器/配置中，通过参数传入。
import { readFileSync } from "node:fs";

export class ContractError extends Error {}

export function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** 读取 JSON 文件；IO/JSON 错误经调用方 fatal 输出（保持各检查器错误前缀与退出码 2）。 */
export function loadJsonFile(path, label, fatal) {
  let text;
  try {
    text = readFileSync(path, "utf8");
  } catch (error) {
    fatal(`无法读取${label} ${path}（${error.message}）`);
  }
  try {
    return JSON.parse(text);
  } catch (error) {
    fatal(`${label}不是合法 JSON：${path}（${error.message}）`);
  }
}

/**
 * 读取 OpenAPI 基线工件与可选 live OpenAPI（保持读取/顶层校验顺序与原有 fatal 文案一致）。
 * 返回 { contract, live }；live 未提供时为 null。
 */
export function loadOpenApiInputs(options, fatal) {
  const contract = loadJsonFile(options.contract, "基线契约工件", fatal);
  const live = options.openapi ? loadJsonFile(options.openapi, " live OpenAPI ", fatal) : null;
  if (!isPlainObject(contract)) fatal(`基线契约工件顶层应为 JSON 对象：${options.contract}`);
  if (live !== null && !isPlainObject(live)) fatal(`live OpenAPI 顶层应为 JSON 对象：${options.openapi}`);
  return { contract, live };
}

export function refName(ref) {
  if (typeof ref !== "string" || !ref.startsWith("#/components/schemas/")) return null;
  return ref.slice("#/components/schemas/".length);
}

export function resolveRef(schema, root) {
  let current = schema;
  const seen = new Set();
  while (isPlainObject(current) && typeof current.$ref === "string") {
    const ref = current.$ref;
    if (seen.has(ref)) throw new ContractError(`循环 $ref：${ref}`);
    seen.add(ref);
    if (!ref.startsWith("#/components/schemas/")) throw new ContractError(`不支持的外部 $ref：${ref}`);
    const name = refName(ref);
    current = root?.components?.schemas?.[name];
    if (current === undefined) throw new ContractError(`无法解析 $ref：${ref}`);
  }
  return current;
}

// ---------------------------------------------------------------------------
// OpenAPI schema 归一化
// ---------------------------------------------------------------------------

/** 字段级 schema 指纹：用于 baseline vs live 对比（允许 live 额外字段，但基线字段必须一致）。 */
export function schemaFingerprint(raw, root, stack = []) {
  if (!isPlainObject(raw)) throw new ContractError("schema 不是对象");
  if (typeof raw.$ref === "string") {
    const name = refName(raw.$ref);
    if (!name) throw new ContractError(`不支持的外部 $ref：${raw.$ref}`);
    return `ref:${name}`;
  }
  const schema = raw;
  if ("const" in schema) return `literal:${JSON.stringify(schema.const)}`;
  if (Array.isArray(schema.enum)) {
    if (schema.enum.length === 1) return `literal:${JSON.stringify(schema.enum[0])}`;
    return `enum:${JSON.stringify([...schema.enum].sort())}`;
  }
  const typeName = Array.isArray(schema.type) ? schema.type.find((t) => t !== "null") : schema.type;
  if (Array.isArray(schema.anyOf) || Array.isArray(schema.oneOf)) {
    const parts = schema.anyOf || schema.oneOf;
    return `union:${parts.map((part) => schemaFingerprint(part, root, stack)).sort().join("|")}`;
  }
  if (typeName === "array") {
    return `array<${schemaFingerprint(schema.items || {}, root, stack)}>`;
  }
  if (typeName === "integer" || typeName === "number") return "number";
  if (typeName === "string") return schema.format === "date-time" ? "string:date-time" : "string";
  if (typeName === "boolean") return "boolean";
  if (typeName === "null") return "null";
  if (typeName === "object" || schema.properties) {
    if (schema.properties) return `object(addl=${schema.additionalProperties !== false ? "yes" : "no"})`;
    // 无 properties 的动态对象必须区分「开放映射」与「闭合空对象」：
    // baseline 是开放动态 dict 时，live 去掉 additionalProperties 或改成 false 会静默丢弃字段。
    if (schema.additionalProperties === true) return "map-open<any>";
    if (isPlainObject(schema.additionalProperties)) {
      return `map-open<${schemaFingerprint(schema.additionalProperties, root, stack)}>`;
    }
    return "map-closed";
  }
  if (typeName === undefined) return "any";
  throw new ContractError(`不支持的 schema 形态：${JSON.stringify(schema).slice(0, 120)}`);
}

/** 把 schema 归一化为前端 TS 字段期望（对象内部的属性比较）。 */
export function expectedFromSchema(raw, root) {
  if (!isPlainObject(raw)) throw new ContractError("schema 不是对象");
  if (typeof raw.$ref === "string") {
    const name = refName(raw.$ref);
    if (!name) throw new ContractError(`不支持的外部 $ref：${raw.$ref}`);
    return { kind: "ref", name };
  }
  if ("const" in raw) return { kind: "literal", value: raw.const };
  if (Array.isArray(raw.enum)) {
    if (raw.enum.length === 1) return { kind: "literal", value: raw.enum[0] };
    return { kind: "enum", values: raw.enum };
  }
  if (Array.isArray(raw.anyOf) || Array.isArray(raw.oneOf)) {
    const parts = raw.anyOf || raw.oneOf;
    const nonNull = parts.filter((part) => !(isPlainObject(part) && part.type === "null"));
    const nullable = nonNull.length < parts.length;
    if (nonNull.length > 1) {
      // A2-3A 最小扩展：只接受数值联合（integer | number），用于保留 progress 的 0/0.0 原表示；
      // 一般字段联合仍明确失败，不静默放宽。
      if (nonNull.every((part) => isPlainObject(part) && (part.type === "integer" || part.type === "number"))) {
        return { kind: "number", nullable };
      }
      throw new ContractError(`字段联合类型不受支持：${JSON.stringify(raw).slice(0, 120)}`);
    }
    if (nonNull.length !== 1) throw new ContractError(`字段联合类型不受支持：${JSON.stringify(raw).slice(0, 120)}`);
    const inner = expectedFromSchema(nonNull[0], root);
    return { ...inner, nullable: inner.nullable || nullable };
  }
  if (raw.type === "array") {
    const itemRaw = raw.items || {};
    const item = typeof itemRaw.$ref === "string" ? { kind: "ref", name: refName(itemRaw.$ref) } : expectedFromSchema(itemRaw, root);
    return { kind: "array", item };
  }
  if (raw.type === "integer" || raw.type === "number") return { kind: "number" };
  if (raw.type === "string") return { kind: "string" };
  if (raw.type === "boolean") return { kind: "boolean" };
  if (raw.type === "object") {
    if (raw.properties) return { kind: "object" };
    if (raw.additionalProperties === true) return { kind: "map", value: { kind: "any" } };
    if (isPlainObject(raw.additionalProperties)) {
      return { kind: "map", value: expectedFromSchema(raw.additionalProperties, root) };
    }
    return { kind: "map-closed" };
  }
  throw new ContractError(`不支持的字段 schema：${JSON.stringify(raw).slice(0, 120)}`);
}

export function requiredSet(schema) {
  return new Set(Array.isArray(schema.required) ? schema.required : []);
}

/** 校验基线 OpenAPI 中某对象 schema 的字段在 live schema 中仍存在且类型/必填性一致；live 可多字段。 */
export function compareBaselineObjectToLive(schemaName, baselineRoot, liveRoot, problems) {
  const baselineRaw = baselineRoot?.components?.schemas?.[schemaName];
  const liveRaw = liveRoot?.components?.schemas?.[schemaName];
  if (!isPlainObject(baselineRaw)) {
    problems.push(`基线工件缺少 schema ${schemaName}`);
    return;
  }
  if (!isPlainObject(liveRaw)) {
    problems.push(`后端 OpenAPI 缺少 schema ${schemaName}`);
    return;
  }
  const baseline = resolveRef(baselineRaw, baselineRoot);
  const live = resolveRef(liveRaw, liveRoot);
  if (!isPlainObject(baseline) || !isPlainObject(live)) {
    problems.push(`schema ${schemaName} 解析后不是对象`);
    return;
  }
  const baselineProps = baseline.properties || {};
  const liveProps = live.properties || {};
  const baselineRequired = requiredSet(baseline);
  const liveRequired = requiredSet(live);
  // 对基线声明的全部字段（含可选字段）检查存在性、必填性与类型；live 额外字段允许。
  for (const field of Object.keys(baselineProps)) {
    if (!(field in liveProps)) {
      problems.push(`${schemaName}.${field}：基线字段在后端 OpenAPI 中缺失（被删除或改名）`);
      continue;
    }
    const baseRequired = baselineRequired.has(field);
    const liveIsRequired = liveRequired.has(field);
    if (baseRequired && !liveIsRequired) {
      problems.push(`${schemaName}.${field}：基线必需字段在后端 OpenAPI 中不再是 required`);
    }
    if (!baseRequired && liveIsRequired) {
      problems.push(`${schemaName}.${field}：基线可省略/非必填字段在后端 OpenAPI 中变成 required`);
    }
    try {
      const baseFp = schemaFingerprint(baselineProps[field], baselineRoot);
      const liveFp = schemaFingerprint(liveProps[field], liveRoot);
      if (baseFp !== liveFp) {
        problems.push(`${schemaName}.${field}：后端类型漂移（基线 ${baseFp}，live ${liveFp}）`);
      }
    } catch (error) {
      problems.push(`${schemaName}.${field}：无法比较后端 schema（${error.message}）`);
    }
  }
  // 基线字段的额外属性策略：基线允许兼容新增（additionalProperties=true）时 live 也必须保留该弹性。
  if (baseline.additionalProperties === true && live.additionalProperties !== true) {
    problems.push(`${schemaName}：基线允许兼容新增字段，但 live additionalProperties 不是 true（会过滤动态/兼容字段）`);
  }
}
