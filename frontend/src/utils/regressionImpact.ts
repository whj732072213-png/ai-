import type { Advice, AdviceRow, PreparationLink, ImpactCandidate, ImpactConfirmation, ImpactOptions, ImpactReport, ImpactScope } from "@/api/impact";

export interface ImpactFields {
  requirements: string;
  operations: string;
  files: string;
  before?: number | null;
  after?: number | null;
}

export const kindLabels = { api: "接口用例", functional: "功能用例", web: "Web 场景" } as const;
export const referenceLimit = 50;
const isId = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value) > 0;
const isTexts = (values: unknown) => Array.isArray(values) && values.every(s => typeof s === "string" && s.trim());
const lines = (text: string) => text.split(/\r\n?|\n/).map(s => s.trim()).filter(Boolean);
const unique = <T>(values: T[]) => Array.from(new Set(values));
const key = (row: ImpactCandidate) => row.kind + "-" + row.id;

// 只接收接口模板和仓库相对路径。不要将完整 URL、鉴权信息或原始请求送入分析。
const privateData = /(?:bearer\s|authorization|password|passwd|cookie|token|credential|secret|api[-_ ]?key|access[-_ ]?key|密钥|密码|口令|令牌|验证码|(?:票号|订单号|姓名|身份证|手机号|银行卡号)\s*[:=]|(?:ticket|order)[_.-]?(?:id|no|code)\s*[:=]|(?:https?|file|javascript|data|mailto):|www\.|@|1[3-9]\d{9}|\d{15,}|sk-[a-z0-9_-]{12,})/i;
const unsafeText = /[\p{C}\p{Zl}\p{Zp}\x60<>|$&!?=;\\]|::|\/\/|%\d[a-f0-9]/iu;
function unsafe(value: string) {
  const text = value.normalize("NFKC");
  return unsafeText.test(text) || privateData.test(text);
}

