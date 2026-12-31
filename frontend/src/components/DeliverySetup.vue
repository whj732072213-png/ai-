<template>
  <section v-loading="busy" class="setup" aria-label="确认报告范围">
    <template v-if="!draft">
      <div class="step-head">
        <h3>1　选择本次要验证的内容</h3>
        <el-button link type="primary" @click="refresh()">更新来源</el-button>
      </div>
      <p>只统计你选中的来源。请用脱敏简称，不填真实单号、账号或链接。</p>
      <div class="source">
        <div class="step-head"><b>人工核验单</b><el-button type="primary" link @click="$emit('sheet',sheet?.id)">查看或新建核验单</el-button></div>
        <p v-if="sheet">已选 #{{sheet.id}} {{sheet.title}} · {{sheet.summary.total}} 项
          <el-button link @click="sheet=undefined">移除核验单</el-button></p>
        <el-select :model-value="sheet?.id" clearable aria-label="选择人工核验单" placeholder="可选 · 选单后带入构建和环境"
          @change="selectSheet">
          <el-option v-for="s in sheets" :key="s.id" :value="s.id" :label="'#'+s.id+' '+s.title+' · '+s.environment+' · '+s.build" />
        </el-select>
        <el-pagination v-if="total>10" small layout="prev, pager, next" :pager-count="5" :page-size="10"
          :total="total" :current-page="page" @current-change="loadSheets" />
      </div>
      <div class="source">
        <div class="step-head"><b>接口版本核验</b><el-button link type="primary" @click="$emit('candidate')">查看或新建清单</el-button></div>
        <el-checkbox v-if="api" v-model="includeApi" @change="includeCandidate">使用本标签页清单 · {{api.build}} · 环境 #{{api.environment_id}} · {{api.case_ids.length}} 项</el-checkbox>
        <p v-else>本标签页没有已冻结的接口清单。普通接口回归记录不计入。</p>
      </div>
      <div class="source">
        <b>Web 回归</b>
        <div class="grid">
          <WebAssetSelect :key="'suite-' + refreshId" v-model="suiteId" kind="suite" :project="pid"
            placeholder="可选 · 选择套件" @picked="pickSuite" />
          <WebAssetSelect :key="'env-' + refreshId" v-model="environmentId" kind="environment"
            :project="suiteId ? pid : null" :disabled="!suiteId" :placeholder="suiteId ? '选择执行环境' : '先选择套件'"
            @picked="item => verifiedEnvironment = item?.id" />
        </div>
        <p>按套件的前置、主体、后置执行，先检查范围，冻结后再单独确认执行。</p>
      </div>
      <label>尚无证据的补测项（可选）<el-input v-model="pending" type="textarea" :autosize="{minRows:2,maxRows:6}"
        aria-label="待补测行为" placeholder="一行一项，例如 断网后重试退款。冻结后保留为待补证。" maxlength="8050" /></label>
      <div class="grid">
        <label>构建号<el-input v-model.trim="build" aria-label="报告构建号" :readonly="!!sheet" placeholder="例如 RC-12" maxlength="120" /></label>
        <label>部署环境<el-input v-model.trim="environment" aria-label="报告环境" :readonly="!!sheet" placeholder="例如 集成测试" maxlength="120" /></label>
      </div>
      <label>范围确认人<el-input v-model.trim="owner" aria-label="范围确认人" maxlength="80" /></label>
      <p v-if="conflict" class="warning" role="alert">{{conflict}}</p>
      <div class="step-head"><span>{{ready?'下一步可合并同一业务行为':'选择至少一项来源，填写构建、环境和确认人'}}</span>
        <el-button type="primary" :disabled="!ready" @click="preview">检查本次范围</el-button></div>
    </template>
    <template v-else>
      <div class="step-head">
        <h3>2　核对来源与业务行为</h3>
        <el-button link type="primary" @click="back">修改范围</el-button>
      </div>
      <strong>{{build}} · {{environment}} · {{owner}}</strong>
      <div v-for="t in draft.targets" :key="t.kind">{{targetText(t)}}</div>
      <p>同名不会自动合并。勾选验证同一行为的多条证据，合并后需全部通过。重复场景的各次执行仍逐一核对。</p>
      <div v-for="(group,i) in groups" :key="group.label" class="source">
        <div class="step-head"><b>{{group.label}}</b><el-button link type="primary" @click="groups.splice(i,1);confirmed=false">拆开</el-button></div>
        <span>{{group.keys.map(k=>sourceText(byKey.get(k)!)).join('、')}}</span>
      </div>
      <el-input v-if="remaining.length>6" clearable v-model="query" aria-label="搜索未分组来源" placeholder="按编号、类型或标题查找" />
      <el-checkbox-group v-if="remaining.length" v-model="checked" class="members" aria-label="选择同一业务行为的证据">
        <el-checkbox v-for="m in filtered" :key="m.key" :value="m.key" :class="{warning:m.writes || m.skipped}">
          {{sourceText(m)}}　{{m.label}}
        </el-checkbox>
        <p v-if="!filtered.length">没有匹配的来源，请调整搜索条件。</p>
      </el-checkbox-group>
      <div v-if="remaining.length>1" class="step-head">
        <el-input v-model.trim="groupName" aria-label="业务行为名称" maxlength="160" placeholder="合并时填写业务行为名称" />
        <el-button :disabled="checked.length<2 || !groupName" @click="combine">合并所选（{{checked.length}}）</el-button>
      </div>
      <p v-if="checked.length || groupName">请先合并所选或<el-button link type="primary" @click="clear">取消选择</el-button>，避免漏掉分组。</p>
      <strong>{{draft.members.length}} 项来源 · 按 {{remaining.length+groups.length}} 项业务行为统计</strong>
      <p v-if="draft.members.some(m=>m.skipped)" class="warning">有场景将跳过，对应行为不能计为通过。</p>
      <el-checkbox v-model="confirmed">已核对以上来源、部署与构建一致，确认补测项和分组</el-checkbox>
      <div class="step-head"><span>冻结不会立即执行。清单保存在本标签页，服务重启后需重新冻结。</span>
        <el-button type="primary" :disabled="!confirmed || !!checked.length || !!groupName" @click="freeze">冻结本次范围</el-button></div>
    </template>
    <p v-if="error" class="warning" role="alert">{{error}}</p>
  </section>
