<template>
  <section class="plan" :class="{ retry: retryRun }" aria-label="执行前检查">
    <header>
      <strong>执行前检查</strong>
      <span v-if="trialChanged" class="problem" role="status">版本已变，需重新核对</span>
      <span v-else-if="retryInfo && !retryInfo.can_run" class="problem" role="status">暂时不能重跑</span>
      <span v-else-if="plan" role="status">
        可执行 {{ ready }} · 跳过 {{ skips }} · 阻塞 {{ blocked }}
      </span>
      <el-button link type="primary" :disabled="busy || locked || !hasSource" @click="check">重新检查</el-button>
    </header>
    <div v-if="retryRun && !envId" class="problem" role="alert">原记录未保存环境，无法重跑。请重新选择环境执行。</div>
    <div v-else-if="!hasSource" class="muted">{{ scenarioId ? "选择环境后核对场景版本和执行条件。" : "选择套件和环境，预览各阶段将执行的场景。" }}检查不会访问被测网站。</div>
    <div v-else-if="busy" role="status">正在核对场景、审核版本和环境…</div>
    <div v-else-if="error" class="problem" role="alert">{{ error }}</div>
    <div v-else-if="trialChanged && scenarioId" class="problem" role="alert">
      打开时为 v{{ expectedVersion }}，当前为 v{{ rows[0]?.version }}。请重新核对最新场景后再执行。
      <el-button link type="primary" :disabled="locked" @click="emit('review', scenarioId)">查看最新场景</el-button>
    </div>
    <template v-else-if="plan">
      <WebRetrySummary v-if="retryInfo" :plan="retryInfo" :residue="residue" :warning="retryRun?.evidence_warning" />
      <div v-for="message in plan.errors" :key="message" class="problem" role="alert">{{ message }}</div>
      <div v-if="plan.active_run_id" class="problem">Web 任务 #{{ plan.active_run_id }} 正在执行，请稍后重新检查。</div>
      <div v-if="isolatedNeeded && !plan.isolated" class="problem">{{ retryRun ? "请在环境页核对隔离配置，再重新检查。" : "请在上方选择隔离沙箱，或在环境页核对隔离配置。" }}</div>
      <div v-if="hasRepeats && mode === 'smoke'" class="notice">冒烟模式不会执行循环步骤。{{ retryRun ? "如需验证全部轮次，请另选回归模式执行。" : "需要验证全部轮次时请选择回归模式。" }}</div>
      <div v-if="plan.can_run && ready && !readyMain" class="notice">本次没有可执行的主体，只会运行前置或清理。</div>
      <div v-if="rows.length > 2" class="jump">
        <span role="status">共 {{ rows.length }} 项{{ current < 0 ? " · 按顺序查看" : " · 已定位第 " + (current + 1) + " 项" }}</span>
        <el-button v-if="blocked" link type="primary" :disabled="locked" @click="locate('blocked')">定位阻塞</el-button>
        <el-button v-if="skips" link type="primary" :disabled="locked" @click="locate('skipped')">定位跳过</el-button>
        <el-button v-if="rows.some(changed)" link type="primary" :disabled="locked" @click="locate('changed')">定位版本变化</el-button>
        <el-button v-if="!blocked && !skips && !rows.some(changed)" link type="primary" :disabled="locked"
          @click="locate('edge')">{{ current === rows.length-1 ? "回到首项" : "查看末项" }}</el-button>
      </div>
      <ol v-if="plan.items.length" ref="list" tabindex="0" aria-label="按阶段查看实际执行顺序">
        <li v-for="(item, index) in plan.items" :key="index" :aria-current="current===index ? 'step' : undefined">
          <span class="phase">第 {{ index + 1 }} 项 · {{ phaseTitle[item.phase] }}</span>
          <div>
            <b>{{ item.name || '场景不可用' }}</b>
            <span v-if="item.scenario_id"> #{{ item.scenario_id }} </span>
            <span v-if="item.version"> · v{{ item.version }}</span>
            <span v-if="changed(item)" class="notice"> · 选入时 v{{ item.ref_version }}，将以当前审核版本为准</span>
            <div v-if="item.reason" :class="item.status === 'blocked' ? 'problem' : 'notice'">{{ item.reason }}</div>
            <div v-if="item.name" class="muted">
              {{ item.requires_write ? '修改数据' : item.requires_isolation ? '主动交互' : '只读' }}
              {{ item.requires_isolation ? ' · 需隔离' : '' }}
              {{ !item.has_assertion ? ' · 缺少断言' : '' }}
              {{ item.requires_write && !item.has_cleanup ? ' · 缺少清理' : '' }}
            </div>
          </div>
          <el-tag size="small" :type="item.status === 'blocked' ? 'danger' : item.status === 'skipped' ? 'warning' : 'success'">
            {{ item.status === 'ready' ? '可执行' : item.status === 'blocked' ? '阻塞' : '跳过' }}
          </el-tag>
          <el-button v-if="item.name && item.scenario_id" link type="primary" :disabled="locked" @click="emit('review', item.scenario_id)">
            {{ item.review_status === "draft" && item.enabled ? "去审核" : "查看场景" }}
          </el-button>
        </li>
      </ol>
      <el-checkbox v-if="plan.can_run && needConsent" v-model="confirmed" :disabled="locked">
        <template v-if="retryInfo">{{ residue ? "已回查测试数据，" : "" }}已核对环境、版本和重跑范围</template>
        <template v-else>已核对跳过项、场景版本和本次实际范围，按以上清单执行</template>
      </el-checkbox>
      <div class="muted" v-else>只检查已保存的配置。网站是否可访问及断言结果以执行报告为准。</div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import {
  preflightE2eRetry, preflightE2eRun, preflightE2eScenario,
  type E2ERun, type E2ERetryPreflight, type E2EPlanItem, type E2EPreflight, type E2ETrialPreflight,
} from "@/api/e2e";
import { phaseTitle } from "@/utils/webSuite";
import WebRetrySummary from "./WebRetrySummary.vue";
const props = defineProps<{
  suiteId?: number | null; scenarioId?: number; expectedVersion?: number; envId: number | null;
  retryRun?: E2ERun; mode: string; locked: boolean;
}>();
const emit = defineEmits<{ review: [id: number]; ready: [key: string | null] }>();
const plan = ref<E2EPreflight | E2ETrialPreflight | E2ERetryPreflight>();
const hasSource = computed(() => Boolean((props.retryRun || props.scenarioId || props.suiteId) && props.envId));
const retryInfo = computed(() => plan.value && "run_id" in plan.value ? plan.value : undefined);
const residue = computed(() => props.retryRun?.residue || retryInfo.value?.residue);
const busy = ref(false);
const error = ref("");
const confirmed = ref(false);
const rows = computed(() => plan.value?.items ?? []);
const trialChanged = computed(() => Boolean(props.scenarioId && plan.value && rows.value[0]?.version !== props.expectedVersion));
const count = (status: E2EPlanItem["status"]) => computed(() => rows.value.filter(r => r.status === status).length);
const ready = count("ready"), skips = count("skipped"), blocked = count("blocked");
const readyMain = computed(() => rows.value.some(r => r.status === "ready" && r.phase === "main"));
const isolatedNeeded = computed(() => rows.value.some(r => r.requires_isolation && r.status === "blocked"));
const hasRepeats = computed(() => rows.value.some(r => r.has_repeat && r.status === "ready"));
function changed(r: E2EPlanItem) { return r.ref_version && r.version && r.ref_version !== r.version; }
const needConsent = computed(() => skips.value > 0 || !readyMain.value || rows.value.some(changed)
  || (hasRepeats.value && props.mode === "smoke")
  || Boolean(retryInfo.value && (residue.value || props.retryRun?.evidence_warning ||
    retryInfo.value.changes.length || !retryInfo.value.environment_recorded)));
