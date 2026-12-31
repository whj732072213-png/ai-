<template>
  <div class="api-target">
    <el-select :model-value="chosen?.id" :aria-label="label || '执行环境'" :disabled="disabled || project === null"
      placeholder="按名称、地址或 #编号查找" clearable filterable remote default-first-option :reserve-keyword="false"
      :remote-method="search" :loading="busy" loading-text="正在读取环境…" popper-class="api-target-popup"
      :no-data-text="error ? '读取失败，请重试' : keyword ? '没有匹配的接口环境' : '暂无接口环境'"
      @visible-change="open" @change="pick">
      <template #label>{{ chosen?.name }}</template>
      <el-option v-for="item in rows" :key="item.id" :label="item.name" :value="item.id" :disabled="!available(item)">
        <div>{{ item.name }}</div>
        <div class="meta">#{{ item.id }} · {{ project ? "" : (item.project_name || "未归属") + " · " }}{{ permission(item) }}</div>
        <div class="meta">{{ item.base_url || "未设置地址" }}</div>
      </el-option>
      <template v-if="total > size" #footer>
        <div class="pages" @mousedown.prevent>
          <el-button size="small" :disabled="busy || page<=1" @click.stop="load(page-1)">上一页</el-button>
          <span>{{ page }} / {{ Math.ceil(total/size) }}</span>
          <el-button size="small" :disabled="busy || page*size>=total" @click.stop="load(page+1)">下一页</el-button>
        </div>
      </template>
    </el-select>
    <div v-if="chosen" class="meta destination" role="status">
      <span :class="{ write:chosen.allow_writes }">{{ permission(chosen) }}</span>
      <span v-if="!project"> · {{ chosen.project_name || "未归属" }}</span> · {{ chosen.base_url }}
    </div>
    <div v-if="error" class="warning" role="alert">
      环境加载失败 <el-button link type="primary" @click="load(page)">重试加载环境</el-button>
    </div>
    <p v-else-if="missing" class="warning" role="alert">指定的接口环境不可用，请核对项目和地址后重新选择。</p>
    <p v-else-if="!chosen && !busy && !keyword && !total" class="meta">当前范围没有接口环境，请先配置同项目环境。</p>
    <p v-else-if="!chosen && !busy && guide" class="meta">先选择执行环境，再预演实际范围。</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { pageEnvironments, type EnvironmentRow } from "@/api/environments";
import { useChoicePage } from "@/composables/useChoicePage";

const props = defineProps<{
  modelValue?: number | null; project: number | null; disabled?: boolean; guide?: boolean; label?: string;
}>();
const emit = defineEmits<{
  "update:modelValue": [id: number | null];
  resolved: [item: EnvironmentRow | undefined];
}>();
const chosen = ref<EnvironmentRow>();
const missing = ref(false);
const lookup = ref(props.modelValue || undefined);
const scope = computed(() => props.project === null ? null : {
  project_id: props.project || undefined, id: lookup.value,
});
const { rows, busy, error, total, page, size, keyword, load } = useChoicePage(pageEnvironments, scope);

function available(item: EnvironmentRow) {
  return (!props.project || (item.project_id ?? -1) === props.project) && item.project_status !== "archived" && !!item.base_url;
}
function permission(item: EnvironmentRow) {
  if (item.project_status === "archived") return "项目已归档";
  return item.allow_writes ? "隔离可写" : "仅只读方法";
}
function resolve(item?: EnvironmentRow) {
  chosen.value = item;
  emit("resolved", item);
}
function pick(id?: number) {
  const item = rows.value.find(r => r.id === id && available(r));
  if (id && !item) return;
  missing.value = false;
  resolve(item);
  emit("update:modelValue", item?.id ?? null);
}
watch([() => props.modelValue, () => props.project], ([id, project], [,previous]) => {
  if (project === previous && id && chosen.value?.id === id) return;
  resolve();
  missing.value = false;
  keyword.value = "";
  lookup.value = id || undefined;
});
watch(busy, value => {
  if (value || error.value || !lookup.value || props.project === null) return;
  const item = rows.value.find(r => r.id === lookup.value && available(r));
  missing.value = !item;
  resolve(item);
});
function open(visible: boolean) {
  if (!visible) return;
  if (lookup.value) lookup.value = undefined;
  else if (keyword.value) keyword.value = "";
  else if (page.value !== 1 || error.value) load();
}
function search(value: string) {
  lookup.value = undefined;
  keyword.value = value;
}
</script>

<style scoped>
.api-target { min-width: 0; width: 100%; }
.meta, .warning, .pages { color:var(--app-text-secondary); font-size:12px; line-height:1.5; margin:0; overflow-wrap:anywhere; }
.destination, .api-target p, .warning { margin-top:5px; }
.write, .warning { color:var(--app-warning-text); }
.pages { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:6px; }
:global(.api-target-popup.el-popper) { max-width:calc(100vw - 24px); }
:global(.api-target-popup .el-select-dropdown__item) { height:auto; padding:8px 13px; white-space:normal; overflow-wrap:anywhere; line-height:1.5; }
</style>
