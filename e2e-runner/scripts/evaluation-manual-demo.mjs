// AI 评测中心 · 完整业务场景演示（用户手册素材采集）
//
// 业务场景：「科技周刊」内容全链路（12 个故事点 SP1-SP12，作者建档→栏目规划→编辑写稿→投稿送审→
// 管理员发布→读者浏览→数据回流→归档→重新发布→误删恢复→权限矩阵→校验汇总），被测业务=Directus 内容条目管理。
//
// 运行（沙箱 8100，只读平台 UI + 演示项目 API；LLM 调用慢，全部 timeout 0）：
//   cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/evaluation-manual-demo.mjs http://127.0.0.1:8100
//
// 产出：docs/assets/screenshots/v3/eval-manual/ 下 33 张截图 + notes.json + summary.json。
import { chromium } from "playwright";
import { fileURLToPath } from "node:url";
const repoPath = (path) => fileURLToPath(new URL("../../" + path, import.meta.url));
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync, readFileSync, unlinkSync } from "node:fs";
import { createHash } from "node:crypto";

const BASE = process.argv[2] || "http://127.0.0.1:8100";
// N0 夜间隔离保护：该脚本会真实调用 LLM/Directus 并写入演示数据；必须显式 opt-in 且仅允许 loopback 非 8000。
{
  const { assertLoopbackNonProductionTarget } = await import("./lib/sandbox-guard.mjs");
  try {
    assertLoopbackNonProductionTarget(BASE, { label: "evaluation-manual-demo", optInEnv: "ATP_ALLOW_E2E_DEMO" });
  } catch (error) {
    console.error(String(error?.message || error));
    process.exit(2);
  }
}
const OUT = repoPath("docs/assets/screenshots/v3/eval-manual");
const DB = repoPath("backend/storage/e2e-sandbox/autotest.db");
const PRD_PATH = repoPath("docs/demo/directus-content-prd.md");
const OPENAPI_PATH = repoPath("docs/demo/directus-items-openapi.json");
const PRD_FILENAME = "directus-content-prd-v2.md";
const OPENAPI_FILENAME = "directus-items-openapi.json";

const now = new Date();
const DAY = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
const PROJECT = `手册演示-评测中心-${DAY}`;
const PROJECT_EMPTY = `手册演示-评测中心-空-${DAY}`;

// 截图清单（固定 33 张，编号=顺序）
const SHOT_ORDER = [
  "prep-requirements", "prep-testpoints", "prep-cases", "prep-api-points", "prep-api-cases",
  "eval-overview", "eval-tasks-list", "eval-create-dialog", "report-empty",
  "report-requirement", "report-testpoint", "report-functional", "report-judge-on",
  "sample-detail-judge", "report-api", "report-pending", "report-execution-failed",
  "report-metrics", "report-issue-tags", "report-calibration", "report-regression",
  "report-samples-filter", "sample-detail-failed", "sample-confirm-issue", "sample-review-saved",
  "dataset-list-empty", "dataset-create-dialog", "dataset-detail", "dataset-run-report",
  "sampling-plan", "sampling-run", "regressions-list", "overview-empty",
];

mkdirSync(OUT, { recursive: true });
try { unlinkSync(`${OUT}/00-script-error.png`); } catch { /* 不存在则忽略 */ }

const failures = [];
const issues = []; // 平台 bug 记录（不改代码）
const shotResults = {}; // name → notes 条目
const shotHashes = new Map(); // md5 → 首个截图名（查重）
let pid = null;
let pidEmpty = null;
let prep = {}; // 数据准备产物
let conclusionCodes = {}; // 各报告质量结论码（宽容记录，不硬断言）

function log(msg) {
  console.log(`STEP: ${msg}`);
}
function fail(msg) {
  failures.push(msg);
  console.log(`FAIL: ${msg}`);
}
function ok(msg) {
  console.log(`PASS: ${msg}`);
}
// 用项目 venv 的 Python 清理演示项目评测产物（engine busy_timeout=30s，避免 sqlite3 CLI 的 database is locked）
const PYTHON = repoPath("backend/.venv/bin/python");
const BACKEND_DIR = repoPath("backend");
const SANDBOX_DB_URL = "sqlite:///" + DB;

function pyCleanup(projectId) {
  const script = `
import os
from datetime import datetime
from app.core.db import SessionLocal
from app.models import (
    Document, EvaluationDataset, EvaluationDatasetSample, EvaluationRun,
    EvaluationSampleResult, RegressionConstraint, Requirement, TestCase, TestPoint,
)

pid = int(os.environ["DEMO_PID"])
db = SessionLocal()
now = datetime.utcnow()
try:
    run_ids = [r[0] for r in db.query(EvaluationRun.id).filter(EvaluationRun.project_id == pid).all()]
    if run_ids:
        db.query(EvaluationSampleResult).filter(
            EvaluationSampleResult.run_id.in_(run_ids)
        ).delete(synchronize_session=False)
        db.query(EvaluationRun).filter(EvaluationRun.project_id == pid).delete(synchronize_session=False)
    ds_ids = [d[0] for d in db.query(EvaluationDataset.id).filter(EvaluationDataset.project_id == pid).all()]
    if ds_ids:
        db.query(EvaluationDatasetSample).filter(
            EvaluationDatasetSample.dataset_id.in_(ds_ids)
        ).delete(synchronize_session=False)
        db.query(EvaluationDataset).filter(EvaluationDataset.project_id == pid).delete(synchronize_session=False)
    db.query(RegressionConstraint).filter(RegressionConstraint.project_id == pid).delete(synchronize_session=False)
    # 旧命名 PRD 文档链软删（演示改用 v2 文件名文档重建需求链；数据不物理删）
    old_docs = db.query(Document).filter(
        Document.project_id == pid,
        Document.name == "directus-content-prd.md",
        Document.deleted_at.is_(None),
    ).all()
    old_doc_ids = [d.id for d in old_docs]
    old_req_ids = []
    if old_doc_ids:
        old_req_ids = [
            r[0] for r in db.query(Requirement.id).filter(
                Requirement.document_id.in_(old_doc_ids), Requirement.deleted_at.is_(None)
            ).all()
        ]
    if old_req_ids:
        db.query(TestCase).filter(
            TestCase.requirement_id.in_(old_req_ids), TestCase.deleted_at.is_(None)
        ).update({TestCase.deleted_at: now}, synchronize_session=False)
        db.query(TestPoint).filter(
            TestPoint.requirement_id.in_(old_req_ids), TestPoint.deleted_at.is_(None)
        ).update({TestPoint.deleted_at: now}, synchronize_session=False)
        db.query(Requirement).filter(Requirement.id.in_(old_req_ids)).update(
            {Requirement.deleted_at: now}, synchronize_session=False
        )
    if old_doc_ids:
        db.query(Document).filter(Document.id.in_(old_doc_ids)).update(
            {Document.deleted_at: now}, synchronize_session=False
        )
    # 接口测试点保持 AI 标注状态（草稿），供截图 04 演示审核状态差异；回退历史误审核
    db.query(TestPoint).filter(
        TestPoint.project_id == pid,
        TestPoint.api_spec_id.isnot(None),
        TestPoint.deleted_at.is_(None),
    ).update({TestPoint.review_status: "draft", TestPoint.locked: False}, synchronize_session=False)
    # 清除任何误从接口测试点派生出的功能用例（软删）
    api_point_ids = [
        p[0] for p in db.query(TestPoint.id).filter(
            TestPoint.project_id == pid, TestPoint.api_spec_id.isnot(None)
        ).all()
    ]
    if api_point_ids:
        db.query(TestCase).filter(
            TestCase.project_id == pid,
            TestCase.test_point_id.in_(api_point_ids),
            TestCase.case_type == "functional",
            TestCase.deleted_at.is_(None),
        ).update({TestCase.deleted_at: now}, synchronize_session=False)
    db.commit()
    print("PY-CLEANUP-OK")
finally:
    db.close()
`;
  const out = execFileSync(PYTHON, ["-c", script], {
    cwd: BACKEND_DIR,
    env: { ...process.env, ATP_DATABASE_URL: SANDBOX_DB_URL, DEMO_PID: String(projectId) },
    encoding: "utf8",
    timeout: 600000,
    maxBuffer: 10 * 1024 * 1024,
  });
  if (!out.includes("PY-CLEANUP-OK")) throw new Error(`python 清理异常：${out}`);
  return out;
}

async function req(method, path, { json, form, multipart } = {}) {
  for (let attempt = 0; attempt < 8; attempt++) {
    const options = { timeout: 0 };
    if (json !== undefined) options.data = json;
    if (form !== undefined) options.form = form;
    if (multipart) options.multipart = multipart;
    const res = await page.request[method](`${BASE}${path}`, options);
    let body = null;
    try { body = await res.json(); } catch { /* ignore */ }
    if (res.status() === 429) {
      log(`HTTP 429（后台任务并发闸），20s 后重试 ${attempt + 1}/8`);
      await new Promise((r) => setTimeout(r, 20000));
      continue;
    }
    if (!res.ok()) {
      throw new Error(`${method.toUpperCase()} ${path} → HTTP ${res.status()}: ${JSON.stringify(body).slice(0, 400)}`);
    }
    return body;
  }
  throw new Error(`${method.toUpperCase()} ${path} 连续 429，放弃`);
}

/* ------------------------------ 浏览器与 UI 工具 ------------------------------ */

const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
const consoleErrors = [];
page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
page.on("console", (msg) => {
  const text = msg.text();
  if (msg.type() === "error" && !/404|Failed to load resource|favicon/.test(text)) consoleErrors.push(`console: ${text}`);
});

