/** API 请求表单和持久化数据分开。表单为显示补的默认值不能写回未改动的内容。 */
type Data = Record<string, any>;
type GroupKey = "path_params" | "query" | "headers";
type Pair = {name: string; value: string};
type Group = {key: GroupKey; label: string; rows: Pair[]};
type BodyMode = "json" | "text";
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const has = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value,key);

function parse(text: string) {
  try { return JSON.parse(text); } catch { return text; }
}

/** 普通文本和占位符按原样显示。能被 JSON 解析的字符串必须加引号才能无损往返。 */
export function fieldText(value: unknown): string {
  if (typeof value === "string" && value !== "" && parse(value) === value) return value;
  return JSON.stringify(value) ?? "";
}

export function fieldType(text: string) {
  if (/^\{\{\s*[a-zA-Z_]\w*\s*\}\}$/.test(text)) return "变量";
  const value = parse(text);
  if (value === null) return "空值";
  if (Array.isArray(value)) return "数组";
  if (typeof value === "number") return "数字";
  if (typeof value === "boolean") return "布尔";
  if (typeof value === "object") return "对象";
  return "文本";
}

function pairs(data: Data, key: GroupKey, label: string): Group {
  const rows = Object.entries(data[key] ?? {}).map(([name,item]: [string,any]) => {
    const value = key==="path_params" && item && typeof item==="object" && has(item,"value") ? item.value : item;
    return {name, value:key==="headers" && typeof value==="string" ? value : fieldText(value)};
  });
  return {key,label,rows};
}

export function requestDraft(data: Data) {
  const bodyMode: BodyMode = typeof data.body === "string" && data.body_format !== "json" ? "text" : "json";
  const variables: Data[] = (data.variables || []).map((item: Data) => ({
    ...item, type:item.type || "value", sensitive:item.sensitive ?? true, valueText:fieldText(item.value),
    ...(item.type==="random_int" ? {min:item.min ?? 1,max:item.max ?? 1000000} : {}),
    ...(item.type==="random_string" ? {length:item.length ?? 12} : {}),
  }));
  const extracts: Data[] = (data.extract || []).map((item: Data) => ({
    ...item, source:item.source || "json", required:item.required ?? true, sensitive:item.sensitive ?? true,
  }));
  return {
    method:data.method || "GET", path:data.path_template || data.path || "/",
    groups:[pairs(data,"path_params","路径参数"),pairs(data,"query","查询参数"),pairs(data,"headers","请求头")],
    bodyMode, body:data.body == null ? "" : bodyMode==="text" ? data.body : JSON.stringify(data.body,null,2),
    variables, extracts,
  };
}

type Draft = ReturnType<typeof requestDraft>;

function checkNumbers(value: unknown) {
  if (typeof value==="number" && (!Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value)))) {
    throw new Error("请求含无法精确保存的数字。长整数编号请按接口要求用双引号写为文本。");
  }
  if (value && typeof value==="object") Object.values(value).forEach(checkNumbers);
}

/** 先由原生解析器验证语法，再核对每个对象的键，避免同名字段静默覆盖。 */
export function inspectJsonBody(text: string) {
  function invalid(message: string, offset=0) {
    const line=text.slice(0,offset).split(/\r\n?|\n/).length;
    return {value:undefined, error:"请求体第 "+line+" 行"+message, offset};
  }

  let value: unknown = null;
  try {
    if (text.trim()) value=JSON.parse(text);
  } catch (error) {
    // 浏览器的解析错误可能带有用户输入。只取位置。
    const position=error instanceof Error ? /at position (\d+)/.exec(error.message) : null;
    const offset=position ? Math.min(text.length,Number(position[1])) : text.length;
    return invalid("附近不是合法 JSON，请检查格式或切换到原始文本。",offset);
  }
  const objects: Set<string>[]=[];
  for (const match of text.matchAll(/[{}]|"(?:[^"\\]|\\.)*"(?:\s*:)?/g)) {
    const token=match[0];
    if (token==="{") objects.push(new Set());
    else if (token==="}") objects.pop();
    else if (token.endsWith(":")) {
      const name=JSON.parse(token.slice(0,-1));
      const keys=objects[objects.length-1];
      if (keys.has(name)) return invalid("有重复字段，请确认只保留一个或修改字段名。",match.index);
      keys.add(name);
    }
  }
  try { checkNumbers(value); }
  catch { return {value:undefined, error:"请求体含无法精确保存的数字。长整数编号请按接口要求加双引号。", offset:0}; }
  return {value,error:"",offset:0};
}

