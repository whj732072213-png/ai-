<template>
  <el-dialog :model-value="true" :title="source ? '编辑业务链' : '新建业务链'" class="suite-composer"
    width="min(1040px, 96vw)" top="3vh" :close-on-click-modal="false" :before-close="close"
    :close-on-press-escape="!saving" :show-close="!saving" @opened="focusName">
    <div class="composer" :inert="saving || readingLatest || undefined" ref="editor">
      <div class="identity">
        <label>套件名称
          <el-input ref="nameField" v-model="form.name" aria-label="套件名称" placeholder="例如 下单后核对付款" maxlength="255" />
        </label>
        <label>所属项目
          <el-select v-model="owner" aria-label="套件所属项目" filterable>
            <el-option label="未归属" :value="-1" />
            <el-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" />
          </el-select>
        </label>
        <el-switch v-model="form.enabled" aria-label="启用套件" active-text="启用" />
      </div>
      <details class="notes" :open="Boolean(source?.description)">
        <summary>{{ form.description ? '套件说明' : '添加说明（可选）' }}</summary>
        <el-input v-model="form.description" type="textarea" :rows="2" aria-label="套件说明" />
      </details>
      <div class="stages" role="group" aria-label="选择要添加到的阶段">
        <button v-for="stage in stages" :key="stage" type="button" :aria-pressed="active === stage"
          :aria-label="'选择' + phaseTitle[stage]" @click="active = stage">
          <b>{{ phaseTitle[stage] }} · {{ plan[stage].length }}</b>
          <span>{{ stage === 'main' ? '必选' : '可选' }}</span>
        </button>
      </div>
      <p class="hint">{{ instructions[active] }}</p>
      <div class="workspace">
        <section class="choices" aria-label="可选场景">
          <div class="line">
            <strong>可选场景 <span v-if="!busy && !error">· 共 {{ total }} 个</span></strong>
            <el-checkbox v-model="approved">仅看已通过且启用</el-checkbox>
          </div>
          <el-input v-model="keyword" aria-label="查找场景" placeholder="搜名称、标识、模块或 #编号"
            :prefix-icon="Search" clearable maxlength="255" @keyup.enter="load()" />
          <div v-if="busy" role="status" class="blank">正在读取项目场景…</div>
          <div v-else-if="error" role="alert" class="blank">场景列表加载失败
            <el-button link type="primary" @click="load(page)">重试搜索</el-button>
          </div>
          <div v-else-if="!rows.length" class="blank">
            <template v-if="keyword.trim() || approved">没有匹配的场景
              <el-button link type="primary" @click="clearSearch">清除筛选</el-button>
            </template>
            <template v-else>还没有场景，先在测试场景页添加操作和验证步骤。
              <el-button link type="primary" @click="goToScenes">去新建场景</el-button>
            </template>
          </div>
          <ul v-else class="results">
            <li v-for="item in rows" :key="item.id">
              <button type="button" :disabled="chosen.has(item.id) || checking || referenceError"
                :aria-label="(chosen.has(item.id) ? '已在' : '添加到') + phaseTitle[active] + ' #' + item.id" @click="add(item)">
                <span class="text">
                  <b>{{ item.name }}</b>
                  <small>#{{ item.id }} · {{ item.code }}{{ item.module ? ' · ' + item.module : '' }}{{ owner === -1 ? ' · ' + projectName(item.project_id) : '' }}</small>
                </span>
                <span class="state" :class="{ caution: attention(item) }">{{ state(item) }}</span>
                <span class="add" :title="chosen.has(item.id) ? '本阶段已添加' : '添加到' + phaseTitle[active]">
                  <Check v-if="chosen.has(item.id)" :size="17" aria-hidden="true" />
                  <Plus v-else :size="17" aria-hidden="true" />
                </span>
              </button>
            </li>
          </ul>
          <div v-if="total > size" class="pager">
            <el-button :disabled="busy || page <= 1" @click="load(page - 1)">上一页</el-button>
            <span>{{ page }} / {{ Math.ceil(total / size) }}</span>
            <el-button :disabled="busy || page * size >= total" @click="load(page + 1)">下一页</el-button>
          </div>
        </section>
        <section class="order" aria-label="执行顺序">
          <div class="line">
            <strong>执行顺序 · {{ summary.total }} 项</strong>
            <el-button v-if="previous" :disabled="checking || referenceError" link type="primary" :icon="Undo2" @click="undo">撤销</el-button>
          </div>
          <div v-if="checking" role="status" class="blank">正在核对已选场景…</div>
          <div v-else-if="referenceError" role="alert" class="blank">已选场景读取失败，编排已保留。
            <el-button link type="primary" @click="checkSelected">重试读取已选场景</el-button>
          </div>
          <div v-else class="sequence">
            <div v-for="stage in stages" :key="stage" class="phase" :class="{ current: active === stage }">
              <button class="phase-heading" type="button" @click="active = stage">
                {{ phaseTitle[stage] }} · {{ plan[stage].length }}
                <small v-if="!plan[stage].length">{{ stage === 'main' ? '从可选场景添加' : '无需此阶段可留空' }}</small>
                <small v-else-if="active !== stage">选择此阶段</small>
              </button>
              <ol v-if="plan[stage].length" :aria-label="phaseTitle[stage] + '顺序'">
                <li v-for="(entry, index) in plan[stage]" :key="String(entry.scenario_id)" tabindex="-1"
                  :data-order="stage + '-' + index">
                  <span class="number">{{ index + 1 }}</span>
                  <div class="text">
                    <b>{{ scene(entry)?.name || '不可用的场景' }}</b>
                    <small>#{{ entry.scenario_id }}{{ scene(entry)?.code ? ' · ' + scene(entry)?.code : '' }}{{ owner === -1 && scene(entry) ? ' · ' + projectName(scene(entry)?.project_id) : '' }}</small>
                    <small v-if="!scene(entry)" class="caution">已删除或不在当前项目</small>
                    <small v-else-if="attention(scene(entry))" class="caution">{{ state(scene(entry)) }} · {{ stage === "main" ? "跳过" : "阻断执行" }}</small>
                    <template v-if="outdated(entry)">
                      <small class="caution">引用 v{{ entry.version }} · 当前 v{{ scene(entry)?.current_version }}</small>
                      <el-button link type="primary" :aria-label="actionLabel('确认当前版本', stage, entry)"
                        @click="acceptVersion(entry)">确认当前版本</el-button>
                    </template>
                  </div>
                  <div class="actions">
                    <button type="button" :disabled="!index" title="上移" :aria-label="actionLabel('上移', stage, entry)"
                      @click="move(stage, index, -1)"><ArrowUp :size="16" aria-hidden="true" /></button>
                    <button type="button" :disabled="index + 1 === plan[stage].length" title="下移" :aria-label="actionLabel('下移', stage, entry)"
                      @click="move(stage, index, 1)"><ArrowDown :size="16" aria-hidden="true" /></button>
                    <button type="button" title="移除" :aria-label="actionLabel('移除', stage, entry)"
                      @click="remove(stage, index)"><X :size="16" aria-hidden="true" /></button>
                  </div>
                </li>
              </ol>
            </div>
          </div>
          <div v-if="!checking && !referenceError" class="notice" role="status">
            <div v-if="summary.blocked || summary.skipped" class="caution">阻断 {{ summary.blocked }} 项 · 跳过 {{ summary.skipped }} 项。保存后请逐条审核。</div>
            <div v-if="summary.outdated">有 {{ summary.outdated }} 项版本已变化。执行采用当前场景，保存会保留未确认的引用版本。</div>
            <div v-if="!summary.blocked && !summary.skipped && !summary.outdated">按前置、主体、清理依次执行。保存不会发起测试。</div>
          </div>
        </section>
      </div>
    </div>
    <template #footer>
      <div class="editor-foot">
        <div role="status">
          <template v-if="conflict">套件已变化，当前修改仍在此处。
            <el-button link type="primary" :loading="readingLatest" @click="readLatest">读取最新套件</el-button>
          </template>
          <template v-else>{{ saveIssue || disabledReason || '已选 ' + summary.total + ' 项' }}</template>
        </div>
        <div>
          <el-button :disabled="saving || readingLatest" @click="close()">取消</el-button>
          <el-button type="primary" :loading="saving" :disabled="!!disabledReason || conflict || readingLatest" @click="save">保存</el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from "vue-router";
