<template>
  <el-dialog v-model="visible" :title="golden ? '创建金标数据集' : '开始一次评测'" class="eval-create"
    :width="compact ? '100vw' : 'min(860px, 96vw)'" :top="compact ? '0' : '4vh'" :close-on-click-modal="false" :close-on-press-escape="!saving"
    :show-close="!saving" @closed="emit('close')">
    <el-radio-group v-if="!golden" v-model="purpose" aria-label="评测方式" class="mode">
      <el-radio-button value="quick">快速规则检查</el-radio-button>
      <el-radio-button value="reference">与参考基准对照</el-radio-button>
    </el-radio-group>
    <p v-else class="intro">保存已审核通过的用例快照，之后可以逐条对照当前版本。</p>
    <el-form :model="form" :label-position="compact ? 'top' : 'right'" label-width="82px" :disabled="saving">
      <el-form-item label="项目">
        <el-select v-model="form.project" filterable placeholder="选择要检查的项目">
          <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
      </el-form-item>
      <el-form-item :label="golden ? '用例类型' : '评测对象'">
        <el-radio-group v-model="form.target" :disabled="readingTargets" aria-label="评测对象">
          <el-radio v-for="item in targets" :key="item[0]" :value="item[0]">
            <span>{{ item[1] }}</span>
            <small v-if="source === 'manual_selection' && counts[item[0]] != null" class="target-count">{{ counts[item[0]] }} 条</small>
          </el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="purpose === 'quick'" label="选择范围">
        <el-radio-group v-model="form.source">
          <el-radio value="manual_selection">项目内选取</el-radio>
          <el-radio value="document">按文档</el-radio>
          <el-radio v-if="form.target !== 'requirement'" value="requirement">按需求</el-radio>
          <el-radio v-if="form.target !== 'requirement'" value="generation_batch">生成批次</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="golden" label="基准名称">
        <el-input v-model="form.name" maxlength="120" placeholder="例如  船票退改 · 第 2 版（可留空）" />
      </el-form-item>
      <template v-if="form.project && source !== 'manual_selection'">
        <el-form-item :label="scopeLabel">
          <el-select v-model="form.ref" filterable clearable :placeholder="'按名称或编号查找' + scopeLabel" :loading="loading"
            :remote="source === 'requirement'" :remote-method="searchRequirements"
            :filter-method="source === 'requirement' ? undefined : filterOptions"
            :no-data-text="requirementQuery ? '未找到需求，请换个名称或编号' : '暂无可选' + scopeLabel"
            no-match-text="没有匹配项，请换个名称或编号"
            @visible-change="scopeVisibility" @clear="searchRequirements('')">
            <template v-if="form.ids.length" #header>选择其他{{ scopeLabel }}会清除已选的 {{ form.ids.length }} 条</template>
            <el-option v-for="item in visibleOptions" :key="item.ref" :value="item.ref" :label="item.label" :disabled="item.matched === 0" />
            <template v-if="source === 'requirement' && moreRequirements" #footer>
              <el-button link type="primary" @click="loadOptions(true)">加载更多需求</el-button>
            </template>
          </el-select>
        </el-form-item>
        <div v-if="optionError" class="empty" role="alert">读取{{ scopeLabel }}失败。<el-button type="primary" link @click="loadOptions()">重新加载</el-button></div>
        <div v-else-if="reference && !loading && options.length && options.every(item => item.matched === 0)" class="empty">
          现有基准没有可对照的有效原用例。
          <el-button link type="primary" @click="emit('newDataset', form.project, form.target)">用已通过的用例重新创建</el-button>
        </div>
        <div v-else-if="reference && selectedReference?.matched === 0" class="empty" role="status">
          {{ selectedReference.note || "该基准已没有有效原用例，请重新选择。" }}
        </div>
        <div v-else-if="!loading && !options.length && !requirementQuery && !form.ref" class="empty">
          <template v-if="reference">没有同类型的参考基准。<el-button link type="primary" @click="emit('newDataset', form.project, form.target)">用已通过的用例创建基准</el-button></template>
          <template v-else>暂无匹配的{{ scopeLabel }}，可换个关键词或改用「项目内选取」。</template>
        </div>
      </template>
      <div v-if="reference && selectedReference && selectedReference.matched" class="summary">
        基准共 {{ selectedReference.count }} 条，{{ selectedReference.matched }} 条可对照。
        {{ selectedReference.note || "只对照原用例的当前版本。" }}
      </div>
      <div v-if="readingTargets" class="empty" role="status">正在核对项目内容…</div>
      <div v-else-if="noTargets" class="empty">
        这个项目还没有可检查的内容。
        <router-link :to="{path:'/requirements',query:{project_id:form.project}}">去整理需求</router-link>
      </div>
      <EvaluationPicker v-else-if="pickerReady" :key="pickerKey" :project="form.project!" :target="form.target"
        :source="source" :source-ref="form.ref" :approved-only="golden"
        @update:model-value="form.ids = $event" @summary="selectionSummary = $event" @busy="picking = $event" />
      <el-collapse v-if="!golden && form.project" class="advanced">
        <el-collapse-item :title="'检查设置 · ' + checks.length + ' 项指标' + (form.judge ? ' · 已开启 AI 辅助' : '')" name="advanced">
          <el-form-item label="检查指标">
            <el-checkbox-group v-model="checks">
              <el-checkbox v-for="(title, key) in metrics[form.target]" :key="key" :value="key">{{ title }}</el-checkbox>
              <el-checkbox v-if="reference" value="reference_match" disabled>金标对照</el-checkbox>
            </el-checkbox-group>
          </el-form-item>
          <el-form-item v-if="caseTarget" label="AI 辅助">
            <el-switch v-model="form.judge" aria-label="调用大模型辅助检查" />
            <span class="switch-note">可选。向配置的模型发送样本，可能产生费用。</span>
          </el-form-item>
          <el-form-item label="任务名称"><el-input v-model="form.name" maxlength="120" :placeholder="suggestedName" /></el-form-item>
        </el-collapse-item>
      </el-collapse>
    </el-form>
    <template #footer>
      <div class="actions">
        <div class="status" aria-live="polite">
          <strong>{{ prompt }}</strong>
          <span v-if="!golden" :class="{cost:form.judge}">{{ form.judge ? '会调用模型，可能产生费用' : '仅用规则，不调用模型' }} · 不改原数据</span>
        </div>
        <el-button :disabled="saving" @click="visible=false">取消</el-button>
        <el-button v-if="!golden" :disabled="!ready || saving" @click="submit(false)">仅创建</el-button>
        <el-button type="primary" :disabled="!ready" :loading="saving" @click="submit(true)">{{ golden ? '创建基准' : '创建并执行' }}</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { matchesEvaluation } from "@/utils/evaluationSearch";
