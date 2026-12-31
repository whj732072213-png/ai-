<template>
  <div v-if="!project || project < 0" class="panel">
    <h3>先在页面顶部选择项目</h3>
    <p>选定项目后，可抽查本周的需求和测试点，或用保存的规则重新检查已确认的问题。</p>
  </div>
  <div v-else>
    <section class="panel">
      <div class="line">
        <h3>每周抽检</h3>
        <span v-if="plan" class="muted">{{ plan.week }}</span>
        <el-button link type="primary" :loading="loading" @click="refresh">刷新计划</el-button>
      </div>
      <el-alert v-if="error" :title="error" :closable="false" type="error" />
      <template v-else-if="plan && !loading">
        <div v-if="current" class="line">
          <p>本周已生成评测报告 {{ current.id }}，共 {{ current.total_samples }} 条。{{ current.config_snapshot.judge?.enabled ? '已启用 AI 辅助。' : '仅用规则检查。' }}</p>
          <el-button type="primary" @click="emit('open',current)">打开本周报告</el-button>
        </div>
        <template v-else>
          <p>{{ plan.note }}</p>
          <div v-for="(item,i) in plan.items" :key="i" class="entry">
            <span>{{ item.chain === 'requirement' ? '需求' : '测试点' }}</span>
            <strong>{{ item.blind ? '先读原文，再核对需求' : item.title }}</strong>
            <span>{{ item.blind ? '原文抽检' : item.sample_kind === 'risk' ? '待复核' : '随机草稿' }}</span>
          </div>
          <div v-if="plan.items.length" class="line options">
            <el-checkbox v-model="judge" :disabled="creating">AI 辅助</el-checkbox>
            <span :class="judge ? 'warn' : 'muted'">{{ judge ? '发送样本给模型，可能产生费用' : '默认只用规则，每周保留一份报告' }}</span>
            <el-button type="primary" :loading="creating" @click="create">开始本周抽检（{{ plan.items.length }} 条）</el-button>
          </div>
          <p v-else>近 7 天暂无符合条件的需求或测试点。检查用例请点「开始一次评测」。</p>
        </template>
        <el-button v-if="history.length" type="primary" link @click="emit('history')">查看历次抽检</el-button>
      </template>
    </section>
    <section class="panel">
      <div class="line">
        <h3>回归规则</h3>
        <span class="muted">草稿经确认后才参与检查</span>
        <el-button @click="editing=!editing">{{ editing ? '收起表单' : '添加规则' }}</el-button>
        <el-button type="primary" :loading="checking" :disabled="!active || !!changing" @click="check">检查已确认规则（{{ active }}）</el-button>
      </div>
      <EvaluationRule v-if="editing" :project="project" :datasets="datasets" @saved="saved" @refresh-datasets="emit('refreshDatasets')" />
      <el-alert v-if="ruleError" title="规则读取失败" type="error" :closable="false"><el-button link @click="loadRules">重新加载</el-button></el-alert>
      <p v-else-if="!rules.length && !rulesLoading">还没有回归规则。可添加需反复核对的关键词，也可从复核页保存草稿。</p>
      <div v-if="result" class="result" role="status">
        本次检查 {{ result.checked }} 条，符合 {{ result.passed }}，不符合 {{ result.failed }}，覆盖不完整 {{ result.incomplete }}，跳过 {{ result.skipped }}。
        <div v-for="v in result.violations" :key="v.id">
          <strong>规则 {{ v.id }} · {{ v.note }}</strong>
          <span v-if="v.missing_golden?.count"> · {{ v.missing_golden.count }} 条缺少基准</span>
          <span v-if="v.kind === 'must_include'"> · 这个范围内没有匹配的文字</span>
          <details v-for="group in affected(v)" :key="group.label">
            <summary>{{ group.label }}（最多显示 50 条）</summary>
            <router-link v-for="ref in group.values" :key="ref" :to="targetLink(ref, v.case_type)">{{ targetName(ref) }}</router-link>
          </details>
        </div>
      </div>
      <article v-for="rule in rules" :key="rule.id" class="rule">
        <div>
          <strong>{{ label(rule) }} · {{ regressionKindLabel(rule.kind) }}</strong> <span class="muted">规则 {{ rule.id }}</span>
          <p>{{ rule.kind === 'match_golden' ? '基准编号 ' + rule.dataset_id : rule.note }}</p>
          <p v-if="rule.availability_note" class="check-note">{{ rule.availability_note }}</p>
          <p v-else-if="rule.last_check_status === 'skipped'" class="check-note">上次检查没有可判断的对象，请核对规则范围和当前有效产出后再检查。</p>
          <span v-if="rule.document_id" class="muted">限定文档 {{ rule.document_id }}</span>
        </div>
        <el-tag size="small" :type="regressionStatusTagType(rule.status)">{{ regressionStatusLabel(rule.status) }}</el-tag>
        <span v-if="rule.last_checked_at" class="muted">最近检查 {{ formatDateTime(rule.last_checked_at) }}
          <el-tag size="small" :type="regressionCheckStatusTagType(rule.last_check_status)">{{ regressionCheckStatusLabel(rule.last_check_status) }}</el-tag>
        </span>
        <el-button v-if="rule.status !== 'confirmed'" link type="primary" :disabled="checking || !!changing || rule.match_available === false" @click="change(rule.id,'confirmed')">确认启用</el-button>
        <el-button v-if="rule.status !== 'dismissed'" link :disabled="checking || !!changing" @click="change(rule.id,'dismissed')">忽略</el-button>
      </article>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import {
  checkRegressions, createSamplingRun, getSamplingPlan, listEvaluationRuns, listRegressions, patchRegression,
  type EvaluationDatasetListItem, type EvaluationRunSummary, type EvaluationSamplingPlan, type EvaluationRegressionConstraint,
  type EvaluationRegressionCheck, type EvaluationRegressionCheckViolation,
} from "@/api/evaluations";
import { regressionKindLabel,regressionStatusLabel,regressionStatusTagType,regressionCheckStatusLabel,regressionCheckStatusTagType } from "@/utils/labels";
import { formatDateTime } from "@/utils/datetime";
import EvaluationRule from "./EvaluationRule.vue";

