<template>
  <el-button :disabled="!project" :title="project?'核对构建、执行和待补测项':'请先选择具体项目'" @click="open">本次测试报告</el-button>
  <el-drawer v-model="visible" title="本次测试报告" class="delivery-panel" append-to-body
    size="min(760px, 97vw)" :close-on-click-modal="false" :before-close="close">
    <div class="delivery-body" v-if="project">
      <div class="between">
        <strong>{{project.name}} · 项目 #{{project.id}}</strong>
        <el-button v-if="plan" :disabled="busy" link type="primary" @click="reset">重新选定范围</el-button>
      </div>
      <p v-if="error" class="problem" role="alert">{{error}}</p>
      <DeliverySetup v-if="!plan" ref="setup" :project-id="project.id" @ready="ready" @sheet="id=>emit('sheet',id)" @candidate="emit('candidate')" />
      <template v-else>
        <div class="overview">
          <div class="between">
            <h3>{{plan.scope.build}} · {{plan.scope.environment}}</h3>
            <span>确认人 {{plan.scope.owner}} · 范围 {{plan.plan_id.slice(0,8)}}</span>
          </div>
          <div v-for="t in plan.targets" :key="t.kind">{{targetText(t)}}</div>
          <p>{{plan.members.length}} 项来源 · {{displayTime(plan.frozen_at)}} 冻结。本标签页关闭或服务重启前请下载报告。</p>
          <details>
            <summary>查看冻结明细与写入风险</summary>
            <ul><li v-for="m in plan.members" :key="m.key">{{sourceText(m)}} · {{m.label}}</li></ul>
          </details>
          <div class="actions">
            <el-button v-if="plan.scope.sheet_id" plain :disabled="busy || !verified" @click="goSheet">填写人工核验单</el-button>
            <el-button v-if="plan.scope.api" plain :disabled="busy || !verified" @click="goApi">带清单去接口回归</el-button>
            <el-button v-if="plan.scope.web_suite_id" plain :disabled="busy || !verified || observed!==plan.scope.build" @click="runWeb">执行本次 Web 套件</el-button>
          </div>
          <p v-if="plan.scope.api || plan.scope.web_suite_id">只统计已绑定的执行。普通重跑不会更新本次报告。</p>
          <p v-if="plan.scope.web_suite_id">核实并填写下方现场构建号后，可单独确认 Web 回归。执行后请重新核实。</p>
        </div>
        <div class="verification">
          <div class="grid">
            <label>现场构建号<el-input aria-label="现场构建号" v-model.trim="observed" :disabled="busy" maxlength="120" placeholder="核实部署后填写" /></label>
            <label>复核人<el-input aria-label="本次复核人" v-model.trim="reviewer" :disabled="busy" maxlength="80" placeholder="可先查看缺口" /></label>
          </div>
          <p v-if="observed && observed!==plan.scope.build" class="problem">构建号与冻结范围不一致，请检查部署，无法认定通过。</p>
          <div class="between">
            <el-checkbox v-model="clean" :disabled="busy">已确认数据清理完成或无需清理</el-checkbox>
            <el-button type="primary" :loading="busy" @click="check()">核对本次证据</el-button>
          </div>
        </div>
        <DeliveryResult v-if="result" :report="result" :plan="plan" :busy="busy" @sheet="goSheet" @save="check" />
        <p v-else-if="!busy && !error" role="status">信息已更新，请重新核对本次证据。</p>
        <label v-if="copy" class="backup">浏览器未允许复制，请选中以下文字复制
          <el-input type="textarea" readonly :rows="5" :model-value="copy" @focus="($event.target as HTMLTextAreaElement).select()" />
        </label>
      </template>
    </div>
  </el-drawer>
