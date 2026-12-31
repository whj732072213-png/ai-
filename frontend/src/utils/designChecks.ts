import type { DesignCheckCounts, DesignCheckSource, DesignChecks } from "@/api/worksheets";

const count = (n:number) => Number.isSafeInteger(n) && n>=0;

export function consistentCounts(value?:DesignCheckCounts|null): value is DesignCheckCounts {
  if (!value) return false;
  const {planned,covered,uncovered,exploratory,exploratory_reviewed,unmapped,unmatched_cases}=value;
  return [planned,covered,uncovered,exploratory,exploratory_reviewed,unmapped,unmatched_cases].every(count)
    && covered+uncovered===planned && exploratory_reviewed<=exploratory;
}

export function checkSummary(value?:DesignCheckCounts|null): string {
  if (!value) return "";
  if (!consistentCounts(value)) return "检查统计待核对";
  const {planned,covered,exploratory,unmapped,unmatched_cases}=value;
  if (!(planned || exploratory || unmapped || unmatched_cases)) return "";
  return [
    planned ? `明确检查 ${covered}/${planned}` : "尚无明确检查",
    exploratory && `待确认探索 ${exploratory} 项`,
    unmapped && `未拆解 ${unmapped} 处`,
    unmatched_cases && `未匹配用例 ${unmatched_cases} 条`,
  ].filter(Boolean).join(" · ");
}

export type CheckGroup = "missing"|"gap"|"explore"|"other"|"matched";
export const groupNames:Record<CheckGroup,string>={
  missing:"未覆盖检查",gap:"未拆解",explore:"待确认探索",other:"未匹配用例",matched:"已覆盖检查",
};
export type DisplayCheck = DesignCheckSource & {group: CheckGroup; title:string; outcome?:string; question?:string};

export function checkRows(checks?:DesignChecks|null): DisplayCheck[] {
  if (!consistentCounts(checks)) return [];
  const rows:DisplayCheck[]=[];
  for (const row of Array.isArray(checks.rows) ? checks.rows : []) {
    const group = row.exploratory ? "explore" : row.case_id ? "matched" : "missing";
    rows.push({...row, group});
  }
  for (const item of Array.isArray(checks.gaps) ? checks.gaps : []) {
    rows.push({group:"gap",title:"这段原文还需要补充具体检查",basis:item.quote,line:item.line,case_id:null});
  }
  for (const item of Array.isArray(checks.unmatched) ? checks.unmatched : []) {
    rows.push({...item,group:"other",title:"用例 "+item.case_id});
  }
  const order=Object.keys(groupNames);
  return rows.sort((a,b)=>order.indexOf(a.group)-order.indexOf(b.group) || (a.line??Infinity)-(b.line??Infinity));
}

/** Only open a verified project, requirement and case. No query text or batch filters cross scopes. */
export function evidenceLink(project?:number, requirement?:number, item?:number|null) {
  if (!project || !count(project) || !requirement || !count(requirement)) return;
  const query={project_id:String(project),requirement_id:String(requirement)};
  if (item==null) return {path:"/requirements",query};
  if (!item || !count(item)) return;
  return {path:"/testcases",query:{...query,design_for:String(requirement),case_id:String(item)}};
}
