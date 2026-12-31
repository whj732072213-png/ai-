<template>
  <el-drawer v-model="visible" title="失败排查" size="min(650px, 97vw)" append-to-body
    class="failure-panel" destroy-on-close :close-on-click-modal="false" @close="cancel">
    <div v-if="refId" class="triage">
      <div class="line">
        <strong>{{kind==="api"?"接口结果":"Web 步骤记录"}} #{{refId.result_id}} · 执行 #{{runId}}</strong>
        <el-button link type="primary" :disabled="busy" @click="read()">重新核对</el-button>
      </div>
      <p v-if="error" class="warning" role="alert">{{error}}</p>
      <p v-if="busy" role="status">{{progress}}</p>
      <template v-if="info">
        <section class="local" aria-label="本机排查">
          <h3>{{info.title}}</h3>
          <div v-for="fact in info.facts" :key="fact">{{fact}}</div>
          <ol><li v-for="item in info.checks" :key="item">{{item}}</li></ol>
          <p>本机按执行时的记录给出核对顺序。只有人工确认后才关联缺陷。</p>
          <div class="line">
            <el-button :disabled="busy" plain type="primary" @click="read(true)">请 AI 分析本条</el-button>
            <span>可选，仅发送上方编号、状态与错误码</span>
          </div>
          <div v-if="info.model" class="analysis">
            <strong>AI 推测 · 仍需核实</strong>
            <p>{{info.model.summary}}</p>
            <ul><li v-for="v in info.model.possible_causes" :key="v">{{v}}</li></ul>
            <div>{{info.model.recommendation}}</div>
          </div>
          <p v-if="info.degraded" role="status">AI 暂不可用，已保留本机证据与排查步骤。</p>
        </section>
        <section v-if="info.locator?.available || ['E2E_001','E2E_002'].includes(info.code)" aria-label="定位器修复建议">
          <h3>定位器修复建议</h3>
          <template v-if="info.locator?.available">
            <div>原目标　{{locatorText(info.locator.old)}}</div>
            <p>仅核对隔离环境 #{{info.environment_id}} 的静态页面，不运行页面脚本，不登录或点击。动态生成的控件请在场景中手动核对。</p>
            <el-button type="primary" plain :disabled="busy" @click="probe()">检查页面并找候选</el-button>
            <template v-if="choices">
              <p>原目标匹配 {{count}} 个。{{choices.length?"核对候选的业务含义后再验证。":"没有足够相近的候选，请在场景中手动核对。"}}</p>
              <div v-for="candidate in choices" :key="candidate.seal" class="line option">
                <span>{{locatorText(candidate.target)}}</span>
                <el-button link type="primary" :disabled="busy" @click="probe(candidate)">重新验证此候选</el-button>
              </div>
            </template>
            <div v-if="repair" class="checked">
              <b>唯一且可见 · {{locatorText(repair.target)}}</b>
              <p>本次浏览器重新读取了页面。仅能确认控件匹配情况，建议 15 分钟内带入编辑器核对。</p>
              <el-button type="primary" :disabled="busy" @click="goRepair">去编辑器预览</el-button>
            </div>
          </template>
          <p v-else>{{info.locator?.reason || "请在场景中核对定位与前置步骤。"}}</p>
        </section>
        <section aria-label="同类历史与缺陷">
          <div class="line"><h3>同类历史与缺陷</h3>
            <span>{{info.history.length}} 条参考</span></div>
          <p v-if="!info.active">未归属或已归档的执行不推荐历史，也不能新增缺陷关联。</p>
          <template v-else>
            <p>{{kind==="api"?"同项目、同用例，按执行方式、状态码和断言差异查找。顺序链还要匹配步骤和调用次数。":"同一项目和场景，按阶段、步骤、轮次、子步骤、动作和错误码查找。"}}当前关联的缺陷编号仅供核对，不能据此认定同一问题。</p>
            <p v-if="info.limited">仅检索最近 100 条候选，最多显示 8 条，优先展示有人工关联的记录。</p>
            <p v-if="!info.history.length">没有可核对的同类历史。缺少错误码或证据不全时不猜测。</p>
            <article v-for="item in info.history" :key="item.result_id">
              <div class="line">
                <b v-if="item.defect">人工关联 · {{item.defect}}</b>
                <span v-else>历史失败 · 未关联缺陷</span>
                <router-link v-if="sourceUrl(refId,item,origin)" :to="sourceUrl(refId,item,origin)!" @click="visible=false">
                  执行 #{{item.run_id}} · {{kind==="api"?"结果":"步骤记录"}} #{{item.result_id}}
                </router-link>
              </div>
              <div class="line">
                <small>{{item.version?'v'+item.version:'版本未知'}}{{item.version!==info.version?' · 版本不同':''}} · 环境 {{item.environment_id?'#'+item.environment_id:'未知'}}{{item.environment_id!==info.environment_id?' · 环境不同':''}}</small>
                <el-button v-if="item.defect && item.defect!==info.defect && info.asset_id" link type="primary" :disabled="busy" @click="beginLink(item.defect)">带入编号核对</el-button>
              </div>
            </article>
          </template>
        </section>
        <section v-if="info.active && info.asset_id" aria-label="人工关联缺陷">
          <div class="line">
            <h3>{{info.defect?'已关联 '+info.defect:'本条尚未关联缺陷'}}</h3>
            <el-button link type="primary" :disabled="busy" @click="beginLink('')">{{info.defect?"更改编号":"关联已有缺陷"}}</el-button>
          </div>
          <el-button v-if="info.defect && !editing" link type="danger" :disabled="busy" @click="beginLink(null)">撤销关联</el-button>
          <form v-if="editing" @submit.prevent="saveLink">
            <p>{{unlink?'只撤销本条的人工关联，保留审核记录。':'先在原缺陷系统核实。只存脱敏编号和复核人，不会向外部系统发送信息。'}}</p>
            <div class="form-grid">
              <label v-if="!unlink">缺陷编号<el-input v-model.trim="defect" aria-label="缺陷编号" :disabled="busy" maxlength="40" placeholder="例如 QA-37" /></label>
              <label>复核人<el-input v-model.trim="reviewer" aria-label="缺陷复核人" :disabled="busy" maxlength="40" placeholder="填写人员代号" /></label>
            </div>
            <el-checkbox v-model="confirmed" :disabled="busy">{{unlink?"确认撤销当前关联":"已核实本条证据与该缺陷一致"}}</el-checkbox>
            <div class="buttons">
              <el-button type="primary" native-type="submit" :disabled="busy || !confirmed || !reviewer || (!unlink && !defect)">{{unlink?"确认撤销":"保存关联"}}</el-button>
              <el-button :disabled="busy" @click="editing=false">取消</el-button>
            </div>
          </form>
        </section>
      </template>
    </div>
  </el-drawer>
