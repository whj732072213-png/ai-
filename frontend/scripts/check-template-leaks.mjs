// 构建期静态检查：Vue 模板中「标签结束后漏出属性片段」的文本泄漏
// 事故背景（2026-12-09）：场景编辑器 <el-drawer> 开标签被重复拼接了半截属性
//   `...class="scenario-editor"> :with-header="false" class="scenario-editor">`
//   第一个 `>` 结束了标签，剩余属性变成纯文本渲染在页面顶部——vue-tsc 与 vite build
//   都不会报错（文本节点合法），必须静态/浏览器级检查兜底。
// 规则：同一行中，元素标签关闭 `>` 之后出现「属性样式片段」（:xxx= / @xxx= / v-xxx= / class= / style=），
//      且该片段前面没有新的 `<`（即不是新标签），判定为泄漏。
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../", import.meta.url));
const SRC = join(ROOT, "src");
const ATTR_FRAGMENT = /^(?::[\w.-]+|@[\w.-]+|v-[\w:.-]+|class|style|id|ref|key)\s*=/;
const failures = [];

function walk(dir) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full);
    else if (name.endsWith(".vue")) checkFile(full);
  }
}

function checkFile(file) {
  const lines = readFileSync(file, "utf8").split("\n");
  let inTemplate = false;
  lines.forEach((line, index) => {
    if (line.includes("<template")) inTemplate = true;
    if (!inTemplate) return;
    if (line.trim().startsWith("//") || line.trim().startsWith("*")) return;
    // 逐字符找「标签关闭 > 之后的属性片段」；文本里出现 > 无属性片段则不受影响
    for (let i = 0; i < line.length; i++) {
      if (line[i] !== ">") continue;
      const rest = line.slice(i + 1);
      // 去掉前导空白后，如果紧跟新标签/花括号/普通文字，不算泄漏
      const candidate = rest.replace(/^\s+/, "");
      if (!candidate) continue;
      // 取首个「词」，判断是否为属性片段（排除 </ 闭合标签与 < 新标签）
      const word = candidate.split(/\s/)[0];
      if (ATTR_FRAGMENT.test(word)) {
        failures.push(`${relative(ROOT, file)}:${index + 1} 标签 '>' 之后漏出属性片段：${candidate.slice(0, 80)}`);
      }
    }
  });
}

walk(SRC);
if (failures.length) {
  console.error("模板属性泄漏检查未通过：");
  for (const item of failures) console.error(`  - ${item}`);
  process.exit(1);
}
console.log("模板属性泄漏检查通过");
