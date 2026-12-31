<!-- INF4（docs/plans/43 §0.5）：平台级项目筛选公共组件。
约定：0=全部项目；-1=未归属；正整数=指定项目；URL 深链 ?project_id= 由组件统一维护（保留页面其他 query 参数）。
页面职责：v-model 绑定 projectId + @ready 接收项目列表（表单/预填/内置判定用），监听 projectId 变化重载列表并重置分页。
-->
<template>
  <el-button v-if="projectLoadFailed" aria-label="项目加载失败，重试" type="warning" plain @click="initializeProjects">项目加载失败，重试</el-button>
  <el-select
    v-else
    :disabled="projectListPending"
    :loading="projectListPending"
    :model-value="modelValue"
    aria-label="选择项目"
    placeholder="选择项目"
    style="width: 220px"
    @update:model-value="onChange"
  >
    <el-option label="全部项目" :value="0" />
    <!-- 默认提供「未归属」（与 resolve 的 showUnassigned !== false 及 docs「资产列表默认开」一致）；无未归属语义的页面显式 false -->
    <el-option v-if="showUnassigned" label="未归属" :value="-1" />
    <el-option
      v-for="item in sortedProjects"
      :key="item.id"
      :label="item.name"
      :value="item.id"
    >
      <span class="pf-option">
        <span class="pf-option-name">{{ item.name }}</span>
        <el-tag v-if="item.is_builtin" size="small" effect="plain" type="info">内置</el-tag>
      </span>
    </el-option>
  </el-select>
</template>

<style scoped>
.pf-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
}
.pf-option-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { Project } from "@/api/projects";
import { useProjectList } from "@/composables/useProjectList";
import { validProjectQuery } from "@/utils/qualityFlow";
import { PROJECT_ALL, PROJECT_UNASSIGNED } from "@/utils/projectScope";

// Vue 布尔 prop 未传时默认 false；这里显式默认 true（「未归属」默认开），否则 resolve(-1) 与模板都会把 -1 当无效
// 并回退首个项目（方案 71：/e2e/runs?project_id=-1 被归一为 project_id=6 的根因）。
const props = withDefaults(
  defineProps<{
    modelValue: number | null;
    /** 是否提供「未归属」入口（资产列表默认开；智能发现等无未归属语义的页面可关） */
    showUnassigned?: boolean;
    /** 报告链接不能在项目不存在时悄悄扩大范围，等用户重新选择。 */
    strictScope?: boolean;
    /** 无 project_id 且父级未指定时的默认范围：first=第一个项目（默认，历史行为）；all=全部项目（docs/plans/51） */
    defaultScope?: "first" | "all";
  }>(),
  { showUnassigned: true, defaultScope: "first" },
);

const emit = defineEmits<{
  (e: "update:modelValue", value: number | null): void;
  (e: "ready", projects: Project[]): void;
  (e: "load-error"): void;
}>();

const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
const { projectLoadFailed, projectListPending, readProjects } = useProjectList();
/** 内置项目置顶（其余保持接口顺序稳定），便于识别与选择平台自身项目 */
const sortedProjects = computed(() => [...projects.value].sort((a, b) => Number(b.is_builtin) - Number(a.is_builtin)));
let hydrated = false;
let disposed = false;
onUnmounted(() => { disposed = true; });

function fallbackProject(): number {
  return props.defaultScope === "all" ? PROJECT_ALL : projects.value[0]?.id ?? PROJECT_ALL;
}

function resolve(value: number | undefined): number | null {
  if (value === undefined) return null;
  const num = Number(value);
  if (num === PROJECT_ALL || (num === PROJECT_UNASSIGNED && props.showUnassigned !== false)) return num;
  return projects.value.some((item) => item.id === num) ? num : null;
}

function emitProject(value: number | null) {
  if (value !== props.modelValue) {
    emit("update:modelValue", value);
  }
}

/** 从 URL 恢复项目选择；0（及支持时的 -1）恒有效。返回最终生效值，供初始化时同步 URL。 */
function syncFromQuery(): number | null | undefined {
  const raw = route.query.project_id;
  if (raw === undefined) return undefined;
  const resolved = props.strictScope && !validProjectQuery(raw, props.showUnassigned) ?
    null : resolve(Array.isArray(raw) ? Number(raw[0]) : Number(raw));
  if (resolved !== null) {
    emitProject(resolved);
    return resolved;
  }
  if (props.strictScope) {
    emitProject(null);
    return null;
  }
  // 深链指向不存在的项目：按页面默认范围回退（defaultScope=all → 全部项目；否则首个项目）
  const fallback = fallbackProject();
  emitProject(fallback);
  return fallback;
}

function onChange(value: number | null) {
  emitProject(value);
  syncQuery(value);
}

function syncQuery(value: number | null) {
  if (!hydrated) return;
  if (props.strictScope && value === null) return;
  // 切换项目不带走上一个报告的编号、问题位置或核验清单。
  const query: Record<string, string> = props.strictScope && route.query.project_id !== undefined
    ? {} : { ...(route.query as Record<string, string>) };
  if (value === null) {
    delete query.project_id;
  } else {
    query.project_id = String(value);
  }
  const same = (route.query.project_id ?? undefined) === (value === null ? undefined : String(value));
  if (!same) {
    router.replace({ query });
  }
}

watch(
  () => route.query.project_id,
  () => { if (hydrated) syncFromQuery(); },
);

// 父级（含「清空筛选」等程序化操作）改变 v-model 时同步 URL；
// 仅在 hydration 完成后生效，避免初始化阶段把深链参数覆盖掉。
watch(
  () => props.modelValue,
  (value) => {
    if (hydrated) syncQuery(value);
  },
);

onMounted(initializeProjects);
async function initializeProjects() {
  const rows = await readProjects();
  if (disposed) return;
  if (!rows) {
    if (projectLoadFailed.value) emit("load-error");
    return;
  }
  projects.value = rows;
  emit("ready", projects.value);
  // 初始化：深链优先；否则沿用父级默认值；都没有则取第一个项目。
  // 注意：emit 后父级 props 尚未更新，必须用本次解析出的值归一化 URL，
  // 否则会把深链里的 project_id 当成「未选择」删掉（刷新后筛选上下文丢失）。
  let initial: number | null = props.modelValue;
  if (route.query.project_id !== undefined) {
    const resolved = syncFromQuery();
    initial = resolved === undefined ? props.modelValue : resolved;
  } else if (props.modelValue === null) {
    initial = fallbackProject();
    emitProject(initial);
  }
  hydrated = true;
  syncQuery(initial);
}
</script>