import { ArrowDown, ArrowUp, Check, Plus, Search, Undo2, X } from "lucide-vue-next";
import { ElMessage, ElMessageBox } from "element-plus";
import type { Project } from "@/api/projects";
import {
  createE2eSuite, getE2eSuite, listE2eScenarioChoices, updateE2eSuite,
  type E2EScenarioChoice, type E2EScenarioRef, type E2ESuite,
} from "@/api/e2e";
import {
  buildPlan, inspectPlan, moveRef, phaseTitle, stages, type Stage, type WebPlan,
} from "@/utils/webSuite";
import { useChoicePage } from "@/composables/useChoicePage";

const props = defineProps<{ suite?: E2ESuite; project: number | null; projects: Project[] }>();
const emit = defineEmits<{ close: []; saved: [id: number, project: number | null] }>();
const router = useRouter();
const editor = ref<HTMLElement>();
const nameField = ref<{ focus: () => void }>();
const source = ref(props.suite);
const plan = ref(buildPlan(source.value));
const previous = ref<WebPlan>();
const assets = ref(new Map<number, E2EScenarioChoice>());
const active = ref<Stage>("main");
const instructions = {
  setup: "正在添加前置。可放登录和数据准备，失败会跳过主体。",
  main: "正在添加主体。按希望执行的顺序选择场景，随后可用箭头调整。",
  teardown: "正在添加清理。主体失败后仍会尝试清理，草稿或停用项会阻断执行。",
};
const saving = ref(false), readingLatest = ref(false), checking = ref(false), referenceError = ref(false);
const conflict = ref(false);
const saveIssue = ref("");
const approved = ref(false);
const initialProject = props.project && props.project > 0 ? props.project : null;
function identity(suite?: E2ESuite) {
  return {
    project_id: suite ? suite.project_id : initialProject, name: suite?.name || "",
    description: suite?.description || "", enabled: suite?.enabled ?? true,
  };
}
const form = reactive(identity(source.value));
const owner = computed({
  get: () => form.project_id ?? -1,
  set: value => { form.project_id = value > 0 ? value : null; },
});
const searchScope = computed(() => ({ project_id: form.project_id ?? undefined, approved_only: approved.value || undefined }));
const { keyword, page, size, total, busy, error, rows, load } = useChoicePage(listE2eScenarioChoices, searchScope);
const chosen = computed(() => new Set(plan.value[active.value].map(item => Number(item.scenario_id))));
const summary = computed(() => inspectPlan(plan.value, assets.value, form.project_id));
const disabledReason = computed(() => {
  if (checking.value) return "正在核对已选场景";
  if (referenceError.value) return "请重试读取已选场景";
  if (!form.name.trim()) return "请填写套件名称";
  return summary.value.problem;
});
function focusName() { if (!form.name) nameField.value?.focus(); }
function scene(entry: E2EScenarioRef) { return assets.value.get(Number(entry.scenario_id)); }
function attention(item?: E2EScenarioChoice) { return !item?.enabled || item.review_status !== "approved"; }
function state(item?: E2EScenarioChoice) { return !item?.enabled ? "停用" : item.review_status === "approved" ? "已通过" : "草稿"; }
function outdated(entry: E2EScenarioRef) {
  const item = scene(entry);
  return !!item && entry.version != null && Number(entry.version) !== item.current_version;
}
function actionLabel(verb: string, stage: Stage, entry: E2EScenarioRef) {
  return verb + " " + phaseTitle[stage] + " #" + entry.scenario_id;
}
function projectName(id?: number | null) {
  return id ? props.projects.find(p => p.id === id)?.name || "项目 #" + id : "未归属";
}
function clearSearch() { keyword.value = ""; approved.value = false; }