</template>
<script setup lang="ts">
import { nextTick, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type { Project } from "@/api/projects";
import { assessDelivery,runDelivery,type DeliveryPlan,type DeliveryReport } from "@/api/delivery";
import { readCandidate,saveApiSelection } from "@/utils/apiSelection";
import { assessmentMatches,displayTime,readDelivery,removeDelivery,sourceText,targetText,reportHtml,reportText } from "@/utils/delivery";
import DeliverySetup from "./DeliverySetup.vue";
import DeliveryResult from "./DeliveryResult.vue";

const props=defineProps<{project?:Project}>();
const emit=defineEmits<{sheet:[id?:number];candidate:[]}>();
const route=useRoute(),router=useRouter();
const setup=ref<InstanceType<typeof DeliverySetup>>();
const visible=ref(false),busy=ref(false),verified=ref(false),error=ref(""),copy=ref("");
const observed=ref(""),reviewer=ref(""),clean=ref(false);
const plan=ref<DeliveryPlan|null>(null),result=ref<DeliveryReport>();
let alive=true;
function invalidate(){result.value=undefined;copy.value="";}
watch([observed,reviewer,clean],invalidate,{flush:"sync"});
function open() {
  if(!props.project || busy.value) return;
  try { plan.value=readDelivery(sessionStorage,props.project.id); }
  catch { error.value="本标签页无法保存核验范围，请检查浏览器存储。"; }
  visible.value=true;
  if(plan.value) void ready(plan.value);
  else void setup.value?.refresh();
}
function clearReturn(){
  if(route.path!=="/reports" || !route.query.delivery) return;
  const query={...route.query};
  delete query.delivery;
  void router.replace({query});
}
function close(done:()=>void){
  if(busy.value || setup.value?.busy) { ElMessage.info("正在核对，请稍候");return; }
  clearReturn();done();
}
async function ready(next:DeliveryPlan) {
  plan.value=next;
  observed.value=reviewer.value="";clean.value=false;
  invalidate();verified.value=false;error.value="";
  await nextTick();
  document.querySelector(".delivery-panel .el-drawer__body")?.scrollTo(0,0);
  await check();
}
watch(()=>props.project?.id,pid=>{
  if(pid && route.query.delivery && String(pid)===route.query.project_id) {
    let saved;
    try {saved=readDelivery(sessionStorage,pid);}
    catch {saved=null;}
    if(!saved || saved.plan_id!==route.query.delivery) {
      ElMessage.warning("当前标签页没有这份范围，请从本次测试报告重新查看。");
      clearReturn();return;
    }
    open();
  }
},{immediate:true});
async function reset(){
  if(!plan.value || busy.value) return;
  try {
    await ElMessageBox.confirm("重新选择会移除本标签页中的本次范围。原执行和核验单保留，新范围不能直接使用原 Web 执行。需要留档请先下载报告。","重新选定范围",
      {confirmButtonText:"重新选择",cancelButtonText:"保留当前范围",type:"warning"});
  } catch {return;}
  if(!alive) return;
  try{removeDelivery(sessionStorage,plan.value);}
  catch{error.value="无法更新标签页存储，请检查后重试。";return;}
  plan.value=null;invalidate();error.value="";verified.value=false;clearReturn();
}
function goSheet(){if(plan.value?.scope.sheet_id && verified.value)emit("sheet",plan.value.scope.sheet_id);}
function goApi(){
  const frozen=plan.value;
  if(!verified.value || !frozen?.scope.api) return;
  const {project_id,api}=frozen.scope;
  const active=readCandidate(project_id);
  if(active?.plan_id!==api.plan_id || active.seal!==api.seal) {
    error.value="本标签页的版本核验清单已更换或失效。请核对新清单并重新选定范围。";return;
  }
  try {
    const selection_ref=saveApiSelection(project_id,api.case_ids,api.plan_id);
    void router.push({path:"/executions",query:{project_id,environment_id:api.environment_id,selection_ref,candidate:"1",delivery:frozen.plan_id}});
  } catch {error.value="无法交接选例，请检查标签页存储。";}
}
async function runWeb(){
  const frozen=plan.value;
  if(!verified.value || busy.value || !frozen?.scope.web_suite_id || observed.value!==frozen.scope.build) return;
  const web=frozen.members.filter(m=>m.kind==="web");
  const t=frozen.targets.find(t=>t.kind==="web");
  if(!t) return;
  const detail=["构建 "+frozen.scope.build,targetText(t),"套件 #"+frozen.scope.web_suite_id+" · "+web.length+" 个场景",
    web.some(m=>m.writes)?"涉及写入，请核实测试数据与清理方式。":"仍需核对测试环境。",
    web.some(m=>m.skipped)?"存在跳过项，报告将标为证据不足。":""].filter(Boolean).join("　");
  try{await ElMessageBox.confirm(detail,"确认执行 Web 回归",{confirmButtonText:"确认执行",cancelButtonText:"取消",type:"warning"});}
  catch{return;}
  if(!alive || busy.value || frozen!==plan.value || !visible.value || observed.value!==frozen.scope.build) return;
  busy.value=true;error.value="";invalidate();
  try{
    const {run_id}=await runDelivery(frozen,observed.value,true);
    observed.value="";clean.value=false;
    if(!alive || !Number.isSafeInteger(run_id) || run_id<1) throw Error();
    await router.push({path:"/e2e/runs",query:{project_id:frozen.scope.project_id,id:run_id,delivery:frozen.plan_id}});
  }catch(e:any){error.value=e?.response?.data?.detail || "没有收到执行回执，请先核对本次证据与 Web 执行记录，避免重复提交。";}
  finally{busy.value=false;}
}
async function check(mode?:"html"|"todo"|"text"){
  const frozen=plan.value;
  if(!alive || busy.value || !frozen || !visible.value) return;
  const fields={reviewer:reviewer.value,observed_build:observed.value,cleanup_confirmed:clean.value};
  busy.value=true;error.value="";copy.value="";
  try{
    const data=await assessDelivery(frozen,fields);
    if(!alive || frozen!==plan.value) return;
    if(!assessmentMatches(frozen,fields,data)) {
      invalidate();verified.value=false;error.value="返回范围、计数或证据与当前核对不符，已停止展示和导出。请重新核对。";return;
    }
    result.value=data;verified.value=true;
    if(mode==="html"){
      const url=URL.createObjectURL(new Blob([reportHtml(data)],{type:"text/html;charset=utf-8"}));
      const a=document.createElement("a");a.href=url;a.download="测试报告-"+data.project_id+"-"+data.plan_id.slice(0,8)+".html";
      a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);
    }else if(mode){
      const text=reportText(data,mode==="todo");
      try{await navigator.clipboard.writeText(text);ElMessage.success(mode==="text"?"已复制测试报告":"已复制补测清单");}
      catch {copy.value=text;await nextTick();document.querySelector(".delivery-panel .backup")?.scrollIntoView();}
    }
  }catch(e:any){
    invalidate();verified.value=false;
    error.value=e?.response?.data?.detail || "核对未完成，未导出旧结论。请检查本机服务后重试。";
  }finally{busy.value=false;}
}
function refresh(){
  if(!visible.value || !alive) return;
  if(plan.value){clean.value=false;void check();}
  else void setup.value?.refresh();
}
defineExpose({refresh});
onUnmounted(()=>{alive=false;});
</script>
<style scoped>
.delivery-body,.overview,.verification{display:grid;gap:12px;min-width:0;font-size:14px;line-height:1.6;overflow-wrap:anywhere;color:var(--app-text-primary)}
.delivery-body>*,.overview>*,.verification>*{min-width:0}
.overview,.verification{background:var(--el-fill-color-light);border-radius:10px;padding:14px 16px;gap:8px}
.verification{background:var(--el-color-primary-light-9)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.between,.actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.between{justify-content:space-between}
.actions .el-button{margin:0}
span,p{font-size:13px;color:var(--app-text-secondary)}
h3,p{margin:0}
summary{cursor:pointer;color:var(--el-color-primary)}
ul{margin:4px 0;padding-left:18px;max-height:200px;overflow:auto}
.problem{font-size:14px;color:var(--el-color-danger-dark-2);background:var(--el-color-danger-light-9);padding:10px;border-radius:8px}
:global(.delivery-panel .el-drawer__header){margin-bottom:0}
@media(max-width:560px){
  .grid{grid-template-columns:1fr;gap:6px}.overview,.verification{padding:10px}
  :global(.delivery-panel .el-drawer__body){padding-inline:12px}
  .delivery-body :deep(.el-checkbox){height:auto;white-space:normal;line-height:1.6}
  .delivery-body :deep(.el-checkbox__label){line-height:1.6}
}
</style>
