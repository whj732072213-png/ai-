import type { ActionPreview, Draft, GapGuide, PendingSource, PreviewAction } from "@/api/preparation";

export type CopyItem = (note:string,active:()=>boolean)=>Promise<boolean>;
export type PreviewEntry=PreviewAction & {group:"planned"|"gap"|"explore";guide?:GapGuide};
export const previewGroups={all:"全部",planned:"明确检查",question:"含待确认",gap:"未拆解"};
const count=(n:number)=>Number.isSafeInteger(n) && n>=0;
const text=(value:unknown)=>typeof value==="string" && !!value.trim();

export function validPreview(view?:ActionPreview):view is ActionPreview {
  if (!view) return false;
  const {eligible,pending,planned,exploratory,unmapped,rows,gaps,truncated}=view;
  if (![eligible,pending,planned,exploratory,unmapped].every(count) || typeof truncated!=="boolean" ||
    !Array.isArray(rows) || !Array.isArray(gaps) || gaps.length!==unmapped ||
    gaps.some(item=>!item || !count(item.line) || !item.line || !text(item.quote))) return false;
  if (rows.some(r=>!r || !count(r.line) || !r.line || ![r.title,r.basis,r.setup].every(text) ||
    !r.data || Array.isArray(r.data) || typeof r.data!=="object" || !Array.isArray(r.steps) ||
    r.steps.length<2 || !r.steps.every(text) || typeof r.outcome!=="string" || typeof r.question!=="string" ||
    r.exploratory!==!text(r.outcome) || (r.exploratory && !text(r.question)))) return false;
  const shown=rows.filter(r=>!r.exploratory).length;
  return shown<=planned && rows.length-shown<=exploratory && truncated===(rows.length<planned+exploratory);
}

export function validGuide(guide?:GapGuide):guide is GapGuide {
  return !!guide && Object.keys(guide).length===3 && text(guide.sample) && text(guide.question) &&
    Array.isArray(guide.steps) && guide.steps.length===2 && guide.steps.every(text);
}

export function previewEntries(view?:ActionPreview):PreviewEntry[] {
  if (!validPreview(view)) return [];
  const entries:PreviewEntry[]=view.rows.map(r=>({...r,group:r.exploratory?"explore":"planned"}));
  for(const gap of view.gaps) entries.push({group:"gap",line:gap.line,basis:gap.quote,title:"待补充具体检查",
    setup:"",data:{},steps:[],outcome:"",question:"",exploratory:false,
    ...(validGuide(gap.guide)?{guide:gap.guide}:{})});
  return entries.sort((a,b)=>a.line-b.line);
}

export function uniqueOffset(raw:string,basis:string) {
  if (!basis) return -1;
  const at=raw.indexOf(basis);
  return at>=0 && raw.lastIndexOf(basis)===at ? at : -1;
}

type SourceFragment=Pick<PreviewAction,"basis"|"line">;
export function sourceOffset(raw:string,{basis,line}:SourceFragment) {
  const at=uniqueOffset(raw,basis);
  return at>=0 && raw.slice(0,at).split("\n").length===line ? at : -1;
}

function holdHint(ref:PendingSource,quote:string) {
  if (ref.section==="unclear") {
    if (ref.reason==="conflict") return "规则有冲突，请先核实适用条件和最终口径。";
    if (ref.reason==="clarify") return "请核对待确认内容，并在原文中补齐已确定的要求。";
  } else if (ref.section==="rules") {
    switch(ref.reason) {
      case "scope": return "原句位置或适用范围不明确，请核对重复内容、条件和例外。";
      case "wording": return "涉及字段或文案，请说明显示位置和应显示的内容。";
      case "target": return "系统尚未识别出独立的检查目标，请核对条件、动作和可观察的结果。";
      case "length": return Array.from(quote).length>1000 ? "原句超过 1000 字，请保留条件并分句整理。" : "原句过短，请补全对象和预期结果。";
    }
  }
}

type Hold={hint:string;line:number;clarify:boolean;conflict:boolean};
// 旧版或不完整的明细只保留总数。不能用未抽到的检查反推哪些原句被暂缓。
export function pendingReview(draft:Draft) {
  const view=draft.action_preview;
  if (draft.id || !validPreview(view) || (view.eligible && !view.pending)) return;
  const title=view.eligible ? view.pending+" 处原文未进入起草" : "当前原文暂不能起草测试点";
  const fallback={title,notes:new Map<string,Hold>(),canFilter:false};
  const refs=view.pending_sources, analysis=draft.analysis;
  if (!Array.isArray(refs) || !view.pending || refs.length!==view.pending ||
      view.eligible+view.pending!==analysis.rules.length+analysis.unclear.length) return fallback;
  const notes=new Map<string,Hold>();
  for (const ref of refs) {
    if (!ref || !count(ref.index) || (ref.section!=="rules" && ref.section!=="unclear")) return fallback;
    const quote=analysis[ref.section][ref.index], key=ref.section+":"+ref.index;
    if (!text(quote) || notes.has(key)) return fallback;
    const hint=holdHint(ref,quote);
    if (!hint) return fallback;
    const at=uniqueOffset(draft.text,quote);
    notes.set(key,{hint,line:at<0 ? 0 : draft.text.slice(0,at).split("\n").length,
      clarify:ref.reason==="clarify",conflict:ref.reason==="conflict"});
  }
  if (analysis.unclear.some((_,i)=>!notes.has("unclear:"+i))) return fallback;
  const canFilter=!!(view.eligible || analysis.context.length || analysis.excluded?.length);
  return {title,notes,canFilter};
}

