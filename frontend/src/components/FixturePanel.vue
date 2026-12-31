<template>
  <el-button @click="history()" :disabled="busy">数据记录{{live?" · "+live+" 批待清理":""}}</el-button>
  <el-drawer v-model="visible" append-to-body destroy-on-close size="min(720px,100vw)" class="review-drawer fixture-drawer"
    :close-on-click-modal="false" :before-close="close" :title="page?'隔离数据记录':'本机隔离数据'">
    <div class="fixtures" ref="top">
      <div class="line">
        <b>{{projectName(batch?.project_id || plan?.project_id || scope)}}</b>
        <el-button v-if="!page" link type="primary" :disabled="busy" @click="history()">查看数据记录</el-button>
        <el-button v-if="batch" link type="primary" :disabled="busy" @click="open(batch)">刷新状态</el-button>
      </div>
      <p class="explain">只生成本机合成数据。不会操作真实订单或发送请求到业务系统，模拟结果不计入测试通过数。</p>
      <div v-if="error" role="alert" class="error">
        {{error}}
        <el-button link type="primary" :disabled="busy" @click="history()">核对批次</el-button>
      </div>
      <p v-if="busy" role="status">正在核对本机样本…</p>
      <template v-if="page">
        <div class="line">
          <el-checkbox v-model="onlyActive" :disabled="busy" @change="history()">只看待清理（{{page.live}}）</el-checkbox>
          <el-button link type="primary" :disabled="busy" @click="history(page.page)">刷新列表</el-button>
        </div>
        <button type="button" class="batch" v-for="row in page.items" :key="row.id" :disabled="busy" @click="open(row)">
          <span><b>{{row.title}}</b> · {{row.verified?batchStates[row.status]:"清单异常"}}{{row.exclusive?" · 脚本":""}}</span>
          <span v-if="row.source_title">{{row.source_title}}</span>
          <span>{{projectName(row.project_id)}} · 需求 {{row.preparation_id}} · 批次 {{row.id}} · 剩余 {{row.count}} 条</span>
          <small>{{formatDateTime(row.updated_at)}}</small>
        </button>
        <p v-if="!page.items.length">{{onlyActive?'没有待清理的批次。':'没有样本记录。可从已保存的准备单一键准备隔离数据。'}}</p>
        <el-pagination v-if="page.total>page.size" small :total="page.total" :current-page="page.page"
          :page-size="page.size" layout="prev, pager, next" :pager-count="5" @current-change="history"/>
      </template>
      <FixtureDetail v-else-if="batch" :key="batch.id" :batch="batch" :busy="busy" @run="change" @download="download" @abandoned="abandoned"/>
      <div v-if="!page && plan && (!batch || batch.status==='cleaned')" class="choose">
        <b>{{batch?"再准备一批":"选择隔离数据"}}</b>
        <template v-if="!plan.recipe">
          <p>未找到明确适用的模板。请先对照原文核实角色和数量。选中只预览，确认后才生成。</p>
          <details v-if="draft && samePlan(plan,draft)" class="original" :open="draft.text.length<=120">
            <summary>需求原文 · 编号 {{draft.id}}</summary>
            <div>{{draft.text}}</div>
          </details>
        </template>
        <el-select v-model="recipe" filterable :disabled="busy" style="width:100%" aria-label="隔离模板" placeholder="请选择数据模板">
          <el-option v-for="option in plan.options" :value="option.key" :label="option.name+(option.key===plan.recipe?' · 推荐':'')" :key="option.key"/>
        </el-select>
        <p v-if="chosen">{{chosen.count}} 条 · {{chosen.description}}</p>
        <div class="line">
          <el-button type="primary" :disabled="busy || !chosen" @click="create(false)">生成隔离样本</el-button>
          <el-button :disabled="busy || !chosen" @click="create(true)">准备、模拟并清理</el-button>
        </div>
        <details v-if="command" class="command">
          <summary>本机脚本自动准备和回收</summary>
          <p>在平台仓库根目录运行。每次独占新批次，模拟后自动清理。准备单或模板变动后需重新复制。</p>
          <code>{{command}}</code>
          <el-button link type="primary" @click="copyCommand">复制命令</el-button>
        </details>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import {computed,nextTick,ref,watch} from "vue";