import { countEvaluationTargets, preferredEvaluationTarget, type TargetCounts } from "@/utils/evaluationTargets";
import { createEvaluationDataset, createEvaluationRun, listEvaluationBatches, listEvaluationCandidates,
  listEvaluationDatasets, type EvaluationRunSummary, type EvaluationDataset } from "@/api/evaluations";
import { listProjectDocuments } from "@/api/documents";
import type { Project } from "@/api/projects";
import { formatDateTime } from "@/utils/datetime";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import EvaluationPicker from "./EvaluationPicker.vue";

const props = defineProps<{
  projects: Project[]; project: number | null; target?: string; datasetId?: number; golden?: boolean;
}>();
const emit = defineEmits<{
  refreshDatasets: []; close: []; created: [row: EvaluationRunSummary, execute: boolean]; saved: [row: EvaluationDataset];
  newDataset: [project: number, target: string];
}>();
const compact = useNarrowLayout(620);
const visible = ref(true);
const purpose = ref(props.golden ? "golden" : props.datasetId ? "reference" : "quick");
const reference = computed(() => purpose.value === "reference");
const form = reactive({
  project: props.project && props.project > 0 ? props.project : null, target: props.target || "functional_testcase",
  source: "manual_selection", ref: props.datasetId ? "dataset:" + props.datasetId : "",
  ids: [] as number[], judge: false, name: "",
});
const metrics: Record<string, Record<string,string>> = {
  functional_testcase: {structure_completeness:"结构完整性",association:"需求或测试点关联",expected_verifiability:"预期结果可验证",duplicate_detection:"重复用例",traceability:"需求追溯"},
  api_testcase: {contract_conformance:"接口契约一致性",request_completeness:"请求完整性",association:"关联有效",contract_source:"契约来源",document_source:"文档来源",business_association:"业务需求关联"},
  requirement: {structure:"标题和描述",evidence_traceable:"引文可追溯",state_consistency:"审核状态一致",duplicate:"重复候选"},
  testpoint: {structure:"标题完整",association:"需求或规则关联",expected_verifiable:"预期可判定",duplicate:"重复候选"},
};
const targets = computed(() => [
  ["functional_testcase","功能用例"],["api_testcase","接口用例"],
  ...(purpose.value === "quick" ? [["requirement","需求分析"],["testpoint","需求测试点"]] : []),
]);
const caseTarget = computed(() => form.target.endsWith("_testcase"));
const source = computed(() => reference.value ? "dataset" : form.source);
const scopeLabel = computed(() => ({dataset:"参考基准",generation_batch:"生成批次",document:"文档",requirement:"需求"}[source.value]));
const checks = ref<string[]>([]);
const selectionSummary = ref("");
const picking = ref(false);
const saving = ref(false);
const loading = ref(false);
const optionError = ref(false);
type ScopeOption = { ref: string; label: string; count?: number; matched?: number; note?: string };
const options = ref<ScopeOption[]>([]);
// 远程搜索会替换下拉候选，已选需求可能不在当前页。取消查找后仍按原名称创建任务。
const selectedRequirement = ref<ScopeOption>();
watch(() => form.ref, ref => {
  selectedRequirement.value = source.value === "requirement" ? options.value.find(item => item.ref === ref) : undefined;
});
function scopeVisibility(open: boolean) {
  optionQuery.value = "";
  if (open && requirementQuery.value) searchRequirements("");
}
const optionQuery = ref("");
function filterOptions(value: string) { optionQuery.value = value; }
const visibleOptions = computed(() => {
  if (source.value === "requirement" || !optionQuery.value) return options.value;
  const type = source.value === "dataset" ? "基准" : source.value === "document" ? "文档" : "批次";
  return options.value.filter(item => matchesEvaluation(optionQuery.value, Number(item.ref.split(":")[1]), item.label, type));
});
const selectedReference = computed(() => options.value.find(item => item.ref === form.ref));
const counts = ref<TargetCounts>({});
const readingTargets = ref(false);
const noTargets = computed(() => purpose.value === "quick" && source.value === "manual_selection" &&
  !!form.project && targets.value.every(([key]) => counts.value[key] === 0));
