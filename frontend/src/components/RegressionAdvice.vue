<template>
  <section class="advice" aria-label="回归建议">
    <div class="bar">
      <el-button :loading="busy" type="primary" plain @click="fetchAdvice()">{{data?"刷新回归建议":"生成回归建议"}}</el-button>
      <span v-if="!data">按变更和历史失败排序，不会勾选或执行。</span>
      <el-button v-else link type="primary" :disabled="busy" @click="clear">收起建议</el-button>
    </div>
    <p role="alert" v-if="error">{{error}}</p>
    <template v-if="data">
      <strong>建议核对 {{data.rows.length}} 项 · 曾失败 {{failures}} 项 · 缺口 {{data.gap_count}} 项</strong>
      <div class="plan" v-if="data.rows.length">
        <b v-if="groups.included.length">接口建议选入 {{groups.included.length}} / {{groups.included.length+groups.later.length}} 项<span v-if="groups.later.length">，相同检查可后查 {{groups.later.length}} 项</span></b>
        <b v-else>本次没有可交接的接口，请先核对人工项。</b>
        <div v-if="groups.attention.length || groups.pending">人工先看 {{groups.attention.length}} 项 · 待澄清 {{groups.pending}} 项</div>
        <div class="bar">
          <el-button v-if="missingIds.length" type="primary" :disabled="busy || blocked || tooManyIds" @click="fetchAdvice('select')">选入推荐接口（{{missingIds.length}}）</el-button>
          <el-button v-if="missingRefs.length" type="primary" plain :disabled="busy || blocked || tooManyRefs" @click="fetchAdvice('reference')">引用人工优先项（{{missingRefs.length}}）</el-button>
          <el-button v-if="groups.later.length" link type="primary" @click="toggle('defer')">{{filter==='defer'?'查看全部建议':'查看相同检查'}}</el-button>
          <el-button v-if="groups.pending" link type="primary" @click="toggle('pending')">{{filter==='pending'?'查看全部建议':'只看待澄清'}}</el-button>
        </div>
        <small v-if="tooManyIds || tooManyRefs">合并会超过上限。请缩小范围或在下方逐项选择。</small>
        <small v-if="missingIds.length || missingRefs.length">{{filter?"筛选只改变显示，按钮按全部建议追加。":"只追加到现有选择。"}}交接前仍需核对预期和环境。</small>
        <div class="bar" role="status" v-if="selected.length || references.length">
          <span>当前已选接口 {{selected.length}} 项 · 已引用 {{references.length}} 项</span>
          <el-button link type="primary" @click="emit('chosen')">查看已选</el-button>
        </div>
      </div>
      <CiHandoff v-if="data.rows.some(r=>r.ci)" :scope="scope" :report="report" :link="link" :advice="data"
        :blocked="blocked || busy" :selected="selected" @locate="row=>emit('locate',row)"/>
      <small v-if="data.rows.some(r=>r.kind==='api')">只按同项目、同用例编号查已完成的接口执行。版本与环境可能不同，不能据此认定缺陷或修复。</small>
      <div class="diff" v-if="data.comparison">
        <b>准备单编号 {{data.comparison.preparation_id}} · 第 {{data.comparison.revision}} 版</b>
        <div v-if="data.comparison.mode==='revision'">对照原需求 {{data.comparison.source_id}}，新增 {{data.comparison.added}} 句，旧版未再出现 {{data.comparison.removed}} 句，保留 {{data.comparison.kept}} 句。请确认改写与取消的区别。</div>
        <div v-else-if="data.comparison.mode==='supplement'">补充 {{data.comparison.added}} 句，未提及的原句仍需核对。</div>
        <div v-else>请核对本次 {{data.comparison.added}} 条目标原句。</div>
        <div v-for="key in data.comparison.focus" :key="key">建议 · {{focusLabels[key]}}</div>
      </div>
      <p v-if="!data.rows.length">没有已关联的检查。请先核对下方缺口，按需补充人工核验。</p>
      <div class="suggestion" v-for="row in pageRows" :key="row.kind+row.id">
        <div class="bar">
          <b :class="{risk:row.priority==='first'}">{{priorityLabels[row.priority]}}</b>
          <span>{{row.basis.map(k=>basisLabels[k]).join("、")}}</span>
        </div>
        <strong>{{names.get(row.kind+row.id)}}</strong>
        <div class="reason"><b>{{actionNames[row.selection]}}</b> · {{explain(row)}}</div>
        <div>{{kindLabels[row.kind]}}编号 {{row.id}} · 版本 {{row.version}} · {{row.selectable?"可去预演":"需复核"}}</div>
        <div v-if="row.history">{{historyNote(row.history)}}</div>
        <div v-else-if="row.kind==='api'">没有可核对的完整接口执行记录。</div>
        <div class="bar">
          <span v-if="row.selection!=='defer' && row.reason!=='pending_rule'">{{adviceAction(row)}}</span>
          <el-button link type="primary" :aria-label="'定位'+kindLabels[row.kind]+'编号 '+row.id" @click="$emit('locate',row)">定位候选</el-button>
        </div>
      </div>
      <div class="bar" v-if="pages>1">
        <el-button :disabled="page===1" @click="flip(-1)">上一组</el-button>{{page}} / {{pages}}
        <el-button :disabled="page===pages" @click="flip(1)">下一组</el-button>
      </div>
      <small>下载前会重新核对来源和历史。只导出编号、分类和建议，不含手动选择、原文、请求或路径。不会发送到外部或启动流水线。</small>
      <div class="bar">
        <el-button :disabled="busy" @click="fetchAdvice('text')">开发复核清单</el-button>
        <el-button :disabled="busy" @click="fetchAdvice('json')">只读建议 JSON</el-button>
      </div>
    </template>
  </section>
