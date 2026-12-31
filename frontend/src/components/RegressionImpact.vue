<template>
  <section ref="panel" class="regression-impact" aria-label="变更影响分析">
    <div v-if="!editing && singleRequirement" class="line source-title">
      <div v-if="names.has(singleRequirement)">
        <router-link :to="requirementLink(singleRequirement)" target="_blank" rel="noopener noreferrer">{{ names.get(singleRequirement) }}</router-link>
        <small>需求编号 {{ singleRequirement }}</small>
      </div>
      <strong v-else>需求编号 {{ singleRequirement }}</strong>
      <el-button plain size="small" @click="editing=true">调整范围</el-button>
    </div>
    <div v-else-if="!editing && analysis" class="line source-title">
      <strong>{{ scopeSummary }}</strong>
      <el-button plain size="small" @click="editing=true">调整范围</el-button>
    </div>
    <p v-else-if="!analysis && initialRequirement && busy==='analysis'" role="status">正在查找关联检查…</p>
    <template v-else>
    <p>从报告中添加需求，或直接填编号。也可单独按接口或源码查找。</p>
    <div class="fields">
      <div v-if="requirements?.length">
        <span>按标题查找</span>
        <el-select :model-value="null" aria-label="按标题添加需求" filterable placeholder="搜索并添加需求" @change="addRequirement">
          <el-option v-for="r in requirements" :key="r.id" :value="r.id" :label="r.title+' · 编号 '+r.id" />
        </el-select>
      </div>
      <label>需求编号
        <el-input v-model="form.requirements" aria-label="需求编号" autocomplete="off" clearable
          placeholder="如 12, 35，用逗号或空格分隔" />
      </label>
    </div>
    <details>
      <summary>按接口、文档差异或源码查找{{ form.operations || form.files || form.before || form.after ? "（已填写）" : "" }}</summary>
      <p>请用路径模板，勿粘贴单号、凭据或完整网址。</p>
      <div class="fields">
      <label>接口方法与路径
        <el-input v-model="form.operations" type="textarea" :rows="2" spellcheck="false" aria-label="接口方法与路径"
          placeholder="每行一项，如 GET /orders/{id}" />
      </label>
      <label>相对源码路径
        <el-input v-model="form.files" type="textarea" :rows="2" spellcheck="false" aria-label="相对源码路径"
          placeholder="每行一项，如 src/orders.vue" />
      </label>
      <div v-for="field in docFields" :key="field.key">
        <span>{{ field.label }}</span>
        <el-select v-model="form[field.key]" :aria-label="field.label" clearable filterable
          :disabled="!options?.documents.length" :placeholder="options?.documents.length ? '按需选择' : '暂无可选文档'">
          <el-option v-for="doc in options?.documents" :key="doc.id" :value="doc.id" :label="doc.name + ' · 编号 ' + doc.id" />
        </el-select>
      </div>
    </div>
    <p v-if="options">
      <span v-if="options.scan_id">最新扫描编号 {{ options.scan_id }}{{ commit ? ' · ' + commit : '' }}。请确认与变更对应。</span>
      <span v-else>无源码扫描快照，未匹配路径需人工确认。</span>
      对比需选两份不同的接口文档。
    </p>
    </details>
    <p v-if="optionsError" class="alert" role="alert">未能读取接口文档及扫描信息。<el-button link type="primary" @click="loadOptions()">重新读取</el-button></p>
    <p v-else-if="!options" role="status">正在读取本项目的接口文档与扫描信息…</p>
    <div class="actions">
      <el-button type="primary" :loading="busy === 'analysis'" :disabled="!!busy" @click="analyze()">分析影响</el-button>
      <el-button text @click="reset()">清空输入</el-button>
    </div>
    </template>
    <p v-if="error" role="alert" class="alert">{{ error }}</p>
    <template v-if="report">
      <div class="overview" role="status">
        <strong>候选 {{ report.candidates.length }} 项 · 可交接 {{ eligible }} 项 · 缺口 {{ report.gaps.length }} 项</strong>
        <p>{{ singleRequirement ? '按这条需求的已有关联查找，尚未执行。' : '同一检查只列一次，尚未执行。筛选不改变选中范围。' }}</p>
      </div>
      <RegressionAdvice v-if="analysis && !editing" :scope="analysis.scope" :report="report"
        :link="preparation && analysis.scope.requirement_ids.includes(preparation.target)?preparation:undefined"
        :selected="selected" :references="references" :blocked="!!busy" @locate="locate"
        @choose="includeApi" @reference="includeManual" @chosen="showChosen" />
      <details v-if="!singleRequirement && report.changes.length">
        <summary>查看变更明细（{{ report.changes.length }} 项）</summary>
        <ul><li v-for="(change, i) in report.changes" :key="i">{{ change }}</li></ul>
      </details>
      <div v-if="report.gaps.length" class="gaps">
        <strong>需要人工核对的缺口</strong>
        <div v-for="(gap, i) in report.gaps" :key="i" class="gap">
          <span>{{ gap }}</span>
          <el-button v-if="singleRequirement && !report.candidates.length && report.changes.length && report.gaps.length===1"
            type="primary" plain @click="prepare(['gap-0'])">为这条需求起草核验单</el-button>
          <label v-else class="check"><input type="checkbox" v-model="references" :value="'gap-' + i"
            :aria-label="'引用缺口 ' + (i + 1) + ' 到核验单'" :disabled="referenceDisabled('gap-' + i)" />引用到核验单</label>
        </div>
      </div>
      <p v-if="!report.candidates.length">没有匹配的检查。请核实编号和路径，或在核验单中手动补充行为。</p>
      <template v-else>
        <strong ref="listHeading">候选检查</strong>
        <p>只有已审、生效且能独立运行的接口用例可交接。存在前置依赖时，请到接口回归中另行编排整条链。</p>
        <div v-if="report.candidates.length > 1" class="actions">
          <el-select v-if="sources.length>1" v-model="source" class="filter" aria-label="筛选关联需求" placeholder="全部关联需求" filterable clearable>
            <el-option v-for="r in sources" :key="r.id" :value="r.id" :label="r.label" />
          </el-select>
          <el-input v-model="filter" aria-label="筛选候选" placeholder="按标题或编号筛选" clearable class="filter" />
          <label class="check" v-if="eligible && eligible < report.candidates.length">
            <input type="checkbox" v-model="onlyEligible" />只看可交接
          </label>
          <label v-if="selected.length || references.some(key=>!key.startsWith('gap-'))" class="check">
            <input type="checkbox" v-model="chosenOnly" />只看已勾选
          </label>
          <span>显示 {{ filtered.length }} / {{ report.candidates.length }} 项</span>
          <span v-if="(filter || source != null || onlyEligible || chosenOnly) && (references.length || selected.length)">筛选保留已勾选项</span>
        </div>
        <p v-if="!filtered.length">没有符合当前筛选的检查。<el-button link type="primary" @click="clearFilter()">清除筛选</el-button></p>
        <article v-for="row in visibleRows" :key="row.kind + '-' + row.id" :data-candidate="row.kind + '-' + row.id">
          <div class="line headline">
            <router-link :to="target(row)" target="_blank" rel="noopener noreferrer">{{ row.name }}</router-link>
            <span :class="row.selectable ? 'ready' : 'review'">{{ row.selectable ? '可交接' : '需复核' }}</span>
          </div>
          <div class="line metadata">
            <span>{{ kindLabels[row.kind] }}编号 {{ row.id }} · 版本 {{ row.version }}</span>
            <router-link v-if="row.requirement_id && row.requirement_id!==singleRequirement"
              :to="requirementLink(row.requirement_id)" target="_blank" rel="noopener noreferrer">
              {{ sourceLabel(row.requirement_id) }}
            </router-link>
          </div>
          <p v-if="!singleRequirement && otherReasons(row)">命中依据 · {{ otherReasons(row) }}</p>
          <p v-if="row.blockers.length" class="review">{{ row.blockers.join("、") }}</p>
          <div class="line">
            <label v-if="row.selectable" class="check">
              <input type="checkbox" v-model="selected" :value="row.id" :aria-label="'选择接口用例编号 ' + row.id"
                :disabled="!!busy || (selected.length >= API_SELECTION_LIMIT && !selected.includes(row.id))" />选入接口回归
            </label>
            <label class="check"><input type="checkbox" v-model="references" :value="row.kind + '-' + row.id"
              :aria-label="'引用' + kindLabels[row.kind] + '编号 ' + row.id + ' 到核验单'"
              :disabled="referenceDisabled(row.kind + '-' + row.id)" />引用到核验单</label>
          </div>
        </article>
        <div v-if="pages > 1" class="actions">
          <el-button size="small" :disabled="page === 1" @click="changePage(-1)">上一页</el-button>
          <span>{{ page }} / {{ pages }}</span>
          <el-button size="small" :disabled="page === pages" @click="changePage(1)">下一页</el-button>
        </div>
      </template>
      <div class="result-actions">
        <p>导出包含全部候选与缺口，另标所选接口。文件仅供复核。</p>
        <div class="actions">
          <el-button :loading="busy === 'md'" :disabled="!!busy" @click="handle('md')">导出 Markdown</el-button>
          <el-button :loading="busy === 'json'" :disabled="!!busy" @click="handle('json')">导出 JSON</el-button>
        </div>
        <p v-if="selected.length">交接后请再选环境并预演。</p>
        <p v-if="references.length">引用仅用于人工核验，请自行核实行为和预期。</p>
      </div>
      <div v-if="selected.length || references.length || actionError" class="handoff">
        <div v-if="selected.length" class="actions">
          <el-button type="primary" :disabled="!!busy" :loading="busy === 'handoff'" @click="handle('handoff')">带选例去接口回归</el-button>
          <span>已选 {{ selected.length }} / {{ API_SELECTION_LIMIT }}</span>
          <el-button v-if="outsideCount" link type="primary" @click="showChosen()">另有 {{ outsideCount }} 项在筛选外，查看已选</el-button>
          <el-button link :disabled="!!busy" @click="selected = []">清空接口选择</el-button>
        </div>
        <div v-if="references.length" class="actions">
          <el-button type="primary" :disabled="!!busy" @click="prepare()">起草核验单</el-button>
          <span>已引用 {{ references.length }} / {{ referenceLimit }}</span>
          <el-button link :disabled="!!busy" @click="references = []">清空核验引用</el-button>
        </div>
        <p v-if="actionError" class="alert" role="alert">{{ actionError }}</p>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import type { CoverageRequirement } from "@/api/reports";