function groupValue(group: Group, before: Group, source: Data) {
  const seen = new Set<string>();
  const original = new Map(before.rows.map(row=>[row.name,row.value]));
  return Object.fromEntries(group.rows.map(({name,value},i) => {
    const key = group.key==="headers" ? name.toLowerCase() : name;
    if (!name.trim() || seen.has(key)) throw new Error(group.label+"第 "+(i+1)+" 行名称不能为空或重复");
    seen.add(key);
    if (has(source,name) && original.get(name)===value) return [name,source[name]];
    if (group.key==="headers") return [name,value];
    const parsed = parse(value);
    if (group.key==="query") return [name,parsed];
    const meta = has(source,name) && typeof source[name]==="object" ? source[name] : {};
    return [name,{...meta,value:parsed}];
  }));
}

function variableValue(row: Data, i: number) {
  const data: Data = {name:row.name, type:row.type, sensitive:row.sensitive};
  const label = "第 "+(i+1)+" 个变量";
  if (row.type==="value") {
    data.value = parse(row.valueText);
    if (!["string","number","boolean"].includes(typeof data.value))
      throw new Error(label+"的固定值应为文本、数字或布尔值");
  } else if (row.type==="random_string") {
    if (!Number.isInteger(row.length) || row.length<1 || row.length>128)
      throw new Error(label+"的随机字符串长度应为 1 至 128 的整数");
    data.length = row.length;
  } else if (row.type==="random_int") {
    if (![row.min,row.max].every(Number.isInteger) || row.min < -2147483648 || row.max > 2147483647 || row.min>row.max)
      throw new Error(label+"的整数范围无效，请核对最小值和最大值");
    Object.assign(data,{min:row.min,max:row.max});
  }
  return data;
}

export function requestChange(original: Data, before: Draft, draft: Draft): Data | undefined {
  if (same(before,draft)) return undefined;
  const next = {...original};
  if (draft.method!==before.method) next.method = draft.method;
  for (const [i,group] of draft.groups.entries()) {
    if (!same(group,before.groups[i])) next[group.key] = groupValue(group,before.groups[i],original[group.key] ?? {});
  }
  if (draft.path!==before.path || next.path_params!==original.path_params) {
    if (!draft.path.startsWith("/") || draft.path.startsWith("//")) throw new Error("请填写以 / 开头的相对接口路径");
    next.path_template = draft.path;
    next.path = draft.path.replace(/(?<!\{)\{([^{}]+)\}(?!\})/g,(raw:string,key:string) => {
      if (!has(next.path_params ?? {},key)) return raw;
      const item = next.path_params[key];
      const value = item && typeof item==="object" ? item.value : item;
      return encodeURIComponent(String(value ?? ""));
    });
  }
  if (draft.body!==before.body || draft.bodyMode!==before.bodyMode) {
    // 仅最外层的 JSON 字符串需要单独标识。旧字符串继续按原始文本发出。
    delete next.body_format;
    if (draft.bodyMode==="text") next.body = draft.body;
    else {
      const result=inspectJsonBody(draft.body);
      if (result.error) throw new Error(result.error);
      next.body=result.value;
      if (typeof next.body==="string") next.body_format = "json";
    }
  }
  for (const key of ["variables","extracts"] as const) {
    if (same(draft[key],before[key])) continue;
    const field = key==="variables" ? "variables" : "extract";
    const rows = new Map(before[key].map((row,i)=>[row.name,i]));
    next[field] = draft[key].map((row,i) => {
      const prev = rows.get(row.name);
      if (prev!==undefined && same(row,before[key][prev])) return original[field][prev];
      return key==="variables" ? variableValue(row,i) : {...row};
    });
  }
  if (same(next,original)) return undefined;
  checkNumbers(next);
  return next;
}