let pending: AbortController | undefined;
async function checkSelected() {
  pending?.abort();
  const task = new AbortController();
  pending = task;
  const project_id = form.project_id ?? undefined;
  const ids = [...new Set(stages.flatMap(s => plan.value[s].map(item => Number(item.scenario_id))))];
  const map = new Map<number, E2EScenarioChoice>();
  assets.value = map;
  referenceError.value = false;
  checking.value = !!ids.length;
  try {
    for (let i = 0; i < ids.length; i += 100) {
      const batch = ids.slice(i, i + 100);
      const result = await listE2eScenarioChoices({ project_id, ids: batch.join(","), size: batch.length },
        { signal: task.signal, silent: true });
      if (task.signal.aborted) return;
      for (const item of result.items) map.set(item.id, item);
    }
    assets.value = new Map(map);
  } catch {
    if (!task.signal.aborted) referenceError.value = true;
  } finally {
    if (!task.signal.aborted) checking.value = false;
  }
}
watch(() => form.project_id, () => {
  previous.value = undefined;
  void checkSelected();
}, { immediate: true, flush: "sync" });
onBeforeUnmount(() => pending?.abort());

function remember() {
  previous.value = buildPlanFromCurrent();
  saveIssue.value = "";
}
function buildPlanFromCurrent(): WebPlan {
  const copy = (stage: Stage) => plan.value[stage].map(item => ({ ...item }));
  return { setup: copy("setup"), main: copy("main"), teardown: copy("teardown") };
}
function undo() {
  if (!previous.value) return;
  plan.value = previous.value;
  previous.value = undefined;
  saveIssue.value = "";
}
function add(item: E2EScenarioChoice) {
  if (chosen.value.has(item.id) || checking.value || referenceError.value || saving.value) return;
  remember();
  assets.value.set(item.id, item);
  const stage = active.value;
  plan.value[stage].push({ scenario_id: item.id, version: item.current_version });
  void focusPosition(stage, plan.value[stage].length - 1, false);
}
async function focusPosition(stage: Stage, index: number, focus = true) {
  await nextTick();
  const element = editor.value?.querySelector<HTMLElement>('[data-order="' + stage + '-' + index + '"]');
  if (!element) return;
  if (focus) element.focus({ preventScroll: true });
  const list = element.closest(".sequence");
  if (list && !focus) {
    const bounds = list.getBoundingClientRect(), row = element.getBoundingClientRect();
    if (row.bottom > bounds.bottom) list.scrollTop += row.bottom - bounds.bottom + 4;
    else if (row.top < bounds.top) list.scrollTop += row.top - bounds.top - 4;
  } else element.scrollIntoView({ block: "nearest" });
}
function move(stage: Stage, index: number, delta: -1 | 1) {
  remember();
  moveRef(plan.value[stage], index, delta);
  void focusPosition(stage, index + delta);
}
function remove(stage: Stage, index: number) {
  remember();
  plan.value[stage].splice(index, 1);
  void focusPosition(stage, Math.min(index, plan.value[stage].length - 1));
}
function acceptVersion(entry: E2EScenarioRef) {
  const selected = scene(entry);
  if (!selected) return;
  remember();
  entry.version = selected.current_version;
}

