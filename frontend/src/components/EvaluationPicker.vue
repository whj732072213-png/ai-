<template>
  <section class="picker" aria-label="选择本次检查对象">
    <div class="tools">
      <el-input v-model="keyword" clearable :placeholder="searchHint" aria-label="搜索标题或编号" @keydown.enter.prevent="reload()" />
      <el-select v-model="priority" aria-label="优先级" placeholder="优先级" clearable>
        <el-option v-for="level in ['P0','P1','P2','P3']" :key="level" :value="level" :label="level" />
      </el-select>
      <el-button v-if="filtered" link type="primary" @click="resetFilters">清除筛选</el-button>
      <el-button v-if="chosen.size || onlySelected" :type="onlySelected ? 'primary' : 'default'" plain @click="showSelection(!onlySelected)">
        {{ onlySelected ? '返回候选' : '查看已选' }} ({{ chosen.size }})
      </el-button>
      <el-button v-if="chosen.size" link type="primary" @click="clearSelection">清空已选</el-button>
      <el-button v-else-if="cleared" link type="primary" :disabled="busy" @click="undoClear">撤销清空（{{ cleared.size }} 条）</el-button>
    </div>
    <div v-if="error && !onlySelected" class="hint" role="alert">{{ error }} <el-button link type="primary" @click="reload()">重新加载</el-button></div>
    <template v-else>
      <div v-if="!onlySelected" class="tools range">
        <strong aria-live="polite">{{ busy ? '正在查询…' : (filtered ? '匹配 ' : approvedOnly ? '已通过 ' : '有效 ') + total + ' 条' }}</strong>
        <template v-if="total">
          <el-button v-if="total <= MAX" :disabled="busy || allChosen" type="primary" plain size="small" @click="bulk(1)">
            {{ allChosen ? '已全选' : (filtered && chosen.size ? '加入匹配的 ' : '全选 ') + total + ' 条' }}
          </el-button>
          <el-dropdown v-else trigger="click" :disabled="busy" @command="bulk">
            <el-button :disabled="busy" size="small" plain type="primary">分组选取 ▾</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="n in Math.ceil(total / MAX)" :key="n" :command="n">
                第 {{ (n-1)*MAX+1 }}–{{ Math.min(n*MAX,total) }} 条
              </el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <span v-if="total > MAX" class="note">每次最多 {{ MAX }} 条</span>
          <div v-if="total > 1" class="draw">
            <el-input-number v-model="amount" aria-label="随机抽取数量" :disabled="busy" :min="1" :max="Math.min(total, MAX)" :precision="0" size="small" controls-position="right" />
            <el-button size="small" :disabled="busy || !amount" @click="bulk(0)">随机抽取</el-button>
          </div>
        </template>
      </div>
      <div v-if="rows.length" ref="scroller" class="list scroll">
        <label class="line heading">
          <input type="checkbox" aria-label="选择本页" :checked="wholePage" :indeterminate="someOnPage && !wholePage" :disabled="busy" @change="togglePage" />
          <span>本页 · {{ rows.length }} 条</span><span>优先级</span><span>审核</span>
        </label>
        <label v-for="item in rows" :key="item.id" class="line" :class="{selected: chosen.has(item.id)}">
            <input type="checkbox" :checked="chosen.has(item.id)" :disabled="busy || (chosen.size >= MAX && !chosen.has(item.id))" @change="toggle(item)" />
            <span>{{ item.title || '未命名' }} <small class="object-number">编号 {{ item.id }}<span v-if="item.priority" class="inline-priority"> · {{ item.priority }}</span></small></span>
            <span>{{ item.priority || '—' }}</span><span>{{ reviewLabel(item.status) }}</span>
        </label>
      </div>
      <div v-else class="hint" role="status">
        <template v-if="busy">正在读取可选对象…</template>
        <template v-else-if="filtered">{{ onlySelected ? "已选对象中没有匹配项。" : "没有匹配项，请换个关键词或清除筛选。" }}</template>
        <template v-else-if="approvedOnly">当前项目该类型还没有已通过的有效用例。<router-link :to="{path:'/testcases',query:{project_id:project,case_type:target==='api_testcase'?'api':'functional',status:'all'}}">前往测试用例管理审核</router-link></template>
        <template v-else>这个范围没有有效产出，请切换评测对象或范围。</template>
      </div>
      <div class="foot">
        <span class="note">{{ onlySelected ? (filtered ? '已选中匹配 ' + count + ' 条' : '取消勾选可移除') : '已选 ' + chosen.size + ' 条 · 翻页和搜索保留选择' }}</span>
        <el-pagination v-if="count > SIZE" small :current-page="page" :page-size="SIZE" :pager-count="5"
          :total="count" :disabled="busy" layout="prev,pager,next" @current-change="page = $event" />
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { listEvaluationCandidates, type EvaluationCandidate } from "@/api/evaluations";
import { drawSize, matchesEvaluation } from "@/utils/evaluationSearch";
import { reviewLabel } from "@/utils/labels";
import { useNarrowLayout } from "@/composables/useNarrowLayout";