// 只展示原文旁边的片段。逐码点截取，前后文不参与搜索、引用或复制。
export function previewContext(raw:string,source:SourceFragment) {
  const at=sourceOffset(raw,source);
  if (at<0) return;
  const left=Array.from(raw.slice(0,at)), right=Array.from(raw.slice(at+source.basis.length));
  const limit=120, before=left.slice(-limit).join(""), after=right.slice(0,limit).join("");
  if (!/[^\p{P}\s]/u.test(before+after)) return;
  return {before:(left.length>limit?"…":"")+before, after:after+(right.length>limit?"…":"")};
}

export const maxScenarios=50;
type GapTarget={index:number}|{label:string}|{reason:string};

// 未拆解项只协助人工填写。即使同名也不标记为已覆盖，更不生成期望结果。
export function gapTarget(draft:Draft,row:PreviewEntry):GapTarget|undefined {
  if (row.group!=="gap" || draft.id || draft.read_only || sourceOffset(draft.text,row)<0) return;
  const {basis,line}=row;
  if (draft.action_preview?.gaps.filter(g=>g.quote===basis && g.line===line).length!==1) return;
  const items=draft.sheet.scenarios;
  const matching=items.flatMap(({label},i)=>[basis,"核对 · "+basis].includes(label.trim()) ? [i] : []);
  if (matching.length>1) return {reason:"存在多个同名场景，请到「场景」中逐项核对。"};
  if (matching.length) return {index:matching[0]};
  if (items.length>=maxScenarios) return {reason:"已达到 "+maxScenarios+" 个场景，请先整理已有场景。"};
  if (basis.length>160) return {reason:"原句过长，请复制本项后手动拆分场景。"};
  return {label:basis};
}

const normalize=(value:string)=>value.normalize("NFKC").toLowerCase().replace(/\s+/gu,"");

type Section=keyof Draft["analysis"];
// 分类顺序与原文行号是两个概念。检索时保留分组和原始下标，重复句不显示行号。
export function sourceRows(draft:Draft,labels:Record<Section,string>,notes?:Map<string,Hold>){
  return (Object.keys(labels) as Section[]).flatMap(key=>(draft.analysis[key] || []).map((quote,index)=>{
    const note=notes?.get(key+":"+index);
    const at=note ? -1 : uniqueOffset(draft.text,quote);
    const line=note?.line ?? (at<0 ? 0 : draft.text.slice(0,at).split("\n").length);
    const search=[quote,labels[key],line ? "第"+line+"行" : ""].map(normalize);
    return {key,index,quote,note,line,search};
  }));
}

type SourceRow = ReturnType<typeof sourceRows>[number] & {question?:number};

// 并列引用的冲突只有一题。保持整组一致，任一原句或原题不再唯一时取消全组跳转。
function conflictLinks(rows:SourceRow[], current:string[], initial:string[]) {
  const links = new Map<string,number>();
  const eligible = new Set(rows.filter(row=>row.note?.conflict && row.line).map(row=>row.quote));
  if (eligible.size<2) return links;
  for (const question of initial) {
    const group = /^冲突待确认 · (「[^「」]+」(?:、「[^「」]+」)+)的限额有冲突。/.exec(question);
    if (!group) continue;
    const quotes = group[1].slice(1,-1).split("」、「");
    if (new Set(quotes).size!==quotes.length || quotes.some(q=>!eligible.has(q))) continue;
    const index = current.indexOf(question);
    if (index<0 || current.some((q,i)=>i!==index && quotes.some(text=>q.includes("「"+text+"」")))) continue;
    for (const quote of quotes) links.set(quote,index+1);
  }
  return links;
}

