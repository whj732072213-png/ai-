import type { Decision, Draft, ImpactReport, ImpactRow, Selection } from "@/api/preparation";

export function matchesDraft(report:ImpactReport, draft:Draft, focus:number) {
  return report.id===draft.id && report.project_id===draft.project_id && report.focus===focus &&
    report.edit_token===draft.edit_token && report.revision===draft.revision &&
    !!report.token && Array.isArray(report.rows) &&
    new Set(report.rows.map(row=>row.key)).size===report.rows.length;
}

export function selectImpact(row:ImpactRow, action:Decision):Selection {
  const choice:Selection={key:row.key, action};
  if(action==="edit" || action==="add"){
    choice.label=row.proposed_label || row.label;
    choice.expected=row.proposed || row.expected;
  }
  return choice;
}

export function validation(choices:Selection[]):string {
  if(choices.length>50)return "一次最多处理 50 项，请分批确认。";
  if(choices.some(c=>c.action==="retire" && !c.reason?.trim()))return "请填写本版停用原因。";
  if(choices.some(c=>(c.action==="edit" || c.action==="add") && (!c.expected?.trim() || !c.label?.trim())))
    return "请补全选中的场景标题和预期。";
  return "";
}

export function availableKeeps(rows:ImpactRow[], picks:Record<string,Selection>) {
  return rows.filter(row=>row.action==="keep" && !row.adopted && !picks[row.key])
    .map(row=>selectImpact(row,"keep"));
}