let countTicket = 0;
watch([() => form.project, purpose], async ([project, mode], [, previous]) => {
  const ticket = ++countTicket;
  counts.value = {};
  readingTargets.value = !!project && mode !== "reference";
  if (!project || mode === "reference") return;
  const values = await countEvaluationTargets(key => listEvaluationCandidates({
    project_id:project, target_type:key, approved_only:props.golden, page:1, size:1,
  }), props.golden);
  if (ticket !== countTicket) return;
  counts.value = values;
  // 首次推荐时已明确点选的对象保持原意。仅在打开通用入口、切换项目或回到快速检查时择优。
  if (previous || !props.target) form.target = preferredEvaluationTarget(form.target, values);
  readingTargets.value = false;
}, {immediate:true});
const pickerReady = computed(() => form.project && !reference.value && (source.value === "manual_selection" || form.ref));
const pickerKey = computed(() => JSON.stringify([form.project, form.target, source.value, form.ref]));
const ready = computed(() => !!form.project && !readingTargets.value && !loading.value && !optionError.value && !picking.value &&
  (reference.value ? !!selectedReference.value?.matched : form.ids.length > 0) && (props.golden || checks.value.length > 0));
const prompt = computed(() => {
  if (!form.project) return "请先选择项目";
  if (noTargets.value) return "请选择有内容的项目";
  if (readingTargets.value || loading.value || picking.value) return "正在核对范围…";
  if (optionError.value) return "范围加载失败";
  if (!props.golden && !checks.value.length) return "请至少开启一项检查指标";
  if (source.value !== "manual_selection" && !form.ref) return "请选择" + scopeLabel.value;
  if (reference.value) return selectedReference.value?.matched ? "按基准对照 · " + selectedReference.value.matched + " 条" : "请重新选择基准";
  return form.ids.length ? (props.golden ? "保存快照 " : "本次检查 ") + form.ids.length + " 条" : "请勾选或批量选取";
});

