<template>
  <details ref="box" class="ci-handoff" @toggle="toggle">
    <summary>CI 选测与回执 · 可导出 {{ids.length}} 项</summary>
    <div class="body" v-if="opened">
      <p>计划含推荐的只读接口及手选的同组检查。下载只登记计划，不会发送请求或自动启动流水线。</p>
      <div class="summary">
        <b>本次导出 {{ids.length}} 项</b> · 同组后查 {{eligible-ids.length}} 项 · 另行核对 {{advice.rows.length-eligible}} 项 · 缺口 {{advice.gap_count}} 项
      </div>
      <details class="preview">
        <summary>核对将导出的用例与版本</summary>
        <div v-for="id in ids" :key="id">{{names.get(id)}} · 用例 {{id}} · 版本 {{cases.get(id)?.version}}</div>
      </details>
      <div class="line">
        <el-input v-model="build" aria-label="CI 构建编号" placeholder="数字构建编号" maxlength="12" inputmode="numeric"
          class="build" :disabled="busy || blocked" @keyup.enter="create"/>
        <el-button :disabled="!canCreate" type="primary" @click="create">导出 CI 计划</el-button>
        <el-button link type="primary" :disabled="busy || blocked" @click="load()">刷新记录</el-button>
      </div>
      <p v-if="ids.length>200">本次超过 200 项。请缩小分析范围，未自动截断。</p>
      <p v-if="build && !buildId(build)">请使用 1 至 12 位正整数，不含前导零。</p>
      <p v-if="busy" role="status">正在核对来源和计划…</p>
      <p v-if="error" role="alert" class="error">{{error}}</p>
      <p v-if="message" role="status" class="message">{{message}}</p>
      <template v-if="entry">
        <div class="selected">
          <b>当前计划</b>
          <el-select v-if="entries.length>1" aria-label="选择已登记计划" v-model="chosen" :disabled="busy" @change="clearNotice">
            <el-option v-for="item in entries" :key="item.plan.plan_id" :value="item.plan.plan_id" :label="label(item)"/>
          </el-select>
          <span v-else>{{label(entry)}}</span>
          <el-pagination v-if="total>8" small :disabled="busy" layout="prev, pager, next" :pager-count="5"
            :page-size="8" :current-page="page" :total="total" @current-change="load"/>
          <details>
            <summary>已登记范围与标记（{{entry.plan.cases.length}} 项）</summary>
            <div v-for="c in entry.plan.cases" :key="c.id" class="case">
              {{names.get(c.id)}} · 用例 {{c.id}} · 版本 {{c.version}}
              <code>@pytest.mark.atp_case(project={{entry.plan.project_id}}, case={{c.id}}, version={{c.version}})</code>
            </div>
          </details>
        </div>
        <div class="line">
          <el-button type="primary" plain :disabled="busy || blocked" @click="picker?.click()">导入本次回执</el-button>
          <input type="file" accept=".json,application/json" aria-label="CI 回执文件" hidden ref="picker" @change="pick"/>
          <el-button link type="primary" :disabled="busy || blocked" @click="repeatDownload">重新下载计划</el-button>
        </div>
        <div class="results">
          <p v-if="!entry.latest">等待第 1 次回执。已有测试须按当前版本标记，未覆盖的用例要先补齐。</p>
          <CiRound v-if="entry.latest" label="最近回执" :names="names" :round="entry.latest" :total="entry.plan.cases.length" @locate="locate"/>
          <CiRound v-if="entry.first_failure && entry.first_failure.attempt!==entry.latest?.attempt"
            label="首次失败" :names="names" :round="entry.first_failure" :total="entry.plan.cases.length" @locate="locate"/>
          <details v-if="entry.recent.length" class="previous">
            <summary>其余回执（最近 {{entry.recent.length}} 次）</summary>
            <CiRound v-for="r in entry.recent" :key="r.attempt" label="历史回执" :round="r"
              :total="entry.plan.cases.length" :names="names" @locate="locate"/>
          </details>
          <p>回执由外部提供，未认证执行来源。不计入平台实测，不代表可以发布。复测须覆盖整份计划。</p>
        </div>
        <details class="guide">
          <summary>pytest 接入与第 {{(entry.latest?.attempt||0)+1}} 次命令</summary>
          <p>将计划和测试文件放到平台仓库根目录，激活装有 pytest 的 Python 环境。将 ATP_BUILD_ID 设为流水线的实际数字构建编号。</p>
          <p>已有测试可复制上方标记，再把命令末尾文件名换成可信测试目录。每条只对应一个测试。模板须补充真实断言，空模板会跳过并返回失败。</p>
          <code>{{pytestCommand(entry)}}</code>
          <div class="line">
            <el-button link type="primary" @click="copyCommand">复制选测命令</el-button>
            <el-button link type="primary" @click="template">下载映射模板</el-button>
          </div>
          <p>命令只负责选测和写回执。测试代码可能访问业务系统，请先确认专用隔离环境和权限。跳过、缺项与失败都需复查。</p>
        </details>
      </template>
      <p v-else-if="!busy && !error">本次范围暂无记录。来源、选测依据或历史变化后请重新导出。</p>
    </div>
  </details>
