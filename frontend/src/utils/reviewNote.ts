import type { Draft, GapGuide, Mode, PreviewAction } from "@/api/preparation";
import { displayInput, gapQuestion, pendingReview, sourceOffset, validGuide, validPreview, type PreviewEntry } from "./preparationActions";

// 表单提交前会去除首尾空白。按 Unicode 码点与服务端的 6000 字限制对齐。
export const materialLength=(text:string)=>Array.from(text.trim()).length;

// 与编辑器的阅读顺序及可访问名称保持一致。只要求写明问题，允许会后再补答复。
export function missingDraftFields({title,sheet}:Draft) {
  const names:string[]=[];
  const check=(label:string,value:string)=>{if (!value.trim()) names.push(label);};
  check("需求标题",title);
  sheet.questions.forEach((q,i)=>check("问题 "+(i+1),q.question));
  sheet.scenarios.forEach((s,i)=>{
    check("场景 "+(i+1),s.label);
    check("观察方式 "+(i+1),s.expected);
  });
  check("数据准备",sheet.preparation);
  check("清理与回查",sheet.cleanup);
  check("开发自测清单",sheet.checks);
  return names;
}

export type Part = "全文" | "问题" | "自测";
export const changeLabels={added:"新增原句",removed:"旧版未再出现",kept:"保留原句"};
const kinds:Record<Mode,string>={new:"新增需求",supplement:"补充需求",revision:"完整改版"};
export const sections={rules:"关键业务规则 · 原文",context:"现状与背景",unclear:"待确认原句",excluded:"明确排除 · 本期不做"};
export function liveNotes(d:Draft){
  return (d.review_notes || []).map(note=>{
    const questions=d.sheet.questions.filter(q=>q.question.trim()===note.question);
    const current=note.current && (!note.question || (questions.length===1 && questions[0].answer.trim()===note.answer));
    const items=note.items.map(item=>({...item,drifted:!!item.drifted ||
      (item.action!=="retire" && !!item.expected && !d.sheet.scenarios.some(s=>s.label===item.label && s.expected===item.expected))}));
    return {...note,current,items};
  });
}

function fieldValue(value:unknown) {
  return typeof value==="boolean" ? (value?"是":"否") : displayInput(value);
}

function inputFields(data:Record<string,unknown>) {
  return Object.entries(data).map(([k,v])=>k+" = "+fieldValue(v)).join("，");
}

// 保留输入的精度和类型。只展开能完整解释的条件，其余数据按原字段显示。
export function describeInput(data:PreviewAction["data"]): [string,string][] {
  return Object.entries(data).flatMap<[string,string]>(([key,value])=>{
    if (key==="输入值" && value && typeof value==="object" && !Array.isArray(value)) {
      return [["演练输入",inputFields(value as Record<string,unknown>)]];
    }
    if (key==="条件核对" && Array.isArray(value) && value.length && value.every(c=>
      c && Object.keys(c).length===5 && ["字段","比较","单位"].every(k=>typeof c[k]==="string")
      && ["string","boolean"].includes(typeof c.条件值) && typeof c.满足==="boolean")) {
      return value.map(c=>["条件核对",[c.字段,c.比较,typeof c.条件值==="boolean"?fieldValue(c.条件值):c.条件值,c.单位].filter(Boolean).join(" ")+
        " → "+(c.满足?"满足":"不满足")] as [string,string]);
    }
    if (key==="命中条件" && typeof value==="boolean") return [[key,value?"是":"否"]];
    // 演练票号和金额按人并排显示。空白、零值和特殊输入仍按原类型显示。
    const ticket=/^(?:[A-Z][A-Z0-9]*|甲|乙)$/;
    if (key==="保留票" && Array.isArray(value) && value.length &&
        value.every(v=>typeof v==="string" && ticket.test(v))) return [[key,value.join("、")]];
    if (["退订票","他单票"].includes(key) && typeof value==="string" && value.split("、").every(t=>ticket.test(t)))
      return [[key,value]];
    if ((key==="票款（元）" || key.endsWith("原编号")) && value && typeof value==="object" && !Array.isArray(value)) {
      const pairs=Object.entries(value);
      if (pairs.length && pairs.every(([k,v])=>ticket.test(k) && typeof v==="string" &&
          (key==="票款（元）" ? /^\d+\.\d{2}$/.test(v) : ticket.test(v))))
        return [[key,pairs.map(([k,v])=>k+" "+v).join("，")]];
    }
    if (key.endsWith("（元）") && typeof value==="string" && /^\d+\.\d{2}$/.test(value)) return [[key,value]];
    return [[key,displayInput(value)]];
  });
}

