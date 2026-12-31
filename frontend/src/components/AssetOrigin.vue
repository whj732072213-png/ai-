<template>
  <router-link v-if="target" class="asset-origin" :to="target">
    {{ title }}<span>编号 {{ id }}</span>
  </router-link>
  <span v-else class="muted">{{ id ? "来源不可用 · 编号 " + id : "未关联" }}</span>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { originPath, type DesignScope } from "@/utils/designFlow";

const props = defineProps<{
  kind: "requirement" | "testpoint" | "case";
  id?: number | null;
  title?: string;
  projectId: number | null;
  scope?: DesignScope;
  pointId?: number | null;
  requirementId?: number | null;
  coverageRef?: string;
}>();
const target = computed(() => {
  if (!props.title?.trim() || !props.id) return null;
  const dest = originPath(props.kind,props.id,props.projectId,props.scope,props.requirementId,props.pointId);
  if (!dest || !props.coverageRef) return dest;
  return {...dest,query:{...dest.query,project_id:String(props.projectId ?? -1),coverage_ref:props.coverageRef}};
});
</script>

<style scoped>
.asset-origin { display: inline; color: var(--el-color-primary); text-decoration: none; overflow-wrap: anywhere; }
.asset-origin:hover, .asset-origin:focus-visible { text-decoration: underline; }
.asset-origin span { display: inline-block; max-width: 100%; margin-inline-start: 6px; color: var(--app-text-secondary); font-size: 12px; font-variant-numeric: tabular-nums; }
</style>
