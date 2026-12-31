<template>
  <section class="export-summary" tabindex="0" role="region" aria-label="本次 Excel 的范围与排除项">
    <h3 v-if="preview.count">预计导出 {{ preview.count }} 条</h3>
    <h3 v-else class="attention">没有可导出的已审用例，未生成文件。</h3>
    <div v-if="preview.pending_source_cases" class="source-note">
      {{ preview.pending_source_cases }} 条用例的来源尚未通过复核<span v-if="examples">（{{ examples }}）</span>。
      详见文件中「审核状态」列的批注。
    </div>
    <p v-if="selected">只检查勾选的 {{ selected }} 条。<strong v-if="preview.count < selected">其中 {{ selected - preview.count }} 条不会写入文件。</strong></p>
    <p v-else>未勾选，按下列范围检查所有页，含历史用例。</p>
    <p v-if="filtered && !selected" class="attention">列表的复核状态不会限制导出范围。</p>
    <dl>
      <dt>项目</dt><dd>{{ project }}</dd>
      <dt>用例类型</dt><dd>{{ kind }}</dd>
      <template v-for="row in rows" :key="row.label">
        <dt>{{ row.label.endsWith("文档") ? "文档范围" : row.label }}</dt>
        <dd>
          <details v-if="row.ids">
            <summary>{{ row.value }} · <span class="expand">展开核对</span><span class="collapse">收起</span></summary>
            <div class="numbers" tabindex="0" :aria-label="row.label+'编号'">{{ row.ids.join('、') }}</div>
          </details>
          <template v-else-if="row.label.endsWith('文档')">{{ row.label }}编号 {{ row.value }}</template>
          <template v-else>{{ row.value }}</template>
        </dd>
      </template>
    </dl>
    <p v-if="preview.skipped_stale || preview.skipped_conflict" class="attention">
      <span v-if="preview.skipped_stale">跳过已失效 {{ preview.skipped_stale }} 条。</span>
      <span v-if="preview.skipped_conflict">跳过冲突或依据待核对 {{ preview.skipped_conflict }} 条。</span>
    </p>
    <template v-if="coverage">
      <p>本次涉及 {{ coverage.requirements }} 份可核对的准备单，文件覆盖明确规则
        {{ coverage.covered }}/{{ coverage.eligible }} 条，原文待核对 {{ coverage.pending }} 处。实际执行结果请另查。</p>
      <div v-if="summary" class="check-scope" aria-label="本次文件的独立检查">
        <strong>{{ summary }}</strong>
        <template v-if="checks">
          <p v-if="checks.uncovered">本次文件尚缺 {{ checks.uncovered }} 项明确检查。可回用例详情展开原文覆盖，逐项核对。</p>
          <p v-if="checks.exploratory">本次含 {{ checks.exploratory_reviewed }} 项已审探索，预期待确认，单独计数。</p>
          <p v-if="checks.unmapped || checks.unmatched_cases">未拆解的原文或未匹配的用例仍需人工比对，不计入明确检查。</p>
        </template>
      </div>
      <p class="attention" v-if="coverage.unanswered_questions || coverage.unverified_sheets">
        <span v-if="coverage.unanswered_questions">准备单待答 {{ coverage.unanswered_questions }} 项。</span>
        <span v-if="coverage.unverified_sheets">有 {{ coverage.unverified_sheets }} 份准备单的答复无法核实。</span>
        可从用例详情回到来源需求核对。
      </p>
    </template>
    <p class="note">只导出已通过且有效的用例。已删除、有未解决冲突或依据未核实的记录会跳过。</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { ExportPreview } from "@/api/testcases";
import type { ExportRange } from "@/utils/caseExport";
import { checkSummary, consistentCounts } from "@/utils/designChecks";

const props = defineProps<{
  preview: ExportPreview;
  project: string;
  kind: string;
  rows: ExportRange[];
  selected: number;
  filtered: boolean;
}>();
const examples = computed(() => {
  const ids = props.preview.pending_source_examples ?? [];
  const prefix = ids.length && ids.length < props.preview.pending_source_cases ? "如 " : "";
  return prefix + ids.map(id => "TC-"+id).join("、");
});
// The confirmed preview belongs to a single frozen export request.
const coverage = computed(() => props.preview.source_coverage);
const summary = computed(() => checkSummary(props.preview.design_checks));
const checks = computed(() => consistentCounts(props.preview.design_checks) ? props.preview.design_checks : undefined);
</script>

<style scoped>
.export-summary {
  color: var(--app-text-primary);
  text-align: left;
  max-height: min(65vh, calc(100dvh - 164px));
  overflow: auto;
  overflow-wrap: anywhere;
  line-height: 1.58;
  padding: 2px 4px;
}
h3 { font-size: 18px; margin: 0 0 4px; color: #1652a4; }
.export-summary p { margin: 5px 0 0; line-height: inherit; }
dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 6px 14px;
  margin: 12px 0;
  padding: 12px;
  background: #f4f7fc;
  border-radius: 8px;
  font-variant-numeric: tabular-nums;
}
dt, .note { color: #506079; }
dd { margin: 0; font-weight: 500; }
summary { color: #1757a7; cursor: pointer; }
details:not([open]) .collapse, details[open] .expand { display: none; }
.numbers { max-height: 17vh; overflow: auto; padding: 4px 0; font-weight: normal; }
.source-note { border-radius: 6px; padding: 9px 12px; margin: 8px 0; background: #fff6df; color: #834600; }
.attention { color: #964e07; font-weight: 600; }
.check-scope { margin-top:8px; background:#f4f7fc; border-left:3px solid #688fc2; padding:8px 12px;
  font-size:13px; font-variant-numeric:tabular-nums; }
.note { font-size: 13px; }
</style>