export function actionNote(row:PreviewEntry) {
  const source="原文第 "+row.line+" 行　"+row.basis;
  const title="检查建议（按原文推演，未执行）";
  if (row.group==="gap") {
    const guide=row.guide;
    const method=guide ? ["补写参考　"+guide.sample,...guide.steps.map((step,i)=>(i+1)+". "+step),
      "请确认　"+guide.question] : [];
    return [title,"未拆解，需补充输入、操作和判定依据",source,...method].join("\n");
  }
  return [title,row.title,source,"准备　"+row.setup,
    ...describeInput(row.data).map(([k,v])=>k+"　"+v),
    ...row.steps.map((step,i)=>(i+1)+". "+step),
    row.outcome && "本项判定　"+row.outcome,row.question && "待确认　"+row.question].filter(Boolean).join("\n");
}

function actionDetail(row:PreviewAction){
  const instructions=row.steps.map((step,i)=>(i+1)+". "+step);
  if(row.outcome)instructions.push("本项判定　"+row.outcome);
  if(row.question)instructions.push("待确认　"+row.question);
  return {...row,inputs:describeInput(row.data),instructions};
}
function exactSource(text:string,row:PreviewAction){
  return sourceOffset(text,row)>=0;
}

// 引用只属于当次预览的原样场景。编辑、同名、另存或原文定位不唯一时保留用户文字。
export function reviewScenario(d:Draft,item:Draft["sheet"]["scenarios"][number]) {
  const raw=item.expected;
  if (d.id || !raw.startsWith("演练输入　") || !validPreview(d.action_preview)) return;
  if (d.sheet.scenarios.filter(s=>s.label===item.label).length!==1) return;
  const rows=d.action_preview.rows.filter(row=>row.title===item.label);
  if (rows.length!==1) return;
  const row=rows[0];
  if(!exactSource(d.text,row))return;
  const [input,...rest]=raw.split("\n"),detail=actionDetail(row);
  if (rest.join("\n")!==detail.instructions.join("\n")) return;
  try {
    const payload=JSON.parse(input.slice("演练输入　".length));
    if (JSON.stringify(payload)!==JSON.stringify(row.data)) return;
  } catch { return; }
  return detail;
}

// 回看只排版这一次保存的文字。不重算规则，不推测来源、准备条件和行号。
export function savedObservation(d:Draft,item:Draft["sheet"]["scenarios"][number]) {
  if (!d.id || !item.expected.startsWith("演练输入　")) return;
  const [first,...lines]=item.expected.split("\n");
  const raw=first.slice("演练输入　".length);
  let data:PreviewAction["data"];
  try {
    data=JSON.parse(raw);
    if (!data || Array.isArray(data) || typeof data!=="object" || !Object.keys(data).length) return;
    // 重复键、数字舍入或替换转义均保留原文，不能丢失手工输入。
    const compact=raw.replace(/"(?:[^"\\]|\\.)*"|\s+/g,v=>v.startsWith('"')?v:"");
    if (JSON.stringify(data)!==compact) return;
  } catch { return; }
  const instructions=lines.slice();
  function take(prefix:string) {
    if (!lines[lines.length-1]?.startsWith(prefix)) return "";
    return lines.pop()!.slice(prefix.length);
  }
  const question=take("待确认　"), outcome=take("本项判定　");
  if ((!outcome && !question) || lines.length<2 ||
      instructions.length!==lines.length+Number(!!question)+Number(!!outcome)) return;
  const steps=lines.map((line,i)=>line.startsWith((i+1)+". ")?line.slice(String(i+1).length+2):"");
  if ([...steps,outcome||question,question||outcome].some(s=>!s || s.trim()!==s)) return;
  return {outcome,question,steps,inputs:describeInput(data),instructions};
}

