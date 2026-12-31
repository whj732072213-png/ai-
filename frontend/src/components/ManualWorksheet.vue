<template>
  <section ref="top" class="ws" aria-label="人工核验单">
    <div class="line top">
      <el-button v-if="mode!=='list'" link type="primary" :disabled="saving" @click="back">返回清单</el-button>
      <strong v-else>本项目核验单 · {{ error ? '未能读取' : busy ? '读取中' : total+' 份' }}</strong>
      <div v-if="mode==='list'" class="buttons">
        <el-button :disabled="busy" @click="loadList(page)">刷新列表</el-button>
        <el-button type="primary" @click="start()">新建核验单</el-button>
      </div>
      <span v-if="mode==='new'" class="note">未保存，关闭后草稿将丢失</span>
      <div class="buttons" v-if="mode==='detail' && row && !editor">
        <el-button :disabled="busy" @click="read(row.id)">重新读取</el-button>
        <el-button :disabled="busy" @click="download">导出记录</el-button>
        <el-button type="primary" plain :disabled="busy" @click="start(reuse(row))">复用到新版</el-button>
      </div>
    </div>
    <div class="note">人工记录与自动化结果分别统计。只填脱敏摘要和证据代号，不填真实单号、身份信息、链接或密钥。</div>
    <div v-if="error" class="issue" role="alert">{{ error }}
      <el-button v-if="staleIndex" link type="primary" @click="locate">定位行为 {{staleIndex}}</el-button>
      <el-button v-if="mode==='list'" link type="primary" @click="loadList(page)">重试</el-button>
      <el-button v-if="mode==='detail' && !editor && requestedId" link type="primary" @click="read(requestedId)">重试</el-button>
    </div>
    <p v-if="busy && !saving" role="status">正在读取核验单…</p>
    <template v-else-if="mode==='list' && !error">
      <div v-if="!rows.length" class="starter">
        <h3>从一项业务变更开始</h3>
        <p>写下需要保持的行为和准备方法，提测后逐项留证。也可以先在「变更选例」引用已有检查。</p>
        <div class="buttons">
          <el-button @click="start(example('contract'))">试填合同示例</el-button>
          <el-button @click="start(example('ticket'))">试填期票示例</el-button>
        </div>
        <small>示例为虚构数据，点击后仅填入草稿。</small>
      </div>
      <button class="list-row" type="button" v-for="s in rows" :key="s.id" @click="read(s.id)">
        <span><strong>{{ s.title }}</strong><small>核验单编号 {{ s.id }} · {{ s.build }} · {{ s.environment }} · {{ s.owner }}</small></span>
        <span><strong>人工通过 {{ s.summary.passed }}/{{ s.summary.total }}</strong>
          <small>失败 {{ s.summary.failed }} · 待复核 {{ s.summary.review }} · 未验证 {{ s.summary.missing }}</small>
          <small :class="s.cleanup_status">{{ cleanLabel(s.cleanup_status) }}</small>
        </span>
      </button>
      <el-pagination v-if="total>10" small layout="prev, pager, next" :page-size="10" :current-page="page" :total="total" :pager-count="5" @current-change="loadList" />
    </template>
    <form v-else-if="mode==='new'" @submit.prevent="create">
      <div class="line"><h3>新建核验单</h3><div v-if="!dirty" class="buttons">
        <el-button size="small" @click="start(example('contract'))">试填合同示例</el-button>
        <el-button size="small" @click="start(example('ticket'))">试填期票示例</el-button>
      </div></div>
      <fieldset :disabled="saving">
        <div v-if="draft.collection" class="line">
          <span>第 {{ draft.collection.number }} 批将整批建单，保存时重新核对所有批次来源。可以编辑行为名称与预期。</span>
          <el-button link type="primary" @click="customize">改为自选范围</el-button>
        </div>
        <label data-field="title">本次变更<el-input v-model="draft.title" maxlength="160" placeholder="例：按险种调整生效月份" /></label>
        <div class="line"><strong>必测行为 · {{ draft.items.length }} / 50</strong><span class="note">一项行为只计一次</span>
          <DesignPicker v-if="!draft.collection" :project-id="projectId" :items="draft.items" :disabled="saving" @append="appendDesign" /></div>
        <div class="behavior" :class="{attention:staleIndex===index+1}" v-for="(item,index) in draft.items" :key="index">
          <div class="line source" v-if="sourceNames.get(item.label)">
            <span>{{ sourceNames.get(item.label) }}</span>
            <el-button link type="primary" :disabled="item.label.length + sourceNames.get(item.label)!.length + 3 > 160"
              @click="item.label += ' · ' + sourceNames.get(item.label)">采用标题</el-button>
          </div>
          <div class="source" v-if="item.origin">引用 · {{sourceText(item.origin)}} · 保存前请核对预期
            <el-button v-if="!draft.collection" type="primary" link @click="delete item.origin; error=''">转为手填</el-button>
          </div>
          <label :data-field="'label'+index">行为 {{ index+1 }}<el-input v-model="item.label" type="textarea" autosize maxlength="160" placeholder="要检查的动作或业务结果" /></label>
          <div v-if="!item.expected && pendingAnswers.has(item.label)" class="issue" role="status">
            答复已变化，未带入这项旧预期。请核对后填写，或移除此项。
          </div>
          <label :data-field="'expected'+index">可观察预期 {{ index+1 }}<el-input v-model="item.expected" type="textarea" autosize maxlength="1000" placeholder="明确对象和可核对的预期" /></label>
          <el-button v-if="!draft.collection" link type="danger" :disabled="draft.items.length===1" :aria-label="'移除行为 '+(index+1)" @click="draft.items.splice(index,1); error=''">移除</el-button>
        </div>
        <el-button v-if="!draft.collection" :disabled="draft.items.length >= 50" @click="draft.items.push({label:'',expected:''})">添加行为</el-button>
        <div class="cols pair">
          <label data-field="preparation">数据准备<el-input v-model="draft.preparation" type="textarea" :rows="3" maxlength="1000" placeholder="样本条件、操作和初始值" /></label>
          <label data-field="cleanup">清理与回查<el-input v-model="draft.cleanup" type="textarea" :rows="3" maxlength="1000" placeholder="怎样恢复并确认无残留，或写明无需清理的原因" /></label>
        </div>
        <div class="buttons">
          <el-button plain type="primary" @click="exportDraft">导出准备单</el-button>
          <span class="note">评审前可先导出草稿，未填预期标为待确认。</span>
        </div>
        <strong>提测后再填写</strong>
        <div class="cols">
          <label data-field="build">构建号<el-input v-model="draft.build" maxlength="120" placeholder="如 RC-12" /></label>
          <label data-field="environment">测试环境<el-input v-model="draft.environment" maxlength="120" placeholder="如 隔离环境 A" /></label>
          <label data-field="owner">负责人<el-input v-model="draft.owner" maxlength="80" placeholder="姓名代号或角色" /></label>
        </div>
        <div class="note">保存后锁定本次范围和预期。变更构建或修改设计时请复用到新版，重新取证。</div>
        <div class="buttons"><el-button type="primary" native-type="submit" :loading="saving" :disabled="!canCreate">保存并锁定范围</el-button>
          <template v-if="missing.length">
            <span class="note" role="status">还缺 {{missing.length}} 项</span>
            <el-button v-for="field in missing.slice(0,5)" :key="field.key" link type="primary"
              @click="focusField(field.key)">{{ field.name }}</el-button>
            <span class="note" v-if="missing.length>5">等，点名称去填写</span>
          </template>
          <span v-if="!draft.items.length" class="note">请添加至少一项行为</span>
        </div>
      </fieldset>
    </form>
    <template v-else-if="row">
      <div class="detail">
        <h3>{{ row.title }}</h3>
        <div class="note">核验单编号 {{ row.id }} · {{ row.build }} · {{ row.environment }} · {{ row.owner }} · {{ time(row.created_at) }}</div>
        <div class="metrics" role="status">
          <b>人工通过 {{ row.summary.passed }}/{{ row.summary.total }}</b>
          <span :class="{failed:row.summary.failed}">失败 {{ row.summary.failed }}</span>
          <span>未验证 {{ row.summary.missing }}<template v-if="row.summary.missing">（未做 {{ unverified.untested }}，受阻 {{ unverified.blocked }}）</template></span>
          <span :class="{review:row.summary.review}">待复核 {{ row.summary.review }}</span>
          <span :class="row.cleanup_status">{{ cleanLabel(row.cleanup_status) }}</span>
        </div>
        <p><b>数据准备　</b>{{ row.preparation }}</p>
        <p><b>清理回查　</b>{{ row.cleanup }}</p>
        <p class="note">追加实测后需重新确认清理。顺序执行中断时，末尾的清理可能没跑，请单独回查。</p>
      </div>
      <form v-if="editor" class="editor" @submit.prevent="saveEvent">
        <h3>{{ selected ? '记录实测 · '+selected.label : '记录清理情况' }}</h3>
        <p>{{ selected ? '预期　'+selected.expected : row.cleanup }}</p>
        <fieldset :disabled="saving">
          <div class="buttons" role="group" aria-label="选择记录结果">
            <button type="button" v-for="value in choices" :key="value" class="choice" :aria-pressed="editor.status===value" @click="editor.status=value">{{ labels[value] }}</button>
          </div>
          <label>实际情况<el-input v-model="editor.actual" type="textarea" :rows="2" maxlength="1000" placeholder="实测结果、受阻原因或清理回查情况" /></label>
          <div class="cols pair">
            <label>证据代号<el-input v-model="editor.evidence" maxlength="80"
              :placeholder="editor.status==='blocked' ? '必填，如 截图-B2 或 工单-B1' : '如 截图-A1 或 API-42'" /></label>
            <label>记录人<el-input v-model="editor.reviewer" maxlength="80" placeholder="姓名代号或角色" /></label>
          </div>
          <el-checkbox v-model="confirmed">已核对构建 {{ row.build }} 和环境 {{ row.environment }}</el-checkbox>
          <p v-if="issues.length" role="status" class="note">还需{{ issues.join("、") }}。</p>
          <div class="buttons">
            <el-button type="primary" native-type="submit" :loading="saving" :disabled="!canSave">追加记录</el-button>
            <el-button :disabled="saving" @click="editor=null">取消填写</el-button>
          </div>
        </fieldset>
      </form>
      <template v-else>
        <div class="line">
          <strong>必测行为</strong><el-button @click="edit(null)">记录清理</el-button>
        </div>
        <article v-for="item in row.items" :key="item.id">
          <div class="line">
            <strong>{{ item.id }}. {{ item.label }}</strong>
            <div class="buttons"><span :class="item.status">{{ labels[item.status] }}</span>
              <el-button type="primary" plain :aria-label="'记录实测 '+item.id" @click="edit(item.id)">记录实测</el-button></div>
          </div>
          <div class="note" v-if="item.origin">引用 · {{sourceText(item.origin)}}</div>
          <p>预期　{{ item.expected }}</p>
          <div v-for="{label,event} in marks.get(item.id)" :key="label" class="evidence">
            <details v-if="event.actual.length>64 || event.actual.includes('\n')">
              <summary><b :class="event.status">{{ label }} · {{ event.evidence }}</b>　查看实际情况</summary>
              <p>{{ event.actual }}</p>
            </details>
            <p v-else><b :class="event.status">{{ label }} · {{ event.evidence }}</b>　{{ event.actual }}</p>
          </div>
          <div class="note" v-if="item.status==='review'">曾经失败，后续成功仍需独立复核。请对照原始记录。</div>
        </article>
        <strong>实测与清理历史 · {{ row.events.length }} 条</strong>
        <section v-for="(ev,i) in row.events" :key="i" class="event">
          <div class="line"><b :class="ev.status">{{ ev.item_id===null?'清理':'行为 '+ev.item_id }} · {{ labels[ev.status] }}</b>
            <small>{{ time(ev.created_at) }} · {{ ev.reviewer }}</small></div>
          <p>{{ ev.actual }}　<span class="note">证据 {{ ev.evidence }}</span></p>
        </section>
        <el-button type="danger" link :disabled="saving" @click="remove">删除核验单</el-button>
      </template>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { appendRecord, createSheet, deleteSheet, getSheet, listSheets,
  type Behavior, type Design, type Brief, type Cleanup, type ManualRecord, type Worksheet } from "@/api/worksheets";