import { useRouter } from "vue-router";
import {mergeSelection} from "@/utils/regressionPlan";
import RegressionAdvice from "./RegressionAdvice.vue";
import { type AdviceRow, type PreparationLink, analyzeImpact, confirmImpact, impactOptions, type ImpactCandidate, type ImpactOptions, type ImpactReport, type ImpactScope } from "@/api/impact";
import { API_SELECTION_LIMIT, saveApiSelection } from "@/utils/apiSelection";
import { draftItems, exactConfirmation, exportImpact, kindLabels, makeScope, referenceLimit, validOptions, validReport, type ImpactFields } from "@/utils/regressionImpact";

type Link = Pick<CoverageRequirement,"project_id"|"id"|"title">;
const props = defineProps<{ projectId: number; preparation?:PreparationLink; initialRequirement?: Link; requirements?: Link[] }>();
const emit = defineEmits<{ prepare: [items: { label: string; expected: string }[], title:string, hints:string[]] }>();
const router = useRouter();
const panel = ref<HTMLElement>();
const listHeading = ref<HTMLElement>();
const docFields = [{key: "before", label: "变更前接口文档"}, {key: "after", label: "变更后接口文档"}] as const;
const blank = (): ImpactFields => ({requirements:"",operations:"",files:"",before:null,after:null});
const form = ref(blank());
const editing=ref(true);
const names = computed(()=>new Map((props.requirements || [])
  .filter(r=>r.project_id===props.projectId).map(r=>[r.id,r.title])));
