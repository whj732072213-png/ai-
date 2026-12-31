<template>
  <div class="finding">
    <router-link v-if="location" class="finding-object" :to="location" @click="emit('select')">
      <span v-if="name">{{ name }}</span>
      <span v-else>打开{{ kind }}</span>
      <small>{{ kind }}编号 {{ issue.object_id }}</small>
    </router-link>
    <span v-else>{{ name || kind }} · 无法定位，请核对项目和编号</span>
    <small v-if="!name && issue.object_title === undefined">历史记录未留名称</small>
    <small v-else-if="!name">检查时名称为空</small>
    <div v-if="location && issue.object_type !== 'requirement' && issue.requirement_id" class="finding-source">
      <template v-if="!issue.requirement_title?.trim() || !Number.isSafeInteger(issue.requirement_id) || issue.requirement_id < 1">来源需求不可用 · 编号 {{ issue.requirement_id }}</template>
      <template v-else>
        来源需求
        <router-link class="source-link" @click="emit('select')" :to="{path:'/requirements',query:{
            project_id:location.query.project_id, requirement_id:String(issue.requirement_id),...origin
          }}">{{ issue.requirement_title }} · 编号 {{ issue.requirement_id }}</router-link>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { QualityIssue } from "@/api/quality";
import { qualityIssueLocation, qualityIssueTitle, qualityIssueType } from "@/utils/qualityNavigation";

const props = defineProps<{ issue: QualityIssue; projectId: number | null; origin?:Record<string,string> }>();
const emit = defineEmits<{select:[]}>();
const name = computed(() => qualityIssueTitle(props.issue));
const kind = computed(() => qualityIssueType(props.issue.object_type));
const location = computed(() => {
  const dest = qualityIssueLocation(props.issue, props.projectId);
  if (!dest) return null;
  return { path:dest.path, query:{ ...dest.query, ...props.origin } };
});
</script>

<style scoped>
.finding { overflow-wrap: anywhere; word-break: normal; line-height: 1.55; }
.finding small, .finding-source { display: block; color: var(--app-text-secondary); font-size: 12px; }
.finding-source { margin-top: 4px; }
.source-link { color:var(--el-color-primary); }
.finding-object { display: block; color: var(--el-color-primary); text-decoration: none; }
.finding-object:focus-visible, .finding-object:hover { text-decoration: underline; }
.finding-object small { font-variant-numeric: tabular-nums; }
</style>