function scenarioText(d:Draft,item:Draft["sheet"]["scenarios"][number]) {
  const row=reviewScenario(d,item) ?? savedObservation(d,item);
  if (!row) return item.expected;
  const inputs=row.inputs.map(([key,value])=>key+"　"+value);
  return [...("line" in row && row.line?["依据　原文第 "+row.line+" 行"]:[]),...inputs,...row.instructions].join("\n   ");
}

// 只并排展示同一来源的一列数值。多条件或抽样保留逐项视图，避免把差异误归给一个输入。
function singleInput(data:PreviewAction["data"]) {
  let name=data.核对项, value=data.输入, unit="";
  const fields=data.输入值, conditions=data.条件核对;
  if (fields && typeof fields==="object" && !Array.isArray(fields)) {
    const entries=Object.entries(fields);
    if (entries.length!==1 || !Array.isArray(conditions) || conditions.length!==1) return;
    [name,value]=entries[0];
    const condition=conditions[0];
    if (name!==condition?.字段 || typeof condition?.单位!=="string") return;
    unit=condition.单位;
  }
  if (typeof name!=="string" || !name.trim() || !["string","number"].includes(typeof value) ||
      !/^-?\d+(\.\d+)?$/.test(String(value))) return;
  return {field:name,unit,value:String(value)+(unit?" "+unit:"")};
}

export function compareScenarios(d:Draft) {
  const view=d.action_preview, scenarios=d.sheet.scenarios;
  if (d.id || !validPreview(view) || view.truncated || view.unmapped || view.pending || view.exploratory ||
      view.eligible!==1 || scenarios.length!==view.planned || scenarios.length<2 || scenarios.length>8) return;
  const rows:{value:string;outcome:string}[]=[];
  let field="", unit="";
  for(const item of scenarios) {
    const row=reviewScenario(d,item);
    if (!row || !row.outcome || row.question || row.basis!==view.rows[0].basis) return;
    const point=singleInput(row.data);
    if (!point || (field && (point.field!==field || point.unit!==unit)) ||
        rows.some(other=>other.value===point.value)) return;
    field=point.field;
    unit=point.unit;
    rows.push({value:point.value,outcome:row.outcome});
  }
  return {field,rows};
}

interface DraftGroup {
  line:number;
  basis:string;
  rows:{number:number;title:string;outcome:string;question:string;detail?:ReturnType<typeof actionDetail>}[];
  limit:number;
}

// 编辑页只认原样场景。原文页另列有逐字证据的独立建议，直接展开步骤，不推测场景编号。
export function caseDraftGroups(d:Draft,fromInput=false) {
  // 已保存的原文回看不能复用编辑稿的场景序号、内容或答复。
  const saved=!!d.id;
  if(saved && (!fromInput || !d.can_reuse || !d.project_id || d.stale || !d.edit_token || d.action_preview ||
      d.review_status==="rejected" || d.source_id))return;
  const view=saved ? d.original_preview : d.action_preview;
  if (d.mode!=="new" || d.source || !validPreview(view) || !view.planned) return;
  const bySource=new Map<string,DraftGroup>();
  let count=0;
  function add(row:ReturnType<typeof reviewScenario>,number:number){
    if (!row || row.exploratory || !row.outcome) return;
    const {basis,line,title,outcome,question}=row;
    if (!bySource.has(basis)) bySource.set(basis,{line,basis,rows:[],limit:0});
    bySource.get(basis)!.rows.push({number,title,outcome,question,detail:number?undefined:row});
    count++;
  }
  if(!saved)d.sheet.scenarios.forEach((item,i)=>add(reviewScenario(d,item),i+1));
  if(fromInput){
    for(const row of view.rows){
      if((!saved && d.sheet.scenarios.some(s=>s.label===row.title)) || view.rows.filter(r=>r.title===row.title).length!==1 ||
         !exactSource(d.text,row))continue;
      add(actionDetail(row),0);
    }
  }
  if (!count) return;
  const groups=[...bySource.values()].sort((a,b)=>d.text.indexOf(a.basis)-d.text.indexOf(b.basis));
  // 首屏最多三项，每条原句先展示一个判定。有空位再补同一条的其他分支。
  let shown=0;
  for (const g of groups) if (shown<3) { g.limit=1; shown++; }
  for (const g of groups) {
    const extra=Math.min(3-shown,g.rows.length-g.limit);
    g.limit+=extra;
    shown+=extra;
  }
  return {groups,count,more:count-shown,sampled:view.truncated || count<view.planned,
    exploratory:view.exploratory,unmapped:view.unmapped,pending:view.pending};
}