const props = defineProps<{project:number | null;datasets:EvaluationDatasetListItem[]}>();
const emit = defineEmits<{open:[row:EvaluationRunSummary];history:[];refreshDatasets:[]}>();
const plan=ref<EvaluationSamplingPlan>();
const history=ref<EvaluationRunSummary[]>([]);
const current=computed(()=>history.value.find(run=>run.source_ref === "sampling:"+plan.value?.week || run.source_ref === "sampling:"+props.project+":"+plan.value?.week));
const judge=ref(false), creating=ref(false), loading=ref(false), error=ref("");
const rules=ref<EvaluationRegressionConstraint[]>([]);
const editing=ref(false), checking=ref(false), changing=ref<number>(), rulesLoading=ref(false), ruleError=ref(false);
const result=ref<EvaluationRegressionCheck>();
const active=computed(()=>rules.value.filter(rule=>rule.status==="confirmed").length);
let disposed=false;
onUnmounted(()=>{disposed=true;});
onMounted(()=>{ if (props.project && props.project>0) {void refresh();void loadRules();} });

async function refresh() {
  if (!props.project || loading.value) return;
  loading.value=true;
  error.value="";
  try {
    const [week,runs] = await Promise.all([getSamplingPlan(props.project),listEvaluationRuns({project_id:props.project,source_type:"sampling",size:10})]);
    plan.value=week;
    history.value=runs.items;
  } catch {error.value="无法核对本周计划，请刷新后重试。";}
  finally {loading.value=false;}
}
async function create() {
  if (!props.project || !plan.value?.items.length || creating.value) return;
  creating.value=true;
  try {
    const row=await createSamplingRun({project_id:props.project,judge_enabled:judge.value});
    if (!disposed && row.project_id===props.project) emit("open",row);
  } catch {if (!disposed) await refresh();}
  finally {creating.value=false;}
}
async function loadRules() {
  if (!props.project) return;
  rulesLoading.value=true;
  ruleError.value=false;
  try {rules.value=(await listRegressions(props.project)).items;}
  catch {ruleError.value=true;}
  finally {rulesLoading.value=false;}
}
async function saved() {
  editing.value=false;
  result.value=undefined;
  await loadRules();
}
async function change(id:number,status:string) {
  changing.value=id;
  try { await patchRegression(id,status);result.value=undefined;await loadRules(); }
  catch { emit("refreshDatasets"); await loadRules(); }
  finally {changing.value=undefined;}
}
async function check() {
  if (!props.project || checking.value) return;
  checking.value=true;
  result.value=undefined;
  try {result.value=await checkRegressions(props.project);emit("refreshDatasets");await loadRules();}
  catch { /* 失败时不延用旧的本次统计 */ }
  finally {checking.value=false;}
}
function label(r:EvaluationRegressionConstraint) {
  if (r.chain==="testcase") return r.case_type==="api"?"接口用例":r.case_type==="functional"?"功能用例":"用例";
  return r.chain==="requirement"?"需求":"测试点";
}
function affected(v:EvaluationRegressionCheckViolation) {
  return [{label:"不符合的对象",values:v.violations},{label:"缺少基准",values:v.missing_golden?.target_refs || []}].filter(g=>g.values.length);
}
function targetName(ref:string) {
  const [kind,id]=ref.split(":");
  return (kind==="requirement"?"需求":kind==="testpoint"?"测试点":"用例")+" "+id;
}
function targetLink(ref:string,caseType:string|null) {
  const [kind,id]=ref.split(":");
  const base={project_id:String(props.project)};
  if(kind==="requirement") return {path:"/requirements",query:{...base,requirement_id:id,review_status:"all"}};
  if(kind==="testpoint") return {path:"/testpoints",query:{...base,testpoint_id:id,review_status:"all"}};
  return {path:"/testcases",query:{...base,case_id:id,case_type:caseType || "functional",status:"all"}};
}
</script>

<style scoped>
.panel .rule .check-note { color: var(--el-color-warning-dark-2); max-width: 46em; white-space:normal }
.panel {padding:18px 20px;margin-bottom:16px;border:1px solid var(--app-border);border-radius:10px;background:var(--app-card-bg);font-size:14px;line-height:1.65}
.line,.rule {display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap}
.line h3 {margin:0;font-size:16px}
.line .muted,.rule>div {margin-right:auto}
.panel .el-button {margin-left:0}
.options {margin:12px 0}
.warn {color:var(--el-color-danger)}
.entry,.rule {padding:10px 0;border-top:1px solid var(--app-border);overflow-wrap:anywhere}
.entry {display:grid;grid-template-columns:70px minmax(0,1fr) 110px;gap:8px}
.entry span {color:var(--app-text-secondary)}
.entry strong {font-weight:500}
.rule p {margin:3px 0}
.rule,.result {margin-top:12px}
.result {padding:12px;background:var(--app-fill);border-radius:8px}
.result a {display:inline-block;margin-right:14px;color:var(--el-color-primary)}
.result summary {cursor:pointer}
@media(max-width:620px){.panel {padding:12px}.entry {grid-template-columns:46px 1fr 68px}}
</style>