async function bodyText() {
  return page.evaluate(() => document.body.innerText);
}
async function open(url) {
  await page.goto(`${BASE}${url}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
}
async function clickTab(name) {
  await page.getByRole("tab", { name }).click();
  await page.waitForTimeout(800);
}
function visiblePane() {
  return page.getByRole("tabpanel", { includeHidden: false });
}
// 评测页：当前可见页签工具栏的第一个项目下拉
async function pickProjectInPane(name) {
  const select = visiblePane().locator(".toolbar").first().locator(".el-select").first();
  await select.click();
  await page.waitForTimeout(600);
  await page.locator(".el-select-dropdown:visible").getByText(name, { exact: true }).first().click();
  await page.waitForTimeout(1500);
}
// 独立页面（需求/测试点/用例管理）：页面级第一个项目下拉
async function pickProjectOnPage(name) {
  const select = page.locator(".page .toolbar").first().locator(".el-select").first();
  await select.click();
  await page.waitForTimeout(600);
  await page.locator(".el-select-dropdown:visible").getByText(name, { exact: true }).first().click();
  await page.waitForTimeout(1800);
}
// 需求/测试点/用例页默认「仅看待复核」过滤 → 切到全部
async function togglePendingOnlyOff() {
  const btn = page.getByRole("button", { name: "仅看待复核 ✓", exact: false });
  if (await btn.count()) {
    await btn.first().click();
    await page.waitForTimeout(1400);
  }
}

// 截图 + notes：expects 全部命中 → PASS，否则 FAIL（不中断，继续走）
async function shot(name, { title, desc, state, expects = [], expectNo = [], before = null, scrollTo = null }) {
  if (before) await before();
  if (scrollTo) {
    // 把目标标题滚到视口顶部（滚动发生在页面容器而非 window，因此不校验 window.scrollY）
    await page.evaluate((label) => {
      const nodes = [...document.querySelectorAll("h4, .section-title, .el-alert__title, th, .el-tabs__item")];
      const target = nodes.find((n) => (n.innerText || "").trim() === label);
      if (target) target.scrollIntoView({ block: "start" });
    }, scrollTo);
    await page.waitForTimeout(600);
  }
  await page.waitForTimeout(450);
  const raw = await bodyText();
  const text = raw.replace(/\s*\n\s*/g, " | ").trim();
  const passed = expects.filter((e) => text.includes(e));
  const unexpected = expectNo.filter((e) => text.includes(e));
  const num = SHOT_ORDER.indexOf(name) + 1;
  const file = `${String(num).padStart(2, "0")}-${name}.png`;
  const entry = {
    file,
    title,
    desc,
    state,
    asserts: passed,
    text_dump: text.slice(0, 800),
  };
  await page.screenshot({ path: `${OUT}/${file}`, fullPage: false });
  // 防「多张截图字节完全相同」缺陷：同一次运行内截图内容必须互不相同
  const hash = createHash("md5").update(readFileSync(`${OUT}/${file}`)).digest("hex");
  if (shotHashes.has(hash) && shotHashes.get(hash) !== file) {
    fail(`${file} 与 ${shotHashes.get(hash)} 字节完全相同（疑似未滚动/未换页面）`);
  }
  shotHashes.set(hash, file);
  shotResults[name] = entry;
  const missing = expects.filter((e) => !passed.includes(e));
  if (!missing.length && !unexpected.length) {
    ok(`${file}`);
  } else {
    const msg = `${file} 缺失断言: ${missing.join("；")}${unexpected.length ? "；不应出现: " + unexpected.join("；") : ""}`;
    fail(msg);
  }
  // 每完成一张截图就重写 summary.json，便于协作方查看进度
  writeFileSync(
    `${OUT}/summary.json`,
    JSON.stringify(
      {
        base: BASE,
        project: PROJECT,
        project_empty: PROJECT_EMPTY,
        shots: Object.keys(shotResults).length,
        fails: [...failures],
      },
      null,
      2,
    ),
  );
  return entry;
}

/* ------------------------------ 数据准备（沙箱 API + sqlite3） ------------------------------ */

// 漂移/僵尸任务等一次性 sqlite3 直写（带 busy 重试；清理类操作已改用 python 执行）
function db(sql) {
  let lastErr = null;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      return execFileSync("sqlite3", ["-cmd", ".timeout 15000", DB, sql], { encoding: "utf8", timeout: 120000 });
    } catch (e) {
      lastErr = e;
      if (!/locked|busy/i.test(String(e.message || ""))) throw e;
      log(`sqlite 忙（locked/busy），第 ${attempt + 1}/6 次重试`);
      execFileSync("sleep", ["6"]);
    }
  }
  throw lastErr;
}

async function ensureProject(name, description) {
  try {
    const created = await req("post", "/api/projects", { json: { name, description, status: "active" } });
    log(`新建项目「${name}」 id=${created.id}`);
    return created.id;
  } catch (e) {
    const list = await req("get", `/api/projects?keyword=${encodeURIComponent(name.split("-")[0] + "-" + name.split("-")[1])}&size=50`);
    const hit = (list.items || []).find((item) => item.name === name);
    if (hit) {
      log(`复用已有项目「${name}」 id=${hit.id}`);
      return hit.id;
    }
    throw e;
  }
}

async function prepData() {
  log("1) 创建/复用演示项目");
  pid = await ensureProject(PROJECT, "手册演示：科技周刊内容全链路（SP1-SP12，Directus 内容条目管理业务）");
  pidEmpty = await ensureProject(PROJECT_EMPTY, "手册演示：空态截图用空项目");

  log("2) 清理本项目既有评测产物（python + busy_timeout，幂等重跑）");
  pyCleanup(pid);

  log("3) 上传 PRD（科技周刊 12 故事点）");
  let docPrd = ((await req("get", `/api/projects/${pid}/documents`)) || []).find((d) => d.name === PRD_FILENAME);
  if (!docPrd) {
    const uploaded = await req("post", "/api/documents/upload", {
      multipart: {
        file: { name: PRD_FILENAME, mimeType: "text/markdown", buffer: readFileSync(PRD_PATH) },
        project_id: String(pid),
        doc_type_hint: "markdown",
      },
    });
    docPrd = { id: uploaded.document_id, name: uploaded.name, doc_type: uploaded.doc_type };
    log(`上传 PRD → document_id=${docPrd.id}`);
  } else {
    log(`复用已有 PRD 文档 id=${docPrd.id}`);
  }
  prep.docPrd = docPrd;

  log("4) 上传 OpenAPI 契约（Directus items CRUD）");
  let docApi = ((await req("get", `/api/projects/${pid}/documents`)) || []).find((d) => d.name === OPENAPI_FILENAME);
  if (!docApi) {
    const uploaded = await req("post", "/api/documents/upload", {
      multipart: {
        file: { name: OPENAPI_FILENAME, mimeType: "application/json", buffer: readFileSync(OPENAPI_PATH) },
        project_id: String(pid),
        doc_type_hint: "openapi",
      },
    });
    docApi = { id: uploaded.document_id, name: uploaded.name, doc_type: uploaded.doc_type };
    log(`上传 OpenAPI → document_id=${docApi.id}`);
  } else {
    log(`复用已有 OpenAPI 文档 id=${docApi.id}`);
  }
  prep.docApi = docApi;

  log("5) 需求分析（PRD，wait=true，指纹幂等）");
  const analyze = await req("post", `/api/documents/${docPrd.id}/analyze`, { json: { wait: true } });
  log(`需求分析完成 stats=${JSON.stringify(analyze.stats || {}).slice(0, 300)}`);

  log("6) 需求审核：前 4 条通过，保留至少 1 条草稿");
  let reqs = (await req("get", `/api/requirements?project_id=${pid}&size=500`)).items || [];
  if (!reqs.length) throw new Error("需求分析没有产出任何需求");
  const approveCount = Math.min(4, Math.max(0, reqs.length - 1));
  const reqApproveIds = reqs.slice(0, approveCount).map((r) => r.id);
  if (reqApproveIds.length) {
    await req("post", "/api/requirements/bulk-review", { json: { ids: reqApproveIds, action: "approve" } });
  }
  reqs = (await req("get", `/api/requirements?project_id=${pid}&size=500`)).items || [];
  prep.reqTotal = reqs.length;
  prep.reqApproved = reqs.filter((r) => r.review_status === "approved").length;
  prep.reqDraft = reqs.filter((r) => r.review_status === "draft").length;
  prep.reqPending = reqs.filter((r) => r.review_status === "needs_review").length;
  const approvedReqs = reqs.filter((r) => r.review_status === "approved");
  const demoReq =
    approvedReqs.find((r) => r.title.includes("读者")) ||
    approvedReqs.find((r) => r.title.includes("发布")) ||
    approvedReqs[0];
  prep.firstReqTitle = demoReq.title;
  log(`需求总数=${prep.reqTotal}（已通过 ${prep.reqApproved}、草稿 ${prep.reqDraft}、待复核 ${prep.reqPending}），演示需求=「${prep.firstReqTitle}」`);

  log("7) 需求测试点批量生成（wait=true，每批 ≤5）");
  const approvedReqIds = reqs.filter((r) => r.review_status === "approved").map((r) => r.id);
  for (let i = 0; i < approvedReqIds.length; i += 5) {
    const chunk = approvedReqIds.slice(i, i + 5);
    const res = await req("post", "/api/requirements/testpoints/generate-bulk", {
      json: { requirement_ids: chunk, wait: true },
    });
    log(`批量测试点生成 批${i / 5 + 1}: 成功=${res.succeeded} 失败=${res.failed} 跳过=${res.skipped}`);
  }

  log("8) 测试点审核：需求链测试点通过大部分（保留 1-2 条草稿），接口测试点保持 AI 标注状态");
  let points = (await req("get", `/api/testpoints?project_id=${pid}&size=500`)).items || [];
  const reqChainPoints = points.filter((p) => p.requirement_id != null);
  const keepDraftPoints = Math.min(2, reqChainPoints.length);
  const pointApproveIds = reqChainPoints.slice(0, Math.max(0, reqChainPoints.length - keepDraftPoints)).map((p) => p.id);
  if (pointApproveIds.length) {
    await req("post", "/api/testpoints/bulk-review", { json: { ids: pointApproveIds, action: "approve" } });
  }
  points = (await req("get", `/api/testpoints?project_id=${pid}&size=500`)).items || [];
  prep.pointTotal = points.length;
  prep.pointApproved = points.filter((p) => p.review_status === "approved" && p.requirement_id != null).length;
  log(`测试点总数=${prep.pointTotal}（需求链已通过 ${prep.pointApproved}）`);

  log("9) 功能用例生成（LLM，wait=true，仅需求链已通过测试点）");
  const approvedPointIds = points
    .filter((p) => p.review_status === "approved" && p.requirement_id != null)
    .map((p) => p.id);
  if (approvedPointIds.length) {
    const caseStats = await req("post", "/api/testpoints/generate-cases", {
      json: { test_point_ids: approvedPointIds, use_llm: true, wait: true },
    });
    log(`功能用例生成 stats=${JSON.stringify(caseStats.stats || caseStats).slice(0, 300)}`);
  }
  let funcCases = (await req("get", `/api/testcases?project_id=${pid}&case_type=functional&size=500`)).items || [];
  const funcPendingIds = funcCases.filter((c) => ["draft", "generated", "needs_review"].includes(c.status)).map((c) => c.id);
  if (funcPendingIds.length) {
    await req("post", "/api/testcases/bulk-review", { json: { ids: funcPendingIds, action: "approve" } });
  }
  funcCases = (await req("get", `/api/testcases?project_id=${pid}&case_type=functional&size=500`)).items || [];
  prep.funcCaseTotal = funcCases.length;
  log(`功能用例总数=${prep.funcCaseTotal}（全部审核通过）`);

  log("10) 接口链：测试点生成（openapi + schemathesis + LLM，wait=true）");
  const apiPointStats = await req("post", "/api/testpoints/generate", {
    json: { document_id: docApi.id, use_schemathesis: true, use_llm: true, wait: true },
  });
  log(`接口测试点生成 stats=${JSON.stringify(apiPointStats.stats || apiPointStats).slice(0, 300)}`);

  log("11) 接口用例生成（wait=true）");
  const apiCaseStats = await req("post", "/api/testcases/generate", {
    json: { document_id: docApi.id, use_llm: true, wait: true },
  });
  log(`接口用例生成 stats=${JSON.stringify(apiCaseStats.stats || apiCaseStats).slice(0, 300)}`);
  let apiCases = (await req("get", `/api/testcases?project_id=${pid}&case_type=api&size=500`)).items || [];
  const apiPendingIds = apiCases.filter((c) => ["draft", "generated", "needs_review"].includes(c.status)).map((c) => c.id);
  if (apiPendingIds.length) {
    await req("post", "/api/testcases/bulk-review", { json: { ids: apiPendingIds, action: "approve" } });
  }
  apiCases = (await req("get", `/api/testcases?project_id=${pid}&case_type=api&size=500`)).items || [];
  prep.apiCaseTotal = apiCases.length;
  prep.apiCaseNames = apiCases.map((c) => c.name);
  prep.apiPointTotal = ((await req("get", `/api/testpoints?project_id=${pid}&size=500`)).items || []).filter(
    (p) => p.requirement_id == null && !p.stale,
  ).length;
  log(`接口用例总数=${prep.apiCaseTotal}，接口测试点数（未失效）=${prep.apiPointTotal}`);

  log("12) 金标数据集（已通过功能用例快照）");
  await req("post", "/api/evaluations/datasets", {
    json: {
      project_id: pid,
      name: "手册演示金标集",
      target_type: "functional_testcase",
      case_ids: funcCases.map((c) => c.id),
      sample_limit: 500,
    },
  });
  const datasets = (await req("get", `/api/evaluations/datasets?project_id=${pid}`)).items || [];
  prep.dataset = datasets.find((d) => d.name === "手册演示金标集") || datasets[0];
  log(`金标数据集 id=${prep.dataset.id}，样本数=${prep.dataset.sample_count}`);

  log("13) 制造金标漂移（sqlite3 直接改沙箱库，仅演示项目）");
  const DRIFT_TEXT = "完全无关的内容：申请发票并支付后再发货";
  prep.driftCase = funcCases.find((c) => (c.expected_result || "") !== DRIFT_TEXT) || funcCases[0];
  prep.driftCaseExpected = prep.driftCase.expected_result || "";
  db(`UPDATE test_case SET expected_result='${DRIFT_TEXT}' WHERE id=${prep.driftCase.id} AND project_id=${pid};`);
  const drifted = db(`SELECT expected_result FROM test_case WHERE id=${prep.driftCase.id} AND project_id=${pid};`).trim();
  log(`漂移用例 id=${prep.driftCase.id}（${prep.driftCase.name}）预期结果已改为「${drifted}」`);

  log("14) 制造失败任务（僵尸恢复演示：running 两小时前）");
  db(`DELETE FROM evaluation_run WHERE project_id=${pid} AND name LIKE '模拟中断%';`);
  db(
    `INSERT INTO evaluation_run (project_id,name,target_type,source_type,source_ref,dataset_id,dataset_version,status,config_snapshot,target_snapshot,total_samples,scope_total,scope_truncated,completed_samples,failed_samples,skipped_samples,metric_summary,error_message,created_at,started_at,finished_at) VALUES (${pid},'模拟中断评测（手册演示）','functional_testcase','manual_selection','',NULL,NULL,'running','{"metrics":{"structure_completeness":true},"judge":{"enabled":false},"sample_limit":200}','[]',3,3,0,0,0,0,'{}','',CURRENT_TIMESTAMP,datetime('now','-2 hours'),NULL);`,
  );
  log("模拟中断评测任务已插入（列表接口会将其翻转 failed）");
}

/* ------------------------------ 评测任务创建/等待工具 ------------------------------ */

async function openCreateDialog(cfg) {
  await clickTab("评测任务");
  await pickProjectInPane(PROJECT);
  await page.getByRole("button", { name: "创建评测任务", exact: true }).click();
  await page.waitForTimeout(800);
  const dialog = page.locator(".el-dialog:visible").first();
  if (cfg.target) {
    await dialog.getByText(cfg.target, { exact: true }).click();
    await page.waitForTimeout(600);
  }
  if (cfg.source) {
    await dialog.getByText(cfg.source, { exact: true }).click();
    await page.waitForTimeout(700);
  }
  // 按表单 label 精确定位（避免「按文档/按需求/金标数据集」radio 标签文本的歧义匹配）；
  // filter({has}) 的内层 locator 必须挂 page 根（挂 dialog 根时 Playwright 计数为 0）
  const formItem = (label) =>
    dialog.locator(".el-form-item").filter({
      has: page.locator("label.el-form-item__label", { hasText: new RegExp(`^${label}$`) }),
    });
  if (cfg.documentName) {
    await formItem("文档").locator(".el-select").click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText(cfg.documentName, { exact: true }).first().click();
    await page.waitForTimeout(500);
  }
  if (cfg.requirementTitle) {
    await formItem("需求").locator(".el-select").click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText(cfg.requirementTitle, { exact: true }).first().click();
    await page.waitForTimeout(500);
  }
  if (cfg.datasetLabel) {
    await formItem("金标数据集").locator(".el-select").click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText(cfg.datasetLabel, { exact: false }).first().click();
    await page.waitForTimeout(500);
  }
  if (cfg.caseNames && cfg.caseNames.length) {
    await dialog.locator(".el-select").last().click();
    await page.waitForTimeout(800);
    const names = [...new Set(cfg.caseNames)];
    if (names.length !== cfg.caseNames.length) {
      log(`用例名去重：${cfg.caseNames.length} → ${names.length}（同名用例按标签选择一次）`);
    }
    for (const caseName of names) {
      const item = page.locator(".el-select-dropdown:visible li.el-select-dropdown__item", { hasText: caseName }).first();
      await item.click();
      await page.waitForTimeout(120);
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
  }
  if (cfg.judge) {
    await dialog.locator(".el-switch").click();
    await page.waitForTimeout(400);
  }
  if (cfg.name) {
    await dialog.getByPlaceholder("留空自动生成").fill(cfg.name);
    await page.waitForTimeout(300);
  }
  return dialog;
}

// 创建并执行 → 等任务列表第一行出现该名称且完成/失败
async function createAndExecute(cfg, timeout = 180000) {
  const dialog = page.locator(".el-dialog:visible").first();
  const prevName = await visiblePane().locator(".el-table__row").first()
    .evaluate((row) => row.innerText.split(/\n+/).slice(0, 4).join("")).catch(() => "");
  await dialog.getByRole("button", { name: "创建并执行", exact: true }).click();
  await page.waitForTimeout(1500);
  try {
    await page.waitForFunction(
      ({ name, prev }) => {
        const rows = [...document.querySelectorAll('[role="tabpanel"] .el-table__row')].filter(
          (row) => row.offsetParent !== null,
        );
        const first = rows[0];
        if (!first) return false;
        const text = first.innerText;
        return text.includes(name) && text !== prev && (text.includes("已完成") || text.includes("失败"));
      },
      { name: cfg.name, prev: prevName },
      { timeout },
    );
  } catch {
    fail(`等待任务「${cfg.name}」结束超时（${timeout}ms）`);
  }
  await page.waitForTimeout(1000);
  const firstText = await visiblePane().locator(".el-table__row").first().innerText().catch(() => "");
  if (firstText.includes("失败") && firstText.includes(cfg.name)) {
    fail(`任务「${cfg.name}」执行失败：${firstText.replace(/\s+/g, " ").slice(0, 160)}`);
  }
}

// 仅创建（不执行）
async function createOnly(cfg) {
  const dialog = page.locator(".el-dialog:visible").first();
  await dialog.getByRole("button", { name: "仅创建", exact: true }).click();
  await page.waitForTimeout(1200);
  await page.waitForFunction(
    (name) => {
      const rows = [...document.querySelectorAll('[role="tabpanel"] .el-table__row')].filter(
        (row) => row.offsetParent !== null,
      );
      return rows[0] && rows[0].innerText.includes(name) && rows[0].innerText.includes("待执行");
    },
    cfg.name,
    { timeout: 30000 },
  ).catch(() => fail(`等待待执行任务「${cfg.name}」出现超时`));
  await page.waitForTimeout(800);
}

async function openRunReport(runName) {
  await clickTab("评测任务");
  await pickProjectInPane(PROJECT);
  const row = visiblePane().locator(".el-table__row").filter({ hasText: runName }).first();
  await row.getByRole("button", { name: "查看报告", exact: true }).click();
  await page.waitForTimeout(1600);
}

async function openSampleDetail(sampleTitlePart) {
  const row = visiblePane().locator(".el-table__row").filter({ hasText: sampleTitlePart }).first();
  await row.getByRole("button", { name: "详情", exact: true }).click();
  await page.waitForTimeout(1100);
}

// 报告页「样本结果」工具栏（含状态筛选下拉与刷新按钮；选中值后占位符消失，不能按「结果状态」文本定位）
function samplesToolbar() {
  return visiblePane()
    .locator(".toolbar")
    .filter({ has: page.getByRole("button", { name: "刷新", exact: true }) })
    .first();
}

async function backToOverview(name = PROJECT) {
  await clickTab("评测概览");
  await pickProjectInPane(name);
  await page.waitForTimeout(800);
}

/* ------------------------------ 主流程 ------------------------------ */

try {
  await prepData();
  log("数据准备完成，开始 UI 走查与截图");

  /* ===== 数据准备状态页 ===== */
  log("截图 01-05：数据准备状态页");
  await open("/requirements");
  await pickProjectOnPage(PROJECT);
  {
    // 按文档筛选：只展示 v2 PRD 文档的需求（避免其他文档/历史数据混入演示）
    const docSelect = page.locator(".page .toolbar").first().locator(".el-select").nth(1);
    await docSelect.click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText(PRD_FILENAME, { exact: true }).first().click();
    await page.waitForTimeout(1600);
  }
  await togglePendingOnlyOff();
  await shot("prep-requirements", {
    title: "需求列表（SP1-SP12 需求分析产出）",
    desc:
      `AI 需求分析页按文档筛选为「${PRD_FILENAME}」（科技周刊 12 故事点 PRD v2），展示分析产出的 ${prep.reqTotal} 条需求（SP1-SP12 全链路）。` +
      "顶栏可切换项目、按文档筛选、按复核状态过滤；工具栏提供「AI 分析文档」「批量生成测试点」「批量通过/驳回」等入口。" +
      "表格列为 ID、模块、需求标题、来源文档、可信度、复核、下游、优先级、操作；行内徽标展示每条需求的审核状态与推理类型（原文明确/AI 推断）。",
    state: `需求分析完成：${prep.reqTotal} 条需求（已通过 ${prep.reqApproved} 条、草稿 ${prep.reqDraft} 条、待复核 ${prep.reqPending} 条），保留草稿用于演示审核状态差异。`,
    expects: ["批量生成测试点", "需求标题", "来源文档", "批量通过"],
  });

  await open("/testpoints");
  await pickProjectOnPage(PROJECT);
  await togglePendingOnlyOff();
  // 需求链视图：用「按需求」下拉筛选到预置演示需求（已通过、已生成测试点），只显示该需求的测试点
  {
    const reqSelect = page.locator(".page .toolbar").first().locator(".el-select").nth(1);
    await reqSelect.click();
    await page.waitForTimeout(600);
    const targetOption = page.locator(".el-select-dropdown:visible").getByText(prep.firstReqTitle, { exact: true }).first();
    if (await targetOption.count()) {
      await targetOption.click();
      await page.waitForTimeout(1600);
    } else {
      log(`未在需求下拉中找到「${prep.firstReqTitle}」，按首个选项筛选`);
      const firstReq = page.locator(".el-select-dropdown:visible li.el-select-dropdown__item").first();
      if (await firstReq.count()) {
        await firstReq.click();
        await page.waitForTimeout(1600);
      } else {
        await page.keyboard.press("Escape");
      }
    }
  }
  // 关闭「按需求」下拉，让筛选后的测试点表格完整入镜
  await page.keyboard.press("Escape");
  await page.waitForTimeout(500);
  await shot("prep-testpoints", {
    title: "需求链测试点列表（按需求筛选）",
    desc:
      "测试点管理页用「按需求」下拉筛选到演示需求，只显示该需求的需求链测试点：工具栏含「批量生成功能用例」「批量通过/驳回」「刷新」「抽样复核」；" +
      "表格列为 ID、测试点、模块、类型、优先级、可信度、复核、来源、操作。类型列用彩色徽标区分正向/负向/业务/状态流转等类别，来源列显示「需求模板/AI 补充」，复核列显示草稿/已通过等审核状态。",
    state: `需求链测试点视图（按需求「${prep.firstReqTitle}」筛选；项目内需求链测试点共 ${prep.pointTotal} 条，保留 1-2 条草稿演示审核状态差异）。`,
    expects: ["批量生成功能用例", "批量通过", "测试点", "复核", "已通过"],
    expectNo: ["当前筛选条件下没有测试点"],
  });

  await open("/testcases");
  await pickProjectOnPage(PROJECT);
  await page.locator(".page .toolbar").first().locator(".el-select").nth(1).click();
  await page.waitForTimeout(500);
  await page.locator(".el-select-dropdown:visible").getByText("功能用例", { exact: true }).first().click();
  await page.waitForTimeout(1500);
  await togglePendingOnlyOff();
  await shot("prep-cases", {
    title: "功能用例列表（全部审核通过）",
    desc:
      "测试用例管理页按「功能用例」类型过滤，展示需求测试点生成的用例：工具栏含「导出 Excel（已通过）」「批量通过/驳回」「抽样复核」；" +
      "表格列为 ID、用例标题、用例类型、模块、优先级、可信度、复核、测试场景、版本、操作。复核列统一显示「已通过」徽标，版本列记录用例版本号。",
    state: `功能用例生成并全部审核通过，共 ${prep.funcCaseTotal} 条（已通过 ${prep.funcCaseTotal} 条）。`,
    expects: ["导出 Excel（已通过）", "用例标题", "已通过", "批量通过"],
  });

  // 接口链视图：docs/plans/55 新增「来源」筛选（支持 URL 深链），按来源=接口模糊测试查看接口链测试点
  await open("/testpoints?source=schemathesis");
  await pickProjectOnPage(PROJECT);
  await togglePendingOnlyOff();
  await shot("prep-api-points", {
    title: "接口链测试点（来源筛选：接口模糊测试）",
    desc:
      "测试点管理页用「来源」筛选为「接口模糊测试」，展示由 Directus items 的 OpenAPI 契约生成的接口链测试点（与需求链测试点同表管理）：" +
      "来源列显示「接口模糊测试」等契约类徽标（来源筛选还可切「规则推导/AI 补充」），类型列显示正向/负向/鉴权/缺失等类别；" +
      "「批量生成功能用例」「批量通过/驳回」等入口与需求链共用，分页器在底部（每页 20/50/100 可切）。",
    state: `接口链测试点已生成（来源=契约规则推导/接口模糊测试，未审核保留 AI 标注状态）；本图按来源筛选「接口模糊测试」查看。`,
    expects: ["测试点", "来源", "接口模糊测试"],
  });

  await open("/testcases");
  await pickProjectOnPage(PROJECT);
  await page.locator(".page .toolbar").first().locator(".el-select").nth(1).click();
  await page.waitForTimeout(500);
  await page.locator(".el-select-dropdown:visible").getByText("接口用例", { exact: true }).first().click();
  await page.waitForTimeout(1500);
  await togglePendingOnlyOff();
  await shot("prep-api-cases", {
    title: "接口用例列表（Directus items 契约用例）",
    desc:
      "测试用例管理页按「接口用例」类型过滤，展示由 OpenAPI 契约生成的接口用例（请求方法/路径/断言由契约推导）：" +
      "表格列为 ID、用例标题、用例类型、模块、优先级、可信度、复核、测试场景、版本、操作；复核列显示「已通过」徽标。",
    state: `接口用例生成并全部审核通过，共 ${prep.apiCaseTotal} 条。`,
    expects: ["导出 Excel（已通过）", "用例标题", "接口用例", "已通过"],
  });

  /* ===== 评测中心概览/任务/创建/空态 ===== */
  log("截图 06-09：评测中心概览/任务列表/创建弹窗/报告空态");
  await open("/evaluations");
  await pickProjectInPane(PROJECT);
  await shot("eval-overview", {
    title: "评测概览（演示项目筛选 + 三张统计卡 + 最近任务表 + 说明卡）",
    desc:
      "评测概览页顶部是项目筛选与「刷新概览」按钮；三张统计卡分别显示累计评测任务、累计样本、最近任务状态。" +
      "「最近评测任务」卡片列出该项目的任务表格（ID、任务名称、状态、样本数、进度、操作），每行可点击查看报告；" +
      "底部「本版本评测说明」卡片说明评测口径：功能/接口用例指标、人工金标对照、可选 LLM 评审仅作复核建议，以及评测只读、结论如实区分执行状态与样本构成。",
    state: `演示项目「${PROJECT}」已就绪：模拟中断评测任务（已插入 running）由列表接口翻转为失败，概览显示其状态。`,
    expects: ["累计评测任务", "累计样本", "最近任务状态", "最近评测任务", "本版本评测说明", "模拟中断评测（手册演示）"],
  });

  await clickTab("评测任务");
  await pickProjectInPane(PROJECT);
  await shot("eval-tasks-list", {
    title: "评测任务列表（状态徽标/分页/执行与查看报告按钮）",
    desc:
      "评测任务页签以表格列出演示项目的评测任务：列为 ID、任务名称、来源、状态、样本数、失败、进度、创建时间、操作。" +
      "状态列用彩色徽标区分待执行/执行中/已完成/失败；「模拟中断评测（手册演示）」行显示「失败」徽标（僵尸恢复机制把中断任务翻转为失败，并提供「查看报告」入口）。" +
      "待执行任务行显示「执行评测」按钮；底部为分页器（total/sizes/prev/pager/next），右上角「创建评测任务」按钮打开创建弹窗。",
    state: "僵尸恢复已生效：模拟中断评测从 running 翻转为 failed，失败 ≠ 质量良好。",
    expects: ["创建评测任务", "任务名称", "来源", "状态", "样本数", "失败", "查看报告", "模拟中断评测（手册演示）"],
  });

  await page.getByRole("button", { name: "创建评测任务", exact: true }).click();
  await page.waitForTimeout(800);
  {
    const dialog = page.locator(".el-dialog:visible").first();
    await dialog.getByText("手动选择用例", { exact: true }).click();
    await page.waitForTimeout(600);
  }
  await shot("eval-create-dialog", {
    title: "创建评测任务弹窗（全部字段）",
    desc:
      "「创建评测任务」弹窗包含完整字段：项目、评测对象（功能用例/接口用例/需求分析/需求测试点）、评测来源（生成批次/按需求/手动选择用例/金标数据集）、" +
      "评测指标（结构完整性、需求/测试点关联、预期结果可验证、重复用例、需求追溯）、LLM 评审（功能/接口用例；开启后结论仅作复核建议、需真实 LLM）、样本上限（默认 200，超出截断并如实展示）、任务名称（留空自动生成）。" +
      "底部信息条说明规则评测不调用大模型、评测只读不修改正式用例；按钮为取消/创建并执行/仅创建。",
    state: "弹窗已打开并切到「手动选择用例」来源（展示用例多选与全部指标开关），尚未提交。",
    expects: ["创建评测任务", "项目", "评测对象", "评测来源", "评测指标", "LLM 评审", "样本上限", "任务名称", "创建并执行", "仅创建"],
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  await clickTab("评测报告");
  await shot("report-empty", {
    title: "评测报告页签空态",
    desc:
      "尚未打开任何评测报告时，评测报告页签显示空态：提示文案「还没有打开评测报告：在「评测任务」页签点击已完成任务的「查看报告」，即可查看该任务的指标明细、问题分布与样本结果」，" +
      "并提供两个入口按钮：「去评测任务」跳回任务列表；如当前项目有已完成任务还会显示「打开最近一次已完成报告」快捷按钮。",
    state: "刚进入评测中心、未点击任何「查看报告」时的初始空态。",
    expects: ["还没有打开评测报告", "去评测任务"],
  });

  /* ===== 四类评测（UI 真实创建并执行） ===== */
  log("截图 10：需求分析评测（按文档）");
  {
    await openCreateDialog({ target: "需求分析", documentName: PRD_FILENAME, name: "手册演示-需求分析评测" });
    await createAndExecute({ name: "手册演示-需求分析评测" }, 300000);
  }
  await openRunReport("手册演示-需求分析评测");
  await shot("report-requirement", {
    title: "需求分析评测报告（按文档，覆盖 SP1-SP12）",
    desc:
      "需求分析评测报告页头显示任务名与状态徽标，摘要区显示：评测对象（需求分析）、评测来源（按文档）、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态（样本的人工审核状态构成）、创建时间。" +
      "「质量结论」横幅给出唯一结论（发现问题样本/未发现问题样本等，发现问题时附主要失败原因 TOP 问题码及数量）；下方依次为指标明细（分子/分母/口径）、问题分布、评审器校准、回归约束、样本结果五个区块，样本标题列为需求标题。",
    state: `按文档（${PRD_FILENAME}）评测全部需求链：SP1-SP12 提取的 ${prep.reqTotal} 条需求进入评测。`,
    expects: ["质量结论", "评测对象", "需求分析", "评测来源", "按文档", "匹配候选", "实际评测", "通过/失败/待复核/跳过", "评测对象状态", "主要失败原因", "指标明细（分子/分母/口径）", "样本结果"],
  });

  log("截图 11：需求测试点评测（按需求）");
  {
    await openCreateDialog({ target: "需求测试点", source: "按需求", requirementTitle: prep.firstReqTitle, name: "手册演示-需求测试点评测" });
    await createAndExecute({ name: "手册演示-需求测试点评测" }, 300000);
  }
  await openRunReport("手册演示-需求测试点评测");
  await shot("report-testpoint", {
    title: "需求测试点评测报告（按需求）",
    desc:
      "需求测试点评测报告结构与需求评测一致：页头任务名+状态，摘要区（评测对象=需求测试点、评测来源=按需求、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态、创建时间），" +
      "质量结论横幅（发现问题样本/未发现问题样本），以及指标明细、问题分布、评审器校准、回归约束、样本结果区块；样本标题列为测试点标题。",
    state: `按需求「${prep.firstReqTitle}」评测其测试点链（结构/关联/预期可判定等指标）。`,
    expects: ["质量结论", "评测对象", "需求测试点", "评测来源", "按需求", "匹配候选", "实际评测", "评测对象状态", "指标明细（分子/分母/口径）"],
  });

  log("截图 12：功能用例评测（按需求）");
  {
    await openCreateDialog({ target: "功能用例", source: "按需求", requirementTitle: prep.firstReqTitle, name: "手册演示-功能用例评测" });
    await createAndExecute({ name: "手册演示-功能用例评测" }, 300000);
  }
  await openRunReport("手册演示-功能用例评测");
  await shot("report-functional", {
    title: "功能用例评测报告（按需求，规则指标）",
    desc:
      "功能用例评测报告页头含任务名+状态，摘要区显示评测对象（功能用例）、评测来源（按需求）、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态与创建时间；" +
      "质量结论横幅按样本构成给出唯一结论；指标明细表逐行给出结构完整率、需求/测试点关联率、预期结果可验证性、需求追溯率、重复用例率的分子/分母与结果；" +
      "下方为问题分布标签、评审器校准说明、回归约束统计与样本结果表（ID/用例标题/结果/问题/复核/操作）。",
    state: `按需求「${prep.firstReqTitle}」评测其功能用例（规则评测，不调用 LLM）。`,
    expects: ["质量结论", "评测对象", "功能用例", "评测来源", "按需求", "评测对象状态", "结构完整率", "预期结果可验证性", "问题分布"],
  });

  log("截图 13-14：功能用例评测（LLM 评审开启）");
  {
    await openCreateDialog({ target: "功能用例", source: "按需求", requirementTitle: prep.firstReqTitle, judge: true, name: "手册演示-功能用例评测（LLM评审）" });
    await createAndExecute({ name: "手册演示-功能用例评测（LLM评审）" }, 600000);
  }
  await openRunReport("手册演示-功能用例评测（LLM评审）");
  await shot("report-judge-on", {
    title: "开启 LLM 评审的功能用例评测报告",
    desc:
      "开启 LLM 评审后的报告与规则评测报告同构，但「评审器校准」区块展示校准状态说明：截图项目尚无人工复核，显示「暂无人工复核样本；LLM 评审结论仅作筛查线索，不进入质量结论」；一旦有校准池内可与评审结论对照的复核，报告会列出人工复核总数、校准池内数、可比对照数、LLM 不可用数与未入池数，对照不足 20 条时提示「尚未达到校准验证条件（需 ≥20 条人机对照）」——未通过人机对照验证绝不显示「已校准」。" +
      "如部分样本 LLM 评审不可用，还会出现降级警示条（LLM 评审未完成，本报告仅含规则检查结论）。",
    state: "LLM 评审开启：每个样本附带 LLM 复核建议（仅作线索，不自动批准），评审器校准状态为未校准。",
    expects: ["质量结论", "评测对象状态", "评审器校准", "暂无人工复核样本", "筛查线索", "回归约束", "样本结果"],
  });
  {
    const samples = (await req("get", `/api/evaluations/runs?project_id=${pid}&size=500`)).items.find(
      (r) => r.name === "手册演示-功能用例评测（LLM评审）",
    );
    const sampleList = (await req("get", `/api/evaluations/runs/${samples.id}/samples?size=50`)).items || [];
    const judged = sampleList.find((s) => Object.keys(s.judge_results || {}).length > 0) || sampleList[0];
    prep.judgeSampleTitle = judged?.target_snapshot?.name || judged?.target_snapshot?.title || "";
    await openSampleDetail(prep.judgeSampleTitle || " ");
  }
  await shot("sample-detail-judge", {
    title: "样本详情抽屉：LLM 复核建议区块",
    desc:
      "样本详情抽屉展示该用例快照（步骤、预期结果）、规则结果表（指标/结果/问题）、「LLM 复核建议（不自动批准，仅供人工参考）」区块——LLM 发现的问题以表格列出级别、问题、原文依据（逐字引用）；" +
      "校准状态以报告「评审器校准」区块为准（本任务报告显示「暂无人工复核样本；LLM 评审结论仅作筛查线索，不进入质量结论」）。底部为人工复核区（确认问题/误报/漏报/暂时无法判断四选一 + 备注 + 实际耗时 + 保存复核）。",
    state: `样本「${prep.judgeSampleTitle}」携带 LLM 复核建议（评审器未校准，建议仅作筛查线索）。`,
    expects: ["样本详情", "规则结果", "LLM 复核建议", "人工复核（问题处理", "保存复核"],
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  log("截图 15：接口用例评测（手动选择接口用例，触发样本上限截断）");
  {
    await openCreateDialog({ target: "接口用例", source: "手动选择用例", caseNames: prep.apiCaseNames, name: "手册演示-接口用例评测" });
    await createAndExecute({ name: "手册演示-接口用例评测" }, 300000);
  }
  await openRunReport("手册演示-接口用例评测");
  await shot("report-api", {
    title: "接口用例评测报告（手动选择接口用例，触发样本上限截断）",
    desc:
      "接口用例评测报告展示契约类指标：指标明细含接口契约一致率、请求完整率、需求/测试点关联率，以及拆分为三维的契约来源追溯、文档来源追溯、业务需求关联（分子/分母/口径）；" +
      "无业务需求关联的契约/模糊测试用例在业务需求关联上显示「不适用 N（原因，不判失败）」，不进入问题分布；" +
      "摘要区显示评测对象（接口用例）、评测来源（手动选择）、匹配候选、实际评测、通过/失败/待复核/跳过与评测对象状态；" +
      "质量结论横幅在发现问题时附主要失败原因 TOP 问题码；下方照例为问题分布、评审器校准、回归约束与样本结果（样本行展示请求方法/路径/断言条数等快照信息）。",
    state: "手动选择接口用例评测：契约来源追溯/文档来源追溯/业务需求关联三个维度分别启停；无需求关联的样本判「不适用」而非失败，问题分布只统计可执行问题码。",
    expects: ["质量结论", "评测对象", "接口用例", "评测来源", "手动选择", "评测对象状态", "评测范围被截断", "接口契约一致率", "请求完整率", "契约来源追溯", "文档来源追溯", "业务需求关联", "不适用"],
  });

  log("截图 16：仅创建不执行 → 报告显示评测尚未执行");
  {
    await openCreateDialog({ target: "功能用例", source: "按需求", requirementTitle: prep.firstReqTitle, name: "手册演示-待执行任务" });
    await createOnly({ name: "手册演示-待执行任务" });
  }
  await backToOverview(PROJECT);
  {
    const row = visiblePane().locator(".el-table__row").filter({ hasText: "手册演示-待执行任务" }).first();
    await row.click();
    await page.waitForTimeout(1600);
  }
  await shot("report-pending", {
    title: "待执行任务的评测报告（质量结论：评测尚未执行）",
    desc:
      "从评测概览「最近评测任务」表点击仅创建未执行的任务行，打开其报告页：页头状态为「待执行」徽标，摘要区显示评测对象/来源/匹配候选等字段；" +
      "「质量结论」横幅显示「质量结论：评测尚未执行」，说明文案为「任务已创建但尚未执行，没有可下的质量结论。」——平台不会把未执行的任务伪装成通过。",
    state: "任务「手册演示-待执行任务」仅创建未执行（status=pending），质量结论 code=pending。",
    expects: ["质量结论：评测尚未执行", "任务已创建但尚未执行", "待执行"],
  });

  log("截图 17：失败任务报告（僵尸恢复）");
  await openRunReport("模拟中断评测（手册演示）");
  await shot("report-execution-failed", {
    title: "执行失败任务的评测报告（质量结论：评测执行失败）",
    desc:
      "打开「模拟中断评测（手册演示）」的报告：页头状态为「失败」徽标；「质量结论」横幅为红色错误样式，标题「质量结论：评测执行失败」，" +
      "文案说明任务执行失败原因（评测超时或进程中断），并明示「执行失败不等于质量良好，请修复后重跑。」——执行状态与质量结论严格区分，失败任务不会被呈现为通过。",
    state: "僵尸恢复把两小时前 running 的中断任务翻转为 failed（error=评测超时或进程中断），质量结论 code=execution_failed。",
    expects: ["质量结论：评测执行失败", "执行失败不等于质量良好", "评测超时或进程中断"],
  });

  /* ===== 金标数据集：创建/详情/评测（漂移检出） ===== */
  log("截图 26-28：金标数据集页签");
  await clickTab("金标数据集");
  await pickProjectInPane(PROJECT_EMPTY);
  await shot("dataset-list-empty", {
    title: "金标数据集页签空态（空项目）",
    desc:
      "金标数据集页签在空项目下显示空态：表格内空提示「暂无金标数据集：点右上角「创建金标数据集」，将已通过用例存为参考快照」；" +
      "顶部工具栏为项目筛选、「创建金标数据集」「刷新」按钮；底部说明条解释金标数据集=人工复核通过用例的参考快照（保留证据、规则关联、断言），可在创建评测任务时作为来源做逐样本对照（标题/步骤/预期/断言漂移检测）并可开启 LLM 评审。",
    state: `空项目「${PROJECT_EMPTY}」没有数据集，用于演示空态；演示项目已有「手册演示金标集」。`,
    expects: ["暂无金标数据集：点右上角「创建金标数据集」，将已通过用例存为参考快照", "创建金标数据集", "漂移检测"],
  });
  await pickProjectInPane(PROJECT);
  await page.getByRole("button", { name: "创建金标数据集", exact: true }).click();
  await page.waitForTimeout(700);
  await shot("dataset-create-dialog", {
    title: "创建金标数据集弹窗",
    desc:
      "「创建金标数据集」弹窗字段：项目（默认当前项目）、用例类型（功能用例/接口用例单选）、选择用例（多选下拉，占位提示「选择已人工确认的功能用例作为金标」）、名称（留空自动生成）；" +
      "底部为取消/创建按钮。金标只收录本项目审核通过且未删除、未失效的用例，任一不合格整批拒绝。",
    state: "弹窗已打开（演示项目），用于演示金标创建表单；实际金标集已由 API 预建。",
    expects: ["创建金标数据集", "项目", "用例类型", "功能用例", "接口用例", "选择用例", "名称"],
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);
  {
    const row = visiblePane().locator(".el-table__row").filter({ hasText: "手册演示金标集" }).first();
    await row.getByRole("button", { name: "查看", exact: true }).click();
    await page.waitForTimeout(1100);
  }
  await shot("dataset-detail", {
    title: "金标数据集详情（样本快照表）",
    desc:
      "「金标数据集详情」抽屉顶部为名称与类型描述；下方样本快照表列出每条金标用例：ID、金标用例（快照中的用例名）、快照完整性（规则关联 N 条 · 证据 N 条），" +
      "展示金标保存的证据、规则关联与断言，作为后续逐样本对照（漂移检测）的参考基准。",
    state: `「手册演示金标集」包含 ${prep.funcCaseTotal} 条功能用例快照（含随后被改写预期结果制造漂移的那一条）。`,
    expects: ["金标数据集详情", "快照完整性", "规则关联"],
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  log("截图 29：金标数据集评测（漂移检出）");
  {
    await openCreateDialog({ target: "功能用例", source: "金标数据集", datasetLabel: "手册演示金标集", name: "手册演示-金标数据集评测" });
    await createAndExecute({ name: "手册演示-金标数据集评测" }, 300000);
  }
  await openRunReport("手册演示-金标数据集评测");
  await shot("dataset-run-report", {
    title: "金标数据集评测报告（reference_match 漂移检出）",
    desc:
      "以金标数据集为来源的评测报告：评测来源显示「金标数据集」，摘要区含评测对象状态，指标明细额外出现「金标对照一致率」（reference_match）；" +
      "被 sqlite 直接改写的用例（预期结果变成无关内容）与金标快照对照时判为「预期结果与金标不一致」，样本结果为失败，问题分布出现对应标签；" +
      "其余用例与快照一致则通过。质量结论按失败/待复核数量给出「发现问题样本」，并附主要失败原因。",
    state: `漂移用例（${prep.driftCase.name}）被 reference_match 检出：expected_changed → failed；其余样本通过。`,
    expects: ["质量结论", "评测来源", "金标数据集", "评测对象状态", "主要失败原因", "金标对照一致率", "问题分布", "样本结果"],
  });

  /* ===== 报告内部区块（在金标数据集评测报告上完成） ===== */
  log("截图 18-22：报告内部区块");
  await shot("report-metrics", {
    title: "指标明细（分子/分母/口径）",
    desc:
      "指标明细区块以表格逐行列出本任务启用的指标：指标、通过/命中（分子）、参与样本（分母）、结果（百分比或明确通过/可疑/失败明细）。" +
      "金标评测启用结构完整率、关联率、预期结果可验证性、重复用例率、需求追溯率与金标对照一致率；每项给出分子/分母与口径，不虚报。",
    state: "金标数据集评测的指标明细（含金标对照一致率）。",
    expects: ["指标明细（分子/分母/口径）", "通过/命中", "参与样本", "金标对照一致率"],
    scrollTo: "指标明细（分子/分母/口径）",
  });
  await shot("report-issue-tags", {
    title: "问题分布标签",
    desc:
      "问题分布区块用橙色小标签列出本任务命中的可执行问题码与数量：每个标签=问题类型+计数（如「预期结果与金标不一致」）；" +
      "不适用/跳过原因不进入问题分布（改在指标明细的结果列展示）；无问题样本时显示「无问题样本」空态。标签与样本结果表的问题列一一对应，便于快速定位。",
    state: "漂移样本贡献了「预期结果与金标不一致」等问题标签。",
    expects: ["问题分布"],
    scrollTo: "问题分布",
  });
  await shot("report-calibration", {
    title: "评审器校准栏（暂无人工复核 / 未校准文案）",
    desc:
      "评审器校准区块为一条警示横幅：人机对照须来自校准池内可与评审结论对照的样本；截图项目尚无人工复核，显示「暂无人工复核样本；LLM 评审结论仅作筛查线索，不进入质量结论」。" +
      "有复核但可比对照不足 20 条时会显示「已积累 N 条人工复核（校准池内 E 条，其中 M 条可与评审结论对照……），尚未达到校准验证条件（需 ≥20 条人机对照）」——未通过人机对照验证绝不显示「已校准」，LLM 结论永不自动批准。",
    state: "评审器未校准（尚无人工复核样本），LLM 建议仅作筛查线索。",
    expects: ["评审器校准", "暂无人工复核样本", "筛查线索"],
    scrollTo: "评审器校准",
  });
  await shot("report-regression", {
    title: "回归约束统计",
    desc:
      "回归约束区块以紧凑统计网格展示当前项目回归约束的状态分布：总数、已确认、待确认、已忽略四项数字。" +
      "约束来源于缺陷回灌（确认问题后顺手保存的短约束），本区块让每个报告都能看到回灌治理现状。",
    state: "回归约束统计（当前 0 条；稍后样本复核回灌后 +1）。",
    expects: ["回归约束", "总数", "已确认", "待确认", "已忽略"],
    scrollTo: "回归约束",
  });
  {
    const toolbar = visiblePane().locator(".toolbar").filter({ hasText: "结果状态" }).first();
    await toolbar.locator(".el-select").click();
    await page.waitForTimeout(600);
  }
  await shot("report-samples-filter", {
    title: "样本结果表 + 状态筛选下拉",
    desc:
      "样本结果区块：工具栏含「结果状态」筛选下拉（通过/待复核/失败/跳过）与「刷新」按钮；" +
      "表格列为 ID、用例标题、结果（彩色徽标）、问题、复核、操作（详情）。展开的筛选下拉显示四个可选状态，便于在大样本报告中定位失败/待复核样本。",
    state: "样本结果筛选下拉已展开（用于演示四种状态过滤）。",
    expects: ["样本结果", "结果状态", "通过", "待复核", "失败", "跳过", "用例标题"],
    scrollTo: "样本结果",
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  /* ===== 样本详情与人工复核（漂移失败样本） ===== */
  log("截图 23-25：失败样本详情 + 确认问题 + 回灌 + 保存回显");
  {
    // 55 条样本分页展示，漂移失败样本不一定在第一页：先用「结果状态=失败」筛选定位
    await samplesToolbar().locator(".el-select").click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText("失败", { exact: true }).first().click();
    await page.waitForTimeout(1400);
  }
  await openSampleDetail(prep.driftCase.name);
  await shot("sample-detail-failed", {
    title: "失败样本详情抽屉（规则结果 + 复核四选一 + 备注 + 耗时 + 保存）",
    desc:
      "漂移用例的样本详情抽屉：顶部快照显示步骤与预期结果；「规则结果」表逐项列出指标结果（金标对照一致率=失败，问题=预期结果与金标不一致）；" +
      "「人工复核（问题处理：仅记录评测结论，不改正式资产）」区块提供四选一单选（确认问题（可复现、值得防止）/误报（不存在该问题）/漏报（评测未发现的真实问题）/暂时无法判断）、" +
      "备注文本框（原因与来源）、实际耗时（分钟，可选，用于统计复核成本）与「保存复核」按钮。",
    state: `漂移样本（${prep.driftCase.name}）为失败状态：reference_match 检出 expected_changed。`,
    expects: ["样本详情", "规则结果", "金标对照一致率", "人工复核（问题处理", "确认问题（可复现、值得防止）", "误报（不存在该问题）", "漏报（评测未发现的真实问题）", "暂时无法判断", "实际耗时（分钟，可选，用于统计复核成本）", "保存复核"],
  });
  {
    const drawer = page.locator(".el-drawer:visible").first();
    await drawer.getByText("确认问题（可复现、值得防止）", { exact: true }).click();
    await page.waitForTimeout(500);
    await drawer.getByPlaceholder("备注（可选）：原因与来源").fill("预期结果被改成与业务无关内容（金标漂移），可复现");
    await drawer.getByPlaceholder("短约束，例如：不得把未提及的支付方式当需求").fill("功能用例的预期结果不得改成与金标无关的内容");
    await page.waitForTimeout(300);
    // 展开「链路」下拉，让四条链路选项（含方案 55 新增的功能/接口用例链）都进入截图文本
    await drawer.locator(".el-select").first().click();
    await page.waitForTimeout(500);
  }
  await shot("sample-confirm-issue", {
    title: "选择「确认问题」后出现回灌表单",
    desc:
      "选中「确认问题（可复现、值得防止）」后，抽屉底部出现「加入回归规则（顺手保存，防止同类问题再次发生）」区块：" +
      "链路下拉（需求链/测试点链/功能用例链/接口用例链，当前样本为功能用例链）、类型下拉（应包含/不得包含/须可追溯/须可测试/金标对照（不得偏离金标）等短约束类型）、" +
      "短约束输入框（占位示例「短约束，例如：不得把未提及的支付方式当需求」）与「回灌为回归约束」按钮；" +
      "说明文案提示只有确认可复现、值得防止的问题才需要回灌，这是顺手保存、不是必须完成的审核表。备注与短约束均已填写。",
    state: "复核结论=确认问题，回灌表单已出现并填写（待保存+回灌）。",
    expects: ["加入回归规则（顺手保存，防止同类问题再次发生）", "需求链", "测试点链", "功能用例链", "接口用例链", "回灌为回归约束", "顺手保存"],
  });
  await page.keyboard.press("Escape"); // 关闭链路下拉
  await page.waitForTimeout(300);
  {
    const drawer = page.locator(".el-drawer:visible").first();
    await drawer.getByRole("button", { name: "保存复核", exact: true }).click();
    await page.waitForTimeout(1200);
    const text = await bodyText();
    if (!text.includes("复核已保存")) fail("保存复核成功提示「复核已保存」未出现");
    await drawer.getByRole("button", { name: "回灌为回归约束", exact: true }).click();
    await page.waitForTimeout(1200);
    const text2 = await bodyText();
    if (!text2.includes("已回灌为回归约束")) fail("回灌成功提示「已回灌为回归约束」未出现");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);
    await samplesToolbar().getByRole("button", { name: "刷新", exact: true }).click();
    await page.waitForTimeout(1000);
  }
  await shot("sample-review-saved", {
    title: "保存复核后：列表回显「确认问题」",
    desc:
      "保存复核（结论=确认问题 + 备注）并点「回灌为回归约束」，回到报告页刷新样本表：该漂移样本的「复核」列回显「确认问题」（截图时成功提示已消失）；" +
      "操作过程中系统已分别提示「复核已保存」「已回灌为回归约束」——复核结论仅记录在评测层，不改动正式用例资产，回灌约束进入回归约束列表待确认。",
    state: "漂移样本复核结论已保存（确认问题），回归约束已回灌（状态=待确认）。",
    expects: ["确认问题", "质量结论"],
  });

  /* ===== 抽样复核与回归约束 ===== */
  log("截图 30-32：抽样复核与回归约束");
  await clickTab("抽样复核（可选）");
  await page.waitForTimeout(1000);
  {
    // 计划数据可能被采样请求序号保护机制丢弃（跨页签时序），显式点「刷新计划」确保为最新
    await page.getByRole("button", { name: "刷新计划", exact: true }).click();
    await page.waitForFunction(
      () =>
        [...document.querySelectorAll('[role="tabpanel"] .el-table__row')]
          .filter((row) => row.offsetParent !== null)
          .some((row) => /随机|风险|盲区/.test(row.innerText)),
      { timeout: 8000 },
    ).catch(() => log("抽样计划为空（本周无可抽样资产），按空态截图"));
    await page.waitForTimeout(700);
  }
  await shot("sampling-plan", {
    title: "抽样复核（可选）页签：抽样计划表格 + 说明文案",
    desc:
      "抽样复核页签顶部说明：抽样复核是可选的高级工具，报告内失败/待复核样本可直接处理，对通过样本做例行抽检可在此生成抽样任务（覆盖需求/测试点链，每批 ≤5 份，非必做流程）。" +
      "工具栏含「刷新计划」「生成抽样任务」按钮；计划表格列出本周抽样项：链路（需求链/测试点链）、标题、抽样类型（随机/风险/盲区）、说明（盲区样本的说明列提示「盲区样本：请先读原文，再看 AI 产出」）。",
    state: `本周抽样计划已刷新：按随机（草稿池）/风险（待复核池）/盲区（先看原文）三类抽样策略物化本周样本（每批 ≤5 份）。`,
    expects: ["抽样复核是可选的高级工具", "刷新计划", "生成抽样任务", "链路", "抽样类型"],
  });
  {
    await page.getByRole("button", { name: "生成抽样任务", exact: true }).click();
    // 成功提示为瞬时消息，且后端可能繁忙导致响应延迟：长轮询（18s）+ 样本出现后复查
    let msgSeen = false;
    const checkMsg = async () => (await bodyText()).includes("抽样任务已生成");
    for (let i = 0; i < 60; i++) {
      await page.waitForTimeout(300);
      if (await checkMsg()) {
        msgSeen = true;
        break;
      }
    }
    if (!msgSeen) {
      // 样本列表出现后再复查一次（提示可能随响应较晚到达）
      await page
        .waitForFunction(
          () =>
            [...document.querySelectorAll('[role="tabpanel"] .el-table__row')]
              .filter((row) => row.offsetParent !== null)
              .some((row) => row.innerText.includes("保存")),
          { timeout: 30000 },
        )
        .catch(() => fail("抽样样本列表加载超时"));
      for (let i = 0; i < 10 && !msgSeen; i++) {
        await page.waitForTimeout(300);
        msgSeen = await checkMsg();
      }
    }
    if (msgSeen) ok("抽样任务生成成功提示");
    else fail("抽样任务生成成功提示未出现");
    // 等样本行（含「保存」按钮）出现
    await page.waitForFunction(
      () =>
        [...document.querySelectorAll('[role="tabpanel"] .el-table__row')]
          .filter((row) => row.offsetParent !== null)
          .some((row) => row.innerText.includes("保存")),
      { timeout: 30000 },
    ).catch(() => fail("抽样样本列表加载超时"));
    await page.waitForTimeout(800);
    const row = visiblePane().locator(".el-table__row").filter({ hasText: "保存" }).first();
    await row.locator(".el-select").click();
    await page.waitForTimeout(600);
  }
  await shot("sampling-run", {
    title: "抽样任务样本列表 + 结论下拉四选项 + 耗时/备注/保存",
    desc:
      "点击「生成抽样任务」后系统物化本周抽样计划并自动选中该任务，样本表格列出每条样本：样本（标题）、自动检查（通过/失败徽标）、结论（下拉四选项：确认问题/误报/漏报/暂时无法判断）、" +
      "耗时（分钟，可选，数字输入）、备注（文本输入）、操作（保存）。展开的结论下拉显示四个选项——抽样结论同样只记录在评测层。",
    state: "抽样任务已生成并自动选中（每批 ≤5 份，非必做流程）。",
    expects: ["自动检查", "确认问题", "误报", "漏报", "暂时无法判断", "耗时（分钟，可选）", "备注", "保存"],
  });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);
  {
    const row = visiblePane().locator(".el-table__row").filter({ hasText: "保存" }).first();
    await row.locator(".el-select").click();
    await page.waitForTimeout(500);
    await page.locator(".el-select-dropdown:visible").getByText("确认问题", { exact: true }).first().click();
    await page.waitForTimeout(400);
    // 列序：样本/自动检查/结论/耗时/备注/操作（.el-input-number 内部也是 .el-input，必须按列定位）
    await row.locator("td").nth(3).locator("input").fill("3");
    await row.locator("td").nth(4).locator("input").fill("抽检复测：内容与原文一致，问题可复现");
    await row.getByRole("button", { name: "保存", exact: true }).click();
    await page.waitForTimeout(1200);
    const t = await bodyText();
    if (!t.includes("抽检结论已保存")) fail("抽样保存提示「抽检结论已保存」未出现");
    await page.getByText("缺陷回灌（回归约束：短约束，不复制标准答案）", { exact: true }).first().scrollIntoViewIfNeeded();
    await page.waitForTimeout(500);
  }
  {
    // 先「确认」回灌的回归约束，再执行命中检查
    const regRow = visiblePane().locator(".el-table__row").filter({ hasText: "功能用例的预期结果不得改成与金标无关的内容" }).first();
    await regRow.getByRole("button", { name: "确认", exact: true }).click();
    await page.waitForTimeout(900);
    await page.getByRole("button", { name: "执行命中检查", exact: true }).click();
    await page.waitForTimeout(1100);
  }
  await shot("regressions-list", {
    title: "回归约束列表：确认/忽略 + 执行命中检查结果",
    desc:
      "缺陷回灌区块：顶部表单为链路（需求链/测试点链/功能用例链/接口用例链）、类型（应包含/不得包含/须可追溯/须可测试/金标对照（不得偏离金标）；选金标对照时须选择金标数据集）、短约束输入、「回灌」「执行命中检查」按钮；" +
      "下方约束表格列出链路、类型、约束内容、状态（待确认/已确认）、最近检查（待检查/通过/失败）、操作（确认/忽略）。" +
      "本例把样本复核时回灌的短约束「确认」后点击「执行命中检查」，页面出现「命中检查完成：检查 N，通过 X，失败 Y」提示，行内「最近检查」徽标更新为检查结果。",
    state: "回归约束已确认并执行命中检查（结果提示已出现，行内最近检查徽标更新）。",
    expects: ["缺陷回灌（回归约束：短约束，不复制标准答案）", "执行命中检查", "最近检查", "确认", "忽略", "命中检查完成"],
    scrollTo: "缺陷回灌（回归约束：短约束，不复制标准答案）",
  });

  /* ===== 空项目概览空态 ===== */
  log("截图 33：概览空态（空项目）");
  await backToOverview(PROJECT_EMPTY);
  await shot("overview-empty", {
    title: "评测概览空态（空项目）",
    desc:
      "概览顶部切换到空项目后，「最近评测任务」卡片显示空态：文案「当前项目还没有评测记录。可以在「评测任务」页签选择该项目，创建第一次 AI 质量评测。」" +
      "并提供「创建第一次评测」按钮（跳转评测任务页签）；统计卡显示该项目的累计任务/样本为 0。",
    state: `空项目「${PROJECT_EMPTY}」无任何评测记录，演示首次使用空态。`,
    expects: ["当前项目还没有评测记录", "创建第一次评测", "累计评测任务"],
  });

  /* ===== 结论码采集（宽容记录，不硬断言） ===== */
  log("采集各报告质量结论码（记录进 summary/notes，不硬断言）");
  const runs = (await req("get", `/api/evaluations/runs?project_id=${pid}&size=500`)).items || [];
  const runByName = Object.fromEntries(runs.map((r) => [r.name, r]));
  for (const key of [
    ["report-requirement", "手册演示-需求分析评测"],
    ["report-testpoint", "手册演示-需求测试点评测"],
    ["report-functional", "手册演示-功能用例评测"],
    ["report-judge-on", "手册演示-功能用例评测（LLM评审）"],
    ["report-api", "手册演示-接口用例评测"],
    ["report-pending", "手册演示-待执行任务"],
    ["report-execution-failed", "模拟中断评测（手册演示）"],
    ["dataset-run-report", "手册演示-金标数据集评测"],
  ]) {
    const run = runByName[key[1]];
    if (!run) {
      issues.push(`未找到任务「${key[1]}」`);
      continue;
    }
    const report = await req("get", `/api/evaluations/runs/${run.id}/report`);
    conclusionCodes[key[0]] = {
      run_id: run.id,
      code: report.quality_conclusion?.code || "",
      label: report.quality_conclusion?.label || "",
      sample_counts: report.sample_counts || {},
      degraded: !!report.degraded,
    };
  }
  // 漂移样本最终状态
  const datasetRun = runByName["手册演示-金标数据集评测"];
  if (datasetRun) {
    const driftSamples = (await req("get", `/api/evaluations/runs/${datasetRun.id}/samples?size=500`)).items || [];
    const drift = driftSamples.find((s) => String(s.target_ref || "").includes(`case:${prep.driftCase.id}`));
    if (drift) {
      conclusionCodes.drift_sample = {
        sample_id: drift.id,
        overall_status: drift.overall_status,
        issue_codes: drift.issue_codes,
        human_review_status: drift.human_review_status,
      };
    }
  }
} catch (error) {
  fail(`脚本异常：${error.message.split("\n")[0]}`);
  console.log(error.stack?.split("\n").slice(0, 6).join("\n"));
  try {
    const text = await bodyText();
    console.log(`DEBUG 页面文本片段：${text.replace(/\s*\n\s*/g, " | ").slice(0, 600)}`);
  } catch { /* ignore */ }
  await shot("script-error", {
    title: "脚本异常现场",
    desc: "脚本异常时的页面现场（用于排障，不计入 33 张清单）。",
    state: `异常：${error.message.split("\n")[0]}`,
    expects: [],
  }).catch(() => {});
} finally {
  if (consoleErrors.length) {
    fail(`浏览器控制台错误：${consoleErrors.slice(0, 5).join(" | ")}`);
  }
  // notes.json：33 条截图记录 + issues
  const shots = SHOT_ORDER.map((name) => shotResults[name]).filter(Boolean);
  const missingShots = SHOT_ORDER.filter((name) => !shotResults[name]);
  if (missingShots.length) {
    fail(`缺失截图 ${missingShots.length} 张：${missingShots.join(", ")}`);
  }
  const notesPayload = {
    demo_context: {
      business_scene: "科技周刊内容全链路（12 个故事点 SP1-SP12）",
      target_system: "Directus 内容条目管理（http://127.0.0.1:8055）",
      prd_file: PRD_FILENAME,
      prd_version: "v2（12 故事点全链路版；旧命名文档 directus-content-prd.md 及其需求链已软删，需求链全部基于本 v2 文档重建）",
      prd_document_id: prep.docPrd?.id ?? null,
      openapi_file: OPENAPI_FILENAME,
      openapi_document_id: prep.docApi?.id ?? null,
      project: PROJECT,
      project_empty: PROJECT_EMPTY,
      date: DAY,
    },
    shots,
    issues,
  };
  writeFileSync(`${OUT}/notes.json`, JSON.stringify(notesPayload, null, 2));
  const summary = {
    base: BASE,
    project: PROJECT,
    project_empty: PROJECT_EMPTY,
    shots: shots.length,
    fails: failures,
    issues,
    conclusion_codes: conclusionCodes,
    screenshot_dir: OUT,
  };
  writeFileSync(`${OUT}/summary.json`, JSON.stringify(summary, null, 2));
  console.log(`\n=== 结果：截图 ${shots.length}/33，失败 ${failures.length} 项 ===`);
  for (const f of failures) console.log(`  ${f}`);
  await browser.close();
  process.exit(shots.length === 33 && failures.length === 0 ? 0 : 1);
}