export function reviewNote(d:Draft, project:string, part:Part) {
  const s=d.sheet;
  const header=[d.title.trim() || "标题待补充", project+" · "+kinds[d.mode]+(d.id?" · 需求编号 "+d.id:"")+" · 测试准备单 · 评审草稿，尚未执行"];
  if(d.source)header.push("关联　"+d.source.title+" · 编号 "+d.source.id+" · "+d.source.document_name);
  if(d.read_only)header.push(d.read_only);
  if(d.user_story)header.push("用户故事（助手整理）　"+d.user_story);
  if(d.notice)header.push(d.notice);
  const diff=d.changes?["","变化与待核对影响",d.changes.impact,
    ...(d.changes.comparisons || []).flatMap(pair=>[
      "同一输入对照（设计推演）　"+pair.old+" → "+pair.new,
      ...pair.samples.map(s=>s.input+"　旧条件 "+s.old+"　新条件 "+s.new+(s.changed?" · 变化":""))
    ]),...Object.entries(changeLabels).flatMap(([k,label])=>
    d.changes[k].length?[label,...d.changes[k].map((line:string)=>"• "+line)]:[])]:[];
  const questions=s.questions.length?["待澄清问题与答复（请核对出处）", ...s.questions.map((q,i)=>
    (i+1)+". "+q.question+"\n   答复　"+(q.answer.trim() || "待确认"))]:[];
  const notes=liveNotes(d);
  if(notes.some(n=>!n.current))header.push("注意　历史采纳依据已变化，需重新核对场景和用例预期。");
  const active=notes.filter(n=>n.current);
  const adopted=active.flatMap(n=>n.rule?["• 评审补充　"+n.rule]:[]);
  if(active.some(n=>n.items.some(item=>item.drifted)))header.push("注意　已采纳的场景有后续修改，按本版场景复核。");
  const decisions=active.flatMap(n=>n.items.filter(item=>!item.drifted).map(item=>
    ({keep:"沿用",edit:"修改",add:"新增",retire:"停用"})[item.action]+"　"+item.label+
    (item.case_id?" · 用例 "+item.case_id:"")+(item.reason?"　"+item.reason:"")));
  const checks=["开发自测清单", ...active.filter(n=>n.check).map(n=>"□ 评审补充　"+n.check), ...s.checks.split("\n").filter(Boolean).map(c=>"□ "+c)];
  if (part==="问题") return [...header,"",...questions.length?questions:["暂无已记录的待澄清问题。"]].join("\n");
  if (part==="自测") return [...header,"",...checks].join("\n");
  header.push("本单场景 "+s.scenarios.length+" 项 · 问题 "+s.questions.length+" 项 · 待答复 "+
    s.questions.filter(q=>!q.answer.trim()).length+" 项");
  const rules=Object.entries(sections).flatMap(([key,label])=>{
    const rows:string[]=d.analysis[key as keyof typeof sections] || [];
    return rows.length?["",label,...rows.map(r=>"• "+r)]:key==="rules"?["","目标规则待确认"]:[];
  });
  return [...header,...diff,...rules,...adopted,...(decisions.length?["","人工选择的设计处理",...decisions]:[]),
    ...(questions.length?["",...questions]:[]),"","核心测试场景与观察方式（设计建议）",
    ...s.scenarios.map((item,i)=>(i+1)+". "+item.label+"\n   "+scenarioText(d,item)),
    "","数据准备",s.preparation,"","清理与回查",s.cleanup,"",...checks,"","需求原文",d.text].join("\n");
}