// 按编辑中的问题重新关联。引用不完整、原句重复或多个问题引用同一句时不猜目标。
export function linkSourceQuestions(rows:SourceRow[],draft:Draft,initial:string[]=[]):SourceRow[] {
  const questions=draft.sheet?.questions;
  if (draft.id || draft.read_only || !questions?.length) return rows;
  const groups=conflictLinks(rows,questions.map(q=>q.question),initial);
  return rows.map(row=>{
    const group=row.note?.conflict && row.line && groups.get(row.quote);
    if (group) return {...row,question:group};
    if (!row.note?.clarify || !row.line || row.quote.includes("」")) return row;
    const prefix="「"+row.quote+"」";
    const index=questions.findIndex(q=>q.question.startsWith(prefix));
    if (index<0 || questions.some((q,i)=>i!==index && q.question.startsWith(prefix))) return row;
    const hint=questions[index].question.slice(prefix.length).trim();
    if (!hint) return row;
    return {...row,question:index+1,note:{...row.note,hint}};
  });
}

export function matchSources(rows:SourceRow[],term:string,onlyHeld:boolean){
  const query=normalize(term);
  return rows.filter(row=>(!onlyHeld || row.note) && (
    !query || row.search.some(field=>field.includes(query)) ||
    (row.note && normalize("待核对"+row.note.hint).includes(query))
  ));
}

// 以展示中的明细为准。一项可同时有明确判定和未决问题。
export function previewMatches(entries:PreviewEntry[],term:string) {
  const query=normalize(term);
  const all=query ? entries.filter(r=>[
    "第"+r.line+"行",r.title,r.basis,r.setup,...r.steps,r.outcome,r.question,displayInput(r.data),
    ...(r.group==="gap" && r.guide ? [r.guide.sample,...r.guide.steps,r.guide.question] : []),
  ].some(value=>normalize(value).includes(query))) : entries;
  return {all,planned:all.filter(r=>r.group==="planned"),question:all.filter(r=>r.question.trim() || (r.group==="gap" && r.guide)),
    gap:all.filter(r=>r.group==="gap")};
}

export function previewSummary(view?:ActionPreview) {
  if (!validPreview(view) || !(view.planned || view.exploratory || view.unmapped)) return "";
  return [
    "明确检查 "+view.planned+" 项",
    view.exploratory && "待确认探索 "+view.exploratory+" 项",
    view.unmapped && "未拆解 "+view.unmapped+" 处",
  ].filter(Boolean).join(" · ");
}

// 保留首尾空格、换行与实际类型，避免把空值、空字符串与未传混在一起。
export function displayInput(value:unknown) {
  return JSON.stringify(value);
}

// 仅借原句组织待问的内容。补问不会创建用例、改变已回答条目或把缺口记为覆盖。
function askAbout(quote:string) {
  // 原文有显式例外时，先确认它排除了哪些义务。不要用正文里的金额覆盖适用范围。
  const except=quote.match(/(?:^|[。，,；;！!？?\n])\s*(?:但是|但)?\s*([^。，,；;！!？?\n]{1,40}?)除外[。；;\s]*$/u);
  if (except?.[1].trim()) {
    const subject=except[1].trim();
    const resource=quote.match(/床位|铺位|座位/)?.[0];
    const money=quote.match(/票款|退款/)?.[0];
    const scope=resource && money
      ? "这条例外影响"+resource+"、"+money+"，还是两者都受影响？"
      : "哪些要求仍适用，哪些需要按例外处理？";
    return "如何识别「"+subject+"」？"+scope+"请给出例外内外各一笔的预期结果。";
  }
  if (/退款|票款|金额|收费|扣费|扣款|价格/.test(quote))
    return "请给一笔可复算的明细。按什么金额、费率和精度计算，最后核对哪笔记录？";
  if (/审批|复核|校验|审核/.test(quote))
    return "由谁按哪些条件判定通过？未通过时应拦住哪一步，保留哪些记录？";
  if (/名额|库存|占用|释放|床位/.test(quote))
    return "按什么单位计数？请给出变更前后的数量、触发时点和不应受影响的对象。";
  if (/权限|角色|允许|禁止/.test(quote))
    return "哪些人可以操作哪些数据？请给出一组允许和一组拒绝的情况，并说明拒绝后哪些数据应保持不变。";
  if (/超时|重试|重复|回调/.test(quote))
    return "从何时开始计时，用哪个编号核对重复请求，最后以哪笔记录为准？";
  return "请给出一组输入和对应结果。只改变一个条件后，哪个结果应当不同，在哪里核对？";
}

export function gapQuestion(d:Draft,quote:string,line:number) {
  if (d.id || d.read_only || !validPreview(d.action_preview) ||
      !d.action_preview.gaps.some(g=>g.line===line && g.quote===quote)) return;
  const at=d.text.indexOf(quote);
  if (at<0 || at!==d.text.lastIndexOf(quote) || d.text.slice(0,at).split("\n").length!==line) return;
  const prefix="原文第 "+line+" 行「"+quote+"」";
  const text=prefix+"。"+askAbout(quote);
  const questions=d.sheet.questions;
  const index=questions.findIndex(q=>q.question.trim().startsWith(prefix));
  if (text.length>1000 || (index<0 && questions.length>=30)) return;
  return {text,index};
}
