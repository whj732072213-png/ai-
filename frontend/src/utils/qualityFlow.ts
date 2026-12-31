import type { CoverageItem } from "@/api/reports";
import type { QualityIssue, QualityReport } from "@/api/quality";

const positive = (n:unknown):n is number => Number.isSafeInteger(n) && Number(n)>0;
const count = (n:unknown) => n===0 || positive(n);
export const historyScopes = ["all", "requirement", "test_point", "test_case"];

export function validProjectQuery(value:unknown, allowUnassigned:boolean) {
  return value==="0" || (value==="-1" && allowUnassigned) ||
    (typeof value==="string" && /^[1-9]\d*$/.test(value) && positive(Number(value)));
}

/** 两页之间只带项目和恢复意图。流程参数、执行编号和搜索内容不能随菜单传递。 */
export function qualityTarget(path:string, from:string, query:Record<string,unknown>) {
  const pages=["/reports","/quality"];
  if (!pages.includes(path) || !pages.includes(from) || path===from) return;
  const raw=query.project_id;
  return {path,query:{
    project_id:raw===undefined ? "0" : validProjectQuery(raw,true) ? String(raw) : "invalid",
    resume:"1",
  }};
}

export const coverageStates = ["failed","partial","needs_review","insufficient","not_executed",
  "no_testpoint","no_case","pending_review","passed"];
const priority:Record<string,number>={P0:0,P1:1,P2:2,P3:3};
export function coverageOrder(a:CoverageItem, b:CoverageItem) {
  return coverageStates.indexOf(a.coverage_state) - coverageStates.indexOf(b.coverage_state) ||
    (priority[a.requirement.priority] ?? 9) - (priority[b.requirement.priority] ?? 9) ||
    b.requirement.id - a.requirement.id;
}

type ListFilters={module:string; keyword:string; status:string; page:number; size:number};
const key=(project:number,entry?:string)=>"coverage-list:1:"+project+(entry?":"+entry:"");
const entryId=(value:unknown):value is string=>typeof value==="string" && /^[a-f0-9-]{36}$/.test(value);
export function savedFilters(storage:Storage, project:number, filters:ListFilters, entry?:string) {
  const json=JSON.stringify({...filters,project,created:Date.now()});
  storage.setItem(key(project),json);
  if (entryId(entry)) storage.setItem(key(project,entry),json);
}
export function loadFilters(storage:Storage, project:number, entry?:unknown): ListFilters|null {
  try {
    const entryKey=entry===undefined ? key(project) : entryId(entry) ? key(project,entry) : "";
    if (!entryKey) return null;
    const raw=JSON.parse(storage.getItem(entryKey) ?? "null");
    if (!raw || raw.project!==project || (project!==-1 && !count(project)) || !positive(raw.created) ||
        raw.created>Date.now() || Date.now()-raw.created>7200000) return null;
    const {module,keyword,status,page,size}=raw;
    if (typeof module!=="string" || module.length>512 || typeof keyword!=="string" || keyword.length>512 ||
        !["all",...coverageStates].includes(status) || !positive(page) || ![20,50,100].includes(size)) return null;
    return {module,keyword,status,page,size};
  } catch { return null; }
}

export function draftReportId(text:string) {
  const raw=text.trim();
  if (!raw) return undefined;
  const match=/^#?([1-9]\d*)$/.exec(raw);
  return match && positive(Number(match[1])) ? Number(match[1]) : null;
}

export function issueRequirement(issue:QualityIssue, reportProject:number|null) {
  if (!positive(issue.object_id) || !historyScopes.slice(1).includes(issue.object_type)) return null;
  const project=issue.object_project_id===undefined ? reportProject : issue.object_project_id;
  if (!positive(project) || (reportProject!==null && project!==reportProject)) return null;
  const isRequirement=issue.object_type==="requirement";
  if (isRequirement && issue.requirement_id!=null && issue.requirement_id!==issue.object_id) return null;
  const id=isRequirement ? issue.object_id : issue.requirement_id;
  return positive(id) ? {project,id} : null;
}

/** 原报告不补算旧数字。关联审计可能在所选类型无对象时仍发现问题。 */
export function qualityDetailProblem(report:QualityReport) {
  const error="报告的范围、汇总或问题明细不一致，请刷新后核对。";
  if (!positive(report?.id) || (report.project_id!==null && !positive(report.project_id)) ||
      !historyScopes.includes(report.scope) || !Array.isArray(report.issues) || !report.sections ||
      report.issues.some(r=>!r || (report.project_id && r.object_project_id!==undefined &&
        r.object_project_id!==report.project_id))) return error;
  const summary=report.sections.issue_summary;
  if (!summary) return "";
  const {total,error:blocked,warning,info,truncated}=summary;
  if (![total,blocked,warning,info,report.total_count,report.failed_count,report.passed_count,report.warning_count].every(count) ||
      report.total_count!==report.passed_count+report.warning_count+report.failed_count ||
      total!==blocked+warning+info || total<report.issues.length || truncated!==(total>report.issues.length) ||
      (report.truncated!=null && truncated!==report.truncated) ||
      report.status!==(blocked ? "failed" : warning ? "warning" : "passed")) return error;
  const saved={error:0,warning:0,info:0};
  for (const issue of report.issues) {
    const level=issue.level;
    if (level!=="error" && level!=="warning" && level!=="info") return error;
    if (++saved[level]>summary[level]) return error;
  }
  return "";
}