function dirty() {
  return JSON.stringify(form) !== JSON.stringify(identity(source.value))
    || JSON.stringify(plan.value) !== JSON.stringify(buildPlan(source.value));
}
async function confirmDiscard(reload = false) {
  if (saving.value || readingLatest.value) return false;
  if (!dirty()) return true;
  try {
    await ElMessageBox.confirm(reload ? "将用最新套件替换本次未保存的编排。" : "离开后将丢失本次未保存的编排。",
      "有未保存的修改", { confirmButtonText: reload ? "放弃并读取" : "放弃修改", cancelButtonText: "继续编辑", type: "warning" });
    return true;
  } catch { return false; }
}
let leaving = false;
async function close() {
  if (await confirmDiscard()) emit("close");
}
onBeforeRouteLeave(() => leaving || confirmDiscard());
onBeforeRouteUpdate((to, from) => {
  if (to.query.suite_id !== from.query.suite_id || to.query.project_id !== from.query.project_id)
    return leaving || confirmDiscard();
});
async function goToScenes() {
  if (!(await confirmDiscard())) return;
  leaving = true;
  try {
    await router.push({ path: "/e2e/scenarios", query: { project_id: owner.value } });
  } finally { leaving = false; }
}
async function readLatest() {
  if (!source.value || !(await confirmDiscard(true))) return;
  readingLatest.value = true;
  try {
    const latest = await getE2eSuite(source.value.id);
    const sameProject = latest.project_id === form.project_id;
    source.value = latest;
    plan.value = buildPlan(latest);
    Object.assign(form, identity(latest));
    previous.value = undefined;
    conflict.value = false;
    saveIssue.value = "";
    if (sameProject) await checkSelected();
  } catch { /* 保留本地修改与冲突提示 */ }
  finally { readingLatest.value = false; }
}
async function save() {
  if (saving.value || disabledReason.value || conflict.value || readingLatest.value) return;
  saving.value = true;
  saveIssue.value = "";
  const body = {
    ...form, name: form.name.trim(), setup_refs: plan.value.setup, scenario_refs: plan.value.main,
    teardown_refs: plan.value.teardown,
  };
  try {
    const result = source.value
      ? await updateE2eSuite(source.value.id, { ...body, expected_updated_at: source.value.updated_at })
      : await createE2eSuite(body);
    ElMessage.success(source.value ? "套件已保存" : "套件已创建");
    emit("saved", result.id, body.project_id);
  } catch (err) {
    const status = (err as { response?: { status?: number } })?.response?.status;
    conflict.value = status === 409;
    saveIssue.value = "保存失败，修改仍保留在此处";
    if (status === 400) await checkSelected();
  } finally { saving.value = false; }
}
</script>

