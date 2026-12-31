<template>
  <section class="quality-flow" aria-label="执行与质量">
    <div class="track">
      <nav aria-label="执行与质量切换">
        <template v-for="step in steps" :key="step.path">
          <span v-if="route.path===step.path" class="current" aria-current="page">
            <component :is="step.icon" :size="16" aria-hidden="true" />{{ step.label }}
          </span>
          <router-link v-else :to="qualityTarget(step.path,route.path,route.query)!">
            <component :is="step.icon" :size="16" aria-hidden="true" />{{ step.label }}
          </router-link>
        </template>
      </nav>
      <slot name="shortcuts" />
      <span v-if="coverage" class="hint">
        <span class="wide">按需求查执行证据，</span>未绑定构建，不能据此放行
        <router-link v-if="project!==null && project>=0" :to="{path:'/evaluations',query:{project_id:project}}">AI 评测中心 →</router-link>
      </span>
      <span v-else class="hint">检查设计内容与关联，执行结果见需求覆盖报告。</span>
    </div>
    <div class="toolbar" :class="{'report-toolbar':coverage}">
      <ProjectFilter :model-value="project" strict-scope default-scope="all" :show-unassigned="coverage"
        @update:model-value="emit('update:project',$event)"
        @ready="list=>{ ready=true; emit('ready',list); }" />
      <slot v-if="project!==null" />
    </div>
    <p v-if="ready && project===null" role="alert" class="invalid">
      {{ route.query.project_id==="-1" && !coverage ? "质量检查不支持单独查看未归属资产。" : "链接中的项目无效或已归档。" }}
      请重新选择项目，当前未读取任何报告。
    </p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { ChartNoAxesCombined, ShieldCheck } from "lucide-vue-next";
import type { Project } from "@/api/projects";
import { qualityTarget } from "@/utils/qualityFlow";
import ProjectFilter from "@/components/ProjectFilter.vue";

defineProps<{project:number|null}>();
const emit=defineEmits<{"update:project":[id:number|null];ready:[list:Project[]]}>();
const route=useRoute();
const ready=ref(false);
const coverage=computed(()=>route.path==="/reports");
const steps=[
  {path:"/reports",label:"需求覆盖报告",icon:ChartNoAxesCombined},
  {path:"/quality",label:"质量检查",icon:ShieldCheck},
];
</script>

<style scoped>
.quality-flow { margin-bottom:14px; border:1px solid var(--app-border); border-radius:var(--radius-md); background:#fff; }
.track,nav,nav>* { display:flex; align-items:center; }
.track { justify-content:space-between; gap:6px 18px; padding:0 16px; border-bottom:1px solid var(--app-border-light); flex-wrap:wrap; }
nav { gap:24px; }
nav>* { color:var(--app-text-secondary); font-size:14px; font-weight:550; gap:6px; padding:12px 0 10px; border-bottom:2px solid transparent; }
nav a:hover,.current,.hint a { color:var(--app-brand); }
nav a,.hint a { text-decoration:none; }
.hint a { margin-left:10px; white-space:nowrap; }
.hint a:hover { text-decoration:underline; }
.current { border-color:var(--app-brand); font-weight:650; }
.hint { color:var(--app-text-secondary); font-size:12.5px; line-height:1.55; padding-block:6px; }
.toolbar { gap:8px; margin:0; padding:12px 16px; }
.toolbar :deep(.el-button) { margin-left:0; }
.toolbar :deep(.el-select) { max-width:100%; min-width:0; }
.invalid { margin:0; padding:0 16px 14px; font-size:14px; color:var(--app-warning-text); }
@media(max-width:900px) {
  .track { padding:0 12px; gap:0; }
  nav { gap:18px; }
  nav>* { font-size:13px; gap:4px; }
  .hint { font-size:12px; }
  .wide { display:none; }
  .toolbar { padding:10px 12px; }
  .toolbar :deep(.el-select:first-child) { width:100% !important; }
  .toolbar :deep(.el-button) { min-height:34px; padding-inline:6px; }
  .report-toolbar { display:grid; grid-template-columns:1fr 1fr 1.45fr 1fr; gap:6px; }
  .report-toolbar :deep(.el-select) { width:100% !important; }
  .report-toolbar :deep(.el-select:first-child) { grid-column:span 2; }
  .report-toolbar :deep(.el-button) { padding-inline:2px; font-size:13px; }
  .toolbar:not(.report-toolbar) { display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:6px; }
  .toolbar:not(.report-toolbar) :deep(.el-select:first-child) { grid-column:1/3; }
  .toolbar:not(.report-toolbar) :deep(.el-select:not(:first-child)) { width:100%; }
  .toolbar:not(.report-toolbar) :deep(.el-button) { font-size:13px; }
  .toolbar:not(.report-toolbar) :deep(.el-button:not(.el-button--primary)) { grid-column:3; grid-row:1; }
  .track :deep(.el-button) { margin:0; font-size:13px; padding-inline:0; }
  .track .hint { flex-basis:100%; }
}
@media(max-width:365px) {
  .report-toolbar { gap:5px; }
  .report-toolbar :deep(.el-button) { font-size:12px; }
  .toolbar :deep(.el-select__wrapper) { padding:4px 6px; font-size:13px; }
  .hint a { margin-left:6px; }
}
</style>