// 只突出一对高度相近原句的字面变化，不靠相似度判定规则是否取消。
export function highlight(sentence:string, others:string[]) {
  const chars=Array.from(sentence);
  let best={before:"",change:"",after:"",score:0};
  if(others.length>50)return best;
  for (const candidate of others){
    const old=Array.from(candidate);
    const n=Math.min(chars.length,old.length);
    let a=0,b=0;
    while(a<n && chars[a]===old[a])a++;
    while(a+b<n && chars[chars.length-1-b]===old[old.length-1-b])b++;
    if(a+b<=best.score || a+b<Math.max(chars.length,old.length)*0.6)continue;
    const start=Math.max(0,a-1),end=Math.min(chars.length,chars.length-b+1);
    best={before:chars.slice(0,start).join(""),change:chars.slice(start,end).join(""),after:chars.slice(end).join(""),score:a+b};
  }
  return best;
}

// 与 reports/designs 同步。核验草稿也要检查尚未保存的答复，不能只看服务器上的版本。
function answerChanged(notes:ReturnType<typeof liveNotes>,label:string,expected:string){
  const checked=new Set<string>();
  for(const note of notes){
    if(!note.question || checked.has(note.question))continue;
    if(note.items.some(i=>i.action!=="retire" && i.label===label && i.expected===expected)){
      if(!note.current)return true;
      checked.add(note.question);
    }
  }
  return false;
}

export function handoff(d:Draft, saved?:Draft) {
  const {scenarios,preparation,cleanup}=d.sheet;
  const originals=saved?.sheet.scenarios || [];
  const used=new Set<number>();
  const notes=liveNotes(d);
  const items=scenarios.map(({label,expected})=>{
    if(answerChanged(notes,label,expected))return {label,expected:""};
    const item={label,expected};
    if(!saved?.id || !saved.revision || !saved.edit_token || saved.id!==d.id || d.edit_token!==saved.edit_token)return item;
    // After deletion/reordering never attribute an item to the old array offset.
    const matches=originals.flatMap((old,i)=>old.label===label || old.expected===expected?[i]:[]);
    const i=originals.findIndex(old=>old.label===label && old.expected===expected);
    const index=i!==-1?i:matches.length===1?matches[0]:-1;
    if(index<0 || used.has(index))return item;
    used.add(index);
    return {...item,origin:{kind:"preparation" as const,id:saved.id,revision:saved.revision,
      position:index+1,token:saved.edit_token}};
  });
  return {title:d.title,environment:"",build:"",owner:"",preparation,cleanup,items};
}

// 保存回包丢失时只读核对。不同来源、已有其他改动或状态变化时保留本地输入。
export function matchesSavedDraft(sent:Draft,latest:Draft):boolean{
  return !!sent.id && !!sent.revision && sent.project_id===latest.project_id && sent.id===latest.id &&
    !latest.read_only && !latest.stale && sent.review_status===latest.review_status &&
    latest.revision===sent.revision+1 && !!latest.edit_token && latest.edit_token!==sent.edit_token &&
    sent.source_id===latest.source_id && sent.source_token===latest.source_token &&
    sent.mode===latest.mode && sent.text===latest.text && sent.title===latest.title &&
    JSON.stringify(sent.sheet)===JSON.stringify(latest.sheet);
}

// 只复制仍可逐字复核的业务判定。探索、缺失规则和未经核对的手改内容不混进预期。
interface DraftQuestion {
  text:string;
  lines?:number[];
  line?:number;
  title:string;
  steps:string[];
  supplementary:boolean;
  trial?:boolean;
}

function sourced(raw:string,quote:string,line?:number|null){
  if(!quote?.trim() || !raw.includes(quote))return false;
  if(line===null)return true;
  return raw.indexOf(quote)===raw.lastIndexOf(quote) && raw.slice(0,raw.indexOf(quote)).split("\n").length===line;
}

