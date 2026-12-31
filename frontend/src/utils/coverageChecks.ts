import type { CoverageItem, CoverageResult } from "@/api/reports";

const risks = ["failed", "partial", "needs_review", "insufficient"] as const;

export function firstRisk(counts: Record<typeof risks[number], number>) {
  return risks.find(key => counts[key] > 0);
}

export function reviewTarget({requirement: req, counts}: CoverageItem) {
  if (![req.id, req.project_id, req.document_id].every(id => Number.isSafeInteger(id) && Number(id) > 0) ||
      req.stale !== false || !["approved", "draft", "needs_review", "generated"].includes(req.review_status) ||
      (!counts.unreviewed_points && !counts.unreviewed_cases)) return;
  const source = {project_id:String(req.project_id), requirement_id:String(req.id)};
  if (req.review_status !== "approved") return {
    label:"核对需求", path:"/requirements", query:{...source, document_id:String(req.document_id), review_status:"all"},
  };
  const scoped = {...source, design_doc:String(req.document_id), stale:"0"};
  return counts.unreviewed_points
    ? {label:"查看未审测试点", path:"/testpoints", query:{...scoped, review_status:"unreviewed"}}
    : {label:"查看未审用例", path:"/testcases", query:{...scoped, status:"unreviewed"}};
}

export function coverageRate(value: number, total: number) {
  if (!total) return "—";
  if (value === total) return "100%";
  const pct = value * 100 / total;
  if (pct > 0 && pct < 0.1) return "<0.1%";
  if (pct > 99.9 && pct < 100) return ">99.9%";
  return Number(pct.toFixed(1)) + "%";
}

// This endpoint returns all requirements in the selected scope, without pagination.
export function reportProblem(report: CoverageResult, project: number, moduleName: string): string {
  const { filters, summary, items } = report ?? {};
  const scopeError = "报告与当前项目或模块不符，请重新选择范围并刷新。";
  const countError = "汇总和明细不一致，请刷新后再判断覆盖情况。";
  if (!filters || filters.project_id !== project || (filters.module ?? "") !== moduleName ||
      filters.document_id != null) return scopeError;
  if (!Array.isArray(items) || items.length !== summary?.requirements) return countError;
  const states = new Set<string>([...risks, "no_testpoint", "no_case", "pending_review", "passed", "not_executed"]);
  const totals = {
    with_testpoint: 0, with_case: 0, with_approved_case: 0, with_scenario: 0, with_approved_scenario: 0,
    executed: 0, uncovered: 0, testpoints: 0, api_cases: 0, functional_cases: 0, scenarios: 0,
  };
  const validCount = (n: number) => Number.isSafeInteger(n) && n >= 0;
  // Older reports omit both fields. Never interpret a partial count as zero.
  const hasQueue = summary.unreviewed_points !== undefined || summary.unreviewed_cases !== undefined;
  let points = 0, cases = 0;
  const ids = new Set<number>();
  const counts = new Map<string, number>();
  for (const item of items) {
    const req = item?.requirement;
    if (!Number.isSafeInteger(req?.id) || req.id < 1 || ids.has(req.id)) return countError;
    if ((project !== 0 && req.project_id !== (project === -1 ? null : project)) ||
        (moduleName && req.module_name !== moduleName)) return scopeError;
    const c = item.counts;
    if (!states.has(item.coverage_state) || typeof item.executed !== "boolean" ||
        !c || ![c.testpoints, c.cases, c.approved_cases, c.api_cases, c.functional_cases, c.scenarios, c.approved_scenarios].every(validCount) ||
        c.api_cases + c.functional_cases !== c.cases || c.approved_cases > c.cases || c.approved_scenarios > c.scenarios) {
      return countError;
    }
    if (hasQueue || c.unreviewed_points !== undefined || c.unreviewed_cases !== undefined) {
      if (!hasQueue || !validCount(c.unreviewed_points) || !validCount(c.unreviewed_cases) ||
          c.unreviewed_points > c.testpoints || c.unreviewed_cases + c.approved_cases > c.cases) return countError;
      points += c.unreviewed_points;
      cases += c.unreviewed_cases;
    }
    totals.testpoints += c.testpoints;
    totals.scenarios += c.scenarios;
    totals.api_cases += c.api_cases;
    totals.functional_cases += c.functional_cases;
    totals.with_testpoint += Number(c.testpoints > 0);
    totals.with_case += Number(c.cases > 0);
    totals.with_approved_case += Number(c.approved_cases > 0);
    totals.with_scenario += Number(c.scenarios > 0);
    totals.with_approved_scenario += Number(c.approved_scenarios > 0);
    totals.uncovered += Number(c.cases === 0);
    totals.executed += Number(item.executed);
    const proof = item.evidence;
    if (proof && (![proof.total, proof.passed, proof.failed, proof.review, proof.missing].every(validCount) ||
        proof.total !== proof.passed + proof.failed + proof.review + proof.missing ||
        proof.release_authorized !== false || !Array.isArray(proof.issues))) return countError;
    for (const [sources, expected] of [[proof?.retry_sources,proof?.review],[proof?.failure_sources,proof?.failed]] as const) {
      if (sources !== undefined && (!Array.isArray(sources) || sources.length !== expected ||
          sources.some(source => !source || !["api", "e2e"].includes(source.kind) ||
            !Number.isSafeInteger(source.run_id) || source.run_id <= 0 ||
            !Number.isSafeInteger(source.asset_id) || source.asset_id <= 0 ||
            (source.result_id!==undefined && (source.kind!=="api" || !Number.isSafeInteger(source.result_id)
              || source.result_id<1))))) return countError;
    }
    if (item.coverage_state === "passed") {
      const last = item.last_execution;
      const runId = last?.kind === "api" ? last.execution_id : last?.kind === "e2e" ? last.run_id : undefined;
      if (req.stale !== false || req.review_status !== "approved" || !c.testpoints || !c.approved_cases ||
          last?.status !== "passed" || !Number.isSafeInteger(runId) || !runId || runId < 1 ||
          item.executed !== true || !proof || proof.total < 1 ||
          proof.passed !== proof.total || proof.failed !== 0 || proof.missing !== 0 || proof.review !== 0 ||
          !Array.isArray(proof.issues) || proof.issues.length) {
        return "通过项缺少完整执行证据，请刷新后核对同版记录。";
      }
    }
    ids.add(req.id);
    counts.set(item.coverage_state, (counts.get(item.coverage_state) ?? 0) + 1);
  }
  if (hasQueue && (points !== summary.unreviewed_points || cases !== summary.unreviewed_cases)) return countError;
  for (const [key, value] of Object.entries(totals)) {
    if (value !== summary[key]) return countError;
  }
  for (const key of [...risks, "passed", "not_executed"]) {
    if ((counts.get(key) ?? 0) !== summary[key]) return countError;
  }
  return "";
}