let optionSeq = 0;
const requirementQuery = ref("");
const moreRequirements = ref(false);
function searchRequirements(query: string) {
  if (source.value !== "requirement") return;
  requirementQuery.value = query.trim();
  void loadOptions();
}
async function loadOptions(append = false) {
  const seq = ++optionSeq;
  const id = form.project;
  const type = source.value;
  optionError.value = false;
  moreRequirements.value = false;
  if (!append) options.value = [];
  if (!id || type === "manual_selection") { loading.value = false; return; }
  loading.value = true;
  try {
    if (type === "dataset") {
      const {items} = await listEvaluationDatasets({project_id:id,target_type:form.target});
      if (seq !== optionSeq) return;
      options.value = items.filter(r => r.project_id === id && r.target_type === form.target)
        .map(r => ({
          ref:"dataset:"+r.id, count:r.sample_count, matched:r.matched_count ?? r.sample_count,
          note:r.availability_note,
          label:r.name+" · 基准 "+r.id+"（"+(r.matched_count ?? r.sample_count)+"/"+r.sample_count+" 条可对照）",
        }));
    } else if (type === "document") {
      const data = await listProjectDocuments(id);
      if (seq === optionSeq) options.value = data.map(d => ({ref:"doc:"+d.id,label:d.name+" · 文档 "+d.id}));
    } else if (type === "generation_batch") {
      const data = await listEvaluationBatches(id,form.target);
      if (seq === optionSeq) options.value = data.map(b => ({ref:"generation_batch:"+b.id,label:`批次 ${b.id} · ${b.sample_count} 条${b.started_at ? " · "+formatDateTime(b.started_at) : ""}`}));
    } else {
      const result = await listEvaluationCandidates({project_id:id,target_type:"requirement",q:requirementQuery.value,
        page:Math.floor(options.value.length / 50)+1,size:50});
      if (seq !== optionSeq) return;
      options.value.push(...result.items.map(r => ({ref:"requirement:"+r.id,label:r.title+" · 需求 "+r.id})));
      moreRequirements.value = result.total > options.value.length;
    }
  } catch { if (seq === optionSeq) optionError.value = true; }
  finally { if (seq === optionSeq) loading.value = false; }
}

watch(purpose, () => {
  if (reference.value && !caseTarget.value) form.target = "functional_testcase";
  form.source = "manual_selection";
});
watch(() => form.target, () => { if (form.target === "requirement" && form.source !== "document") form.source = "manual_selection"; });
watch([() => form.project, () => form.target, source], (_, old) => {
  if (old?.length) form.ref = "";
  requirementQuery.value = optionQuery.value = "";
  form.judge = false;
  checks.value = Object.keys(metrics[form.target]);
  if (reference.value) checks.value.push("reference_match");
  void loadOptions();
}, {immediate:true});
watch(pickerKey, () => { form.ids = []; selectionSummary.value = ""; picking.value = false; });

const suggestedName = computed(() => {
  const label = targets.value.find(([key]) => key === form.target)?.[1] || "";
  const scope = selectedRequirement.value?.label || selectedReference.value?.label;
  const prefix = props.golden ? label + "基准" : reference.value ? "对照" : label;
  return [prefix, scope, selectionSummary.value].filter(Boolean).join(" · ").slice(0, 120);
});

