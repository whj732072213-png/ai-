<template>
  <div class="combinations">
    <el-button link type="primary" :disabled="disabled" @click="openLibrary">
      常用组合{{ records.length ? '（' + records.length + '）' : '' }}
    </el-button>
    <el-button v-if="ids.length" link type="primary" :disabled="disabled || !!invalid" @click="openSave">保存组合</el-button>
    <el-dialog v-model="visible" :title="saving ? '保存回归组合' : '常用回归组合'" width="min(610px, 94vw)" append-to-body>
      <div class="library" v-loading="busy">
        <p class="muted">仅此浏览器、当前项目可用。保留名称、编号、版本、顺序和环境标识。应用后仍需预演确认。</p>
        <el-alert v-if="error" type="error" :closable="false" :title="error" />
        <template v-if="saving">
          <label>组合名称<el-input v-model.trim="name" maxlength="60" placeholder="例如 订单创建、回查与取消" /></label>
          <p>{{ mode === "sequence" ? "顺序业务链" : "独立用例" }} · {{ ids.length }} 项 · {{ env?.name || '未指定环境' }}</p>
          <p class="ids">{{ ids.map(id => '#' + id).join(mode === 'sequence' ? ' → ' : '、') }}</p>
          <p v-if="existing" class="warning">当前项目已有同名组合，保存后会更新。需要保留旧版时请换一个名称。</p>
        </template>
        <template v-else>
          <el-empty v-if="!records.length && !error" description="选择接口用例后，点「保存组合」即可在这里复用" :image-size="68" />
          <div class="records">
            <div v-for="item in records" :key="item.id" class="entry" :class="{ selected: current?.id === item.id }">
              <div>
                <b>{{ item.name }}</b>
                <div class="muted">{{ item.mode === 'sequence' ? '顺序链' : '独立' }} · {{ item.ids.length }} 项 ·
                  {{ item.environment ? '环境 #' + item.environment : '未指定环境' }}</div>
              </div>
              <el-button type="primary" plain size="small" @click="inspect(item)">核对</el-button>
              <el-button link type="danger" @click="remove(item)">删除</el-button>
            </div>
          </div>
          <div v-if="current && !busy" class="checked">
            <strong>{{ current.name }} · {{ targetName }}</strong>
            <ol class="members"><li v-for="(id, index) in current.ids" :key="index">
              #{{ id }} {{ checked.get(id)?.name || '不可用' }} · v{{ current.versions[index] ?? '未知' }}
            </li></ol>
            <div v-for="text in blocks" :key="text" class="blocked">{{ text }}</div>
            <div v-for="text in changes" :key="text" class="warning">{{ text }}</div>
            <p v-if="blocks.length">未应用组合，也没有自动剔除任何一项。请核对用例后重新选择。</p>
            <el-checkbox v-else-if="changes.length" v-model="accepted">已核对差异，改用当前版本</el-checkbox>
            <div v-else>编号和用例版本一致，实际可执行范围以预演为准。</div>
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="visible=false">关闭</el-button>
        <el-button v-if="saving" type="primary" :loading="busy" :disabled="!name || disabled || !!invalid || unreadable"
          @click="save">{{ existing ? '更新同名组合' : '保存' }}</el-button>
        <el-button v-else-if="current" type="primary" :loading="busy" :disabled="disabled || busy || !!error || blocks.length > 0 || (changes.length > 0 && !accepted)"
          @click="apply">应用到待执行清单</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { executionChoices, type ExecutionChoice } from "@/api/executionReview";
import { environmentById, type Environment } from "@/api/environments";
import { type ApiCombination, type RunMode, addressMark, readCombinations, combinationKey, combinationChanges } from "@/utils/apiCombinations";

const props = defineProps<{project: number; created: string; target?: Environment; environment: number | null;
  mode: RunMode; ids: number[]; disabled: boolean; invalid: string}>();
const emit = defineEmits<{apply: [combo: ApiCombination]}>();
const key = computed(() => combinationKey(props.project, props.created));
const env = computed(() => props.target?.id === props.environment ? props.target : undefined);
const saving = ref(false), visible = ref(false), busy = ref(false), accepted = ref(false), unreadable = ref(false);
const error = ref(""), name = ref(""), targetName = ref("");
const blocks = ref<string[]>([]), changes = ref<string[]>([]);
const records = ref<ApiCombination[]>([]), current = ref<ApiCombination>();
const existing = computed(() => records.value.find(c => c.name === name.value));
const checked = ref(new Map<number,ExecutionChoice>());
let turn = 0;
function refresh() {
  current.value = undefined;
  unreadable.value = false;
  error.value = "";
  busy.value = false;
  ++turn;
  try { records.value = readCombinations(localStorage, key.value, props.project); }
  catch {
    unreadable.value = true;
    records.value = [];
    error.value = "无法读取本机组合，请检查浏览器存储。未改动原有记录。";
  }
}
watch(key, () => { visible.value = false; refresh(); }, { immediate: true });
watch(visible, value => { if (!value) ++turn; });
onUnmounted(() => { ++turn; });
function openSave() { refresh(); saving.value = true; name.value = ""; visible.value = true; }
function openLibrary() { refresh(); saving.value = false; visible.value = true; }