const list = ref<HTMLOListElement>();
const current = ref(-1);
function locate(kind: "blocked" | "skipped" | "changed" | "edge") {
  const items = rows.value;
  if (!list.value || !items.length || props.locked) return;
  if (kind === "edge") {
    current.value = current.value === items.length - 1 ? 0 : items.length - 1;
  } else {
    const match = (item: E2EPlanItem) => kind === "changed" ? Boolean(changed(item)) : item.status === kind;
    const next = items.findIndex((item, index) => index > current.value && match(item));
    current.value = next < 0 ? items.findIndex(match) : next;
  }
  const row = list.value.children[current.value];
  if (row) row.scrollIntoView({ block: "nearest", inline: "nearest" });
}
let seq = 0;
async function check() {
  const turn = ++seq;
  const { suiteId, scenarioId, envId, retryRun } = props;
  confirmed.value = false;
  current.value = -1;
  plan.value = undefined;
  error.value = "";
  busy.value = hasSource.value;
  if (!hasSource.value || !envId) return;
  try {
    if (retryRun) {
      const data = await preflightE2eRetry(retryRun.id, { silent: true });
      if (turn !== seq) return;
      if (data.environment_id !== envId || data.run_id !== retryRun.id || data.suite_id !== retryRun.suite_id ||
          data.project_id !== retryRun.project_id || data.execution_mode !== retryRun.execution_mode ||
          !data.policy?.sources || typeof data.policy.continue_on_failure !== "boolean" ||
          typeof data.policy.reuse_session !== "boolean" || typeof data.headless !== "boolean" ||
          !Number.isSafeInteger(data.policy.flow_overall_timeout_ms) ||
          !Array.isArray(data.changes) || !Array.isArray(data.items) || !Array.isArray(data.errors) ||
          typeof data.residue !== "boolean" || typeof data.environment_recorded !== "boolean" ||
          (data.can_run && (!data.target || data.active_run_id || data.errors.length ||
            !data.items.some(row => row.status === "ready") ||
            data.items.some(row => !["ready", "skipped"].includes(row.status) || !row.scenario_id || !row.version) ||
            data.preflight_key?.length !== 64))) throw new Error();
      plan.value = data;
      return;
    }
    const data = scenarioId
      ? await preflightE2eScenario(scenarioId, envId, { silent: true })
      : await preflightE2eRun(suiteId!, envId, { silent: true });
    if (turn !== seq) return;
    if (data.environment_id !== envId) throw new Error();
    if (scenarioId) {
      if (!("scenario_id" in data) || data.scenario_id !== scenarioId || data.items.length !== 1 ||
          data.items[0].scenario_id !== scenarioId || !data.items[0].version) throw new Error();
    } else if (!("suite_id" in data) || data.suite_id !== suiteId) throw new Error();
    plan.value = data;
  } catch (e: any) {
    if (turn !== seq) return;
    const detail = e?.response?.data?.detail;
    error.value = typeof detail === "string" ? detail : "检查失败，请重试。未创建任务。";
  } finally {
    if (turn === seq) busy.value = false;
  }
}
function invalidate(cause?: unknown) {
  ++seq;
  plan.value = undefined;
  confirmed.value = false;
  busy.value = false;
  const status = (cause as { response?: { status?: number } })?.response?.status;
  error.value = status === 409
    ? "场景、套件或环境已变化，未创建任务。请重新检查后再执行。"
    : status && status >= 400 && status < 500
      ? "提交被拒绝。请核对环境与场景，重新检查后再执行。"
      : "暂时无法确认提交结果，请先核对执行记录，避免重复提交。";
}
watch(() => [props.suiteId, props.scenarioId, props.expectedVersion, props.envId, props.retryRun?.id], check, { immediate: true });
watch(() => props.mode, () => { confirmed.value = false; });
watch(() => plan.value?.can_run && !trialChanged.value && (!needConsent.value || confirmed.value) ? plan.value.preflight_key : null,
  key => emit("ready", key), { immediate: true, flush: "sync" });