// 父级在切换项目、类型和来源时按范围重建组件。只保留已选行和当前页。
const props = defineProps<{
  project: number; target: string; source?: string; sourceRef?: string; approvedOnly?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [ids: number[]]; summary: [label: string]; busy: [value: boolean] }>();
const MAX = 500;
const SIZE = 20;
const chosen = ref(new Map<number, EvaluationCandidate>());
const items = ref<EvaluationCandidate[]>([]);
const keyword = ref("");
const priority = ref("");
const page = ref(1);
// 只暂时收窄到当前可选条数。用户清除筛选后仍按自己指定的数量抽样。
const requested = ref<number | undefined | null>(null);
const amount = computed({
  get: () => drawSize(requested.value, total.value, MAX),
  set: (n: number | undefined) => { requested.value = n; },
});
const cleared = ref<Map<number, EvaluationCandidate>>();
let selectionDescription = "";
const total = ref(0);
const busy = ref(false);
const error = ref("");
const onlySelected = ref(false);
const compact = useNarrowLayout(420);
const searchHint = computed(() => onlySelected.value
  ? compact.value ? "搜已选标题或编号" : "在已选中搜索标题或编号"
  : compact.value ? "搜标题或编号" : "搜索标题或直接输入编号");
const scroller = ref<HTMLElement>();
const filtered = computed(() => Boolean(priority.value || keyword.value.trim()));
const selectedRows = computed(() => {
  const q = keyword.value.trim().toLowerCase();
  return [...chosen.value.values()].filter(item =>
    (!priority.value || item.priority === priority.value) &&
    matchesEvaluation(q, item.id, item.title, props.target === "requirement" ? "需求" : props.target === "testpoint" ? "测试点" : "用例"));
});
const count = computed(() => onlySelected.value ? selectedRows.value.length : total.value);
const rows = computed(() => onlySelected.value
  ? selectedRows.value.slice((page.value-1)*SIZE, page.value*SIZE) : items.value);
const wholePage = computed(() => rows.value.length > 0 && rows.value.every(x => chosen.value.has(x.id)));
const someOnPage = computed(() => rows.value.some(x => chosen.value.has(x.id)));
const allChosen = computed(() => wholePage.value && (
  (total.value <= SIZE && total.value === rows.value.length) ||
  (filtered.value ? selectedRows.value.length === total.value : chosen.value.size === total.value)
));

