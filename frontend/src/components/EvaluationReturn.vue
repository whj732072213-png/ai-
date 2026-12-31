<template>
  <div v-if="origin" class="eval-return">
    <router-link v-if="origin.sample" :to="{path:'/evaluations', query:{...origin.list, sample_id:origin.sample}}">
      返回样本 {{ origin.sample }}
    </router-link>
    <router-link :to="{path:'/evaluations', query:origin.list}">
      返回评测报告 {{ origin.report }}
    </router-link>
    <span v-if="!compact">报告保留评测时的内容。要核对修改后的内容，请回报告复测。</span>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { evaluationReturn } from "@/utils/evaluationHistory";

defineProps<{ compact?: boolean }>();
const route = useRoute();
const origin = computed(() => evaluationReturn(route.query));
</script>

<style scoped>
.eval-return {
  display:flex; gap:6px 14px; flex-wrap:wrap; align-items:center; margin-bottom:12px;
  font-size:14px; color:var(--app-text-secondary);
}
.eval-return a {font-weight:600; color:var(--el-color-primary); line-height: 2; text-underline-offset:3px;}
</style>