</template>
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { listSheets, type Brief } from "@/api/worksheets";
import WebAssetSelect from "./WebAssetSelect.vue";
import type { E2ESuiteChoice } from "@/api/e2e";
import type { CandidatePlan } from "@/api/reports";
import { freezeDelivery,previewDelivery,type DeliveryPlan,type DeliveryScope,type Draft,type Group } from "@/api/delivery";
import { readCandidate } from "@/utils/apiSelection";
import { sourceText,targetText,storeDelivery } from "@/utils/delivery";
const props=defineProps<{projectId:number}>();
const emit=defineEmits<{ready:[plan:DeliveryPlan];sheet:[id?:number];candidate:[]}>();
const busy=ref(false),error=ref("");
const sheets=ref<Brief[]>([]),sheet=ref<Brief>(),page=ref(1),total=ref(0);
const refreshId=ref(0),suiteId=ref<number|null>(null),environmentId=ref<number|null>(null);
const verifiedSuite=ref<number>(),verifiedEnvironment=ref<number>();
const api=ref<CandidatePlan|null>(null),includeApi=ref(false);
function pickSuite(item?: E2ESuiteChoice) {
  verifiedSuite.value=item?.id;
  if (!item || suiteId.value!==item.id) {
    environmentId.value=null;
    verifiedEnvironment.value=undefined;
  }
}
const build=ref(""),environment=ref(""),owner=ref(""),pending=ref("");
const draft=ref<Draft>(),groups=ref<Group[]>([]),checked=ref<string[]>([]),confirmed=ref(false);
const query=ref(""),groupName=ref("");
let current:DeliveryScope|undefined,alive=true;
const pid=props.projectId;
const conflict=computed(()=>includeApi.value && api.value?.build!==build.value?"接口清单构建号不一致，请调整来源。":
  suiteId.value && !environmentId.value?"请为套件选择 Web 环境。":
  suiteId.value && (suiteId.value!==verifiedSuite.value || environmentId.value!==verifiedEnvironment.value)
    ?"请先核对套件和环境是否可用。":"");
const ready=computed(()=>!busy.value && !conflict.value && build.value && environment.value && owner.value &&
  !!(sheet.value || includeApi.value || suiteId.value || pending.value.trim()));
const byKey=computed(()=>new Map(draft.value?.members.map(m=>[m.key,m])));
const remaining=computed(()=>{
  const keys=new Set(groups.value.flatMap(g=>g.keys));
  return (draft.value?.members||[]).filter(m=>!keys.has(m.key));
});
const filtered=computed(()=>remaining.value.filter(m=>remaining.value.length<=6 ||
  (sourceText(m)+m.label).toLowerCase().includes(query.value.trim().toLowerCase())));
