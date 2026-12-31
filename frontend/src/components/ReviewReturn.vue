<template>
  <div v-if="pending && (quality || delivery || coverage)" class="review-return" role="status">
    正在保存或刷新，完成后可返回原报告。
  </div>
  <div v-else-if="quality" class="review-return">
    <router-link :to="quality">返回质量报告 {{ quality.query.report_id }}</router-link>
    <span v-if="route.path==='/reports'">回到原问题 {{ quality.query.finding }}，保留质量报告筛选。</span>
    <span v-else>问题 {{ quality.query.finding }} · 保存后回到原问题，按原范围复查。</span>
  </div>
  <div v-else-if="delivery" class="review-return">
    <router-link :to="delivery">返回本次测试报告</router-link>
    <span>回到原范围核对结果，普通重跑不计入本次报告。</span>
  </div>
  <div v-else-if="coverage" class="review-return">
    <router-link :to="coverage">返回需求覆盖报告</router-link>
    <span>刷新原需求的覆盖情况，继续查看筛选中的缺口。</span>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { qualityBack } from "@/utils/qualityReview";
import { coverageBack } from "@/utils/coverageWork";
import { deliveryBack } from "@/utils/delivery";
defineProps<{pending?: boolean}>();
const route = useRoute();
const delivery=computed(()=>{
  try { return deliveryBack(sessionStorage,route.query); }
  catch { return null; }
});
const coverage = computed(()=>{
  try { return coverageBack(sessionStorage,route.query); }
  catch { return null; }
});
const quality = computed(() => qualityBack(route.query));
</script>

<style scoped>
.review-return { display:flex; flex-wrap:wrap; align-items:center; margin:0 0 10px; gap:6px 12px; font-size:13px; color:var(--app-text-secondary); }
.review-return a { color:var(--el-color-primary); font-weight:600; }
</style>
