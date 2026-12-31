import type { Brief, Cleanup, Behavior, Origin, Design, ManualStatus, ManualRecord, Worksheet,
  CollectionPage, DesignProgress } from "@/api/worksheets";

export function validCollection(group: CollectionPage | undefined, cases: DesignProgress["cases"],
                                anchor: Origin, number: number, snapshot?: string): group is CollectionPage {
  if (!group || group.number !== number || !Number.isSafeInteger(group.total) || group.total < 1 ||
      group.total > cases.approved || group.excluded !== cases.total - group.total ||
      group.pages !== Math.ceil(group.total / 50) || number < 1 || number > group.pages ||
      group.start !== (number - 1) * 50 + 1 || group.end !== Math.min(number * 50, group.total) ||
      !Array.isArray(group.items) || group.items.length !== group.end - group.start + 1 ||
      !/^[0-9a-f]{64}$/.test(group.snapshot) || (snapshot && group.snapshot !== snapshot)) return false;
  const ids = new Set<number>();
  for (const [index,item] of group.items.entries()) {
    const ref = item?.origin;
    if (!item?.label || !item.expected || ref?.kind !== "case" || !Number.isSafeInteger(ref.id) || ref.id < 1 ||
        !Number.isSafeInteger(ref.revision) || ref.revision < 1 || ref.position !== 1 ||
        !/^[0-9a-f]{64}$/.test(ref.token || "") || ids.has(ref.id) ||
        (ref.id === anchor.id && ref.token !== anchor.token)) return false;
    if (group.pages > 1 && index && group.items[index-1].origin.id >= ref.id) return false;
    ids.add(ref.id);
  }
  return group.pages > 1 || group.items[0].origin.id === anchor.id;
}

export const labels = {passed:"人工通过",failed:"失败",missing:"未验证",review:"复测待复核",blocked:"受阻",done:"已清理",not_needed:"无需清理",pending:"清理待确认"} as const;
export function example(type?: "contract" | "ticket"): Design {
  const base = {build:"", environment:"", owner:""};
  if (type === "contract") return {...base,title:"按险种调整生效月份",
    preparation:"准备未出账合同，甲原为 3 月、乙为 5 月。保存原始明细，只把甲改为 4 月。",
    cleanup:"恢复甲的生效月份，回查两个险种的明细及计费预览。",
    items:[{label:"重新打开合同",expected:"甲的生效月份保存为 4 月"},
      {label:"核对同一合同的险种乙",expected:"乙的生效月份保持为 5 月"},
      {label:"结算预览",expected:"甲从 4 月、乙从 5 月开始计费"}]};
  if (type === "ticket") return {...base,title:"期票兑换后核销与退款保护",
    preparation:"在隔离环境准备两张未兑换测试票。保存初态，分别模拟正常与延迟回执。",
    cleanup:"撤销模拟事件，恢复隔离票据，独立核对残留的票与模拟账务记录。",
    items:[{label:"正常兑换后按同票回查",expected:"同一张票出现系统触发的核销记录，无需手动操作"},
      {label:"延迟回执期间发起普通退款",expected:"独立测试账本中未因核销状态滞后而错误放款"}]};
  return {...base,title:"",preparation:"",cleanup:"",items:[{label:"",expected:""}]};
}

export function reuse(row: Worksheet): Design {
  return {...example(), title:row.title, preparation:row.preparation, cleanup:row.cleanup,
    items:row.items.map(({label,expected})=>({label,expected}))};
}
const validText = (s:unknown) => typeof s === "string" && s.trim().length > 0;
const positive = (n:number) => Number.isSafeInteger(n) && n>0;
export function validBrief(r: Brief, project: number) {
  const s = r?.summary;
  return !!s && r.project_id === project && positive(r.id) && positive(r.revision) &&
    [r.title,r.environment,r.owner,r.build,r.created_at].every(validText) &&
    ["done","failed","not_needed","pending"].includes(r.cleanup_status) &&
    [s.passed,s.failed,s.review,s.missing].every(n=>Number.isSafeInteger(n) && n>=0) &&
    positive(s.total) && s.total <= 50 && s.total===s.passed+s.failed+s.review+s.missing;
}
// Treat a mismatched scope or truncated event list as a failed read, never as a new result.
export function validateSheet(r: Worksheet, project:number, id?:number): string {
  if (!validBrief(r,project) || (id!==undefined && id!==r.id) || r.release_authorized!==false ||
    !Array.isArray(r.events) || r.revision!==r.events.length+1 || !Array.isArray(r.items) ||
    r.items.length!==r.summary.total || ![r.preparation,r.cleanup].every(validText))
    return "核验单范围或记录不完整，请重新读取";
  const states = new Map<number,ManualStatus>();
  const failed = new Set<number>();
  let clean: Cleanup = "pending";
  for (const e of r.events) {
    if (!e || ![e.actual,e.reviewer,e.evidence,e.created_at].every(validText)) return "实测记录缺少依据";
    const n=e.item_id;
    if (n===null) {
      if (e.status!=="failed" && e.status!=="done" && e.status!=="not_needed") return "清理记录异常";
      clean=e.status;
      continue;
    }
    if (!positive(n) || n>r.items.length || !["passed","blocked","failed"].includes(e.status)) return "实测对象或状态异常";
    if (clean!=="failed") clean="pending";
    if (e.status==="failed") failed.add(n);
    states.set(n,failed.has(n)?(e.status==="passed"?"review":"failed"):(e.status==="passed"?"passed":"missing"));
  }
  const counts = {passed:0, failed:0, review:0, missing:0};
  for (const [i,item] of r.items.entries()) {
    if (item?.id!==i+1 || ![item.label,item.expected].every(validText) || item.status!==(states.get(item.id) || "missing"))
      return "实测与行为明细不一致，请刷新核对";
    counts[item.status]++;
  }
  if (clean!==r.cleanup_status || Object.entries(counts).some(([key,value])=>value!==r.summary[key]))
    return "实测与汇总不一致，请刷新核对";
  return "";
}