let sequence = 0;
let debounce: number | undefined;
function setBusy(value: boolean) {
  busy.value = value;
  emit("busy", value);
}
function publish(description = "") {
  if (chosen.value.size) {
    cleared.value = undefined;
    selectionDescription = description;
  }
  const [first] = chosen.value.values();
  const title = chosen.value.size === 1 ? first?.title : description;
  emit("summary", title || (chosen.value.size ? "选取 " + chosen.value.size + " 条" : ""));
  emit("update:modelValue", [...chosen.value.keys()]);
  if (!chosen.value.size && onlySelected.value) showSelection(false);
  if (onlySelected.value && page.value > Math.ceil(count.value / SIZE)) page.value = Math.max(1, Math.ceil(count.value / SIZE));
}
function toggle(item: EvaluationCandidate) {
  if (chosen.value.has(item.id)) chosen.value.delete(item.id);
  else if (chosen.value.size < MAX) chosen.value.set(item.id, item);
  publish();
}
function togglePage() {
  const remove = wholePage.value;
  if (!remove && chosen.value.size + rows.value.filter(r => !chosen.value.has(r.id)).length > MAX) {
    ElMessage.warning("整页加入后会超过 500 条，请减少选择或分组评测。");
    return;
  }
  for (const row of rows.value) {
    if (remove) chosen.value.delete(row.id);
    else chosen.value.set(row.id, row);
  }
  publish();
}
function clearSelection() {
  cleared.value = chosen.value;
  chosen.value = new Map();
  publish();
}
function undoClear() {
  if (!cleared.value) return;
  chosen.value = cleared.value;
  publish(selectionDescription);
}
// 核对已选时使用独立的搜索条件，返回时回到候选原页。
let candidateView = { keyword: "", priority: "", page: 1 };
function showSelection(selected: boolean) {
  if (selected) {
    candidateView = {keyword: keyword.value, priority: priority.value, page: page.value};
    resetFilters();
    page.value = 1;
  } else {
    keyword.value = candidateView.keyword;
    priority.value = candidateView.priority;
    page.value = candidateView.page;
  }
  onlySelected.value = selected;
}
function resetFilters() { keyword.value = ""; priority.value = ""; }
function request(index: number, size: number, shuffle = false) {
  return listEvaluationCandidates({
    project_id: props.project, target_type: props.target, source_type: props.source,
    source_ref: props.sourceRef, approved_only: props.approvedOnly,
    priority: priority.value || undefined, q: keyword.value.trim() || undefined, page: index, size, shuffle,
  });
}

async function bulk(group: number) {
  const size = group ? MAX : amount.value;
  if (!size) return;
  const ticket = ++sequence;
  setBusy(true);
  try {
    const result = await request(group || 1, size, !group);
    if (ticket !== sequence) return;
    if (result.total !== total.value || !result.items.length || result.items.length !== (group ? Math.min(MAX, total.value - (group - 1)*MAX) : size)) {
      ElMessage.warning("候选数量已变化，请核对更新后的范围再选。");
      reload();
      return;
    }
    const append = group === 1 && total.value <= MAX && filtered.value && chosen.value.size > 0;
    const next = new Map(append ? chosen.value : undefined);
    for (const item of result.items) next.set(item.id, item);
    if (next.size > MAX) {
      ElMessage.warning("加入后会超过 500 条，已保留原选择。请缩小筛选范围或分组评测。");
      return;
    }
    if ([...chosen.value.keys()].some(id => !next.has(id))) {
      await ElMessageBox.confirm(`将用这 ${next.size} 条替换原来的 ${chosen.value.size} 条，是否继续？`, "更换已选对象",
        { confirmButtonText: "替换选择", cancelButtonText: "保留原选择" });
    }
    if (ticket !== sequence) return;
    chosen.value = next;
    const prefix = [priority.value, keyword.value.trim()].filter(Boolean).join(" ");
    const label = !group ? "随机抽取 " + next.size + " / " + result.total + " 条"
      : result.total > MAX ? "第 " + ((group-1)*MAX+1) + "–" + ((group-1)*MAX+next.size) + " 条"
      : "全部 " + next.size + " 条";
    publish(append ? "" : [prefix, label].filter(Boolean).join(" · "));
    if (!group || total.value > MAX) showSelection(true);
  } catch (cause) {
    if (ticket === sequence && cause !== "cancel" && cause !== "close") ElMessage.error("批量选取失败，原选择已保留。");
  } finally { if (ticket === sequence) setBusy(false); }
}

