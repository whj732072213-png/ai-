<template>
  <div class="rule-form">
    <div class="fields">
      <el-select v-model="chain" aria-label="检查对象" :disabled="saving">
        <el-option v-for="item in chains" :key="item[0]" :label="item[1]" :value="item[0]" />
      </el-select>
      <el-select v-model="kind" aria-label="检查方式" :disabled="saving">
        <el-option v-for="item in choices" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-if="kind === 'match_golden'" v-model="dataset" :disabled="saving" placeholder="选择或搜索基准名称、编号" filterable :filter-method="filterReference" @visible-change="referenceQuery = ''">
        <el-option v-for="item in visibleReferences" :key="item.id" :label="referenceLabel(item)" :value="item.id" :disabled="item.matched_count === 0" />
      </el-select>
      <el-input v-else-if="textRule" v-model="note" :disabled="saving" maxlength="200" placeholder="原文关键词，例如  免手续费" clearable @keydown.enter.prevent="save" />
      <el-button type="primary" :loading="saving" :disabled="!valid" @click="save">保存规则草稿</el-button>
    </div>
    <p v-if="kind === 'match_golden' && selectionNote" role="status" class="unavailable">{{ selectionNote }}</p>
    <p v-else>范围为本项目全部有效{{ objectLabel }}。{{ explanation }}{{ kind === 'match_golden' && !references.length ? '请先在「参考基准」保存同类型用例。' : '' }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { matchesEvaluation } from "@/utils/evaluationSearch";
import { createRegression, type EvaluationDatasetListItem } from "@/api/evaluations";
import { REGRESSION_KIND_MAP } from "@/utils/labels";
const props = defineProps<{ project:number; target?:string; datasetId?:number | null; datasets:EvaluationDatasetListItem[] }>();
const emit = defineEmits<{ saved:[]; refreshDatasets:[] }>();
const chains = [["requirement","需求"],["testpoint","测试点"],["functional_testcase","功能用例"],["api_testcase","接口用例"]];
const chain = ref(props.target || "requirement");
const kind = ref("must_include");
const note = ref("");
const saving = ref(false);
const dataset = ref<number | null>(props.datasetId || null);
const isCase = computed(() => chain.value.endsWith("_testcase"));
const objectLabel = computed(() => chains.find(item=>item[0]===chain.value)?.[1]);
const choices = computed(() => Object.entries(REGRESSION_KIND_MAP)
  .filter(([value]) => isCase.value || value === "must_include" || value === "must_not" ||
    (chain.value === "requirement" ? value === "must_be_traceable" : value === "must_be_testable"))
  .map(([value,label]) => ({value,label})));
const references = computed(() => props.datasets.filter(d => d.target_type === chain.value && d.project_id === props.project));
const textRule = computed(() => ["must_include","must_not"].includes(kind.value));
const referenceQuery = ref("");
function filterReference(value: string) { referenceQuery.value = value; }
const visibleReferences = computed(() => references.value.filter(row =>
  matchesEvaluation(referenceQuery.value, row.id, row.name, "基准")));
function referenceLabel(item: EvaluationDatasetListItem) {
  return item.name + " · 基准 " + item.id + "（" + (item.matched_count ?? item.sample_count) + "/" + item.sample_count + " 条可对照）";
}
const selectionNote = computed(() => {
  const selected = references.value.find(r => r.id === dataset.value);
  if (selected) return selected.availability_note;
  if (references.value.length && references.value.every(r => r.matched_count === 0)) {
    return "当前基准都没有可对照的原用例。请在「参考基准」用已通过的有效用例重新创建。";
  }
  return "";
});
const valid = computed(() => textRule.value ? !!note.value.trim() : kind.value !== "match_golden" || references.value.some(r=>r.id===dataset.value && r.matched_count !== 0));
const explanation = computed(() => ({
  must_include:"至少一条包含输入的文字才通过。忽略空格，请直接填写关键词。",
  must_not:"任一条出现输入的文字就会提示。忽略空格，请直接填写关键词。",
  must_be_traceable:isCase.value ? "逐条检查是否能追溯到有效需求。" : "逐条检查是否记录了文档版本。",
  must_be_testable:isCase.value ? "逐条检查预期结果是否为空。" : "逐条检查预期行为是否为空。",
  match_golden:"逐条对照参考快照，并提示基准未覆盖的用例。",
}[kind.value]));
watch(chain, () => {
  if (!choices.value.some(item=>item.value===kind.value)) kind.value="must_include";
  dataset.value = null;
});
async function save() {
  if (!valid.value || saving.value) return;
  saving.value = true;
  try {
    await createRegression({
      project_id:props.project, chain:isCase.value ? "testcase" : chain.value,
      case_type:isCase.value ? (chain.value === "api_testcase" ? "api" : "functional") : undefined,
      kind:kind.value, note:textRule.value ? note.value.trim() : REGRESSION_KIND_MAP[kind.value],
      dataset_id:kind.value === "match_golden" ? dataset.value : undefined,
    });
    ElMessage.success("草稿已保存，在「抽检与回归」确认后生效。");
    note.value="";
    emit("saved");
  } catch {
    if (kind.value === "match_golden") emit("refreshDatasets");
  }
  finally {saving.value=false;}
}
</script>

<style scoped>
.rule-form .unavailable { color: var(--el-color-warning-dark-2) }
.rule-form {padding:14px;background:var(--app-fill);border-radius:8px;margin:12px 0}
.fields {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.fields .el-select {width:165px;max-width:100%}
.fields .el-input,.fields .el-select:nth-child(3) {flex:1;min-width:min(100%,210px)}
.rule-form p {margin:8px 0 0;color:var(--app-text-secondary);font-size:13px;line-height:1.6}
</style>
