<template>
  <el-form-item label="套件" required>
    <WebAssetSelect :model-value="suite?.id" kind="suite" :project="project" :projects="projects"
      :preferred="preferredSuite" :auto-only="autoOnly && !!project" allow-setup @picked="chooseSuite" />
  </el-form-item>
  <el-form-item label="环境" required>
    <WebAssetSelect :key="environmentScope ?? 'pending'" :model-value="environment?.id" kind="environment"
      :project="environmentScope" :projects="projects" :auto-only="autoOnly && !!project"
      :preferred="preferredEnvironment" :placeholder="environmentScope === null ? '请先选择套件' : '请选择测试环境'"
      allow-setup @picked="chooseEnvironment" />
  </el-form-item>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import type { E2ESuiteChoice } from "@/api/e2e";
import type { Project } from "@/api/projects";
import WebAssetSelect from "@/components/WebAssetSelect.vue";

const props = defineProps<{
  project: number | null;
  projects: Project[];
  preferredSuite?: number | null;
  preferredEnvironment?: number | null;
  autoOnly?: boolean;
}>();
const emit = defineEmits<{ targets: [suite?: E2ESuiteChoice, env?: E2ESuiteChoice] }>();
const suite = ref<E2ESuiteChoice>();
const environment = ref<E2ESuiteChoice>();
const environmentScope = computed(() => props.project === 0
  ? (suite.value ? suite.value.project_id ?? 0 : null)
  : props.project);

function chooseSuite(item?: E2ESuiteChoice) {
  const previousScope = environmentScope.value;
  suite.value = item;
  if (previousScope !== environmentScope.value) environment.value = undefined;
  emit("targets", item, environment.value);
}
function chooseEnvironment(item?: E2ESuiteChoice) {
  environment.value = item;
  emit("targets", suite.value, item);
}
</script>