onUnmounted(() => { ++seq; });
const retryCount = computed(() => retryInfo.value?.can_run ? ready.value : 0);
defineExpose({ check, invalidate, retryCount });
</script>

<style scoped>
.plan { padding: 12px; border: 1px solid var(--app-border); border-radius: var(--radius-md); line-height: 1.65; font-size: 13px; }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin-bottom: 6px; }
header strong { margin-right: auto; }
.jump { display: flex; gap: 2px 12px; align-items: center; flex-wrap: wrap; color: var(--app-text-secondary); }
.jump span { margin-right: auto; }
.jump .el-button { margin: 0; min-height: 30px; }
li[aria-current="step"] { background: var(--el-color-primary-light-9); outline: 1px solid var(--el-color-primary); outline-offset: -1px; border-radius: 5px; }
ol { list-style: none; padding: 0; margin: 6px 0; max-height: min(40vh, 360px); overflow: auto; }
li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto 72px; gap: 4px 10px; padding: 9px 6px; align-items: start; border-top: 1px solid var(--app-border); }
li > div, .problem { overflow-wrap: anywhere; }
.phase { color: var(--app-text-secondary); }
.notice { color: var(--app-warning-text); }
.problem { color: var(--app-danger-text); }
.plan :deep(.el-checkbox__label) { white-space: normal; line-height: 1.5; }
.plan .el-checkbox { height: auto; }
@media (max-width: 620px) {
  .retry header { display: grid; grid-template-columns: 1fr auto; gap: 2px; }
  .retry header > [role="status"] { grid-column: 1 / -1; grid-row: 2; }
  .retry header > .el-button { grid-column: 2; grid-row: 1; }
  li { grid-template-columns: 1fr auto auto; align-items: center; }
  ol { max-height: 29vh; }
  li > div { grid-column: 1 / -1; grid-row: 2; }
  li .el-button { min-height: 32px; }
}
</style>
