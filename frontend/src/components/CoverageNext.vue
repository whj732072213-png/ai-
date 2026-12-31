<template>
  <section class="next" aria-label="本条需求下一步">
    <div class="head">
      <b>{{ coverageAction(item) }}</b>
      <span>{{ position>0 ? "当前缺口 "+position+" / "+total : "筛选内还需核对 "+total+" 条" }}</span>
      <div class="nav">
        <el-button size="small" :disabled="!previous" @click="emit('move',previous)">上一缺口</el-button>
        <el-button size="small" :disabled="!next" @click="emit('move',next)">下一缺口</el-button>
      </div>
    </div>
    <p v-if="outside" class="warning">本条已不在原筛选内。下方为最新追溯，关闭后仍保留原筛选。</p>
    <p>{{ advice }}</p>
    <div class="tasks">
      <template v-if="sources.length">
        <el-button v-for="(s,index) in sources" :key="index" type="primary" plain size="small" @click="emit('source',s)">
          {{ s.kind==="api"?"接口用例":"Web 场景" }} {{ s.asset_id }} · {{ s.result_id ? "结果 "+s.result_id : "执行 "+s.run_id }}
        </el-button>
      </template>
      <el-button v-if="target?.to" type="primary" size="small" @click="emit('go',target.to)">{{ target.label }}</el-button>
      <template v-if="canPrepare">
        <el-button v-if="apiCases.length && apiCases.length<=200" type="primary" size="small" @click="emit('api',apiCases)">
          带入 {{ apiCases.length }} 条接口用例</el-button>
        <el-button v-else-if="apiCases.length" type="primary" plain size="small" @click="emit('go',apiList)">分批选择接口用例</el-button>
        <el-button v-for="scene in web" :key="scene.id" size="small" @click="emit('go',webTarget(scene.id))">核对 Web 场景 {{ scene.id }}</el-button>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import type { CoverageItem, CoverageSource, TraceResult } from "@/api/reports";
import { designProgress, type DesignProgress } from "@/api/worksheets";
import { coverageAction, scopeTarget, type FocusKind } from "@/utils/coverageWork";

type Target={path:string;query:Record<string,string>};
const props=defineProps<{
  item:CoverageItem; trace:TraceResult; active:boolean; previous:number; next:number; position:number; total:number; outside:boolean;
}>();
const emit=defineEmits<{move:[id:number];source:[row:CoverageSource];api:[ids:number[]];go:[target:Target]}>();
const req=computed(()=>props.trace.requirement);
const usable=computed(()=>!!(props.active && req.value.project_id && !req.value.stale && req.value.review_status==="approved"));
const apiCases=computed(()=>props.trace.cases.filter(c=>c.case_type==="api" && c.status==="approved" && !c.stale).map(c=>c.id));
const web=computed(()=>props.trace.scenarios.filter(s=>s.review_status==="approved" && s.enabled));
const pendingApi=computed(()=>props.trace.cases.find(c=>c.case_type==="api" && (c.status!=="approved" || c.stale)));
const base=computed(()=>({project_id:String(req.value.project_id),requirement_id:String(req.value.id)}));
const apiList=computed(()=>({path:"/testcases",query:{...base.value,case_type:"api",status:"approved"}}));
const webTarget=(id:number)=>({path:"/e2e/scenarios",query:{
  project_id:String(req.value.project_id),scenario_id:String(id),
}});
const sources=computed(()=>{
  if (!usable.value) return [];
  const proof=props.item.evidence;
  const rows=proof?.failure_sources?.length ? proof.failure_sources : proof?.retry_sources || [];
  return rows.filter(r=>r.kind==="api" ? props.trace.cases.some(c=>c.id===r.asset_id)
    : props.trace.scenarios.some(s=>s.id===r.asset_id));
});
const canPrepare=computed(()=>usable.value && !sources.value.length &&
  ["insufficient","not_executed"].includes(props.item.coverage_state));
