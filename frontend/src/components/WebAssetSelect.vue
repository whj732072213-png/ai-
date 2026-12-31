<template>
  <div class="asset-picker">
    <el-select :model-value="modelValue || undefined" :aria-label="label || '选择 Web ' + noun"
      :placeholder="placeholder || (requirement ? '输入标题、模块或 #编号' : environment ? '请选择测试环境' : '请选择业务链')"
      :disabled="disabled || project === null" :loading="busy" loading-text="正在查找…"
      :no-data-text="error ? '读取失败，请在下方重试' : emptyText"
      filterable clearable remote default-first-option :remote-method="search"
      :reserve-keyword="false" popper-class="web-asset-popup" @visible-change="onOpen" @change="choose">
      <template #header>
        <span class="picker-hint">输入{{ requirement ? "标题、模块" : environment ? "名称、标识、地址" : "名称、描述" }}或 #编号查找</span>
      </template>
      <template #label="{ label: original }">{{ selected?.name || retainedTitle || original }}</template>
      <el-option v-for="asset in rows" :key="asset.id" :value="asset.id" :label="asset.name">
        <div class="option-name">{{ asset.name }}</div>
        <div class="option-meta">{{ summary(asset) }}</div>
      </el-option>
      <template v-if="total > size" #footer>
        <div class="asset-pages" @mousedown.prevent>
          <el-button size="small" :disabled="busy || page <= 1" @click.stop="load(page - 1)">上一页</el-button>
          <span>{{ page }} / {{ Math.ceil(total / size) }} · 共 {{ total }} 个</span>
          <el-button size="small" :disabled="busy || page * size >= total" @click.stop="load(page + 1)">下一页</el-button>
        </div>
      </template>
    </el-select>
    <div v-if="selected" class="selected" role="status">{{ summary(selected) }}</div>
    <div v-if="error" class="warning" role="alert">{{ noun }}加载失败
      <el-button link type="primary" @click="load(page)">重试加载{{ noun }}</el-button>
    </div>
    <div v-else-if="retainedTitle" class="warning" role="alert">原关联需求 #{{ modelValue }} 已失效或不可用。已保留关联，可清空或重新选择。</div>
    <div v-else-if="missing" class="warning" role="alert">指定的{{ noun }}不可用，请重新选择。</div>
    <div v-else-if="!busy && project !== null && !selected && !keyword && !total" class="selected">
      {{ emptyText }}
      <router-link v-if="allowSetup" :to="{path: environment ? '/e2e/environments' : '/e2e/suites', query:{project_id:project}}">
        {{ environment ? "配置环境" : "配置套件" }}
      </router-link>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  listE2eRequirementChoices, listE2eEnvironmentChoices, listE2eSuiteChoices, type E2EEnvironmentChoice, type E2ESuiteChoice,
} from "@/api/e2e";
import { getRequirement } from "@/api/requirements";
import type { Project } from "@/api/projects";
import { useChoicePage } from "@/composables/useChoicePage";

type Choice = E2EEnvironmentChoice | E2ESuiteChoice | (E2ESuiteChoice & { moduleName: string });
async function requirements(params: Record<string, unknown>, config?: Record<string, unknown>) {
  const result = await listE2eRequirementChoices(params, config);
  return { total: result.total, items: result.items.map(item => ({
    id: item.id, name: item.title, project_id: item.project_id, moduleName: item.module_name, enabled: true,
  })) };
}
const props = defineProps<{
  modelValue?: number | null;
  kind: "environment" | "suite" | "requirement";
  retainMissing?: boolean;
  project: number | null;
  projects?: Project[];
  preferred?: number | null;
  autoOnly?: boolean;
  disabled?: boolean;
  label?: string;
  placeholder?: string;
  allowSetup?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [value: number | null]; picked: [item?: Choice] }>();
