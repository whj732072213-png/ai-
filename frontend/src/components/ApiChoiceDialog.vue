<template>
  <el-dialog :model-value="true" title="选择接口用例" width="min(900px, 96vw)" top="4vh"
    :close-on-click-modal="false" @close="emit('close')" @opened="restoreChecks">
    <div class="choice-filter">
      <el-input v-model="keyword" clearable maxlength="200" aria-label="搜索接口用例" placeholder="编号、名称、模块、接口路径"
        @keyup.enter="search" @clear="search" />
      <el-select v-model="level" placeholder="全部优先级" clearable @change="search" aria-label="筛选用例等级">
        <el-option v-for="item in ['P0','P1','P2','P3']" :key="item" :value="item" :label="item" />
      </el-select>
      <el-button type="primary" plain @click="search">查询</el-button>
    </div>
    <div class="choice-summary">
      <strong>待执行选择 {{ selected.size }} 条</strong>
      <el-button size="small" :disabled="loading || (!onlySelected && (!selected.size || selected.size > 200))" @click="toggleSelected">
        {{ onlySelected ? '返回全部' : '只看已选' }}
      </el-button>
      <el-button size="small" :disabled="loading || !selected.size" @click="reset">清空待选</el-button>
      <el-button v-if="undo" :disabled="loading" size="small" link type="primary" @click="undoReset">撤销清空</el-button>
    </div>
    <div class="muted choice-note">按项目精确选择，最多 200 条。查询和翻页保留勾选。写操作需要可写隔离环境。</div>
    <el-alert v-if="error || selected.size > 200" :title="error || '已超过 200 条，请取消部分勾选，不会自动截断。'" type="error" :closable="false" />
    <div v-if="onlySelected" class="muted">下方展示跨页勾选的全部用例，不限上方筛选条件。</div>
    <div v-if="missing.length" class="invalid">
      {{ missing.map(id => '#' + id).join('、') }} 已删除或移出本项目。
      <el-button link type="danger" @click="removeMissing">从待选中移除</el-button>
    </div>
    <el-table ref="table" :data="rows" row-key="id" v-loading="loading" max-height="44vh" @selection-change="selectionChanged">
      <el-table-column type="selection" width="44" :selectable="canSelect" />
      <el-table-column label="接口用例" min-width="210">
        <template #default="{row}">
          <div class="name">{{ row.name }}</div>
          <div class="meta">#{{ row.id }} · v{{ row.version ?? '未知' }} · {{ row.level }} {{ row.module_name }}</div>
          <div class="endpoint">{{ row.method }} {{ row.path }} <span v-if="row.writes">需隔离</span></div>
          <div v-if="row.problems.length" class="invalid">{{ row.problems.join('、') }}</div>
        </template>
      </el-table-column>
      <el-table-column v-if="!narrow" label="业务链变量" width="200">
        <template #default="{row}">
          <div v-if="row.uses.length">依赖 {{ row.uses.join('、') }}</div>
          <div v-if="row.defines.length">定义 {{ row.defines.join('、') }}</div>
          <div v-if="row.exports.length">提取 {{ row.exports.join('、') }}</div>
          <span v-if="!row.uses.length && !row.defines.length && !row.exports.length" class="muted">无变量</span>
        </template>
      </el-table-column>
      <template #empty>{{ loading ? '正在查询…' : error ? '请重新查询' : '没有匹配的已通过用例' }}</template>
    </el-table>
    <el-pagination v-if="!onlySelected" :current-page="page" :page-size="20" :total="total" :pager-count="5"
      :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'" @current-change="load" />
    <template #footer>
      <el-button @click="emit('close')">返回</el-button>
      <el-button type="primary" :disabled="loading || !!error || !selected.size || selected.size > 200 || !!missing.length"
        @click="confirm">使用选定用例</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { executionChoices, type ExecutionChoice } from "@/api/executionReview";

