<template>
  <header class="toolbar">
    <strong>{{ dataset.name }}</strong>
    <span>{{ typeLabel }} · {{ dataset.samples.length }} 条 · {{ formatDateTime(dataset.created_at) }}</span>
    <el-button v-if="dataset.project_id" type="primary" :disabled="!matched" @click="emit('compare')">发起对照</el-button>
  </header>
  <el-alert v-if="availability?.availability_note" type="warning" :closable="false"
    :title="availability.availability_note" />
  <div class="lookup">
    <el-input v-model="keyword" clearable placeholder="按用例名称或编号查找快照" aria-label="查找基准快照" />
    <el-checkbox v-if="unavailable && matched" v-model="onlyUnavailable">只看不可对照（{{ unavailable }}）</el-checkbox>
  </div>
  <p v-if="onlyUnavailable || keyword.trim()" class="meta" role="status">
    找到 {{ matches.length }} 条快照<span v-if="matched">。筛选仅影响查看，发起对照会使用全部 {{ matched }} 条可用原件。</span>
    <el-button link type="primary" @click="reset">清除筛选</el-button>
  </p>
  <p v-if="!matches.length">没有匹配的快照。</p>
  <details v-for="sample in matches" :key="sample.id" class="snapshot">
    <summary>
      {{ sample.reference_case_snapshot.name || "未命名用例" }}
      <span class="meta">{{ targetRefLabel(sample.sample_key) }}</span>
      <span v-if="sample.comparison_note" class="unavailable">不可对照 · {{ sample.comparison_note }}</span>
      <span v-else-if="unavailable && sample.comparison_note === ''" class="available">可对照</span>
    </summary>
    <p>规则 {{ sample.reference_case_snapshot.rule_refs?.length || 0 }} 条 · 证据 {{ sample.reference_case_snapshot.evidence?.length || 0 }} 条</p>
    <ol><li v-for="(step,i) in sample.reference_case_snapshot.steps" :key="i">{{ step }}</li></ol>
    <p>预期结果　{{ sample.reference_case_snapshot.expected_result || '未填写' }}</p>
    <template v-if="sample.reference_case_snapshot.request">
      <strong>请求</strong>
      <pre>{{ JSON.stringify(sample.reference_case_snapshot.request, null, 2) }}</pre>
    </template>
    <template v-if="sample.reference_case_snapshot.assertions?.length">
      <strong>断言</strong>
      <pre>{{ JSON.stringify(sample.reference_case_snapshot.assertions, null, 2) }}</pre>
    </template>
  </details>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import type { EvaluationDatasetDetail, EvaluationDatasetListItem } from "@/api/evaluations";
import { formatDateTime } from "@/utils/datetime";
import { matchesEvaluation, targetRefLabel } from "@/utils/evaluationSearch";

const props = defineProps<{
  dataset: EvaluationDatasetDetail;
  availability?: EvaluationDatasetListItem;
  typeLabel: string;
}>();
const emit = defineEmits<{ compare: [] }>();
const keyword = ref("");
const onlyUnavailable = ref(false);
const unavailable = computed(() => props.dataset.samples.filter(sample => sample.comparison_note).length);
const matched = computed(() => props.availability?.matched_count ??
  props.dataset.samples.filter(sample => sample.comparison_note === "").length);
const matches = computed(() => props.dataset.samples.filter(sample =>
  (!onlyUnavailable.value || sample.comparison_note) &&
  matchesEvaluation(keyword.value, Number(sample.sample_key.split(":")[1]),
    String(sample.reference_case_snapshot.name || ""), "用例")));

function reset() {
  keyword.value = "";
  onlyUnavailable.value = false;
}
</script>

<style scoped>
.toolbar,.lookup {display:flex;align-items:center;flex-wrap:wrap;gap:8px 16px;margin:0 0 14px}
.toolbar strong {overflow-wrap:anywhere}
.toolbar .el-button {margin-left:auto}
.lookup {margin:14px 0 8px}
.lookup .el-input {flex:1;min-width:min(240px,100%)}
.snapshot {border-bottom:1px solid var(--app-border);padding:14px 6px;line-height:1.65;overflow-wrap:anywhere}
.snapshot summary {cursor:pointer;font-weight:600}
.snapshot pre {white-space:pre-wrap}
.meta,.snapshot summary span {font-size:13px;font-weight:400}
.snapshot summary span {margin-left:8px}
.meta {color:var(--el-text-color-regular)}
.unavailable {color:var(--el-color-warning-dark-2)}
.available {color:var(--el-color-success-dark-2)}
</style>