const progress=ref<DesignProgress>(), reading=ref(false), failed=ref(false);
const tasks:Record<string,[FocusKind,string]>={
  fix_requirement:["requirement","核对需求来源"],clarify:["requirement","澄清需求"],review_requirement:["requirement","复核需求"],
  make_points:["requirement","去准备测试点"],fix_point:["point","核对测试点"],review_point:["point","复核测试点"],
  make_cases:["point","去准备用例"],fix_case:["case","核对用例"],review_case:["case","复核用例"],ready:["case","查看已审用例"],
};
const target=computed(()=>{
  if (!props.active || sources.value.length || props.item.coverage_state==="passed") return null;
  const targetFor=(kind:FocusKind,id:number,label:string,type?:string)=>({
    to:scopeTarget(props.item,kind,id,type), label:label+" "+id,
  });
  if (!usable.value || failed.value) return targetFor("requirement",req.value.id,"核对需求");
  if (props.item.coverage_state==="pending_review" && pendingApi.value)
    return targetFor("case",pendingApi.value.id,"核对接口用例","api");
  const data=progress.value;
  if (data && tasks[data.step]) {
    const [kind,label]=tasks[data.step];
    const selected=targetFor(kind,data.target_id,label);
    if (data.step==="make_points") selected.label="为需求 "+data.target_id+" 补测试点";
    if (data.step==="make_cases") selected.label="为测试点 "+data.target_id+" 补用例";
    return selected;
  }
  if (canPrepare.value && !apiCases.value.length && !web.value.length) {
    const first=props.trace.cases.find(c=>c.case_type==="functional" && c.status==="approved" && !c.stale);
    if (first) return targetFor("case",first.id,"核对功能用例");
  }
  return null;
});
const advice=computed(()=>{
  if (!props.active) return "原项目未归属、已归档或暂不可用。请先核对资产归属。";
  if (!usable.value) return "先核对原文、当前版本和复核状态，避免从失效需求继续生成。";
  if (sources.value.length) return props.item.evidence?.failure_sources?.length
    ? "打开对应失败结果核对原因。顺序链中单步通过不能抵消前面的失败。"
    : "复跑已经通过，请逐项核对原失败和异常记录。";
  if (props.item.coverage_state==="pending_review" && pendingApi.value) return "该需求仍有未通过或失效的接口用例，请先检查。";
  if (reading.value) return "正在核对这条需求的设计进度…";
  if (failed.value) return "暂时无法核对设计进度。可回到原需求检查来源和版本。";
  if (progress.value) return progress.value.reason;
  if (canPrepare.value) {
    if (apiCases.value.length || web.value.length)
      return "仅带入当前需求已审、有效的检查。接口还须选择环境并预演，Web 需核对场景，均不会直接执行。";
    return "先复核已审功能用例。可补 Web 场景，或按实际步骤做人工核验。";
  }
  return props.item.coverage_state==="passed" ? "当前范围已有通过证据。确认本次构建前仍需核对版本和环境。"
    : "请核对下方的运行明细、当前版本和环境。";
});
let disposed=false;
onUnmounted(()=>{disposed=true;});
onMounted(async()=>{
  if (!usable.value || !["no_testpoint","no_case","pending_review"].includes(props.item.coverage_state) ||
      (props.item.coverage_state==="pending_review" && pendingApi.value)) return;
  reading.value=true;
  try {
    const data=await designProgress(req.value.project_id!,req.value.id);
    if (disposed) return;
    const task=tasks[data.step];
    if (!task || data.project_id!==req.value.project_id || data.requirement_id!==req.value.id ||
        data.review_status!==req.value.review_status || (task[0]==="requirement" ? data.target_id!==req.value.id :
          task[0]==="point" ? !props.trace.testpoints.some(p=>p.id===data.target_id) :
            !props.trace.cases.some(c=>c.id===data.target_id && c.case_type==="functional"))) throw new Error();
    progress.value=data;
  } catch { if (!disposed) failed.value=true; }
  finally { if (!disposed) reading.value=false; }
});
</script>

<style scoped>
.next { border-radius:8px; padding:12px 14px; margin:0 0 12px; background:var(--el-color-primary-light-9);
  font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
.head,.nav,.tasks { display:flex; align-items:center; flex-wrap:wrap; gap:6px 10px; }
.head span { font-size:13px; color:var(--app-text-secondary); }
.nav { margin-left:auto; }
.el-button+.el-button { margin-left:0; }
.tasks { max-height:18vh; overflow:auto; }
p { margin:8px 0; }
.warning { color:var(--app-warning-text); }
@media(max-width:530px) { .nav { margin-left:0; } }
</style>
