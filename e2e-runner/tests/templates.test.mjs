// 参数化数据模板单测（docs/plans/49 T1.1）：共享 case 表 + 稳定缓存/seq 自增语义。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  applyDateOffset,
  createTemplateContext,
  functionArgError,
  parseDateString,
  parseTemplate,
  templateIssues,
  toDateString,
} from "../src/templates.mjs";

const CASES = JSON.parse(
  readFileSync(fileURLToPath(new URL("./fixtures/template-cases.json", import.meta.url)), "utf8"),
);

for (const item of CASES.dateCases) {
  test(`date ${item.base} ${item.expr} → ${item.expected}${item.note ? `（${item.note}）` : ""}`, () => {
    const result = toDateString(applyDateOffset(parseDateString(item.base), item.expr));
    assert.equal(result, item.expected);
  });
}

const wrap = (expr) => "${" + expr + "}";

for (const expr of CASES.validTemplates) {
  test(`模板语法合法: ${wrap(expr)}`, () => {
    assert.deepEqual(templateIssues(wrap(expr)), []);
  });
}

for (const expr of CASES.invalidTemplates) {
  test(`模板语法非法: ${wrap(expr)}`, () => {
    assert.ok(templateIssues(wrap(expr)).length > 0, `${wrap(expr)} 应被判非法`);
  });
}

test("parseTemplate：函数名优先于变量名（uuid 是函数不是变量）", () => {
  assert.deepEqual(parseTemplate("uuid"), { kind: "function", fn: "uuid", args: "" });
  assert.deepEqual(parseTemplate("my_var"), { kind: "variable", name: "my_var" });
  assert.equal(parseTemplate("bad-name"), null);
  assert.equal(parseTemplate("nested${x}"), null);
});

test("functionArgError：各函数参数边界", () => {
  assert.match(functionArgError("rand", "0"), /1\.\.12/);
  assert.match(functionArgError("rand", "13"), /1\.\.12/);
  assert.match(functionArgError("date", "+1X"), /today/);
  assert.equal(functionArgError("date", "today"), null);
  assert.equal(functionArgError("date", "+1M"), null);
  assert.equal(functionArgError("uuid", ""), null);
  assert.match(functionArgError("uuid", "1"), /不接受参数/);
  assert.equal(functionArgError("pad", "7,3"), null);
  assert.equal(functionArgError("pad", "7,3,0"), null);
  assert.match(functionArgError("pad", "7"), /value,length/);
  assert.match(functionArgError("pad", "7,3,00"), /单字符/);
});

test("稳定函数同 Run 内同表达式缓存同值（数据闭环）", () => {
  const ctx = createTemplateContext({});
  const first = ctx.resolve("${uuid}");
  const second = ctx.resolve("${uuid}");
  assert.equal(first, second);
  assert.match(first, /^[0-9a-f]{8}$/);

  const randFirst = ctx.resolve("${rand:6}");
  assert.equal(randFirst, ctx.resolve("${rand:6}"));
  assert.match(randFirst, /^\d{6}$/);

  const dateFirst = ctx.resolve("${date:+1M}");
  assert.equal(dateFirst, ctx.resolve("${date:+1M}"));
  assert.match(dateFirst, /^\d{4}-\d{2}-\d{2}$/);
});

test("seq 每次出现自增 1（不缓存），起点 1", () => {
  const ctx = createTemplateContext({});
  assert.equal(ctx.resolve("${seq}"), "1");
  assert.equal(ctx.resolve("${seq}"), "2");
  assert.equal(ctx.resolve("第${seq}项-${seq}"), "第3项-4");
  assert.equal(ctx.seqValue, 4);
});

test("变量引用优先于同名不存在函数；未定义变量保持原样", () => {
  const ctx = createTemplateContext({ created_name: "合同A" });
  assert.equal(ctx.resolve("${created_name}"), "合同A");
  assert.equal(ctx.resolve("${undefined_var}"), "${undefined_var}");
  assert.equal(ctx.resolve("${chain_timestamp}"), "${chain_timestamp}"); // 无 chainVars 时原样
});

test("pad/upper/lower 支持字面量与变量参数（变量名语法未定义即报错）", () => {
  const ctx = createTemplateContext({ name: "abc", CODE: "ABC" });
  assert.equal(ctx.resolve("${pad:7,3,0}"), "007"); // "7" 非变量名语法 → 字面量
  assert.equal(ctx.resolve("${pad:name,6,x}"), "xxxabc");
  assert.equal(ctx.resolve("${upper:name}"), "ABC");
  assert.equal(ctx.resolve("${lower:CODE}"), "abc");
});

test("pad/upper 引用未定义变量抛错（不允许静默）", () => {
  const ctx = createTemplateContext({});
  assert.throws(() => ctx.resolve("${pad:nope,6,0}"), /变量未定义/);
  assert.throws(() => ctx.resolve("${upper:nope}"), /变量未定义/);
});

test("resolveAll 深拷贝解析步骤对象", () => {
  const ctx = createTemplateContext({});
  const step = { action: "fill", value: "合同_${uuid}", target: { type: "label", name: "合同名称" } };
  const resolved = ctx.resolveAll(step);
  assert.match(resolved.value, /^合同_[0-9a-f]{8}$/);
  assert.equal(resolved.value, `合同_${ctx.resolve("${uuid}")}`);
});