import {ElMessageBox,ElMessage} from "element-plus";
import type {Project} from "@/api/projects";
import type {Draft} from "@/api/preparation";
import {
  listFixtures,readBatch,queryPlan,createBatch,changeBatch,getDataset,
  type FixturePlan,type FixturePage,type Batch,type Detail,type FixtureAction
} from "@/api/fixtures";
import {batchStates,validBatch,matchesData,sampleCommand} from "@/utils/fixture";
import {saveText} from "@/utils/worksheet";
import {formatDateTime} from "@/utils/datetime";
import FixtureDetail from "./FixtureDetail.vue";

const props=defineProps<{scope:number;projects:Project[];draft?:Draft}>();
const top=ref<HTMLElement>();
const visible=ref(false),busy=ref(false),error=ref(""),live=ref(0),onlyActive=ref(false);
const plan=ref<FixturePlan>(),page=ref<FixturePage>(),batch=ref<Detail>(),recipe=ref("");
const chosen=computed(()=>plan.value?.options.find(option=>option.key===recipe.value));
const command=computed(()=>plan.value && chosen.value?
  sampleCommand(plan.value.project_id,plan.value.preparation_id,chosen.value.key,chosen.value.snapshot,Number(location.port)):"");
async function copyCommand(){
  try{await navigator.clipboard.writeText(command.value);ElMessage.success("已复制本机命令");}
  catch{ElMessage.warning("可直接选中上方命令复制");}
}
const label=computed(()=>{
  if(!plan.value)return "准备隔离数据";
  if(plan.value.active)return "查看隔离数据";
  return plan.value.recipe?"一键准备隔离数据":"选择隔离数据";
});
function projectName(id:number) {
  if(id===0)return "全部项目";
  if(id===-1)return "未归属";
  return props.projects.find(p=>p.id===id)?.name || "项目 "+id;
}
let seq=0,counterSeq=0,planSeq=0;
async function count(){
  const id=++counterSeq;
  try{const value=await listFixtures(props.scope,true); if(id===counterSeq)live.value=value.live;}
  catch{if(id===counterSeq)live.value=0;}
}
function reset(){
  seq++;planSeq++;
  visible.value=busy.value=false;
  plan.value=page.value=batch.value=undefined;
  error.value="";
}
function close(done:()=>void){
  if(!busy.value){done();count();prefetch();}
}
watch(()=>props.scope,()=>{reset();count();},{immediate:true});
watch(()=>props.draft?.edit_token,()=>{reset();prefetch();},{immediate:true});
function samePlan(p:FixturePlan,d:Draft){
  return p.project_id===d.project_id && p.preparation_id===d.id && p.edit_token===d.edit_token;
}
async function prefetch(){
  const d=props.draft, id=++planSeq;
  if(!d?.id || !d.can_reuse)return;
  try{
    const p=await queryPlan(d.project_id,d.id);
    if(id===planSeq && samePlan(p,d))plan.value=p;
  }catch{/* 点击时重查，静默预取不影响起草。 */}
}
async function run(work:(id:number)=>Promise<void>){
  if(busy.value)return;
  const id=++seq;
  busy.value=true;error.value="";
  try{await work(id);}
  catch(e:any){
    if(id!==seq)return;
    const msg=e?.response?.data?.detail;
    error.value=typeof msg==="string"?msg:"未能确认本次操作。请刷新状态或核对批次，避免重复操作。";
  }finally{
    if(id===seq){
      busy.value=false;
      count();
      await nextTick();
      if(error.value || batch.value)top.value?.closest(".el-drawer__body")?.scrollTo({top:0});
    }
  }
}
async function history(number=1){
  if(busy.value)return;
  visible.value=true;
  batch.value=undefined;
  await run(async id=>{
    const result=await listFixtures(props.scope,onlyActive.value,number);
    if(id!==seq)return;
    if(result.page!==number || (props.scope && result.items.some(r=>r.project_id!==props.scope)))throw Error();
    page.value=result;
  });
}
function accept(id:number,result:Detail,pid:number,bid:number|undefined,rid:number){
  if(id!==seq)return;
  if(!validBatch(result,pid,bid,rid))throw Error();
  batch.value=result;
  page.value=undefined;
  if(plan.value?.preparation_id===rid && plan.value.project_id===pid){
    plan.value.active=result.status==="cleaned"?undefined:result;
    if(!result.source_current)plan.value=undefined;
  }else plan.value=undefined;
}
function open(row:Batch){
  return run(async id=>accept(id,await readBatch(row.project_id,row.id),row.project_id,row.id,row.preparation_id));
}
async function make(id:number,p:FixturePlan,key:string,auto:boolean){
  const request=crypto.randomUUID().replace(/-/g,"");
  accept(id,await createBatch(p,key,request,auto),p.project_id,undefined,p.preparation_id);
}
async function begin(d:Draft,pick=false){
  if(busy.value || !d?.id || !d.can_reuse)return;
  visible.value=true;
  planSeq++;
  page.value=batch.value=undefined;
  await run(async id=>{
    const p=await queryPlan(d.project_id,d.id);
    if(id!==seq)return;
    if(!samePlan(p,d))throw new Error();
    plan.value=p;
    recipe.value=p.recipe || "";
    if(p.active){
      const row=await readBatch(p.project_id,p.active.id);
      accept(id,row,p.project_id,p.active.id,d.id);
    }else if(p.recipe && !pick)await make(id,p,p.recipe,false);
  });
}
function create(auto:boolean){
  if(plan.value && chosen.value)return run(id=>make(id,plan.value,recipe.value,auto));
}
async function change(action:FixtureAction,release=false){
  const b=batch.value;
  if(!b)return;
  await run(async id=>{
    const after=await changeBatch(b,action,release);
    if(after.revision<=b.revision)throw Error();
    accept(id,after,b.project_id,b.id,b.preparation_id);
  });
}
async function abandoned(){
  const original=batch.value;
  const confirmed=await ElMessageBox.confirm("仅在本机测试脚本已意外退出时回收。仍在运行的脚本将失去这批样本。","确认脚本已退出？",{
    confirmButtonText:"已退出，清理本批",cancelButtonText:"保留样本"
  }).then(()=>true,()=>false);
  if(confirmed && original===batch.value)await change("cleanup",true);
}
async function download(){
  const b=batch.value;
  await run(async id=>{
    const data=await getDataset(b);
    if(id!==seq)return;
    if(!matchesData(b,data))throw Error();
    saveText(JSON.stringify(data,null,2),"隔离样本-"+b.id+"-r"+b.revision+".json");
  });
}
defineExpose({begin,label});
</script>
<style scoped>
.fixtures {overflow-wrap:anywhere;color:var(--app-text-primary)}
.line {display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.line .el-button {margin:0}
.explain,p,small {font-size:13px;color:var(--app-text-secondary);line-height:1.7}
.explain {margin:12px 0 20px;background:var(--app-fill);padding:10px 14px;border-radius:8px}
.error {color:var(--app-danger-text);margin-bottom:12px;line-height:1.6}
.choose {padding-top:16px;margin-top:18px;border-top:1px solid var(--app-border)}
.choose .el-select,.choose .line{margin-top:12px}
.batch {display:grid;gap:5px;cursor:pointer;background:var(--app-card-bg);padding:12px;width:100%;margin:8px 0;border:1px solid var(--app-border);border-radius:8px;color:inherit;font:inherit;text-align:left}
.command {margin-top:16px;font-size:13px}
.original {background:var(--app-fill);padding:10px 12px;border-radius:6px;line-height:1.6;font-size:13px}
.original div {margin-top:6px;white-space:pre-wrap}
.original summary,.command summary {cursor:pointer;color:var(--app-brand)}
.command code {display:block;user-select:all;background:var(--app-fill);padding:10px;line-height:1.6;margin-bottom:10px}
.batch:hover {border-color:var(--app-brand)}
.batch b {color:var(--app-brand)}
</style>
