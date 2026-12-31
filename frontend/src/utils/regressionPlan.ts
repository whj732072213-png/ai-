import type { AdviceRow, Focus } from "@/api/impact";

const reasonLabels={
  past_problem:"曾失败或发生执行异常，保留独立核对",
  high_risk:"高优先级检查，单独核对",
  local_preview:"需在本机核对环境或请求，不进入 CI 清单",
  protected:"保留手工、锁定或有质量提示的检查",
  distinct:"独立检查，保留输入和断言",
  direct:"直接受变更影响",
  equivalent:"相同上游、版本、请求、输入和断言",
  needs_review:"保留人工核对",
  focus:"与本次关注点相同",
  decision_edit:"评审已选择改写，先复核新预期",
  decision_keep:"评审已选择沿用，仍需复核",
  decision_retire:"本版已选择停用，请核对替代覆盖",
  pending_rule:"先澄清风险假设，不能直接当作确认预期"
} as const;
export type PlanReason=keyof typeof reasonLabels;
export type Selection="include"|"defer"|"priority"|"review";
const focusWords:Record<Focus,string>={
  boundary:"临界条件",access:"权限",repeat:"重复处理",state:"状态",money:"金额",capacity:"库存与配额",approval:"审批入口"
};
export const actionNames={include:"建议选入",defer:"可后查",priority:"人工先看",review:"待核对"};
const own=(o:object,k:string)=>Object.prototype.hasOwnProperty.call(o,k);

export function explain(row:AdviceRow){
  if(row.selection==="defer")return reasonLabels.equivalent+"。已保留接口用例 "+row.same_as+"，仍可手工选入本项。";
  const topics=row.hits.map(code=>focusWords[code]).join("、");
  return reasonLabels[row.reason]+(topics?" · "+topics:"");
}

function canRepresent(row:AdviceRow){
  return row.ci && !row.history?.failed_run && !row.history?.error_run && row.history?.latest_status!=="error";
}

export function validPlan(rows:AdviceRow[]){
  const candidates=new Map(rows.filter(r=>r.kind==="api").map(r=>[r.id,r]));
  const seen=new Set<string>();
  return rows.every(row=>{
    const key=row.kind+"-"+row.id;
    if(seen.has(key))return false;
    seen.add(key);
    if(typeof row.ci!=="boolean" || !own(reasonLabels,row.reason) || !own(actionNames,row.selection)
      || !Array.isArray(row.hits) || row.hits.some(k=>typeof k!=="string" || !own(focusWords,k)))return false;
    if(row.ci && (row.kind!=="api" || !row.selectable))return false;
    if(row.selection==="defer"){
      const parent=row.same_as && candidates.get(row.same_as);
      return !!(canRepresent(row) && row.reason==="equivalent" && parent && canRepresent(parent) &&
        (parent.reason==="direct" || parent.reason==="distinct") &&
        parent.selection==="include" && parent.version===row.version && parent.id!==row.id);
    }
    if(row.same_as!==null || row.reason==="equivalent")return false;
    if(row.selection==="include")return row.kind==="api" && row.selectable &&
      ["direct","distinct","high_risk","protected","past_problem","local_preview"].includes(row.reason);
    if(row.selectable)return false;
    if(row.selection==="priority")return row.kind==="functional" &&
      (row.reason==="high_risk" || row.reason==="decision_edit" || (row.reason==="focus" && !!row.hits.length));
    return row.reason==="needs_review" || (row.kind==="functional" &&
      ["pending_rule","decision_keep","decision_retire"].includes(row.reason));
  });
}

export function partition(rows:AdviceRow[]){
  return {
    included:rows.filter(r=>r.selection==="include").map(r=>r.id),
    attention:rows.filter(r=>r.selection==="priority").map(r=>r.kind+"-"+r.id),
    later:rows.filter(r=>r.selection==="defer").map(r=>r.id),
    pending:rows.filter(r=>r.reason==="pending_rule").length
  };
}

export function mergeSelection<T>(current:T[],additional:T[],limit:number):T[]|null{
  const union=Array.from(new Set([...current,...additional]));
  return union.length<=limit?union:null;
}
