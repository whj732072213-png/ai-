<template>
  <div class="impact">
    <div class="line">
      <el-button :disabled="saving" @click="back">返回准备单</el-button>
      <b>{{draft.title}}</b>
    </div>
    <p v-if="loading" role="status">正在核对原文、场景和关联用例…</p>
    <p v-if="error" class="problem" role="alert">{{error}}</p>
    <template v-if="view">
      <section class="source" v-if="focus">
        <strong>{{view.question}}</strong>
        <p>答复　{{view.answer}}</p>
        <small v-if="view.clarification">关联待办 · {{taskStatus}}</small>
        <small v-else>无唯一关联待办，本次只处理设计。</small>
      </section>
      <section v-else class="source">
        <strong>对照旧版 · {{view.source_title}}</strong>
        <p>所选设计只进入本版准备单。旧用例与审核记录不变。</p>
        <small>{{view.summary}}</small>
      </section>
      <p v-if="view.blocked || view.read_only" class="notice">{{view.blocked || view.read_only}}</p>
      <RelatedRequirementChecks :project="view.project_id" :items="view.related_checks"/>
      <details v-if="view.rules.length">
        <summary>对照相关业务规则与原句（{{view.rules.length}}）</summary>
        <div class="rule" v-for="(rule,i) in view.rules" :key="i">
          <b>{{rule.name}}</b> {{rule.pending?' · 待确认':''}}
          <div>{{rule.text}}</div>
          <small v-if="rule.terms?.length">共同用词　{{rule.terms.join("、")}}</small>
        </div>
      </details>
      <fieldset :disabled="locked">
        <template v-if="focus && !locked">
          <div class="line"><h3>评审补充</h3>
            <el-button v-if="view.rule && view.check" link type="primary" @click="toggleBoth">
              {{useRule && useCheck?'取消选中两项':'选中口径和自测'}}
            </el-button>
          </div>
          <div class="line options">
            <el-checkbox v-model="useRule">补充业务口径，保留原文</el-checkbox>
            <el-checkbox v-model="useCheck">补充开发自测</el-checkbox>
            <el-checkbox v-if="view.clarification?.status==='open'" v-model="resolve">同时将这条待办标记为已解决</el-checkbox>
          </div>
          <el-input v-if="useRule" v-model="rule" maxlength="1000" type="textarea" autosize aria-label="评审业务口径"/>
          <el-input v-if="useCheck" v-model="check" maxlength="1000" type="textarea" autosize aria-label="评审开发自测"/>
          <details v-else-if="view.check" class="check-preview">
            <summary>查看建议的自测步骤</summary>
            <small>{{view.check}}</small>
          </details>
        </template>
        <h3>{{focus?'受影响的场景和用例':'旧版用例与本版建议'}}</h3>
        <small v-if="scopeChecks" class="notice">
          {{scopeChecks}} 项需分开核对，未预填改写。{{filter==="suggested"?"选「全部」查看原因。":""}}
        </small>
        <small v-else>按原文和共同条件提示，仍需人工判断。未选择的内容保持原样。</small>
        <small v-if="view.skipped" class="notice">有 {{view.skipped}} 条用例存在冲突或内容无法安全展示，请回用例页核对。</small>
        <div class="line version" v-if="!focus">
          <span>{{statistics}}</span>
          <el-button v-if="keeps.length && !locked" plain type="primary" @click="chooseKeeps">选中可沿用项（{{keeps.length}}）</el-button>
        </div>
        <div class="line filters" v-if="view.rows.length>3">
          <button v-for="(name,k) in filters" :key="k" type="button" :aria-pressed="filter===k"
            @click="filter=k">{{name}} {{count(k)}}</button>
        </div>
        <ImpactChoice v-for="row in shown" :key="row.key" :row="row" v-model="picks[row.key]" :readonly="locked"/>
        <p v-if="!shown.length">此范围没有条目。</p>
      </fieldset>
      <div class="bar" v-if="!locked">
        <p v-if="error || issue" class="problem">{{error || issue}}</p>
        <small v-else-if="caseCount">将更新 {{caseCount}} 条用例并留存旧版，仍需复核。</small>
        <small v-else>只更新所选内容，保留原用例和审核状态。</small>
        <el-button type="primary" :disabled="!total || !!issue" :loading="saving" @click="submit">
          确认采纳{{total?'（'+total+'）':''}}
        </el-button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import {computed, onMounted, reactive, ref} from "vue";
import {ElMessageBox} from "element-plus";
import {decisionNames,previewImpact, confirmImpact, type Draft, type ImpactReport, type Selection, type ImpactRow} from "@/api/preparation";
import {availableKeeps, matchesDraft, validation} from "@/utils/impactChoice";
import ImpactChoice from "./ImpactChoice.vue";
import RelatedRequirementChecks from "./RelatedRequirementChecks.vue";

const props=defineProps<{draft:Draft;focus:number}>();
const emit=defineEmits<{back:[];saved:[draft:Draft]}>();
const view=ref<ImpactReport>(), loading=ref(true), saving=ref(false), error=ref("");
const rule=ref(""), check=ref(""), useRule=ref(false), useCheck=ref(false), resolve=ref(false);
const picks=reactive<Record<string,Selection>>({});
const selected=computed(()=>Object.values(picks).filter(Boolean));
const caseCount=computed(()=>selected.value.filter(item=>item.write_case).length);
const total=computed(()=>selected.value.length+Number(useRule.value)+Number(useCheck.value)+Number(resolve.value));
const locked=computed(()=>!!(view.value?.read_only || view.value?.blocked));
const taskStatus=computed(()=>({open:"待处理",resolved:"已解决",closed:"已忽略"}[view.value?.clarification?.status] || "待核对"));
const issue=computed(()=>useRule.value && !rule.value.trim()?"请填写业务口径。":
  useCheck.value && !check.value.trim()?"请填写自测内容。":validation(selected.value));