async function submit(runNow: boolean) {
  if (!ready.value || saving.value || !form.project) return;
  saving.value = true;
  try {
    const common = {project_id:form.project, name:form.name.trim() || suggestedName.value, target_type:form.target, case_ids:[...form.ids]};
    if (props.golden) {
      const dataset = await createEvaluationDataset(common);
      ElMessage.success(`已保存 ${form.ids.length} 条参考快照`);
      emit("saved",dataset);
    } else {
      const enabled = Object.fromEntries(Object.keys(metrics[form.target]).map(key => [key,checks.value.includes(key)]));
      if (reference.value) enabled.reference_match = true;
      const run = await createEvaluationRun({...common, source_type: source.value, source_ref:form.ref || undefined,
        metrics:enabled, judge:{enabled:form.judge}, exact_selection:!reference.value, sample_limit:500});
      emit("created",run,runNow);
    }
  } catch {
    // 选择后，其他页面可能已经删除了原用例。保留表单和名称，重新核对能否提交。
    if (reference.value) {
      emit("refreshDatasets");
      await loadOptions();
    }
  }
  finally { saving.value = false; }
}
</script>

<style scoped>
.mode,.intro {margin:0 0 16px}
.el-form-item {margin-bottom:10px}
.el-form-item :deep(.el-form-item__content) {min-width:0}
.el-radio-group {display:flex;gap:6px 18px;flex-wrap:wrap}
.el-radio-group.mode {gap:0}
.mode :deep(.el-radio-button__inner) {font-weight:600}
.el-radio {margin:0}
.target-count {white-space:nowrap;margin-left:5px;font-size:12px;color:var(--el-text-color-secondary);font-weight:400;font-variant-numeric:tabular-nums}
.empty,.summary {padding:13px;margin:10px 0;background:var(--app-fill);line-height:1.6}
.advanced {margin-top:10px}
.advanced :deep(.el-collapse-item__header) {height:36px}
.switch-note {margin-left:10px;color:var(--app-text-secondary)}
.actions {display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.actions .el-button {margin:0}
.status {display:grid;gap:3px;text-align:left;margin-right:auto;font-size:14px}
.status span {font-size:12px;color:var(--app-text-secondary)}
.status .cost {color:var(--el-color-danger)}
:global(.el-dialog.eval-create) {display:flex;flex-direction:column;max-height:92dvh;margin-bottom:4vh;padding:20px 24px}
:global(.eval-create .el-dialog__body) {overflow:auto;overscroll-behavior:contain;padding:0 4px 0 0}
:global(.eval-create .el-dialog__footer) {padding-top:12px}
@media(max-width:620px) {
  :global(.el-dialog.eval-create) {padding:12px;max-height:100dvh;margin-bottom:0;border-radius:0}
  :global(.eval-create .el-dialog__header) {padding-bottom:10px}
  :global(.eval-create .el-dialog__footer) {padding:8px 0 env(safe-area-inset-bottom)}
  .status {width:100%;font-size:13px}
  .mode,.intro {margin-bottom:8px}
  .el-form-item {margin-bottom:6px}
  .el-form-item :deep(.el-form-item__label) {margin-bottom:0;line-height:20px}
  .actions .el-button {padding:7px 10px}
  .mode :deep(.el-radio-button__inner) {padding:8px 10px}
  .el-form-item :deep(.el-radio-group) {display:grid;width:100%;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 6px}
  .el-form-item :deep(.el-radio) {min-height:34px;height:auto;padding:3px 0;align-items:center}
  .el-form-item :deep(.el-radio__label) {padding-left:5px;display:flex;flex-wrap:wrap;align-items:baseline;gap:0 4px;line-height:18px}
  .target-count {margin-left:0}
  .target-count,.el-form-item :deep(.el-radio__label span) {white-space:nowrap}
}
@media(max-width:370px) {
  .el-form-item :deep(.el-radio__label) {font-size:13px}
  .el-form-item :deep(.el-radio__label:has(.target-count)) {flex-direction:column}
  .target-count {line-height:15px}
}
</style>