export function draftQuestions(d:Draft):DraftQuestion[]{
  const view=d.action_preview;
  if(d.id || d.source || d.mode!=="new" || d.read_only || !validPreview(view))return [];
  if(view.rows.some(r=>!exactSource(d.text,r)) || view.gaps.some(g=>!sourced(d.text,g.quote,g.line)))return [];
  const result=new Map<string,DraftQuestion>();
  const add=(text:string,title:string,line?:number,steps:string[]=[],supplementary=false)=>{
    const question=text.trim();
    if(!question)return;
    const old=result.get(question);
    if(!old)result.set(question,{text:question,line,title,steps,supplementary});
    else if(line && old.line && old.line!==line)
      old.lines=Array.from(new Set([...(old.lines||[old.line]),line])).sort((a,b)=>a-b);
  };
  const questions=(d.sheet.questions||[]).filter(q=>!q.answer.trim());
  const attached=new Set<string>();
  const attach=(quote:string,line:number|null,guide?:GapGuide)=>{
    if(!line || !validGuide(guide) || !sourced(d.text,quote,line) ||
       !guide.question.endsWith("？") || [guide.question,guide.sample,...guide.steps].some(
         s=>s.length>1000 || /本项判定|审核通过|已执行|原文第\s*\d+\s*行/.test(s)))return false;
    const text="「"+quote+"」"+guide.question;
    result.set(text,{text,line,title:"待核对",steps:[guide.sample,...guide.steps],supplementary:false,trial:true});
    attached.add(guide.question);
    return true;
  };
  let pending:{quote:string;line:number|null}[]=(d.analysis?.unclear||[]).map(quote=>({quote,line:null}));
  const refs=view.pending_sources;
  if(refs?.length){
    if(refs.every(r=>r && "quote" in r && "line" in r)){
      // 旧版预览带原句，新版只给同次分析的下标。两者都需在原文中再次定位。
      pending=refs as unknown as typeof pending;
    } else {
      if(!d.analysis || !Array.isArray(d.analysis.rules) || !Array.isArray(d.analysis.unclear))return [];
      const notes=pendingReview(d)?.notes;
      if(!notes || notes.size!==refs.length)return [];
      pending=refs.map(r=>({quote:d.analysis[r.section][r.index],line:notes.get(r.section+":"+r.index)?.line || null}));
    }
  }
  if(!pending.length && !view.eligible && !view.pending && !view.rows.length && !view.gaps.length){
    for(const context of d.analysis?.context||[]){
      const at=d.text.indexOf(context);
      if(!context?.trim() || at<0 || d.text.lastIndexOf(context)!==at)continue;
      const q=questions.find(item=>item.question.startsWith("「"+context+"」"));
      if(q)add(q.question,"现状与目标",d.text.slice(0,at).split("\n").length);
    }
    return [...result.values()];
  }
  for(const {quote,line} of pending){
    if(!sourced(d.text,quote,line))return [];
    if(Array.isArray(view.pending_guides)){
      const i=d.analysis.rules.indexOf(quote);
      if(i>=0 && refs?.some(ref=>ref.section==="rules" && ref.index===i && ref.reason==="target")){
        const rows=view.pending_guides.filter(r=>r?.index===i);
        if(rows.length===1 && attach(quote,line,rows[0].guide))continue;
      }
    }
    const match=(s:string)=>s.includes(quote.replace(/[。；：:]+$/,""));
    const related=view.rows.find(r=>r.question && match(r.question));
    const text=related?.question || questions.find(q=>match(q.question))?.question ||
      "「"+quote+"」的适用范围和预期是什么？";
    add(text,text.startsWith("冲突待确认")?"冲突原文":"原文待核对",line??undefined,related?.steps);
  }
  for(const row of view.rows){
    if(row.question)add(row.question,row.title.replace(/^待确认 · /,""),row.line,row.steps);
  }
  for(const gap of view.gaps){
    if(attach(gap.quote,gap.line,gap.guide))continue;
    const text=gapQuestion(d,gap.quote,gap.line)?.text || "「"+gap.quote+"」用什么输入验证，怎样判断结果？";
    add(text,"还没拆成用例",gap.line);
  }
  for(const q of questions) {
    if(attached.has(q.question))continue;
    if(pending.length && /^(?:哪些表述适用于本次交付？|目标行为待确认。请补充|哪一项条件变化会改变处理结果？)/.test(q.question))continue;
    if(result.size || view.planned || pending.length)add(q.question,"准备单追问",undefined,[],true);
  }
  const entries=[...result.values()];
  return attached.size ? entries.sort((a,b)=>(a.line??Infinity)-(b.line??Infinity)) : entries;
}

export function copyTrials(d:Draft):string {
  const rows=draftQuestions(d).filter(q=>q.trial);
  if(!rows.length)return "";
  return ["待核对的操作建议 · "+rows.length+" 处（未执行，不作为通过依据）",
    ...rows.map(q=>["原文第 "+q.line+" 行 · "+q.text,"准备　"+q.steps[0],
      "1. "+q.steps[1],"2. "+q.steps[2]].join("\n"))].join("\n\n");
}

