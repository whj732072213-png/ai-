// 构建期检查：Web 用户界面不得直出内部英文枚举（硬性规定）。
// 规则：模板插值 / 提示消息中不得直接展示后端枚举码（如 row.status、target_ref、
// 回归约束 kind 等），必须经 labels.ts 的中文映射函数输出；评测中心的问题码
// 必须全部在 ISSUE_CODE_MAP 中有中文映射（防止自动评测新增码后页面直出英文）。
import { readFileSync } from "node:fs";
import { join } from "node:path";

const FILES = [
  "views/E2EEnvironmentsView.vue",
  "views/E2EScenariosView.vue",
  "views/E2ESuitesView.vue",
  "views/E2ERunsView.vue",
  "views/E2ESourceView.vue",
  "views/EvaluationsView.vue",
  "views/AiConfigView.vue",
  "components/E2EStepCard.vue",
  "components/HelpDrawer.vue",
];

const RULES = [
  { re: /\{\{\s*row\.(status|action|source|artifact_type|trigger_type|review_status)\s*\}\}/g, desc: "模板直接展示原始枚举（需用 labels 中文映射函数）" },
  { re: /\{\{\s*(?:row|item)\.(kind|last_check_status|severity|target_ref|human_review_status)\s*\}\}/g, desc: "模板直接展示原始枚举/内部引用（需用 labels 中文映射函数）" },
  { re: /<el-table-column[^>]*prop="(kind|last_check_status|severity|target_ref|human_review_status)"/g, desc: "表格列直接渲染原始枚举字段（应改用插槽 + 中文映射）" },
  { re: /「\$\{step\.action\}」/g, desc: "弹窗直接展示原始动作码（需用 e2eActionLabel）" },
  { re: /run #/g, desc: "用户文案中出现英文 run（改「执行 #N」）" },
  { re: /\{\{\s*t\.key\s*\}\}/g, desc: "帮助抽屉直接展示内部字段名（应只显示中文术语）" },
  { re: /<el-tab-pane[^>]*\s:?disabled(=|[\s>])/g, desc: "页签被禁用（点击无反馈；请保持可点击，未就绪时渲染空态引导）" },
];

const root = join(import.meta.dirname, "..", "src");
const problems = [];

for (const file of FILES) {
  let source;
  try {
    source = readFileSync(join(root, file), "utf8");
  } catch {
    continue;
  }
  for (const rule of RULES) {
    rule.re.lastIndex = 0;
    let match;
    while ((match = rule.re.exec(source)) !== null) {
      const line = source.slice(0, match.index).split("\n").length;
      problems.push(`${file}:${line} ${rule.desc}（命中 ${match[0].trim()}）`);
    }
  }
}

// 评测问题码映射完整性：后端 metrics/service 产出的 issue code 必须在 ISSUE_CODE_MAP 中有中文。
const ISSUE_CODE_RE = /(?:issues\.append\(|issues"\s*:\s*\[|critical\.append\(f?|partial\.append\(f?|issue_codes\.append\()\s*"([a-z][a-z0-9_]*)/g;
const labelsSource = readFileSync(join(root, "utils", "labels.ts"), "utf8");
const issueMapBlock = labelsSource.split("ISSUE_CODE_MAP")[1]?.split("};")[0] || "";
const mappedCodes = new Set([...issueMapBlock.matchAll(/^\s*([a-z][a-z0-9_]*)\s*:/gm)].map((m) => m[1]));
const backendFiles = [
  join(root, "..", "..", "backend", "app", "evaluation", "metrics.py"),
  join(root, "..", "..", "backend", "app", "evaluation", "service.py"),
];
for (const backendFile of backendFiles) {
  let source;
  try {
    source = readFileSync(backendFile, "utf8");
  } catch {
    continue;
  }
  for (const match of source.matchAll(ISSUE_CODE_RE)) {
    if (!mappedCodes.has(match[1])) {
      problems.push(`${backendFile.split("/").slice(-2).join("/")} 问题码「${match[1]}」未在 ISSUE_CODE_MAP 中映射中文（页面会直出英文）`);
    }
  }
}

if (problems.length) {
  console.error("用户界面英文术语检查失败：\n- " + [...new Set(problems)].join("\n- "));
  process.exit(1);
}
console.log("用户界面英文术语检查通过");