const keeps=computed(()=>availableKeeps(view.value?.rows || [],picks));
function chooseKeeps(){
  for(const item of keeps.value.slice(0,50-selected.value.length))picks[item.key]=item;
}
const statistics=computed(()=>Object.entries(decisionNames).map(([key,label])=>{
  const n=view.value?.rows.filter(row=>row.action===key).length;
  return n?label+" "+n:"";
}).filter(Boolean).join(" · "));
const filters={all:"全部",suggested:"有建议",selected:"已选"};
const filter=ref<keyof typeof filters>("all");
function match(row:ImpactRow,key:string) {
  return key==="all" || (key==="selected"?!!picks[row.key]:row.action!=="review");
}
function count(key:string){return view.value?.rows.filter(row=>match(row,key)).length || 0;}
const shown=computed(()=>view.value?.rows.filter(row=>match(row,filter.value)) || []);
const scopeChecks=computed(()=>view.value?.rows.filter(row=>row.scope_check).length || 0);
function toggleBoth(){
  const next=!(useRule.value && useCheck.value);
  useRule.value=useCheck.value=next;
}
function explain(e:any){
  const detail=e?.response?.data?.detail;
  return typeof detail==="string"?detail:"未能核对本次结果，请返回并重新打开准备单核实，避免重复提交。";
}
onMounted(async()=>{
  try{
    const result=await previewImpact(props.draft,props.focus);
    if(!matchesDraft(result,props.draft,props.focus)){
      error.value="当前版本已变化，请返回并重新打开准备单。";
      return;
    }
    view.value=result;
    if(result.rows.length>3 && result.rows.some(row=>row.action==="review") &&
       result.rows.some(row=>row.action!=="review"))filter.value="suggested";
    rule.value=result.rule;
    check.value=result.check;
  }catch(e){error.value=explain(e);}
  finally{loading.value=false;}
});
async function submit(){
  const data=view.value;
  if(!data || saving.value || locked.value || issue.value || !total.value)return;
  saving.value=true;
  error.value="";
  try{
    const draft=await confirmImpact(data,{
      rule:useRule.value?rule.value:"",check:useCheck.value?check.value:"",
      resolve:resolve.value,choices:selected.value
    });
    if(draft.id!==data.id || draft.project_id!==data.project_id || draft.revision!==data.revision+1 || !draft.edit_token)throw Error();
    emit("saved",draft);
  }catch(e){error.value=explain(e);}
  finally{saving.value=false;}
}
async function discard(){
  if(saving.value)return false;
  if(!total.value)return true;
  return ElMessageBox.confirm("未采纳的选择会丢失，已保存的准备单仍在。","离开影响清单？",{
    confirmButtonText:"离开清单",cancelButtonText:"继续核对"
  }).then(()=>true,()=>false);
}
async function back(){if(await discard())emit("back");}
defineExpose({discard,dirty:computed(()=>!!total.value)});
</script>

<style scoped>
.impact {overflow-wrap:anywhere}
.line,.bar {display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.line b {flex:1;min-width:120px}
.source {padding:12px 16px;background:var(--app-fill);margin:16px 0 12px;border-radius:8px}
.rule {padding:8px 0;border-bottom:1px solid var(--app-border)}
summary {cursor:pointer;color:var(--app-brand);margin-bottom:10px}
small {display:block;color:var(--app-text-secondary);font-size:13px;line-height:1.65}
h3 {font-size:16px;margin:14px 0 6px}
p {margin:6px 0;white-space:pre-wrap}
fieldset {padding:0;border:0;min-inline-size:0;margin:0}
.notice {color:var(--app-warning-text)}
.problem {color:var(--app-danger-text);margin:4px 0}
.version {font-size:13px;margin:12px 0;justify-content:space-between}
.filters {margin:10px 0 4px}
.filters button {font:inherit;font-size:13px;border:none;border-radius:6px;padding:6px 10px;background:var(--app-fill);color:var(--app-text-primary);cursor:pointer}
.filters button[aria-pressed=true] {background:var(--el-color-primary-light-9);color:var(--app-brand);font-weight:600}
.bar {position:sticky;bottom:-20px;background:var(--app-card-bg);border-top:1px solid var(--app-border);padding:12px 0;justify-content:space-between;z-index:4}
.bar small,.bar p {flex:1;min-width:116px;font-size:13px}
.el-checkbox {display:flex;white-space:normal;margin:5px 0;height:auto;min-height:30px}
.options {gap:2px 18px}
.options .el-checkbox {margin:0;min-height:34px}
.check-preview {font-size:13px;margin-top:4px}
.check-preview summary {margin-bottom:4px}
:deep(.el-checkbox__label) {line-height:1.55}
@supports(field-sizing:content){:deep(.el-textarea__inner){field-sizing:content;height:auto!important;min-height:34px!important;resize:none}}
@media(max-width:768px){
  .bar {bottom:-16px}
  .source {padding:9px 12px;margin:10px 0}
  .options {gap:2px 12px}
  .filters {gap:5px}
  .filters button {padding:7px}
}
</style>