// 路径可含普通接口名 token 及 @types 目录。导出仍采用更保守的脱敏策略。
const sensitiveInput = /(?:[\p{C}]|[\w.+-]+@[\w.-]+\.\w+|1[3-9]\d{9}|\d{15,}|sk-[a-z0-9_-]{12,})/iu;
const credentialPath = /(?:^|\/)(?:token|secret|api[-_]?key)\/(?!\{)[^/]+/i;
const pathSegment = /^(?:[\p{L}\p{N}_.~+-]+|\{[\p{L}\p{N}_.-]+\})$/u;
const sourceSegment = /^[\p{L}\p{N}_. @()+~-]+$/u;

export function makeScope(projectId: number, fields: ImpactFields): ImpactScope {
  if (!isId(projectId)) throw new Error("请先选择一个具体项目");
  const ids = fields.requirements.split(/[\s,，、]+/).filter(Boolean).map(id => id.replace(/^#(?=[0-9])/,""));
  const operations = lines(fields.operations);
  const files = lines(fields.files);
  const before = fields.before ?? null;
  const after = fields.after ?? null;
  if (Math.max(ids.length, operations.length, files.length) > 200) throw new Error("每种输入最多 200 项，请分批分析");
  if (ids.some(id => !/^[1-9]\d*$/.test(id) || !isId(Number(id)))) throw new Error("需求编号只能填写正整数，用空格或逗号分隔");
  if (before !== null || after !== null) {
    if (!isId(before) || !isId(after) || before === after) throw new Error("请同时选择变更前后两份不同的接口文档");
  } else if (!ids.length && !operations.length && !files.length) {
    throw new Error("请填写至少一种变更来源，或选择两份接口文档");
  }
  const methods = operations.map(line => {
    const match = /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) +(\/[^\s#]*)$/i.exec(line);
    const parts = match?.[2].slice(1).split("/") || [];
    if (parts[parts.length - 1] === "") parts.pop();
    if (!match || sensitiveInput.test(line) || credentialPath.test(match[2]) || line.length > 520 || match[2].length > 512
        || parts.some(part => part === ".." || part === "." || !pathSegment.test(part))) {
      throw new Error("每行填写方法和路径，如 GET /refunds/{id}。不含主机、参数、凭据或单号，每行最多 520 字");
    }
    return match[1].toUpperCase() + " " + match[2];
  });
  if (files.some(file => file.length > 512 || sensitiveInput.test(file)
      || file.split("/").some(part => !sourceSegment.test(part) || ["", ".", ".."].includes(part.trim())))) {
    throw new Error("请填写仓库相对路径，如 src/orders.vue。每行最多 512 字，不含凭据或上级目录");
  }
  return { project_id: projectId, requirement_ids: unique(ids.map(Number)), operations: unique(methods),
    files: unique(files), before_id: before, after_id: after };
}

export function validOptions(data: ImpactOptions, projectId: number) {
  return isId(projectId) && data?.project_id === projectId && (data.scan_id === null || isId(data.scan_id))
    && typeof data.commit === "string" && Array.isArray(data.documents)
    && data.documents.every(d => isId(d?.id) && typeof d.name === "string")
    && unique(data.documents.map(d => d.id)).length === data.documents.length;
}

export function validReport(report: ImpactReport, projectId: number) {
  return isId(projectId) && report?.project_id === projectId && report.release_authorized === false
    && typeof report.fingerprint === "string" && /^[a-f0-9]{64}$/i.test(report.fingerprint)
    && isTexts(report.changes) && isTexts(report.gaps) && Array.isArray(report.candidates)
    && report.candidates.every(c => isId(c?.id) && isId(c.version) && typeof c.name === "string"
      && (c.requirement_id === null || isId(c.requirement_id)) && ["api", "functional", "web"].includes(c.kind)
      && isTexts(c.reasons) && c.reasons.length > 0 && isTexts(c.blockers)
      && (c.selectable === false || (c.selectable === true && c.kind === "api" && !c.blockers.length)))
    && unique(report.candidates.map(key)).length === report.candidates.length;
}

/** 只对照明确选择的独立接口集合，不能用选项数量相同代替逐项确认。 */
export function exactConfirmation(report: ImpactReport, ids: number[], result: ImpactConfirmation | null) {
  const eligible = new Set(report.candidates.filter(c => c.selectable && c.kind === "api" && !c.blockers.length).map(c => c.id));
  return result?.project_id === report.project_id && result.fingerprint === report.fingerprint
    && Array.isArray(result.case_ids) && ids.length > 0 && ids.length <= 200 && ids.length === result.case_ids.length
    && unique(ids).length === ids.length && ids.every(id => eligible.has(id) && result.case_ids.includes(id));
}

function safeSummary(text: string) {
  return unsafe(text) ? "内容已隐藏，请在平台核对" : text;
}

export function draftItems(report: ImpactReport, references: string[]) {
  const labels = new Map<string, string>();
  report.candidates.forEach(c => labels.set(key(c), kindLabels[c.kind] + "编号 " + c.id + " · 版本 " + c.version
    + (c.requirement_id ? " · 需求编号 " + c.requirement_id : "")));
  report.gaps.forEach((text, i) => labels.set("gap-" + i, "缺口 " + (i + 1) + " · " + safeSummary(text)));
  if (!references.length || references.length > referenceLimit || unique(references).length !== references.length
      || !references.every(id => labels.has(id))) throw new Error("请重新勾选 1 至 50 条不同的核验引用");
  return references.map(id => {
    const text = Array.from(labels.get(id)!);
    return { label: text.length > 160 ? text.slice(0, 159).join("") + "…" : text.join(""), expected: "" };
  });
}

// 两种导出共用同一份白名单。原始输入、自由文本标题及请求快照均不拷出。
export function exportImpact(format: "md" | "json", scope: ImpactScope, report: ImpactReport,
                             ids: number[], result: ImpactConfirmation | null) {
  if (!validReport(report, scope.project_id) || (ids.length && !exactConfirmation(report, ids, result))) {
    throw new Error("分析范围或已选用例有变化，请重新分析");
  }
  const data = {
    schema: 1, project_id: report.project_id, fingerprint: report.fingerprint,
    scope: { requirement_ids: scope.requirement_ids, before_id: scope.before_id, after_id: scope.after_id,
      operation_count: scope.operations.length, file_count: scope.files.length },
    executed: false, release_authorized: false, selected_case_ids: ids, selection_verified: ids.length > 0,
    changes: report.changes.map(safeSummary), gaps: report.gaps.map(safeSummary),
    candidates: report.candidates.map(c => ({
      kind: c.kind, id: c.id, version: c.version, requirement_id: c.requirement_id,
      selected: c.kind === "api" && ids.includes(c.id), reasons: c.reasons.map(safeSummary), blockers: c.blockers.map(safeSummary),
    })),
  };
  if (format === "json") return JSON.stringify(data, null, 2);
  const quote = (line: string) => "\x60" + line + "\x60";
  const section = (title: string, items: string[]) => ["", "## " + title, "",
    ...(items.length ? items.map(text => "- " + quote(text)) : ["无"])];
  const rows = [
    "# 变更影响分析 · 项目编号 " + data.project_id, "",
    "仅供复核，未执行，不授权发布。已选编号只代表本次勾选的接口用例，未选项不进入预演。", "",
    "- 需求编号 " + (data.scope.requirement_ids.join("、") || "未指定"),
    "- 接口 " + data.scope.operation_count + " 项，源码路径 " + data.scope.file_count + " 项",
    "- 对比文档编号 " + (scope.before_id ? "" + scope.before_id + " → " + scope.after_id : "未指定"),
    "- 已选接口用例编号 " + (ids.join("、") || "无"),
    "- 分析指纹 " + quote(data.fingerprint),
    ...section("变化", data.changes), ...section("待核对的缺口", data.gaps),
    "", "## 候选检查（" + data.candidates.length + "）", "",
  ];
  for (const c of data.candidates) {
    rows.push("- " + kindLabels[c.kind] + "编号 " + c.id + " · 版本 " + c.version
      + (c.requirement_id ? " · 需求编号 " + c.requirement_id : "") + (c.selected ? " · 已选" : " · 未选"),
      ...c.reasons.map(reason => "  - 命中依据 " + quote(reason)), ...c.blockers.map(reason => "  - 需复核 " + quote(reason)));
  }
  return rows.join("\n") + "\n";
}

export const basisLabels={requirement:"需求关联",operation:"指定接口",schema:"接口定义修改",added:"新增接口",removed:"删除接口",source:"源码快照",linked:"关联检查"};
export const priorityLabels={first:"曾失败，优先复核",changed:"变更相关，核对预期",linked:"关联回归",manual:"人工核对"};
export const focusLabels={
  repeat:"对同一对象重复操作，回查记录条数。换另一对象作对照。",
  boundary:"核对临界值、时间单位与跨日归属。",
  access:"对照允许与受限角色，检查例外和意外写入。",
  money:"拆开金额组成，回查独立账本及重复入账。",
  capacity:"核对占用、配额合计和释放后的归属，保留未动项作对照。",
  approval:"按待审批、已通过和已驳回检查操作入口，回查旧页再次提交。",
  state:"核对触发来源、前后状态和回查结果。"
};
const own=(obj:object,value:string)=>Object.prototype.hasOwnProperty.call(obj,value);
const count=(value:number)=>Number.isSafeInteger(value) && value>=0;
export function validAdvice(a:Advice,r:ImpactReport,link?:PreparationLink){
  if(a?.project_id!==r.project_id || a.fingerprint!==r.fingerprint || !/^[a-f0-9]{64}$/.test(a.snapshot) ||
    a.gap_count!==r.gaps.length || a.executed!==false || a.release_authorized!==false ||
    !Array.isArray(a.rows) || a.rows.length!==r.candidates.length)return false;
  const d=a.comparison;
  if(d ? (!link || d.preparation_id!==link.preparation_id || (d.source_id??d.preparation_id)!==link.target ||
    !isId(d.revision) || !["new","supplement","revision"].includes(d.mode) ||
    ![d.added,d.removed,d.kept].every(count) || !Array.isArray(d.focus) ||
    d.focus.some(k=>typeof k!=="string" || !own(focusLabels,k))) : (link || d!==null))return false;
  const byKey=new Map(r.candidates.map(c=>[key(c),c]));
  for (const row of a.rows){
    const id=row?.kind+"-"+row?.id;
    const c=byKey.get(id);
    if(!c || c.id!==row.id || c.kind!==row.kind || row.version!==c.version || row.selectable!==c.selectable ||
      typeof row.priority!=="string" || !own(priorityLabels,row.priority) || !Array.isArray(row.basis) ||
      !row.basis.length || row.basis.some(k=>typeof k!=="string" || !own(basisLabels,k)))return false;
    const h=row.history;
    if(h!==null && (row.kind!=="api" || !isId(h?.latest_run) || !["passed","failed","error"].includes(h.latest_status) ||
       (h.failed_run!==null && (!isId(h.failed_run) || h.failed_run>h.latest_run)) ||
       (h.error_run!==undefined && (!isId(h.error_run) || h.error_run>h.latest_run || h.error_run===h.failed_run ||
         (h.latest_status==="error")!==(h.error_run===h.latest_run))) ||
       (h.latest_status==="failed")!==(h.failed_run===h.latest_run)))return false;
    if((row.priority==="first")!==!!h?.failed_run)return false;
    byKey.delete(id);
  }
  return !byKey.size;
}
export function adviceAction(row:AdviceRow){
  if(row.basis.includes("removed"))return "先查替代路径，核对旧调用已停用。";
  if(row.priority==="first")return "复查原失败条件和本版结果，核对版本及环境。";
  if(row.basis.includes("schema"))return "先查变更字段相关输入、断言和兼容性。";
  if(row.priority==="changed")return "对照新旧条件和保留行为，核对预期。";
  return row.selectable?"核对适用条件后再决定是否预演。":"先查关联和复核原因，再决定如何验证。";
}

// Rebuild every field. Never serialize a server response, a title, path or free-form input.
export function exportAdvice(a:Advice,r:ImpactReport,link:PreparationLink|undefined,json:boolean){
  if(!validAdvice(a,r,link))throw Error("建议需重新核对");
  const d=a.comparison;
  const plan={schema:"review-advice-v1",project_id:a.project_id,executed:false,release_authorized:false,
    review_only:true,selected_case_ids:[] as number[],gap_count:a.gap_count,
    comparison:d?{preparation_id:d.preparation_id,revision:d.revision,source_id:d.source_id,mode:d.mode,
      added:d.added,removed:d.removed,kept:d.kept,focus:[...d.focus]}:null,
    suggestions:a.rows.map(({id,kind,version,priority,basis,history:h,selectable})=>({
      id,kind,version,priority,basis:[...basis],requires_manual_review:!selectable,
      history:h?{failed_run:h.failed_run,error_run:h.error_run,latest_run:h.latest_run,latest_status:h.latest_status}:null
    }))};
  if(json)return JSON.stringify(plan,null,2);
  return ["回归建议 · 项目编号 "+a.project_id+" · 仅复核，未选择、未执行，不能授权发布",
    "缺口 "+a.gap_count+" 项。请在平台核对原文与构建。历史记录按同项目用例编号匹配，不能证明本版缺陷或修复。",
    ...(d?["准备单编号 "+d.preparation_id+" · 第 "+d.revision+" 版"+(d.source_id?" · 原需求编号 "+d.source_id:""),
      "新增或目标 "+d.added+" 句，旧版未再出现 "+d.removed+" 句，保留 "+d.kept+" 句。",...d.focus.map(k=>focusLabels[k])]:[]),
    ...a.rows.flatMap(row=>[priorityLabels[row.priority]+" · "+kindLabels[row.kind]+"编号 "+row.id+" · 版本 "+row.version,
      row.basis.map(k=>basisLabels[k]).join("、")+"。"+adviceAction(row)+(row.selectable?"":"需人工核对。"),
      ...(row.history?[historyNote(row.history)]:[])])
  ].join("\n");
}
export function historyNote(h:NonNullable<AdviceRow["history"]>){
  return (h.failed_run && h.failed_run!==h.latest_run?"曾失败于执行 "+h.failed_run+"。":"")+
    (h.error_run && h.error_run!==h.latest_run?"执行 "+h.error_run+" 曾出现异常。":"")+
    "最近可核对的执行 "+h.latest_run+" · "+({passed:"通过",failed:"失败",error:"执行异常"})[h.latest_status];
}