type WorksheetEvent = Worksheet["events"][number];
type EvidenceMark = {label:"最近受阻"|"首次失败"|"再次失败"|"复测通过"; event:WorksheetEvent};

// Only present context on already validated records. Append order distinguishes
// same-second retries, even when their evidence labels are identical.
export function evidenceByItem(events: WorksheetEvent[]) {
  const result=new Map<number,EvidenceMark[]>();
  for (const event of events) {
    const id=event.item_id;
    if (id===null) continue;
    const first=result.get(id)?.[0];
    if (first?.label==="首次失败") {
      const label=event.status==="blocked"?"最近受阻":event.status==="passed"?"复测通过":"再次失败";
      result.set(id,[first,{label,event}]);
    } else if (event.status==="failed" || event.status==="blocked") {
      result.set(id,[{label:event.status==="blocked"?"最近受阻":"首次失败",event}]);
    } else {
      result.delete(id);
    }
  }
  return result;
}

/** Split only unverified items. A blocked retry on a failed item still belongs to failures. */
export function unverifiedBreakdown(row: Worksheet, marks = evidenceByItem(row.events)) {
  const missing = row.items.filter(item => item.status === "missing");
  const count = missing.filter(item => marks.get(item.id)?.[0]?.event.status === "blocked").length;
  return { blocked: count, untested: missing.length - count };
}

export function recordIssues(record: ManualRecord, confirmed: boolean) {
  const issues: string[] = [];
  if (!record.status) issues.push("选择结果");
  if (!record.actual.trim()) issues.push("填写实际情况");
  if (!record.evidence.trim()) issues.push("填写证据代号");
  else if (!/^[\u4e00-\u9fffA-Za-z0-9_-]{1,80}$/.test(record.evidence.trim()))
    issues.push("修正证据代号（限 80 个字符，可用中文、英文字母、数字、短横线和下划线）");
  if (!record.reviewer.trim()) issues.push("填写记录人");
  if (!confirmed) issues.push("核对构建和环境");
  return issues;
}

export function manualNote(r: Worksheet) {
  const marks=evidenceByItem(r.events);
  const s=r.summary;
  const missing=unverifiedBreakdown(r, marks);
  return ["人工核验单编号 "+r.id+" · "+r.title, "项目编号 "+r.project_id+" · "+r.build+" · "+r.environment+" · "+r.owner,
    "人工通过 "+s.passed+"/"+s.total+"，失败 "+s.failed+"，未验证 "+s.missing+
      "（未做 "+missing.untested+"，受阻 "+missing.blocked+"），待复核 "+s.review,
    "仅记录人工核验，不替代自动化结果或发布审批。",
    "准备　"+r.preparation, "清理　"+r.cleanup+"（"+labels[r.cleanup_status]+"）",
    ...r.items.map(i=>[
      i.id+". "+i.label+(i.origin?"（"+sourceText(i.origin)+"）":"")+" · "+labels[i.status]+"　预期 "+i.expected,
      ...(marks.get(i.id) || []).map(({label,event})=>label+" · "+event.evidence)
    ].join("　")),
    "历次记录（UTC）", ...r.events.map(e=>[e.created_at, e.item_id===null?"清理":"行为 "+e.item_id,labels[e.status],e.actual,e.evidence,e.reviewer].join(" · "))
  ].join("\n");
}