const environment = props.kind === "environment";
const requirement = props.kind === "requirement";
const noun = requirement ? "需求" : environment ? "环境" : "套件";
const retainedTitle = ref("");
const selected = ref<Choice>();
const missing = ref(false);
const requested = ref(props.preferred || props.modelValue || undefined);
const scope = computed(() => props.project === null || (requirement && props.project <= 0) ? null : {
  project_id: props.project || undefined, enabled_only: true, ids: requested.value || undefined,
});
const { rows, total, keyword, page, size, busy, error, load } = useChoicePage<Choice>(
  requirement ? requirements : environment ? listE2eEnvironmentChoices : listE2eSuiteChoices, scope,
);
const emptyText = computed(() => keyword.value ? "没有匹配的" + noun : requirement ? "本项目暂无可用需求" : "当前范围没有启用的" + noun);
function summary(item: Choice) {
  const parts = ["#" + item.id];
  if (props.project === 0) {
    const pid = item.project_id;
    parts.push(pid ? props.projects?.find(p => p.id === pid)?.name || "项目 #" + pid : "未归属");
  }
  if ("moduleName" in item) parts.push(item.moduleName || "未分模块");
  if ("isolated" in item) parts.push(item.isolated ? "隔离沙箱" : "非隔离环境", item.code, item.base_url);
  return parts.filter(Boolean).join(" · ");
}
function pick(item?: Choice) {
  selected.value = item;
  retainedTitle.value = "";
  missing.value = false;
  emit("picked", item);
  emit("update:modelValue", item?.id ?? null);
}
function choose(id?: number | null) {
  const item = id ? rows.value.find(row => row.id === id) : undefined;
  if (!id || item?.enabled) pick(item);
}
let boot = true;
watch([() => props.project, () => props.preferred], () => {
  boot = true;
  missing.value = false;
  pick();
  keyword.value = "";
  requested.value = props.preferred || undefined;
  if (props.project !== null && !busy.value) load();
}, { flush: "sync" });
watch(() => props.modelValue, value => {
  if (!value) {
    selected.value = undefined;
    retainedTitle.value = "";
    if (requested.value) requested.value = undefined;
  }
  else if (value !== selected.value?.id) {
    boot = true;
    requested.value = value;
  }
});
watch(busy, value => {
  if (value || error.value || !boot || props.project === null) return;
  boot = false;
  const initial = requested.value;
  const only = !initial && props.autoOnly && total.value === 1 && !keyword.value;
  if (!initial && !only) return;
  const match = rows.value.find(row => row.enabled && (!initial || row.id === initial));
  if (match) pick(match);
  else if (initial) {
    if (requirement && props.retainMissing && props.modelValue === initial) {
      retainedTitle.value = "需求 #" + initial;
      const project = props.project;
      void getRequirement(initial, { silent: true }).then(detail => {
        if (props.modelValue === initial && project === props.project && retainedTitle.value
          && detail.requirement?.project_id === project) retainedTitle.value = detail.requirement.title;
      }).catch(() => {});
      return;
    }
    pick();
    missing.value = true;
    requested.value = undefined;
  }
});

function onOpen(open: boolean) {
  if (!open) return;
  boot = false;
  if (requested.value) requested.value = undefined;
  else if (keyword.value) keyword.value = "";
  else if (page.value !== 1 || error.value) load();
}
function search(value: string) {
  boot = false;
  keyword.value = value;
}
</script>

<style scoped>
.asset-picker { width: 100%; min-width: 0; }
.selected, .warning, .option-meta, .picker-hint, .asset-pages {
  font-size: 12px; line-height: 1.5; color: var(--app-text-secondary); overflow-wrap: anywhere;
}
.warning { color: var(--app-warning-text); }
.selected, .warning { margin-top: 4px; }
.selected a { color: var(--el-color-primary); }
.option-name, .option-meta { white-space: normal; overflow-wrap: anywhere; line-height: 1.45; }
.option-meta { font-weight: 400; }
.asset-pages { display: flex; gap: 5px; justify-content: space-between; align-items: center; flex-wrap: wrap; }
:global(.web-asset-popup .el-select-dropdown__item) { height: auto; padding: 8px 14px; }
:global(.web-asset-popup.el-popper) { max-width: calc(100vw - 24px); }
</style>