</template>
<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { reviewOrigin } from "@/utils/reviewOrigin";
import { ElMessage, ElMessageBox } from "element-plus";
import { inspectFailure,linkDefect,probeFailure,type FailureRef,type Inspection,type LocatorChoice,type Repair } from "@/api/failureTriage";
import { keepPreview,locatorText,matchFailure,sameRef,sameTarget,sourceUrl } from "@/utils/failureTriage";

const props=defineProps<{kind:"api"|"web";project?:number|null;runId:number}>();
const router=useRouter(),route=useRoute();
const origin=computed(()=>reviewOrigin(route.query,props.project??-1));
const visible=ref(false),progress=ref(""),error=ref(""),busy=computed(()=>!!progress.value);
const refId=ref<FailureRef>(),info=ref<Inspection>(),repair=ref<Repair>(),choices=ref<LocatorChoice[]>(),count=ref(0);
const editing=ref(false),defect=ref(""),unlink=ref(false),reviewer=ref(""),confirmed=ref(false);
let seq=0;
function resetActions(){
  choices.value=repair.value=undefined; editing.value=false;confirmed.value=false;reviewer.value=defect.value="";
}
function cancel(){
  seq++;visible.value=false;progress.value=error.value="";info.value=refId.value=undefined;resetActions();
}
function open(result_id:number) {
  if(!Number.isSafeInteger(result_id)||result_id<1) return;
  cancel();
  refId.value={kind:props.kind,project_id:props.project??-1,run_id:props.runId,result_id};
  visible.value=true;void read();
}
defineExpose({open});
watch(()=>[props.runId,props.project],cancel);
onUnmounted(cancel);
function hint(err:any){
  const detail=err?.response?.data?.detail;
  error.value=typeof detail==="string"?detail:"无法核对本条结果，请刷新原始记录后重试。";
  void nextTick(()=>document.querySelector(".failure-panel .warning")?.scrollIntoView({block:"center"}));
}
async function read(model=false) {
  const target=refId.value;
  if(!target || busy.value) return;
  const token=++seq;
  progress.value=model?"正在请求 AI 分析…":"正在核对本机记录…";error.value="";
  if(!model){info.value=undefined;resetActions();}
  try{
    const data=await inspectFailure(target,model);
    if(token!==seq) return;
    if(!matchFailure(target,data)){info.value=undefined;throw Error();}
    if(data.revision!==info.value?.revision || data.locator?.source!==info.value?.locator?.source)resetActions();
    info.value=data;
  }catch(e){if(token===seq)hint(e);}
  finally{if(token===seq)progress.value="";}
}
function beginLink(code:string|null) {
  confirmed.value=false;editing.value=true;unlink.value=code===null;defect.value=code||"";error.value="";
  void nextTick(()=>document.querySelector<HTMLElement>(".failure-panel form input")?.focus());
}
watch([defect,reviewer],()=>{confirmed.value=false;});
async function saveLink(){
  const target=refId.value,detail=info.value;
  if(!target || !detail || !confirmed.value || !reviewer.value || busy.value || !editing.value) return;
  const code=unlink.value?null:defect.value.toUpperCase();
  if(!unlink.value && !code) return;
  const token=++seq;progress.value="正在保存关联记录…";error.value="";
  try{
    const r=await linkDefect(target,code,reviewer.value,detail.revision);
    if(token!==seq) return;
    if(!sameRef(target,r) || r.revision<=detail.revision || r.defect!==code)throw Error();
    detail.revision=r.revision;detail.defect=r.defect;editing.value=false;confirmed.value=false;
    ElMessage.success(code?"已保存人工关联":"已撤销本条关联");
  }catch(e){if(token===seq){confirmed.value=false;hint(e);}}
  finally{if(token===seq)progress.value="";}
}
async function probe(choice?:LocatorChoice) {
  const target=refId.value,detail=info.value,source=detail?.locator?.source;
  if(!target || !detail || !source || busy.value) return;
  const token=++seq;
  try{
    await ElMessageBox.confirm("只读打开原隔离环境 #"+detail.environment_id+" 的静态页面及同源样式等资源。不运行页面脚本，不提交表单或修改资产。请自行核对控件含义。",choice?"重新验证所选目标":"确认检查页面",
      {confirmButtonText:"确认检查",cancelButtonText:"取消"});
  }catch{return;}
  if(token!==seq || !visible.value || busy.value) return;
  progress.value="正在隔离浏览器中核对原页面与目标…";error.value="";repair.value=undefined;
  if(!choice)choices.value=undefined;
  try{
    const result=await probeFailure(target,source,choice);
    if(token!==seq)return;
    if(choice){
      const p=result.preview;
      if(!p || p.source!==source || !sameRef(target,p.ref) || p.scenario_id!==detail.asset_id ||
         p.step_index+1!==detail.step || p.version!==detail.version || p.action!==detail.action ||
         !sameTarget(p.target,choice.target) || !sameTarget(p.old,detail.locator?.old))throw Error();
      repair.value=p;
      void nextTick(()=>document.querySelector(".failure-panel .checked")?.scrollIntoView({block:"center"}));
    }else{
      if(result.result_id!==target.result_id || !Array.isArray(result.choices) || result.choices.some(c=>c.source!==source)) throw Error();
      choices.value=result.choices;count.value=result.count??0;
    }
  }catch(e){if(token===seq){choices.value=undefined;hint(e);}}
  finally{if(token===seq)progress.value="";}
}
function goRepair(){
  const proposal=repair.value;
  if(!proposal || !refId.value || !sameRef(proposal.ref,refId.value) || busy.value) return;
  try {
    const repair=keepPreview(sessionStorage,proposal);
    void router.push({path:"/e2e/scenarios",query:{...origin.value,project_id:proposal.ref.project_id,scenario_id:proposal.scenario_id,
      check_env:proposal.environment_id,repair}});
  } catch {error.value="当前标签页无法保存预览，请检查浏览器存储后重试。";}
}
</script>
<style scoped>
.triage,.triage section,.analysis,.checked,form{display:grid;min-width:0;gap:10px}
.triage{gap:18px;font-size:14px;line-height:1.6;color:var(--app-text-primary);overflow-wrap:anywhere}
.triage>*{min-width:0}
.line,.buttons{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap}
.line{justify-content:space-between}
.triage .el-button{margin:0;justify-self:start}
.local,.checked,.analysis{border-radius:10px;background:var(--el-color-primary-light-9);padding:14px}
.checked,.analysis{background:var(--el-fill-color-light)}
h3,p,ol,ul{margin:0}
h3{font-size:16px}
ol,ul{padding-left:20px}
p,span,small{color:var(--app-text-secondary);font-size:13px}
a{color:var(--el-color-primary);font-size:13px}
article,.option{border:1px solid var(--el-border-color);padding:9px 12px;border-radius:8px}
.warning{color:var(--el-color-danger-dark-2);background:var(--el-color-danger-light-9);padding:10px}
.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
:global(.failure-panel .el-drawer__header){margin-bottom:0}
@media(max-width:540px){.form-grid{grid-template-columns:1fr}.local{padding:10px}:global(.failure-panel .el-drawer__body){padding-inline:12px}}
</style>