const props = defineProps<{ project: number; ids: number[] }>();
const emit = defineEmits<{close: []; apply: [ids: number[]]}>();
const narrow = useNarrowLayout();
const selected = ref(new Set(props.ids));
const keyword = ref(""), level = ref("");
const loading = ref(false), onlySelected = ref(false), error = ref("");
const page = ref(1), total = ref(0), rows = ref<ExecutionChoice[]>([]);
const table = ref<{clearSelection: () => void; toggleRowSelection: (r:ExecutionChoice,b:boolean) => void}>();
const undo = ref<Set<number>>();
const unavailable = ref<number[]>([]);
const missing = computed(() => unavailable.value.filter(id => selected.value.has(id)));
let restoring = false, seq = 0;
let priorPage = 1;
function canSelect(row: ExecutionChoice) { return !row.problems.length || selected.value.has(row.id); }
function restoreChecks() {
  restoring = true;
  table.value?.clearSelection();
  for (const row of rows.value) if (selected.value.has(row.id)) table.value?.toggleRowSelection(row, true);
  restoring = false;
}
async function load(n: number) {
  const turn = ++seq;
  loading.value = true;
  error.value = "";
  page.value = n;
  try {
    const ids = [...selected.value];
    const response = onlySelected.value
      ? await executionChoices(props.project, {ids})
      : await executionChoices(props.project, {keyword:keyword.value.trim(), level:level.value, page:n});
    if (turn !== seq) return;
    if (onlySelected.value) {
      const present = new Set(response.items.map(r => r.id));
      unavailable.value = ids.filter(id => !present.has(id));
    }
    rows.value = response.items;
    total.value = response.total;
    await nextTick();
    if (turn === seq) restoreChecks();
  } catch {
    if (turn === seq) { rows.value = []; error.value = "查询失败，请重新查询。已保留勾选。"; }
  } finally { if (turn === seq) loading.value = false; }
}
function search() { onlySelected.value = false; void load(1); }
function toggleSelected() {
  if (loading.value) return;
  if (onlySelected.value) { onlySelected.value = false; void load(priorPage); }
  else if (selected.value.size <= 200) { priorPage = page.value; onlySelected.value = true; void load(1); }
}
function selectionChanged(selection: ExecutionChoice[]) {
  if (restoring || loading.value) return;
  const next = new Set(selected.value);
  const keep = new Set(selection.map(r => r.id));
  for (const row of rows.value) if (!keep.has(row.id)) next.delete(row.id);
  for (const row of selection) next.add(row.id);
  selected.value = next;
  undo.value = undefined;
}
function removeMissing() {
  for (const id of missing.value) selected.value.delete(id);
}
function reset() {
  undo.value = new Set(selected.value);
  selected.value = new Set();
  restoreChecks();
  if (onlySelected.value) { onlySelected.value = false; void load(priorPage); }
}
function undoReset() {
  if (!undo.value) return;
  selected.value = undo.value;
  undo.value = undefined;
  restoreChecks();
}
async function confirm() {
  if (loading.value || !selected.value.size || selected.value.size > 200) return;
  const turn = ++seq;
  loading.value = true;
  const ids = [...selected.value];
  try {
    const {items} = await executionChoices(props.project, {ids});
    if (turn !== seq) return;
    const index = new Map(items.map(row => [row.id, row]));
    unavailable.value = ids.filter(id => !index.has(id));
    if (missing.value.length || items.some(item => item.problems.length)) {
      if (!onlySelected.value) priorPage = page.value;
      onlySelected.value = true;
      rows.value = items;
      await nextTick();
      if (turn === seq) restoreChecks();
      return;
    }
    emit("apply", ids);
  } catch { if (turn === seq) error.value = "未能核对选中成员，已保留勾选，请重新查询。"; }
  finally { if (turn === seq) loading.value = false; }
}
onMounted(() => { void load(1); });
onUnmounted(() => { ++seq; });
</script>

<style scoped>
.choice-filter { display: grid; grid-template-columns: minmax(0,1fr) 150px auto; gap: 8px; }
.choice-summary { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin:14px 0 6px; }
.choice-summary .el-button { margin:0; }
.choice-note { margin-bottom:8px; font-size:13px; }
.name { font-weight:600; color:var(--app-text-primary); }
.meta { font-size:12px; color:var(--app-text-secondary); }
.endpoint { font:12px/1.55 ui-monospace,monospace; overflow-wrap:anywhere; }
.endpoint span { color: var(--app-warning-text); }
.invalid { color:var(--el-color-danger); overflow-wrap:anywhere; }
.el-pagination { margin-top:10px; }
@media(max-width:600px) {
  .choice-filter { grid-template-columns:1fr auto; }
  .choice-filter .el-input { grid-column:1/-1; }
}
</style>
