import type { QualityDelta, QualityIssue, QualityReport } from "@/api/quality";
import { qualityIssueMatches } from "./qualityNavigation";

export type Mark = {state:"held"|"checked"; reason:string};
export type Marks = Record<number,Mark>;
export type Finding = {issue:QualityIssue; number:number; mark?:Mark};
const integer = (n:unknown): n is number => Number.isSafeInteger(n) && Number(n) > 0;
const allowed = (v:unknown,values:string[]) => typeof v === "string" && values.includes(v) ? v : "";
export const reviewKey = (r:QualityReport) => ["quality",1,r.project_id ?? 0,r.id,r.scope,r.created_at].join(":");

export function reviewState(value?:Record<string,unknown>|null) {
  return {
    level: allowed(value?.level, ["error","warning","info"]),
    type: allowed(value?.type, ["requirement","test_point","test_case"]),
    keyword: typeof value?.keyword === "string" ? value.keyword.slice(0,200) : "",
    stage: allowed(value?.stage, ["held","checked","open"]),
    page: integer(value?.page) ? value.page : 1,
    size: integer(value?.size) && [20,50,100].includes(value.size) ? value.size : 20,
    focus: integer(value?.focus) ? value.focus : 0,
  };
}

export function readMarks(raw:string|null, count:number): Marks {
  if (!raw) return {};
  const value = JSON.parse(raw);
  if (!value || Array.isArray(value) || typeof value !== "object" || Object.keys(value).some(key => {
    const mark = value[key];
    return !/^[1-9]\d*$/.test(key) || Number(key)>count || !mark || !["held","checked"].includes(mark.state)
      || typeof mark.reason !== "string" || mark.reason.length>180 || (mark.state === "held" && !mark.reason.trim());
  })) throw new Error("本机标记无法读取");
  return value;
}

const rank = (level:string) => level==="error" ? 0 : level==="warning" ? 1 : 2;
export function reviewRows(report:QualityReport,state:ReturnType<typeof reviewState>,marks:Marks):Finding[] {
  return report.issues.map((issue,i)=>({issue,number:i+1,mark:marks[i+1]}))
    .filter(({issue,mark})=>(!state.level || issue.level===state.level) && (!state.type || issue.object_type===state.type)
      && (!state.stage || state.stage===(mark?.state || "open")) && qualityIssueMatches(issue,state.keyword))
    .sort((a,b)=>rank(a.issue.level)-rank(b.issue.level));
}

export function nextOpen(rows:Finding[], from:number, pageStart=0) {
  const pos=from ? rows.findIndex(row=>row.number===from) : -1;
  const start=pos>=0 ? pos+1 : pageStart<rows.length && integer(pageStart) ? pageStart : 0;
  // 未开始时从本页查找。选中后从下一条找，绕回页首时排除当前项。
  for (let step=0; step<rows.length-(pos>=0 ? 1 : 0); step++) {
    const row=rows[(start+step)%rows.length];
    if (!row.mark) return row;
  }
}

/** 往返只传编号。关键词、暂缓原因和资产内容都不进入链接。 */
export function qualityOrigin(report:QualityReport, project:number, history:number, n:number) {
  const target = report.issues[n-1]?.object_project_id ?? report.project_id ?? 0;
  return {
    quality_from:String(report.id),quality_project:String(report.project_id ?? 0),quality_issue:String(n),
    quality_scope:String(project),quality_history:String(history),quality_target:String(target),
  };
}
export function qualityBack(q:Record<string,unknown>) {
  const valid = (v:unknown):v is string => typeof v==="string" && /^[1-9]\d*$/.test(v) && integer(Number(v));
  const {quality_from:id,quality_issue:issue,quality_project:report,quality_scope:project,quality_history:history} = q;
  if (!valid(id) || !valid(issue) || !valid(history) || (report!=="0" && !valid(report))
      || (project!=="0" && project!==report) || (report!=="0" && q.project_id!==report)
      || (q.project_id!=="0" && !valid(q.project_id)) || q.project_id!==q.quality_target) return null;
  return {path:"/quality",query:{project_id:project,report_id:id,report_project:report,finding:issue,history_page:history}};
}

export function validateDelta(now:QualityReport,old:QualityReport,delta:QualityDelta) {
  if (old.id!==delta.source_id || old.id>=now.id || old.project_id!==now.project_id || old.scope!==now.scope
      || !Array.isArray(delta.items) || !Array.isArray(old.issues) || !Array.isArray(now.issues)) return false;
  const prior = new Set<number>(), latest = new Set<number>();
  for(const row of delta.items) {
    if (!row || (!row.before && !row.after)) return false;
    const {before,after,state} = row;
    if (before!==null) {
      if (!integer(before) || !old.issues[before-1] || prior.has(before)) return false;
      prior.add(before);
    }
    if (after!==null) {
      if (!integer(after) || !now.issues[after-1] || latest.has(after)) return false;
      latest.add(after);
    }
    if (state==="persistent") {
      if (!before || !after) return false;
      const a = old.issues[before-1], b = now.issues[after-1];
      if (a.object_id!==b.object_id || a.object_type!==b.object_type || a.code!==b.code ||
          (a.object_project_id ?? old.project_id)!==(b.object_project_id ?? now.project_id) ||
          a.field!==b.field || a.related_id!==b.related_id || a.test_point_id!==b.test_point_id ||
          a.requirement_id!==b.requirement_id) return false;
    } else if (state==="new") {
      if (before || !after || !delta.before_complete) return false;
    } else if (state==="gone") {
      if (!before || after || !delta.before_complete || !delta.after_complete) return false;
    } else if (state!=="unknown" || (before && after)) return false;
  }
  return prior.size===old.issues.length && latest.size===now.issues.length;
}
