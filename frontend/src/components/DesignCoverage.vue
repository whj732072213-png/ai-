<template>
  <div class="source-coverage" :class="{ attention }">
    <details @toggle="toggle">
      <summary>
        <strong>
          {{ transferred ? "带入时整条需求" : "整条需求" }} ·
          <template v-if="coverage.eligible">已审用例覆盖 {{ coverage.covered }}/{{ coverage.eligible }} 条明确规则</template>
          <template v-else>暂无可起草的明确规则</template>
        </strong>
        <span v-if="coverage.uncovered"> · 未覆盖 {{ coverage.uncovered }} 条</span>
        <span v-if="coverage.pending"> · 原文待核对 {{ coverage.pending }} 处</span>
        <span v-if="coverage.questions.length"> · 准备单待答 {{ coverage.questions.length }} 项</span>
        <span v-if="coverage.questions_unavailable"> · 准备单答复无法核实</span>
        <span v-if="summary" class="checks-summary">{{ summary }}</span>
      </summary>
      <p v-if="coverage.eligible">每条明确规则只计一次。背景和排除项不计入。覆盖情况不代表实测结果。</p>
      <p v-if="transferred">统计包含整条需求的可核对用例。请另核对本单实际带入的条目。</p>
      <DesignCheckDetails v-if="opened && checked && summary" :checks="checked"
        :project="projectId" :requirement="requirementId" />
      <ul v-if="coverage.remaining.length">
        <li v-for="(item, index) in coverage.remaining" :key="index">
          <b>{{ item.kind === "uncovered" ? "未覆盖" : "待核对" }}</b>
          <span v-if="item.line"> · 原文第 {{ item.line }} 行</span>　{{ item.quote }}
        </li>
      </ul>
      <p v-for="(conflict, index) in coverage.conflicts.filter(text=>!coverage.questions.includes(text))"
        :key="index">{{ conflict }}</p>
      <template v-if="coverage.questions.length">
        <b>准备单中尚未回答的问题</b>
        <ul><li v-for="(question, index) in coverage.questions" :key="index">{{ question }}</li></ul>
      </template>
    </details>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import type { SourceCoverage } from "@/api/worksheets";
import { checkSummary, consistentCounts } from "@/utils/designChecks";
import DesignCheckDetails from "./DesignCheckDetails.vue";
const props=defineProps<{coverage:SourceCoverage; transferred?:boolean; projectId?:number; requirementId?:number}>();
const opened=ref(false);
const checked=computed(()=>consistentCounts(props.coverage.checks) ? props.coverage.checks : undefined);
const summary=computed(()=>checkSummary(props.coverage.checks));
const attention=computed(()=>{
  const {pending,uncovered,questions,questions_unavailable,checks}=props.coverage;
  return !!(pending || uncovered || questions.length || questions_unavailable || (checks && (
    !checked.value || checks.uncovered || checks.exploratory || checks.unmatched_cases || checks.unmapped
  )));
});
function toggle(event:Event) {
  opened.value=(event.target as HTMLDetailsElement).open;
}
</script>

<style scoped>
.source-coverage { margin: 6px 0 9px; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
summary { cursor: pointer; color: #164b8f; }
summary span { display: inline-block; }
summary .checks-summary { display:block; margin:1px 0 0 15px; font-size:12px; font-variant-numeric:tabular-nums; }
.attention summary { color: #874508; }
details[open] { padding-bottom: 4px; }
ul { margin: 4px 0 5px; padding-inline-start: 20px; }
p, li { margin-block: 4px; }
</style>