import DesignPicker from "./DesignPicker.vue";
import { evidenceByItem, sourceText, saveText, labels, example, manualNote, preparationNote, reuse, validBrief, validateSheet,
  unverifiedBreakdown, recordIssues } from "@/utils/worksheet";

const props=defineProps<{projectId:number;initialDesign?:Design;initialSheet?:number}>();
const emit=defineEmits<{collected:[collection:NonNullable<Design["collection"]>,id:number];removed:[id:number]}>();
const top=ref<HTMLElement>();
const mode=ref<"list"|"new"|"detail">("list");
const busy=ref(false);
const saving=ref(false);
const error=ref("");
const staleIndex=computed(()=>mode.value==="new"?Number(/^行为 (\d+) 的设计来源/.exec(error.value)?.[1] || 0):0);
function locate(){
  top.value?.querySelectorAll(".behavior")[staleIndex.value-1]?.scrollIntoView({block:"center"});
}
const page=ref(1);
const rows=ref<Brief[]>([]);
const total=ref(0);
const requestedId=ref(0);
const row=ref<Worksheet>();
const marks=computed(()=>evidenceByItem(row.value?.events ?? []));
const unverified=computed(()=>row.value && unverifiedBreakdown(row.value, marks.value));
const draft=ref(example());
const sourceNames=new Map<string,string>();
const pendingAnswers=new Set<string>();
const editor=ref<ManualRecord>();
const confirmed=ref(false);
let seq=0;
const dirty=computed(()=>mode.value==="new" ? JSON.stringify(draft.value)!==JSON.stringify(example()) : !!editor.value);
const selected=computed(()=>row.value?.items.find(i=>i.id===editor.value?.item_id));
const choices=computed<ManualRecord["status"][]>(()=>editor.value?.item_id===null?["done","failed","not_needed"]:["passed","failed","blocked"]);
const missing=computed(()=>{
  const d=draft.value;
  const fields:{key:string;name:string}[]=[];
  if (!d.title.trim()) fields.push({key:"title",name:"本次变更"});
  d.items.forEach((item,i)=>{
    if (!item.label.trim()) fields.push({key:"label"+i,name:"行为 "+(i+1)});
    if (!item.expected.trim()) fields.push({key:"expected"+i,name:"可观察预期 "+(i+1)});
  });
  for (const [key,name] of [["preparation","数据准备"],["cleanup","清理与回查"],["build","构建号"],
    ["environment","测试环境"],["owner","负责人"]] as const) {
    if (!d[key].trim()) fields.push({key,name});
  }
  return fields;
});
const canCreate=computed(()=>draft.value.items.length>0 && !missing.value.length);
function focusField(key:string) {
  const field=top.value?.querySelector('[data-field="'+key+'"]')?.querySelector<HTMLElement>("input,textarea");
  field?.focus({preventScroll:true});
  field?.scrollIntoView({block:"center"});
}
const issues=computed(()=>editor.value ? recordIssues(editor.value, confirmed.value) : []);
const canSave=computed(()=>!!editor.value && !issues.value.length);
const time=(iso:string)=>new Date(iso.endsWith("Z")?iso:iso+"Z").toLocaleString("zh-CN",{hour12:false});
const cleanLabel=(s:Cleanup)=>s==="failed"?"清理失败":labels[s];
const scroll=()=>nextTick(()=>top.value?.closest(".el-drawer__body")?.scrollTo(0,0));
const discard=()=>!dirty.value || ElMessageBox.confirm("确定放弃尚未保存的内容？","返回清单",
  {confirmButtonText:"放弃修改",cancelButtonText:"继续填写"}).then(()=>true,()=>false);

