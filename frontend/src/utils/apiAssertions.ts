/** 与执行器一致的基本编辑校验。完整 Schema、变量依赖及运行时值由服务端核对。 */
interface AssertionRow {
  type: string;
  path?: string;
  original: Record<string,unknown>;
  text: string;
  large?: boolean;
}

const variable = /\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}/;
const wholeVariable = /^\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}$/;

function validCode(code: unknown) {
  return typeof code === "string" ? wholeVariable.test(code)
    : typeof code === "number" && Number.isInteger(code) && code >= 100 && code <= 599;
}

function preservedSchema(row:AssertionRow) {
  return row.large && (row.type==="json_schema" || row.type==="schema");
}

function readExpected(row:AssertionRow): unknown {
  if (preservedSchema(row)) return row.original.expect;
  try { return JSON.parse(row.text); }
  catch { return row.text; }
}

export function assertionIssue(row:AssertionRow, expect=readExpected(row)): string {
  if (!row.type) return "请选择类型";
  if (!preservedSchema(row) && !row.text.trim()) return "缺少预期值，空字符串请填写两个双引号";
  switch(row.type) {
    case "status_code":
    case "status_not_in":
      if (Array.isArray(expect) && expect.length && expect.every(validCode)) return "";
      if (row.type==="status_code" && validCode(expect)) return "";
      return row.type==="status_code" ? "需填写 100–599 的状态码或状态码数组" : "需填写非空状态码数组，例如 [400,500]";
    case "jsonpath":
      return typeof row.path==="string" && row.path.trim() ? "" : "缺少 JSON 路径，根节点请用 $";
    case "contains":
      return expect==null || typeof expect==="string" && !expect.trim() ? "的文本预期不能为空" : "";
    case "schema":
    case "json_schema":
      return expect && typeof expect==="object" && !Array.isArray(expect) && Object.keys(expect).length
        ? "" : "的 Schema 必须是非空 JSON 对象";
    default:
      return typeof row.type==="string" && variable.test(row.type) ? "" : "的类型无效，请重新选择";
  }
}

export function assertionValue(row:AssertionRow, number:number) {
  const expect = readExpected(row);
  const issue = assertionIssue(row,expect);
  if (issue) throw new Error("第 "+number+" 条断言"+issue);
  const copy:Record<string,unknown> = {...row.original,type:row.type,expect};
  if (row.type==="jsonpath") copy.path=row.path;
  if (!("expect" in row.original)) delete copy.expected;
  return copy;
}