function reload(delay = 0) {
  window.clearTimeout(debounce);
  const ticket = ++sequence;
  setBusy(!onlySelected.value);
  error.value = "";
  if (onlySelected.value) return;
  items.value = [];
  debounce = window.setTimeout(async () => {
    try {
      const result = await request(page.value, SIZE);
      if (ticket !== sequence) return;
      total.value = result.total;
      items.value = result.items;
      if (page.value > 1 && !items.value.length) page.value = 1;
    } catch {
      if (ticket === sequence) error.value = "候选读取失败，已保留原选择。";
    } finally { if (ticket === sequence) setBusy(false); }
  }, delay);
}
watch([keyword, priority, onlySelected, page], ([q, level, selected], [old, last, previous]) => {
  const sameView = selected === previous;
  if (sameView && (q !== old || level !== last) && page.value !== 1) {
    page.value = 1;
    return;
  }
  reload(sameView && q !== old ? 220 : 0);
});
watch([page,onlySelected,keyword,priority], () => { if (scroller.value) scroller.value.scrollTop = 0; }, {flush:"post"});
onUnmounted(() => { sequence++; window.clearTimeout(debounce); });
reload();
</script>

<style scoped>
.picker {font-size:14px;color:var(--app-text);line-height:1.45;min-width:0}
.tools,.foot,.draw {display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.tools .el-input {flex:1;min-width:155px}
.tools .el-select {width:122px}
.tools .el-button {margin:0}
.range {margin:10px 0}
.draw {margin-left:auto}
.draw .el-input-number {width:84px}
.note,small,.heading,.line>span:nth-last-child(-n+2) {color:var(--app-text-secondary);font-size:13px}
small {margin-right:6px;font-variant-numeric:tabular-nums}
.list {border:1px solid var(--app-border);border-radius:8px;overflow:hidden}
.scroll {max-height:clamp(155px,26vh,330px);overflow:auto;overscroll-behavior:contain}
.line {display:grid;grid-template-columns:16px minmax(0,1fr) 64px 72px;gap:10px;padding:8px 12px;align-items:center;cursor:pointer;overflow-wrap:anywhere}
.line input {margin:0;width:15px;height:15px;accent-color:var(--el-color-primary);cursor:pointer}
.inline-priority {display:none}
.object-number {white-space:nowrap;margin-left:6px;color:var(--el-text-color-secondary);font-variant-numeric:tabular-nums}
.scroll .line {border-top:1px solid var(--app-border)}
.heading,.hint {background:var(--app-fill)}
.heading {position:sticky;top:0;z-index:1;background:var(--el-fill-color-light)}
.scroll .heading {border-top:none}
.hint a {color:var(--el-color-primary)}
.line:focus-within {outline:2px solid var(--el-color-primary);outline-offset:-2px}
.hint {padding:18px 10px;border-radius:6px;text-align:center;color:var(--app-text-secondary)}
.line:hover,.selected {background:var(--el-color-primary-light-9)}
.foot {justify-content:space-between;margin-top:7px;min-height:25px}
@media(max-width:600px) {
  .line {grid-template-columns:16px minmax(0,1fr) 48px;gap:5px;padding:8px}
  .line>span:nth-last-child(2) {display:none}
  .inline-priority {display:inline}
  .object-number {margin-left:0;font-size:12px}
  .scroll {max-height:clamp(190px,38dvh,350px);overscroll-behavior:auto}
  .range {margin:6px 0}
  .draw {margin-left:0}
  .tools .el-select {width:98px}
  .heading {white-space:nowrap}
  .tools .el-input {min-width:125px}
  .tools .el-button {max-width:100%}
}
</style>
