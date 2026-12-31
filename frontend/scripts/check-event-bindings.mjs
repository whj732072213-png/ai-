// 构建期静态检查：模板里把「带参数的方法」直接绑给事件（如 @click="generateCases"）时，
// Vue 会把 $event 当成第一个参数传入，导致方法拿到 MouseEvent 而不是预期的数据
// （历史事故：批量生成功能用例的 test_point_ids 变成事件对象，后端 422）。
// 约定：带参数的方法必须显式调用（@click="generateCases()" / @click="fn(row)"）。
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = process.argv[2] || fileURLToPath(new URL("../src", import.meta.url));
const problems = [];

function walk(dir) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full);
    else if (name.endsWith(".vue")) check(full);
  }
}

function declaredParams(script, fn) {
  const patterns = [
    new RegExp(`(?:async\\s+)?function\\s+${fn}\\s*\\(([^)]*)\\)`, "s"),
    new RegExp(`const\\s+${fn}\\s*=\\s*(?:async\\s*)?function\\s*\\(([^)]*)\\)`, "s"),
    new RegExp(`const\\s+${fn}\\s*=\\s*(?:async\\s*)?\\(([^)]*)\\)\\s*=>`, "s"),
    new RegExp(`const\\s+${fn}\\s*=\\s*(?:async\\s*)?([A-Za-z_$][\\w$]*)\\s*=>`),
  ];
  for (const re of patterns) {
    const m = script.match(re);
    if (m) return m[1] ? m[1].trim() : "";
  }
  return null;
}

function check(file) {
  const source = readFileSync(file, "utf8");
  const template = source.match(/<template>([\s\S]*)<\/template>/);
  const script = source.match(/<script setup[^>]*>([\s\S]*?)<\/script>/);
  if (!template || !script) return;

  for (const m of template[1].matchAll(/@click(?:\.[\w.]+)?="\s*([A-Za-z_$][\w$]*)\s*"/g)) {
    const fn = m[1];
    const params = declaredParams(script[1], fn);
    if (params === null || params === "") continue;
    problems.push(
      `${relative(process.cwd(), file)}: @click="${fn}" 直接绑定了带参数的方法（${params}），` +
        `事件对象会顶掉第一个参数。请改成显式调用，如 @click="${fn}()"` +
        (params.includes("row") || params.includes("item") ? ` 或 @click="${fn}(row)"` : ""),
    );
  }
}

walk(root);

if (problems.length) {
  console.error("事件绑定检查失败：\n- " + problems.join("\n- "));
  process.exit(1);
}
console.log("事件绑定检查通过");