</template>

<script setup lang="ts">
import {computed,ref,watch,onBeforeUnmount} from "vue";
import {ElMessage} from "element-plus";
import type {Advice,AdviceRow,ImpactReport,ImpactScope,PreparationLink} from "@/api/impact";
import {type Entry,type Update,checkedAdvice,ciHistory,ciImport,ciExport} from "@/api/ci";
import {planned,buildId,validEntry,planName,pytestCommand,pytestTemplate} from "@/utils/ciHandoff";
import {saveText} from "@/utils/worksheet";
import CiRound from "./CiRound.vue";

const props=defineProps<{scope:ImpactScope;report:ImpactReport;advice:Advice;link?:PreparationLink;selected:number[];blocked:boolean}>();
const emit=defineEmits<{locate:[AdviceRow]}>();
const box=ref<HTMLDetailsElement>(),picker=ref<HTMLInputElement>();
const busy=ref(false),opened=ref(false),message=ref(""),error=ref(""),build=ref("");
const entries=ref<Entry[]>([]),chosen=ref(""),page=ref(1),total=ref(0);
const entry=computed(()=>entries.value.find(e=>e.plan.plan_id===chosen.value));
const ids=computed(()=>planned(props.advice,props.selected));
const cases=computed(()=>new Map(props.advice.rows.filter(r=>r.ci).map(r=>[r.id,r])));
const names=computed(()=>new Map(props.report.candidates.filter(r=>r.kind==="api").map(r=>[r.id,r.name])));
const eligible=computed(()=>cases.value.size);
const canCreate=computed(()=>!props.blocked && !busy.value && !!buildId(build.value) && ids.value.length>0 && ids.value.length<=200);
const check=computed(()=>checkedAdvice(props.scope,props.advice,props.link));
let seq=0;
const label=(item:Entry)=>"构建 "+item.plan.build_id+" · "+item.plan.plan_id.slice(0,8);
function locate(id:number){
  const r=cases.value.get(id);
  if(r)emit("locate",r);
}
function clearNotice(){message.value=error.value="";}
function reset(){
  seq++;
  entries.value=[];chosen.value=build.value="";
  total.value=0;page.value=1;busy.value=false;
  clearNotice();
}
watch(()=>props.advice,()=>{reset();if(opened.value)load();},{flush:"post"});
onBeforeUnmount(()=>{seq++;});
function toggle(){
  opened.value=!!box.value?.open;
  if(opened.value && !busy.value)load(page.value);
}
async function run(work:(n:number)=>Promise<void>){
  if(busy.value || props.blocked)return;
  const n=++seq;
  busy.value=true;clearNotice();
  try{await work(n);}
  catch(e:any){
    if(seq!==n)return;
    const code=e?.response?.status,detail=e?.response?.data?.detail;
    error.value=[409,422].includes(code) && typeof detail==="string"?detail:
      "未收到可核对的结果。请检查连接并刷新记录，核对最后一次回执。";
  }finally{if(n===seq)busy.value=false;}
}
function load(number=1){
  return run(async n=>{
    const h=await ciHistory(check.value,number);
    if(n!==seq)return;
    if(h.snapshot!==props.advice.snapshot || h.project_id!==props.scope.project_id ||
      h.page!==number || h.size!==8 || !Number.isSafeInteger(h.total) || h.total<0 ||
      h.items.length!==Math.min(8,Math.max(0,h.total-8*(number-1))) ||
      !h.items.every(e=>validEntry(e,props.advice)))throw Error();
    entries.value=h.items;page.value=number;total.value=h.total;
    if(!entry.value)chosen.value=h.items[0]?.plan.plan_id||"";
  });
}
function accept(r:Update){
  if(r.snapshot!==props.advice.snapshot || r.project_id!==props.scope.project_id ||
     typeof r.duplicate!=="boolean" || !validEntry(r.entry,props.advice))throw Error();
  const id=r.entry.plan.plan_id;
  const index=entries.value.findIndex(e=>e.plan.plan_id===id);
  if(index!==-1)entries.value[index]=r.entry;
  else{
    if(!r.duplicate)total.value++;
    entries.value=[r.entry,...entries.value].slice(0,8);
  }
  chosen.value=id;
}
async function download(n:number,buildNo:number,selected:number[],expected?:string){
  const r=await ciExport(check.value,buildNo,selected);
  if(n!==seq)return;
  const p=r.entry.plan;
  if((expected && p.plan_id!==expected) || p.build_id!==buildNo ||
    p.cases.length!==selected.length || !p.cases.every((c,i)=>c.id===selected[i]))throw Error();
  accept(r);
  if(!expected)build.value="";
  saveText(JSON.stringify(p,null,2),planName(p)+".json");
  message.value=(r.duplicate?"已复用相同计划。":"已登记计划。")+"请在专用环境运行后导入回执。";
}
function create(){
  if(canCreate.value)return run(n=>download(n,buildId(build.value),ids.value));
}
function repeatDownload(){
  const p=entry.value?.plan;
  if(p)return run(n=>download(n,p.build_id,p.cases.map(c=>c.id),p.plan_id));
}
function pick(){
  const field=picker.value,file=field?.files?.[0],p=entry.value?.plan;
  if(field)field.value="";
  if(!file || !p)return;
  return run(async n=>{
    if(file.size>128*1024 || !file.size || !file.name.toLowerCase().endsWith(".json")){
      error.value="请选择不超过 128 KB 的非空 JSON 回执。";return;
    }
    const raw=await file.text();
    if(n!==seq)return;
    const result=await ciImport(check.value,p.plan_id,raw);
    if(n!==seq)return;
    if(result.entry.plan.plan_id!==p.plan_id || result.entry.plan.digest!==p.digest)throw Error();
    accept(result);
    message.value=result.duplicate?"回执已存在，未重复登记。":"已登记外部回执。";
  });
}
function template(){
  const p=entry.value?.plan;
  if(p)saveText(pytestTemplate(p),"test_"+planName(p).replace(/-/g,"_")+".py");
}
async function copyCommand(){
  if(!entry.value)return;
  try{await navigator.clipboard.writeText(pytestCommand(entry.value));ElMessage.success("已复制选测命令");}
  catch{ElMessage.warning("可直接选中命令复制");}
}
</script>
<style scoped>
.ci-handoff{min-width:0;overflow-wrap:anywhere;border:1px solid var(--app-border);border-radius:8px;padding:10px 12px}
.ci-handoff[open]>summary {margin-bottom:10px}
summary{cursor:pointer;color:var(--app-brand);font-weight:600}
.body,.selected,.results{display:grid;grid-template-columns:minmax(0,1fr);min-width:0;gap:10px}
.selected{border-top:1px solid var(--app-border);padding-top:12px}
.line{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center}
.line .el-button{margin:0}
p,.case,.preview,.guide{margin:0;font-size:13px;line-height:1.65;color:var(--app-text-secondary)}
.previous .ci-round,.guide p,.case,.preview div{margin-top:7px}
.build{max-width:165px}
code{display:block;user-select:all;background:var(--app-fill);margin:8px 0;padding:8px;white-space:pre-wrap}
.error{color:var(--app-danger-text)}
.message{font-weight:600;color:var(--app-text-primary)}
</style>