// Early draft stays local. Do not export build metadata, actuals, reviewer or evidence.
export function preparationNote(d: Design): string {
  const rows=d.items.filter(i=>i.label.trim() || i.expected.trim());
  if (!rows.length) throw new Error("请先写下要检查的行为或预期");
  const lines=["测试准备单 · 草稿 · 未执行", d.title.trim() || "变更名称待补充",
    "", "待核对的行为与预期", ...rows.flatMap((i,n)=>[
      (n+1)+". "+(i.label.trim() || "行为待补充")+(i.origin?"（"+sourceText(i.origin)+"）":""),"   "+(i.expected.trim() || "预期待确认")
    ]), "", "数据准备　"+(d.preparation.trim() || "待补充"), "清理与回查　"+(d.cleanup.trim() || "待确认")];
  const text=lines.join("\n");
  ensureSafeText(text);
  return text;
}

const privateMessage="请移除个人信息、业务单号、凭据和链接后再导出";
const safeColumns=new Set(["订单号","票号","状态","类型","备注","说明","日期","时间","序号","名称","数量","金额","票种","航次","票种名称","订单状态","处理状态"]);
const idColumn=/^(?:票号|订单号)$/;
const syntheticId=/^(?:[-—*]+|已脱敏|示例|(?:LAB|TEST|DEMO|MOCK|SAMPLE)[-_]\d{1,6})$/i;

// 表头在标题、分析列表和原文中可重复。只在检查副本中略去已识别的字段名。
// 值列仅允许空白、遮盖符或明确的演练编号。其余列仍做完整的凭据、地址等检查。
function checkTableHeaders(text:string) {
  if(!/(?:票号|订单号)[ \t]*\||\|[ \t]*(?:票号|订单号)/.test(text))return text;
  let columns:number[]=[];
  return text.split(/\r?\n/).map(line=>{
    if(!line.includes("|")){
      columns=[];
      return line;
    }
    const row=line.trim().replace(/^(?:•\s*|目标待确认\s*·\s*)/,"").replace(/^\||\|$/g,"");
    const cells=row.split("|").map(c=>c.trim());
    if(cells.some(c=>idColumn.test(c))){
      if(cells.length<2 || !cells.every(c=>safeColumns.has(c)))throw new Error(privateMessage);
      columns=cells.flatMap((c,i)=>idColumn.test(c)?[i]:[]);
      return line.replace(/票号|订单号/g,"字段");
    }
    if(columns.length && !cells.every(c=>/^:?-{3,}:?$/.test(c))){
      for(const index of columns){
        const value=cells[index];
        if(value===undefined || (value && !syntheticId.test(value)))throw new Error(privateMessage);
      }
    }
    return line;
  }).join("\n");
}

export function ensureSafeText(text:string){
  if (/(?:https?|file|mailto|javascript|data):|www\.|[\w.+-]+@[\w.-]+\.\w+|1[3-9]\d{9}|\d{15,}|sk-[a-z0-9_-]{12,}|bearer\s+\S|(?:authorization|password|passwd|token|cookie|secret|credential|api[-_ ]?key|access[-_ ]?key|密钥|密码|口令|令牌|验证码|(?:ticket|order)[_.-]?(?:id|no|number|code)|身份证号?|姓名|手机号|订单号|票号|证件号|银行卡号|电话号码)\s*['"]?\s*(?:[:=]|[ \t]+\S)|-----BEGIN [A-Z ]*PRIVATE KEY|[\p{Cf}\p{Cs}]/iu.test(checkTableHeaders(text.normalize("NFKC"))))
    throw new Error(privateMessage);
}

export function saveText(content:string,name:string){
  const a=document.createElement("a");
  const url=URL.createObjectURL(new Blob([content],{type:"text/plain;charset=utf-8"}));
  a.href=url;
  a.download=name;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export const designKinds={preparation:"准备单",worksheet:"核验单",case:"功能用例"};
export function sourceText(o:Origin){
  return designKinds[o.kind]+"编号 "+o.id+" · 第 "+o.revision+" 版"+(o.kind==="case"?"":" · 第 "+o.position+" 项")+(o.edited?" · 已改写":"");
}
export const referenceKey=(o:Origin)=>[o.kind,o.id,o.position].join("-");
const labelKey=(label:string)=>label.normalize("NFKC").trim().replace(/\s+/g," ").toLowerCase();
export function mergeDesigns(current:Behavior[],additions:Behavior[]){
  const kept=current.filter(i=>i.label.trim() || i.expected.trim() || i.origin);
  for(const item of additions){
    if(kept.some(i=>item.origin && i.origin && referenceKey(item.origin)===referenceKey(i.origin)))return {error:"已引用该项"};
    if(kept.some(i=>labelKey(i.label)===labelKey(item.label)))return {error:"行为同名，请先核对并区分条件"};
    if(kept.length>=50)return {error:"最多可填写 50 项行为"};
    kept.push(item);
  }
  return {items:kept};
}