function sourceLabel(id:number) {
  return names.value.has(id) ? names.value.get(id)+" · 需求编号 "+id : "需求编号 "+id;
}
function requirementLink(id:number) {
  return {path:"/requirements", query:{project_id:String(props.projectId),requirement_id:String(id)}};
}
function addRequirement(id:number) {
  if (!names.value.has(id)) return;
  const ids=form.value.requirements.trim().split(/[\s,，、]+/).filter(Boolean);
  if (!ids.some(v=>v.replace(/^#/,"")===String(id))) form.value.requirements=[...ids,String(id)].join(", ");
}
const options = shallowRef<ImpactOptions>();
const commit = computed(() => /^[0-9a-f]{7,64}$/i.test(options.value?.commit || "") ? options.value!.commit.slice(0, 12) : "");
const optionsError = ref(false);
type Action = "handoff" | "md" | "json";
const busy = ref<Action | "analysis" | "">("");
const error = ref("");
const actionError = ref("");
const analysis = shallowRef<{scope: ImpactScope; report: ImpactReport}>();
const report = computed(() => analysis.value?.report);
const selected = ref<number[]>([]);
const references = ref<string[]>([]);
const eligible = computed(() => report.value?.candidates.filter(c => c.selectable).length || 0);
const page = ref(1);
const pageSize = 10;
const singleRequirement = computed(() => {
  const scope=analysis.value?.scope;
  return scope && scope.requirement_ids.length===1 && !scope.operations.length && !scope.files.length &&
    !scope.before_id ? scope.requirement_ids[0] : undefined;
});
const scopeSummary=computed(()=>{
  const scope=analysis.value?.scope;
  if (!scope) return "";
  return [scope.requirement_ids.length && scope.requirement_ids.length+" 条需求",
    scope.operations.length && scope.operations.length+" 个接口",
    scope.files.length && scope.files.length+" 个源码文件", scope.before_id && "接口文档对比"].filter(Boolean).join(" · ");
});
function otherReasons(row:ImpactCandidate) {
  return row.reasons.filter(reason=>reason!=="需求编号 "+row.requirement_id).join("、");
}
const filter = ref("");
const onlyEligible = ref(false);
const source=ref<number>();
const chosenOnly=ref(false);
const sources=computed(()=>{
  const counts=new Map<number,number>();
  for (const c of report.value?.candidates || []) {
    const id=c.requirement_id || 0;
    counts.set(id,(counts.get(id)||0)+1);
  }
  return Array.from(counts, ([id,n])=>({id,label:(id ? sourceLabel(id) : "未绑定需求")+" · "+n+" 项"}));
});
watch([references,selected],()=>{
  if (!selected.value.length && !references.value.some(k=>!k.startsWith("gap-"))) chosenOnly.value=false;
}, {deep:true});
const filtered = computed(() => {
  const text = filter.value.toLowerCase().trim();
  return (report.value?.candidates || []).filter(c => (!onlyEligible.value || c.selectable)
    && (source.value==null || (c.requirement_id||0)===source.value)
    && (!chosenOnly.value || (c.kind==="api" && selected.value.includes(c.id)) || references.value.includes(c.kind+"-"+c.id))
    && (!text || (/^#?[0-9]+$/.test(text) ? String(c.id)===text.replace(/^#/,"") : c.name.toLowerCase().includes(text))));
});
watch([filter,onlyEligible,source,chosenOnly],()=>{ page.value=1; }, {flush:"sync"});
const outsideCount=computed(()=>{
  const ids=new Set(filtered.value.filter(c=>c.kind==="api").map(c=>c.id));
  return selected.value.filter(id=>!ids.has(id)).length;
});
function clearFilter() {
  source.value=undefined;
  filter.value="";
  onlyEligible.value=chosenOnly.value=false;
}
async function locate(row:AdviceRow){
  clearFilter();
  const index=filtered.value.findIndex(c=>c.kind===row.kind && c.id===row.id);
  if(index<0)return;
  page.value=Math.floor(index/pageSize)+1;
  await nextTick();
  const el=panel.value?.querySelector<HTMLElement>('[data-candidate="'+row.kind+'-'+row.id+'"]');
  el?.scrollIntoView({block:"center"});
  el?.querySelector("a")?.focus({preventScroll:true});
}
function showChosen() {
  clearFilter();
  chosenOnly.value=true;
  nextTick(()=>listHeading.value?.scrollIntoView({block:"start"}));
}
const pages = computed(() => Math.ceil(filtered.value.length / pageSize));
const visibleRows = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize));
let revision = 0;
let context = 0;

function invalidate() {
  ++revision;
  error.value = actionError.value = busy.value = "";
  analysis.value = undefined;
  clearFilter();
  page.value = 1;
  selected.value = [];
  references.value = [];
}
function reset() { form.value = blank(); }
watch(form, invalidate, {deep:true,flush:"sync"});
watch(() => props.projectId, () => {
  reset();
  if (props.initialRequirement) form.value.requirements=String(props.initialRequirement.id);
  if (!props.initialRequirement) void loadOptions();
  // A row click explicitly requests a scoped, read-only lookup. Options are independent.
  if (props.initialRequirement) void analyze();
}, {immediate:true,flush:"sync"});
onBeforeUnmount(() => { ++revision; ++context; });

watch(editing, (on) => { if (on && !options.value && !optionsError.value) void loadOptions(); });
async function loadOptions() {
  const current = ++context;
  options.value = undefined;
  optionsError.value = false;
  try {
    if (!(props.projectId > 0)) throw new Error();
    const data = await impactOptions(props.projectId);
    if (current !== context) return;
    if (!validOptions(data, props.projectId)) throw new Error();
    options.value = data;
  } catch {
    if (current === context) optionsError.value = true;
  }
}

async function analyze() {
  if (busy.value) return;
  invalidate();
  const current = revision;
  let scope: ImpactScope;
  try {
    scope = makeScope(props.projectId, form.value);
  } catch (err) {
    error.value = (err as Error).message;
    return;
  }
  try {
    busy.value = "analysis";
    const data = await analyzeImpact(scope);
    if (current !== revision) return;
    if (!validReport(data, props.projectId)) throw new Error();
    analysis.value = {scope, report:data};
    editing.value=false;
  } catch (err: any) {
    if (current !== revision) return;
    if (!options.value && !optionsError.value) void loadOptions();
    error.value = [400,404,409,422].includes(err?.response?.status)
      ? "无法分析，请核对本项目的需求编号、路径和文档是否有效，再重试。"
      : "未取得完整的分析结果，请检查连接后重试。";
  } finally {
    if (current === revision) busy.value = "";
  }
}

function includeApi(ids:number[]){
  if(busy.value || !report.value)return;
  const allowed=new Set(report.value.candidates.filter(row=>row.selectable && row.kind==="api").map(row=>row.id));
  const next=mergeSelection(selected.value,ids,API_SELECTION_LIMIT);
  if(next && ids.every(id=>allowed.has(id)))selected.value=next;
}
function includeManual(keys:string[]){
  if(busy.value || !report.value)return;
  const allowed=new Set(report.value.candidates.filter(row=>row.kind==="functional").map(row=>row.kind+"-"+row.id));
  const next=mergeSelection(references.value,keys,referenceLimit);
  if(next && keys.every(key=>allowed.has(key)))references.value=next;
}
function referenceDisabled(id: string) {
  return !!busy.value || (references.value.length >= referenceLimit && !references.value.includes(id));
}
function prepare(keys=references.value) {
  if (!report.value || busy.value || report.value.project_id !== props.projectId) return;
  try {
    const names=new Map(report.value.candidates.map(c=>[c.kind+"-"+c.id,c.name]));
    // Show source names for orientation only. The user must explicitly adopt any text.
    emit("prepare", draftItems(report.value, keys),singleRequirement.value ? "需求编号 "+singleRequirement.value+" 变更核验" : "",
      keys.map(k=>names.get(k) || ""));
  } catch {
    actionError.value = "核验引用已变化，请重新勾选。";
  }
}
function target(row: ImpactCandidate) {
  const project_id = String(props.projectId);
  return row.kind === "web"
    ? {path:"/e2e/scenarios", query:{project_id,scenario_id:String(row.id)}}
    : {path:"/testcases", query:{project_id,case_type:row.kind,status:"all",case_id:String(row.id)}};
}
function changePage(delta: number) {
  page.value += delta;
  nextTick(() => listHeading.value?.scrollIntoView({block:"start"}));
}

async function handle(action: Action) {
  const snapshot = analysis.value;
  if (!snapshot || busy.value || props.projectId !== snapshot.scope.project_id) return;
  const ids = [...selected.value];
  if (!ids.length && action === "handoff") return;
  const current = revision;
  busy.value = action;
  actionError.value = "";
  const {scope, report} = snapshot;
  let confirmed = false;
  try {
    const checked = ids.length ? await confirmImpact(scope,report.fingerprint,ids) : null;
    if (current !== revision) return;
    // 切离页签后仍可能收到确认响应，此时不能跳转或触发下载。
    if (!panel.value?.getClientRects().length) {
      actionError.value = "已切换页面，本次操作已取消。请确认范围后重试。";
      return;
    }
    if (ids.length && !exactConfirmation(report,ids,checked)) throw new Error();
    confirmed = true;
    if (action === "handoff") {
      const reference = saveApiSelection(scope.project_id, ids);
      const failed = await router.push({ path:"/executions",query:{ project_id:String(scope.project_id),selection_ref:reference } });
      if (failed) actionError.value = "未进入接口回归，所选范围仍保留在此页。";
    } else {
      const content = exportImpact(action, scope, report, ids, checked);
      const blob = new Blob([content], { type: action === "json" ? "application/json" : "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "impact-project-" + scope.project_id + "." + action;
      try { link.click(); } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
    }
  } catch (err: any) {
    if (current !== revision) return;
    if (!confirmed) {
      invalidate();
      error.value = err?.response?.status === 409
        ? "变更范围或用例已更新，未交接或导出。请重新分析后再勾选。"
        : "无法确认已选用例，未交接或导出。请检查连接并重新分析。";
    } else {
      actionError.value = action === "handoff" ? "交接失败，未发起执行。请检查标签页存储后重试。" : "未能导出，请重新分析后再试。";
    }
  } finally {
    if (current === revision) busy.value = "";
  }
}
</script>

<style scoped>
.regression-impact {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-3);
  color: var(--app-text-primary);
  font-size: var(--app-font-size);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.regression-impact p { color: var(--app-text-secondary); margin: 0; }
summary { cursor:pointer; color:var(--app-brand); }
details[open] { display:block; }
details[open] > * + * { margin-top:var(--space-2); }
.filter { width:min(300px, 100%); }
.source-title, .headline { justify-content:space-between; }
.source-title { padding:4px 0; }
.source-title > div, .headline a { min-width:0; flex:1 1 160px; }
.source-title a, .headline a { font-size:16px; font-weight:600; text-decoration:none; color:var(--app-brand); }
.source-title a::after, .headline a::after { content:" ↗"; font-size:13px; }
.source-title a:hover, .headline a:hover { text-decoration:underline; color:var(--app-brand); }
.source-title small,.metadata { display:block; font-size:13px; color:var(--app-text-secondary); }
.source-title small { margin-top:2px; }
.fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3); }
.fields > * { display: grid; min-width: 0; grid-template-columns: minmax(0, 1fr); gap: var(--space-1); }
.wide { grid-column: 1/-1; }
.line, .gap, .actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); }
.actions :deep(.el-button + .el-button) { margin-left: 0; }
.overview, .gaps, article { border-radius: var(--radius-md); padding: var(--space-3); }
.overview { background: var(--app-info-surface); }
.gaps { background: var(--app-fill); border-left: 3px solid var(--app-warning); }
.gap { justify-content: space-between; padding-top: var(--space-2); }
ul { margin: var(--space-1) 0 0; padding-left: var(--space-5); }
article { display: grid; grid-template-columns: minmax(0,1fr); gap: var(--space-1); border: 1px solid var(--app-border); }
article .metadata { font-size:13px; }
article a { color: var(--app-brand); text-underline-offset: 3px; }
.line { color: var(--app-text-secondary); }
.ready { color: var(--app-success-text); }
.regression-impact .review { color: var(--app-warning-text); }
.regression-impact .alert { color: var(--app-danger-text); }
.check { display: inline-flex; gap: var(--space-1); align-items: center; min-height: 32px; cursor: pointer; }
.check input { accent-color: var(--app-brand); width: 16px; height: 16px; margin: 0; }
.result-actions { display: grid; grid-template-columns: minmax(0,1fr); gap: var(--space-2); border-top: 1px solid var(--app-border); padding-top: var(--space-3); }
.handoff { position:sticky; bottom:0; background:var(--app-card-bg); padding:10px 0; display:grid; gap:6px; border-top:1px solid var(--app-border); z-index:2; }
@media (max-width: 660px) {
  .fields { grid-template-columns: minmax(0,1fr); }
  .actions { gap: var(--space-2); }
}
</style>