async function perform(job:()=>Promise<void>) {
  if(busy.value || !alive) return;
  busy.value=true; error.value="";
  try {await job();}
  catch(e:any){error.value=e?.response?.data?.detail || "无法读取或保存范围，请检查本机服务和标签页存储后重试。";}
  finally{busy.value=false;}
}
async function sheetsAt(next:number) {
  const rows=await listSheets(pid,next);
  sheets.value=rows.items.filter(s=>s.project_id===pid); total.value=rows.total; page.value=next;
}
const loadSheets=(n:number)=>perform(()=>sheetsAt(n));
function selectSheet(id?:number) {
  const match=sheets.value.find(s=>s.id===id);
  sheet.value=match;
  if(match) {
    build.value=match.build; environment.value=match.environment;
    if(!owner.value) owner.value=match.owner;
  }
}
function includeCandidate() {
  if(!includeApi.value || !api.value) return;
  if(!build.value) build.value=api.value.build;
  if(!owner.value) owner.value=api.value.owner;
}
function refresh(reload=true) {
  if(draft.value) return;
  const candidate=readCandidate(pid);
  if(candidate?.plan_id!==api.value?.plan_id) includeApi.value=false;
  api.value=candidate;
  if (reload) {
    verifiedSuite.value=undefined;
    verifiedEnvironment.value=undefined;
    refreshId.value++;
  }
  return perform(()=>sheetsAt(1));
}
function preview() {
  if(!ready.value) return;
  return perform(async()=>{
    const scope={project_id:pid,build:build.value,environment:environment.value,owner:owner.value,
      pending:pending.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean),sheet_id:sheet.value?.id,
      api:includeApi.value?api.value:null,web_suite_id:suiteId.value||null,web_environment_id:environmentId.value||null};
    const result=await previewDelivery(scope);
    if(!alive) return;
    current=scope; draft.value=result;
    emitStep();
  });
}
function emitStep(){document.querySelector(".delivery-panel .el-drawer__body")?.scrollTo(0,0);}
function clear(){checked.value=[];groupName.value="";error.value="";query.value="";}
function combine() {
  if(!groupName.value || checked.value.length<2) return;
  if(groups.value.some(g=>g.label===groupName.value)){error.value="请区分不同的业务行为名称";return;}
  groups.value.push({label:groupName.value,keys:remaining.value.filter(m=>checked.value.includes(m.key)).map(m=>m.key)});
  confirmed.value=false;clear();
}
function back(){draft.value=undefined;groups.value=[];confirmed.value=false;clear();emitStep();}
function freeze() {
  if(!draft.value || !confirmed.value || checked.value.length || groupName.value || !current) return;
  const scope=current,key=draft.value.review_key;
  return perform(async()=>{
    const {plan}=await freezeDelivery(scope,key,groups.value,true);
    if(!alive || plan.scope.project_id!==pid || plan.review_key!==key) throw Error();
    storeDelivery(sessionStorage,plan);
    emit("ready",plan);
  });
}
defineExpose({refresh,busy});
onMounted(()=>refresh(false));
onUnmounted(()=>{alive=false;});
</script>
<style scoped>
.setup,.source,.members{display:grid;gap:12px;min-width:0}
.step-head{display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;gap:8px 14px}
.step-head .el-input{flex:1 1 190px}
.step-head>span{flex:1 1 200px;font-size:13px;color:var(--app-text-secondary)}
.source{padding:12px 14px;gap:8px;border-radius:9px;border:1px solid var(--el-border-color-light)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
label{display:grid;gap:4px}
h3,p{margin:0}
p{color:var(--app-text-secondary);font-size:13px}
.warning,.warning :deep(.el-checkbox__label){color:var(--el-color-warning-dark-2)}
.members{max-height:34vh;overflow:auto;gap:2px;border-block:1px solid var(--el-border-color-light);padding:8px 0}
.setup :deep(.el-checkbox){display:flex;height:auto;min-height:32px;white-space:normal;margin:0;line-height:1.5}
.setup :deep(.el-checkbox__label){line-height:1.6;overflow-wrap:anywhere}
.setup>*{min-width:0}
@media(max-width:560px){.grid{grid-template-columns:1fr}.source{padding:9px}.step-head>span{flex-basis:100%}}
</style>