async function perform(action:(token:number)=>Promise<void>, write=false){
  if (saving.value) return;
  const token=++seq;
  saving.value=write;
  busy.value=true;
  error.value="";
  try {await action(token);}
  catch (e:any) {
    if (seq!==token) return;
    error.value=draft.value.collection && mode.value==="new" && [404,409].includes(e?.response?.status)?
      "本批范围或来源已变化。请保留改写，重新汇总并核对已有核验单。":
      e?.response?.status===409 && mode.value==="new"?
      (/^行为 [0-9]+ 的设计来源已变化/.test(e.response.data?.detail)?e.response.data.detail:"设计来源已变化，请重新选择")+"。改写仍保留，可核对后转为手填。":
      e?.response?.status===409?"核验单已变化，请重新读取后核对再提交。":
      e?.response?.status===422?"请核对填写内容和证据代号，移除敏感信息。":
      write?"未能核实保存结果，请先返回清单查看最新记录，避免重复提交。":"读取失败或返回的内容不完整，请重新读取。";
    scroll();
  } finally {if (seq===token) {busy.value=false;saving.value=false;}}
}
async function loadList(n:number){
  if (saving.value) return;
  mode.value="list";
  row.value=undefined;
  editor.value=undefined;
  draft.value=example();
  rows.value=[];
  page.value=n;
  await perform(async token=>{
    const list=await listSheets(props.projectId,n);
    if (token!==seq) return;
    if (list?.page!==n || list?.size!==10 || !Number.isSafeInteger(list.total) || list.total<0 ||
        !Array.isArray(list.items) || list.items.length!==Math.min(10,Math.max(0,list.total-(n-1)*10)) ||
        !list.items.every(i=>validBrief(i,props.projectId)) || new Set(list.items.map(i=>i.id)).size!==list.items.length)
      throw new Error("项目范围或数量异常");
    if (!list.items.length && n>1) {await loadList(1);return;}
    rows.value=list.items;
    total.value=list.total;
  });
  scroll();
}
async function back() {
  if (await discard()) await loadList(page.value);
}
function start(value=example()){
  if (saving.value) return;
  seq++;
  busy.value=false;
  error.value="";
  row.value=undefined;
  editor.value=undefined;
  sourceNames.clear();
  pendingAnswers.clear();
  if(value===props.initialDesign){
    for(const item of value.items)if(item.label && !item.expected)pendingAnswers.add(item.label);
  }
  draft.value=value;
  mode.value="new";
  scroll();
}
function startFrom(items:Behavior[],title:string,hints:string[]) {
  start({...example(),title,items:items.map(i=>({label:i.label,expected:i.expected}))});
  items.forEach((item,i)=>{if (hints[i]) sourceNames.set(item.label,hints[i]);});
}
function show(result: Worksheet, id?:number) {
  const reason=validateSheet(result,props.projectId,id);
  if(reason) throw new Error(reason);
  row.value=result;
  requestedId.value=result.id;
  mode.value="detail";
  editor.value=undefined;
  scroll();
}
function read(id:number) {
  requestedId.value=id;
  mode.value="detail";
  row.value=undefined;
  perform(async token=>{
    const result=await getSheet(props.projectId,id);
    if(token===seq) show(result,id);
  });
}
function appendDesign(items:Behavior[]){
  const added=items.length-draft.value.items.filter(i=>i.label.trim() || i.expected.trim() || i.origin).length;
  draft.value.items=items;
  error.value="";
  ElMessage.success("已追加 "+added+" 项设计，请核对本次预期");
  nextTick(()=>top.value?.querySelectorAll(".behavior")[items.length-added]?.scrollIntoView({block:"nearest"}));
}
async function customize() {
  if (!draft.value.collection || saving.value) return;
  const original=draft.value;
  if (!await ElMessageBox.confirm("现有引用会保留。改为自选后可增减行为，保存时仅核对保留的引用，不计作整批建单。",
    "改为自选范围？",{confirmButtonText:"改为自选",cancelButtonText:"保持整批"}).then(()=>true,()=>false)) return;
  if (draft.value!==original || saving.value) return;
  delete draft.value.collection;
  draft.value.title=draft.value.title.replace(/ · 第 \d+\/\d+ 批 · \d+–\d+ 项$/, " · 自选");
  error.value="";
}
function create() {
  if (!canCreate.value || busy.value) return;
  perform(async token=>{
    const result=await createSheet(props.projectId,draft.value);
    if(token!==seq) return;
    if (result.revision!==1 || result.build!==draft.value.build.trim() || result.environment!==draft.value.environment.trim() ||
        result.items?.length!==draft.value.items.length || result.items.some((r,i)=>
          r.label!==draft.value.items[i].label.trim() || r.expected!==draft.value.items[i].expected.trim() ||
          r.origin?.kind!==draft.value.items[i].origin?.kind || r.origin?.position!==draft.value.items[i].origin?.position ||
          r.origin?.id!==draft.value.items[i].origin?.id || r.origin?.revision!==draft.value.items[i].origin?.revision))
      throw new Error("保存范围不符");
    show(result);
    if (draft.value.collection) emit("collected",draft.value.collection,result.id);
    page.value=1;
    ElMessage.success("已锁定核验范围，可以逐项记录实测");
  },true);
}
function edit(item_id:number|null){
  confirmed.value=false;
  editor.value={item_id,status:undefined,actual:"",evidence:"",reviewer:row.value.owner};
  scroll();
}
function saveEvent() {
  if (!canSave.value || !row.value || busy.value) return;
  const original=row.value;
  const record={...editor.value};
  perform(async token=>{
    const result=await appendRecord(original,record);
    if(token!==seq) return;
    const event=result.events?.[original.events.length];
    if(result.revision!==original.revision+1 || result.build!==original.build || result.environment!==original.environment ||
        event?.item_id!==record.item_id || event.status!==record.status || event.evidence!==record.evidence.trim() ||
        event.reviewer!==record.reviewer.trim() || event.actual!==record.actual.trim()) throw new Error("未能核对保存记录");
    show(result,original.id);
    ElMessage.success({message:"记录已追加",duration:1350,grouping:true});
  },true);
}
function download(){
  if (!row.value || validateSheet(row.value,props.projectId,requestedId.value)) return;
  saveText(manualNote(row.value),"人工核验单-"+row.value.id+"-v"+row.value.revision+".txt");
}
function exportDraft(){
  try {
    saveText(preparationNote(draft.value),"测试准备单-草稿.txt");
  } catch (e) {
    ElMessage.warning(e instanceof Error ? e.message : "请检查草稿内容后重试");
  }
}
async function remove(){
  const current=row.value;
  if (!current || busy.value) return;
  if (!await ElMessageBox.confirm("本单及历次记录将从项目中隐藏，不影响用例和执行记录。","删除核验单编号 "+current.id+"？",
    {confirmButtonText:"确认删除",cancelButtonText:"保留",type:"warning"}).then(()=>true,()=>false)) return;
  if(row.value!==current || !top.value) return;
  await perform(async token=>{
    const result=await deleteSheet(current);
    if(token!==seq) return;
    if (!result.deleted || result.id!==current.id) throw new Error("删除结果不匹配");
    emit("removed",current.id);
    ElMessage.success("已删除核验单");
    row.value=undefined;
  },true);
  if(!row.value && top.value) await loadList(1);
}
defineExpose({dirty,saving,startFrom});
function warnOnUnload(e:BeforeUnloadEvent) {
  if (dirty.value || saving.value) {e.preventDefault();e.returnValue=true;}
}
onMounted(()=>{
  window.addEventListener("beforeunload",warnOnUnload);
  if(props.initialDesign)start(props.initialDesign);
  else if(props.initialSheet)read(props.initialSheet);
  else void loadList(1);
});
onUnmounted(()=>{seq++;window.removeEventListener("beforeunload",warnOnUnload);});
</script>