<style scoped>
:global(.el-dialog.suite-composer) {
  display: flex;
  flex-direction: column;
  max-height: 94dvh;
  margin-bottom: 3vh;
}
:global(.suite-composer > .el-dialog__body) { min-height: 0; overflow: auto; }
.composer { color: var(--app-text-primary); padding: 2px 3px; }
.identity { display: grid; grid-template-columns: 1.5fr 1fr auto; align-items: end; gap: 12px; }
.identity label { display: grid; min-width: 0; gap: 6px; font-weight: 600; }
.notes, .hint, .notice, .editor-foot, small, .phase-heading small, .line strong span {
  font-size: 12px; color: var(--app-text-secondary); font-weight: 400; line-height: 1.5;
}
.notes summary { width: fit-content; padding: 8px 0; cursor: pointer; }
.stages { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.composer :where(button:not(.el-button)) { font: inherit; color: inherit; cursor: pointer; background: transparent; border: 0; padding: 0; }
.composer .stages button {
  border: 1px solid var(--app-border);
  border-radius: var(--radius-md);
  background: var(--app-fill);
  padding: 9px;
}
.stages button span { margin-left: 6px; font-size: 12px; }
.composer .stages button[aria-pressed="true"] {
  background: var(--el-color-primary-light-9);
  border-color: var(--el-color-primary);
  color: var(--el-color-primary);
}
.hint { margin: 6px 0 10px; }
.workspace { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.workspace section {
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
  height: clamp(310px, 50vh, 515px); padding: 0 12px 10px;
  border: 1px solid var(--app-border); border-radius: var(--radius-lg); box-sizing: border-box;
}
.line, .editor-foot, .pager { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.line { border-bottom: 1px solid var(--app-border); min-height: 42px; }
.line :deep(.el-checkbox__label) { font-size: 12px; }
ul, ol { list-style: none; padding: 0; margin: 0; }
.results, .sequence { overflow: auto; flex: 1; min-height: 0; overscroll-behavior: contain; }
.results li + li, .phase li + li { border-top: 1px solid var(--app-border); }
.composer .results button, .phase li {
  display: flex; align-items: center; text-align: left; width: 100%; gap: 8px;
  padding: 10px 6px; box-sizing: border-box;
}
.composer button:not(.el-button):disabled { cursor: default; }
.composer button:not(.el-button):hover:enabled { background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.composer :is(button, li):focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.text { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.4; }
.text b { font-weight: 600; }
.text small { display: block; margin-top: 3px; }
.add, .number { color: var(--el-color-primary); display: grid; place-items: center; }
.state { font-size: 12px; color: var(--el-color-success-dark-2); }
.caution { color: var(--app-warning-text); }
.blank { margin: auto; text-align: center; color: var(--app-text-secondary); line-height: 1.7; }
.phase { border: 1px solid transparent; border-radius: var(--radius-md); }
.phase + .phase { margin-top: 8px; }
.phase.current { border-color: var(--el-color-primary-light-5); }
.composer .phase-heading {
  display: flex; align-items: center; justify-content: space-between; width: 100%;
  font-size: 13px; font-weight: 600; padding: 8px; background: var(--app-fill); border-radius: var(--radius-md);
}
.composer .current .phase-heading { background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.actions { display: flex; }
.composer .actions button { display: grid; place-items: center; width: 32px; height: 34px; border-radius: var(--radius-sm); }
.composer .actions button:disabled { color: var(--el-text-color-disabled); }
.notice { line-height: 1.7; }
.editor-foot { text-align: left; }
.editor-foot > :first-child { flex: 1; overflow-wrap: anywhere; }
.editor-foot > :last-child { display: flex; white-space: nowrap; }
@media (max-width: 760px) {
  .workspace { grid-template-columns: minmax(0, 1fr); }
  .identity { grid-template-columns: minmax(0, 1fr) auto; gap: 6px; }
  .identity label:first-child { grid-column: 1 / -1; }
  .composer .stages button { padding: 7px 2px; }
  .stages button span { display: block; margin: 3px 0 0; }
  .workspace section { height: auto; max-height: 420px; padding: 0 8px 8px; }
  .workspace .choices { max-height: 350px; }
  .results, .sequence { flex: auto; max-height: 290px; overscroll-behavior: auto; }
  .composer .actions button { width: 34px; height: 40px; }
  .line { gap: 0 6px; }
  .line strong { font-size: 13px; }
  .blank { padding: 15px 0; }
}
@media (max-width: 420px) {
  .phase li { flex-wrap: wrap; gap: 4px; }
  .phase .text { min-width: calc(100% - 36px); }
  .actions { margin-left: auto; }
  .editor-foot > :first-child { flex-basis: 120px; }
}
</style>
