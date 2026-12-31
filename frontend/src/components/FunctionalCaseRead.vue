<template>
  <section class="case-plan" aria-label="功能用例设计">
    <div class="reading-head">
      <strong>用例设计</strong>
      <span v-if="decided && ['assistant_question','assistant_scope'].includes(item.review_reason || '')">
        {{ reviewReasonLabel(item.review_reason,item.status) }}
      </span>
      <span v-else-if="item.review_reason==='assistant_question'">风险假设，先确认业务口径</span>
      <span v-else-if="item.review_reason==='assistant_scope'">请对照原文复核场景预期</span>
    </div>
    <dl>
      <template v-if="item.preconditions?.length">
        <dt>前置条件</dt><dd><div v-for="(text,i) in item.preconditions" :key="i">{{text}}</div></dd>
      </template>
      <template v-if="Object.keys(item.test_data || {}).length">
        <dt>测试数据</dt>
        <dd><div v-for="(value, key) in item.test_data" :key="key"><span class="data-key">{{key}}</span>{{show(value)}}</div></dd>
      </template>
      <dt>操作步骤</dt>
      <dd>
        <ol v-if="item.steps?.length"><li v-for="(step,i) in item.steps" :key="i">{{step}}</li></ol>
        <span v-else>待补充操作步骤</span>
      </dd>
      <dt>{{item.status==="rejected" ? "送审预期" : !decided && item.review_reason==="assistant_question" ? "待确认预期" : "预期结果"}}</dt>
      <dd><strong>{{item.expected_result || "待补充预期"}}</strong></dd>
      <template v-if="item.review_question">
        <dt>{{ decided ? "送审问题" : "需确认" }}</dt>
        <dd class="confirm">{{item.review_question}}</dd>
      </template>
    </dl>
  </section>
</template>

<script setup lang="ts">
import type { TestCaseDetail } from "@/api/testcases";
import { computed } from "vue";
import { reviewDecided, reviewReasonLabel } from "@/utils/labels";

const props=defineProps<{item: TestCaseDetail}>();
const decided=computed(() => reviewDecided(props.item.status));
function show(value: unknown) {
  return typeof value === "string" ? (value || "（空字符串）") : JSON.stringify(value);
}
</script>

<style scoped>
.case-plan { margin: 12px 0 18px; border: 1px solid var(--app-border); border-radius: 10px; overflow-wrap: anywhere; }
.reading-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; padding: 10px 15px; border-bottom: 1px solid var(--app-border); }
.reading-head span { color: var(--el-color-warning-dark-2); font-size: 13px; }
dl { margin: 0; padding: 14px 15px; display: grid; grid-template-columns: 5.6em minmax(0,1fr); gap: 12px; }
dt, .data-key { color: var(--app-text-secondary); }
.confirm { color: var(--el-color-warning-dark-2); }
.data-key { margin-right: .65em; }
dd { margin: 0; min-width: 0; white-space: pre-wrap; }
ol { margin: 0; padding-left: 1.5em; }
li + li { margin-top: 4px; }
li::marker { color: var(--el-color-primary); font-weight: 600; }
@media (max-width: 600px) {
  dl { grid-template-columns: minmax(0,1fr); gap: 3px; }
  dd + dt { margin-top: 9px; }
  dt { font-size: 13px; }
}
</style>