</template>
<script setup lang="ts">
import {computed,ref,watch,nextTick,onBeforeUnmount,onMounted} from "vue";
import {getAdvice,type Advice,type AdviceRow,type ImpactReport,type ImpactScope,type PreparationLink} from "@/api/impact";
import {basisLabels,priorityLabels,kindLabels,focusLabels,adviceAction,historyNote,validAdvice,exportAdvice} from "@/utils/regressionImpact";
import {actionNames,explain,partition,validPlan} from "@/utils/regressionPlan";
import {referenceLimit} from "@/utils/regressionImpact";
import {API_SELECTION_LIMIT} from "@/utils/apiSelection";
import CiHandoff from "./CiHandoff.vue";
import {saveText} from "@/utils/worksheet";
const props=defineProps<{scope:ImpactScope;report:ImpactReport;link?:PreparationLink;
  selected:number[];references:string[];blocked:boolean}>();
const emit=defineEmits<{locate:[AdviceRow];choose:[number[]];reference:[string[]];chosen:[]}>();
const data=ref<Advice>(),busy=ref(false),error=ref(""),page=ref(1);
const failures=computed(()=>data.value?.rows.filter(r=>r.history?.failed_run).length);
const filter=ref<"defer"|"pending"|"">("");
const groups=computed(()=>partition(data.value?.rows || []));
const missingIds=computed(()=>groups.value.included.filter(id=>!props.selected.includes(id)));
const missingRefs=computed(()=>groups.value.attention.filter(key=>!props.references.includes(key)));
const tooManyIds=computed(()=>props.selected.length+missingIds.value.length>API_SELECTION_LIMIT);
const tooManyRefs=computed(()=>props.references.length+missingRefs.value.length>referenceLimit);
const filtered=computed(()=> (data.value?.rows||[]).filter(r=>!filter.value ||
  (filter.value==="defer"?r.selection==="defer":r.reason==="pending_rule")));
const pageRows=computed(()=>filtered.value.slice((page.value-1)*4,page.value*4));
const pages=computed(()=>Math.ceil(filtered.value.length/4));
function toggle(key:"defer"|"pending"){filter.value=filter.value===key?"":key;page.value=1;}
const names=computed(()=>new Map(props.report.candidates.map(c=>[c.kind+c.id,c.name])));
let seq=0;
function clear(){++seq;data.value=undefined;error.value="";busy.value=false;page.value=1;filter.value="";}
watch(()=>[props.report,props.link],clear,{flush:"sync"});
onBeforeUnmount(clear);
onMounted(()=>{if(props.link?.auto)void fetchAdvice();});
function flip(n:number){
  page.value+=n;
  nextTick(()=>document.querySelector(".advice .suggestion")?.scrollIntoView({block:"start"}));
}
async function fetchAdvice(kind?:"text"|"json"|"select"|"reference"){
  const current=++seq;
  const old=kind?data.value?.snapshot:undefined;
  const {scope,report,link}=props;
  busy.value=true;error.value="";
  try{
    const a=await getAdvice(scope,report.fingerprint,link,old);
    if(current!==seq)return;
    if(!validAdvice(a,report,link) || !validPlan(a.rows) || (kind && (!old || a.snapshot!==old)))throw Error();
    if(kind==="select")emit("choose",partition(a.rows).included);
    else if(kind==="reference")emit("reference",partition(a.rows).attention);
    else if(kind)saveText(exportAdvice(a,report,link,kind==="json"),"回归建议."+(kind==="json"?"json":"txt"));
    else{data.value=a;page.value=1;filter.value="";}
  }catch(e:any){
    if(current!==seq)return;
    data.value=undefined;
    error.value=e?.response?.status===409?"来源或历史已变化，未继续。请重新分析影响，若来自准备单请先重开原稿。":"未能取得完整建议，请检查连接后重试。";
  }finally{if(current===seq)busy.value=false;}
}
</script>
<style scoped>
.advice {display:grid;gap:10px;overflow-wrap:anywhere;padding:14px;border:1px solid var(--app-border);border-radius:8px;line-height:1.6}
.bar {display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap}
.bar .el-button {margin:0}
.suggestion {display:grid;gap:3px;border-top:1px solid var(--app-border);padding-top:9px}
.plan {display:grid;gap:8px;padding:12px;border-radius:8px;background:var(--app-fill)}
.reason {font-size:13px}
.reason b{color:var(--app-brand)}
.diff {padding:10px;background:var(--app-fill);border-radius:6px}
small {font-size:13px;color:var(--app-text-secondary)}
.risk,[role=alert] {color:var(--app-danger-text)}
</style>