function store(next: ApiCombination[]) {
  const latest = readCombinations(localStorage, key.value, props.project);
  if (JSON.stringify(latest) !== JSON.stringify(records.value)) {
    refresh();
    error.value = "组合已在其他页面变更，请重新核对。";
    return false;
  }
  localStorage.setItem(key.value, JSON.stringify(next));
  refresh();
  return true;
}
async function save() {
  if (!name.value || busy.value || props.invalid || props.disabled) return;
  const seq = ++turn;
  const ids = [...props.ids], environment = env.value;
  const scope = JSON.stringify([ids, props.project, props.mode, props.environment]);
  busy.value = true;
  error.value = "";
  try {
    const {items} = await executionChoices(props.project, {ids:[...new Set(ids)]});
    const index = new Map(items.map(row => [row.id, row]));
    const address = environment ? await addressMark(environment.base_url) : null;
    if (seq !== turn) return;
    if (scope !== JSON.stringify([props.ids, props.project, props.mode, props.environment]) ||
        (props.environment && !environment) || ids.some(id => !index.has(id) || index.get(id)!.problems.length)) {
      error.value = "范围已改变或有成员不可用，请重新选例后保存。";
      return;
    }
    const record: ApiCombination = {
      id: existing.value?.id || crypto.randomUUID(), name: name.value, project: props.project,
      environment: environment?.id ?? null, mode: props.mode, updated: Date.now(), ids, address,
      versions: ids.map(id => index.get(id)!.version),
    };
    if (!name.value || !store([record, ...records.value.filter(c => c.id !== record.id)])) return;
    visible.value = false;
    ElMessage.success("已保存回归组合");
  } catch { if (seq === turn) error.value = "保存失败，请核对用例并检查本机存储。"; }
  finally { if (seq === turn) busy.value = false; }
}
let checkedSnapshot = "";
async function review(record: ApiCombination) {
  const [{items}, target] = await Promise.all([
    executionChoices(props.project, {ids:[...new Set(record.ids)]}),
    record.environment ? environmentById(props.project, record.environment) : undefined,
  ]);
  const issues = combinationChanges(record, items);
  if (record.environment && (!target || !target.base_url || target.project_status === "archived" ||
      record.address !== await addressMark(target.base_url))) {
    issues.blocked.push("原环境已不可用或地址已变，请重新选择环境和用例。");
  }
  const index = new Map(items.map(row => [row.id, row]));
  const snapshot = JSON.stringify([target?.revision, target?.project_status, record.ids.map(id => index.get(id))]);
  return { target, issues, index, snapshot };
}
async function inspect(record: ApiCombination) {
  const seq = ++turn;
  busy.value = true;
  current.value = undefined;
  error.value = "";
  accepted.value = false;
  try {
    const {target, issues, index, snapshot} = await review(record);
    if (seq !== turn) return;
    checkedSnapshot = snapshot;
    targetName.value = target ? target.name + " · " + target.base_url : "需重新选择环境";
    changes.value = issues.changes;
    blocks.value = issues.blocked;
    checked.value = index;
    current.value = record;
  } catch { if (seq === turn) error.value = "无法核对组合，未更改当前选例。"; }
  finally { if (seq === turn) busy.value = false; }
}
async function apply() {
  const record = current.value;
  if (!record || blocks.value.length || (changes.value.length && !accepted.value) || props.disabled || busy.value || error.value) return;
  const seq = ++turn;
  busy.value = true;
  try {
    const latest = await review(record);
    if (seq !== turn || props.disabled) return;
    const stored = readCombinations(localStorage, key.value, props.project).find(item => item.id === record.id);
    if (checkedSnapshot !== latest.snapshot || latest.issues.blocked.length ||
        JSON.stringify(stored) !== JSON.stringify(record)) {
      refresh();
      error.value = "组合、用例或环境已变化，请重新核对。保留原有选择。";
      return;
    }
    emit("apply", record);
    visible.value = false;
  } catch {
    if (seq === turn) error.value = "无法核对组合，未更改当前选例。";
  } finally {
    if (seq === turn) busy.value = false;
  }
}
async function remove(item: ApiCombination) {
  const seq = turn;
  try { await ElMessageBox.confirm("仅从此浏览器删除组合「" + item.name + "」。原用例和执行记录保留。", "删除组合"); }
  catch { return; }
  if (seq !== turn) return;
  try { store(records.value.filter(record => record.id !== item.id)); }
  catch { error.value = "删除失败，原记录仍保留。"; }
}
</script>

<style scoped>
.combinations, .entry { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.library { line-height: 1.7; overflow-wrap: anywhere; }
.library > p { margin: 0 0 12px; }
.entry { padding: 10px; border-bottom: 1px solid var(--app-border); }
.entry > div { flex: 1 1 150px; }
.selected { background: var(--el-color-primary-light-9); }
.records, .members, .ids { max-height: 26vh; overflow: auto; }
.checked { margin: 12px 0; }
.members { padding-left: 26px; }
.warning { color: var(--app-warning-text); }
.blocked { color: var(--el-color-danger); }
</style>