export function copyQuestions(d:Draft):string {
  const rows=draftQuestions(d);
  if(!rows.length)return "";
  return ["待确认问题 · "+rows.length+" 项（未定结论）",
    ...rows.map((q,i)=>(i+1)+"）"+(q.line?"原文第 "+(q.lines?.join("、")||q.line)+" 行 · ":"")+q.title+"\n"+q.text)
  ].join("\n\n");
}

function chaptersByLine(d:Draft){
  let current={line:0,title:"开头"};
  const map=new Map<number,typeof current>();
  d.text.split("\n").forEach((line,index)=>{
    const found=line.trim().match(/^#{1,6}\s+(.{1,90})$/);
    if(found && !/^(?:需求说明|验收条件|需求描述|本次需求|业务规则)$/.test(found[1])){
      current={line:index+1,title:found[1]};
    }
    map.set(index+1,current);
  });
  return map;
}

export function draftChapters(d:Draft,groups:DraftGroup[]){
  const chapters=chaptersByLine(d);
  const result=new Map<number,{line:number;title:string;count:number}>();
  for(const group of groups){
    const chapter=chapters.get(group.line);
    if(!chapter)continue;
    const entry=result.get(chapter.line) || {...chapter,count:0};
    entry.count+=group.rows.length;
    result.set(chapter.line,entry);
  }
  return [...result.values()];
}

export function filterDraft(d:Draft,groups:DraftGroup[],line:number|null,query:string){
  const chapters=chaptersByLine(d);
  const term=query.trim().toLowerCase();
  return groups.flatMap(g=>{
    const chapter=chapters.get(g.line);
    if(line!==null && chapter?.line!==line)return [];
    const rows=g.rows.filter(r=>{
      if(!term)return true;
      const detail=r.detail??reviewScenario(d,d.sheet.scenarios[r.number-1]);
      return [r.title,r.outcome,r.question,chapter?.title,...(detail?.steps||[]),detail?.setup,JSON.stringify(detail?.data)]
        .some(value=>value?.toLowerCase().includes(term));
    });
    return rows.length?[{...g,rows,limit:rows.length}]:[];
  });
}

export function copyableCases(d:Draft,fromInput=false,scope?:{line:number|null;query:string}):string {
  const summary=caseDraftGroups(d,fromInput);
  if(!summary)return "";
  const groups=scope?filterDraft(d,summary.groups,scope.line,scope.query):summary.groups;
  if(!groups.length)return "";
  const chapters=draftChapters(d,groups);
  const selected=scope ? (scope.line!==null ? chapters[0].title+" · " : "")+"筛选结果 · " : "";
  const count=groups.reduce((sum,g)=>sum+g.rows.length,0);
  const chapterMap=chaptersByLine(d);
  const lines=[`用例草稿 · ${summary.sampled?"摘选 ":""}${selected}${count} 项 · 未审核，未执行`];
  const remaining=[
    summary.exploratory && "待确认探索 "+summary.exploratory+" 项",
    summary.unmapped && "未拆解 "+summary.unmapped+" 处",
    summary.pending && "原文待核对 "+summary.pending+" 处",
  ].filter(Boolean);
  if(d.id)lines.unshift("需求编号 "+d.id+" · 按原文重新生成，不含手动改写或答复。");
  if(remaining.length)lines.push((scope?"整份原文":"")+"另有"+remaining.join("，")+"，未计入以下判定。");
  let index=0,previous=-1;
  for(const group of groups){
    const chapter=chapterMap.get(group.line);
    if(chapters.length>1 && chapter && chapter.line!==previous){
      lines.push("","【"+chapter.title+"】");
      previous=chapter.line;
    }
    for(const ref of group.rows){
      const row=ref.detail ?? reviewScenario(d,d.sheet.scenarios[ref.number-1]);
      if(!row || row.exploratory || !row.outcome)return "";
      lines.push("",++index+"）"+row.title,"原文第 "+row.line+" 行　"+row.basis,
        "准备　"+row.setup,...row.inputs.map(([k,v])=>k+"　"+v),...row.instructions);
    }
  }
  return lines.join("\n");
}
