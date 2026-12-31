import type { CoverageItem } from "@/api/reports";
import type { QualityReport } from "@/api/quality";
import type { Finding } from "./qualityReview";
import { coverageAction } from "./coverageWork";
import { qualityIssueTitle, qualityIssueType, qualityMessage } from "./qualityNavigation";
import { formatDateTime } from "./datetime";

export type Checklist = { text:string; count:number; filename:string };
const owner=(id:number|null)=>id===0 ? "全部项目" : id===null || id===-1 ? "未归属" : "项目 "+id;
const title=(s:string)=>s ? "「"+s.replace(/[\s\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]+/g," ").trim()+"」" : "";
const join=(parts:string[])=>parts.filter(Boolean).join(" · ");

export function coverageChecklist(input:{
  rows:CoverageItem[]; project:number; total:number; time:Date;
  status:string; byModule:boolean; keyword:boolean; label:(row:CoverageItem)=>string;
},named:boolean):Checklist {
  const {rows,project,total,time,status,byModule,keyword,label}=input;
  const lines:string[]=[];
  for (const row of rows) {
    const {counts,requirement:r,evidence}=row;
    const review=join([counts.unreviewed_points ? "未审测试点 "+counts.unreviewed_points : "",
                       counts.unreviewed_cases ? "未审用例 "+counts.unreviewed_cases : ""]);
    const passed=row.coverage_state==="passed";
    if (passed && !review) continue;
    const references=[...(evidence?.failure_sources ?? []),...(evidence?.retry_sources ?? [])]
      .map(s=>s.kind==="api" ? "接口执行 "+s.run_id+(s.result_id ? " / 结果 "+s.result_id : "")
        : "Web 执行 "+s.run_id+" / 场景 "+s.asset_id);
    lines.push(join([project===0?owner(r.project_id):"", "需求 "+r.id, named?title(r.title):"",
      label(row),passed?"复核未审设计":references.length?"":coverageAction(row), review, ...references]));
  }
  const header=[
    "需求覆盖待办 · "+owner(project)+" · 读取于 "+formatDateTime(time),
    join([byModule?"已选模块":"全部模块",status,keyword?"已按关键词筛选":""]),
    "范围内 "+total+" 条需求 · 跨页匹配 "+rows.length+" 条 · 列入 "+lines.length+" 条",
    "列出未通过的需求和仍有未审设计的通过项。覆盖统计未绑定构建，不能据此放行。",
  ];
  return {count:lines.length,text:[...header,"",...lines].join("\n"),filename:"需求覆盖待办-"+project+".txt"};
}

export function qualityChecklist(input:{
  report:QualityReport; rows:Finding[]; filters:string[]; broken:boolean;
}, named:boolean):Checklist {
  const {report,rows,filters,broken}=input;
  const summary=report.sections.issue_summary;
  const coverage=summary ? "共 "+summary.total+" 条"+(summary.truncated?"（明细截断）":"") : "历史明细完整性未知";
  const labels:Record<string,string>={requirement:"仅需求",test_point:"仅测试点",test_case:"仅功能用例",all:"全部资产"};
  const header=[
    join(["质量问题待办",owner(report.project_id ?? 0),"报告 "+report.id,labels[report.scope],formatDateTime(report.created_at)]),
    "明细筛选 · "+(join(filters) || "不限"),
    coverage+" · 保存 "+report.issues.length+" 条 · 跨页列入 "+rows.length+" 条",
    "标记仅代表本机处理进度。需按原范围复查，结果以新报告和人工核实为准。",
  ];
  const lines=rows.map(({issue,number,mark})=>{
    const state=broken?"标记未核实":!mark?"待处理":mark.state==="held"?"已暂缓":"已处理待复查";
    const level=issue.level==="error"?"阻断":issue.level==="warning"?"警告":"提示";
    const source=report.project_id ? "" : issue.object_project_id===undefined ? "归属未知" : owner(issue.object_project_id);
    return join(["问题 "+number,source,level,qualityIssueType(issue.object_type)+" "+issue.object_id,
      named?title(qualityIssueTitle(issue)):"",named?title(qualityMessage(issue.message)):"",
      /^[A-Z][A-Z0-9_]{0,80}$/.test(issue.code)?issue.code:"",state]);
  });
  return {count:lines.length,text:[...header,"",...lines].join("\n"),filename:"质量问题待办-"+report.id+".txt"};
}