<style scoped>
@supports (field-sizing:content) {
  .ws .behavior :deep(.el-textarea__inner),.ws .pair :deep(.el-textarea__inner) {field-sizing:content;height:auto!important;max-height:none!important;min-height:34px!important}
}
.ws {display:grid; gap:15px; min-width:0; font-size:14px; color:var(--app-text-primary); line-height:1.6; overflow-wrap:anywhere}
.ws > *, .ws fieldset, .ws form, .ws label {min-width:0; margin:0}
.ws fieldset,.ws form {display:grid;gap:16px;border:0;padding:0}
.ws fieldset:disabled {pointer-events:none;opacity:.75}
.ws label:not(.el-checkbox) {display:grid;gap:4px;font-weight:500}
.ws h3,.ws p {margin:0}
.ws h3 {font-size:17px}
.ws p {white-space:pre-wrap}
.ws small, .note {display:block;font-size:13px;color:var(--app-text-secondary)}
.ws .line, .ws .buttons,.ws .metrics {display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.ws .line {justify-content:space-between}
.ws .line>*, .ws .buttons>* {min-width:0;max-width:100%}
.ws .el-button {margin:0}
.ws .cols,.ws .behavior{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.ws .pair {grid-template-columns:repeat(2,minmax(0,1fr))}
.ws .behavior {grid-template-columns:minmax(0,2fr) minmax(0,3fr) auto;align-items:end}
.ws .source {grid-column:1/-1;font-size:13px;color:var(--app-text-secondary)}
.ws .behavior.attention {background:var(--app-fill);border-left:3px solid var(--app-danger-text);padding:8px}
.ws .behavior .el-button {align-self:end;min-height:32px}
.ws .cols {align-items:start}
.ws .list-row {text-align:left;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;cursor:pointer;background:var(--app-card-bg);padding:14px;border-radius:9px;border:1px solid var(--app-border);font:inherit;color:inherit;overflow-wrap:anywhere}
.ws .list-row:hover,.ws .choice:hover {border-color:var(--app-brand)}
.ws .starter,.ws .detail,.ws .editor,.ws .issue {display:grid;gap:10px;padding:16px;background:var(--app-fill);border-radius:10px}
.ws .starter {padding:24px}
.ws .metrics {background:var(--app-card-bg);padding:10px;border-radius:6px;gap:8px 16px;font-variant-numeric:tabular-nums}
.ws .failed, .ws .issue {color:var(--app-danger-text)}
.ws .evidence {border-left:3px solid var(--app-border-strong);padding-left:9px;font-size:13px;min-width:0}
.ws .evidence summary {cursor:pointer}
.ws .review, .ws .blocked, .ws .pending {color:var(--app-warning-text)}
.ws article,.ws .event {border-bottom:1px solid var(--app-border);padding-bottom:12px;display:grid;gap:5px}
.ws .choice {border:1px solid var(--app-border-strong);border-radius:6px;color:var(--app-text-primary);padding:8px 12px;background:var(--app-card-bg);cursor:pointer}
.ws .choice[aria-pressed=true] {border-color:var(--app-brand);color:var(--app-brand);background:var(--app-info-surface);font-weight:600}
.ws :deep(.el-checkbox) {white-space:normal;min-height:32px;height:auto}
.ws :deep(.el-checkbox__label) {white-space:normal;overflow-wrap:anywhere}
@media (max-width:660px) {
  .ws .cols,.ws .behavior {grid-template-columns:minmax(0,1fr);gap:8px}
  .ws .behavior {padding-bottom:10px;border-bottom:1px solid var(--app-border)}
  .ws .behavior .el-button {justify-self:end}
  .ws .detail,.ws .editor,.ws .starter {padding:10px}
  .ws .list-row span {width:100%}
}
</style>
