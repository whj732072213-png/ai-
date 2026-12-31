<template>
  <el-dialog v-model="visible" :title="chain ? 'AI 从需求生成业务链' : 'AI 从需求生成草稿'"
    width="min(660px, calc(100vw - 24px))" top="5vh" :close-on-click-modal="false" :show-close="!saving"
    :close-on-press-escape="!saving" @close="close">
    <div class="draft-body">
      <el-form label-position="top" :disabled="saving" @submit.prevent>
        <el-form-item label="项目" required>
          <el-select v-model="project" filterable aria-label="草稿所属项目" placeholder="请选择项目">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="所测需求" required>
          <WebAssetSelect :key="'req-' + project" v-model="requirement" :project="project" kind="requirement"
            label="选择所测需求" :disabled="saving" :placeholder="project ? undefined : '先选择所属项目'" />
        </el-form-item>
        <el-form-item v-if="chain" label="参考环境（可选）">
          <WebAssetSelect :key="'env-' + project" v-model="environment" :project="project" kind="environment"
            label="业务链参考环境" :disabled="saving" placeholder="用于判断是否需要表单登录" />
        </el-form-item>
      </el-form>
      <p v-if="error" class="problem" role="alert">{{ error }}</p>
      <p v-else-if="loading" role="status">正在为需求 #{{ requirement }} 生成草稿…</p>
      <p v-else-if="notice" role="status">{{ notice }}</p>
      <section v-if="preview" class="preview" aria-label="核对草稿">
        <strong v-if="chain">将导入 {{ parts.length }} 个草稿场景和 1 条业务链</strong>
        <strong v-else>将导入 1 个草稿场景</strong>
        <p v-if="preview.draft.degraded" class="warning">AI 暂不可用，以下步骤来自规则模板，请核对占位内容。</p>
        <article v-for="{ title, part } in parts" :key="title">
          <div class="heading">
            <span>{{ title }}</span>
            <b>{{ part.name }}</b>
            <el-tag v-if="part.requires_write" type="warning" size="small">写操作，需隔离与清理</el-tag>
          </div>
          <div class="meta">{{ part.module || '未分模块' }} · {{ part.priority }} · {{ part.steps.length }} 步 · 清理 {{ part.cleanup_steps.length }} 步</div>
          <details>
            <summary>查看步骤</summary>
            <ol>
              <li v-for="(step, i) in [...part.steps, ...part.cleanup_steps]" :key="i">
                {{ i >= part.steps.length ? "清理 · " : "" }}{{ e2eActionLabel(step.action) }} {{ step.url || step.target?.name || "" }}
              </li>
            </ol>
          </details>
        </article>
        <template v-if="preview.draft.uncertainties.length">
          <b>待人工核对</b>
          <ul><li v-for="(item,i) in preview.draft.uncertainties" :key="i">{{ item }}</li></ul>
        </template>
      </section>
      <p class="meta">导入后打开编辑器，核对步骤与断言。草稿须人工审核，不会自动执行。</p>
    </div>
    <template #footer>
      <div class="actions">
        <el-button :disabled="saving" @click="close">取消</el-button>
        <el-button :type="preview ? 'default' : 'primary'" :loading="loading" :disabled="saving || !project || !requirement"
          @click="generate">{{ preview ? "重新生成" : chain ? "生成业务链" : "生成框架" }}</el-button>
        <el-button v-if="preview" type="primary" :loading="saving" @click="save">{{ chain ? "导入为链草稿" : "导入为草稿" }}</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { ElMessage } from "element-plus";
import type { Project } from "@/api/projects";
import { generateE2eChainDraft, generateE2eDraft, importE2eDraft, type E2EDraftSaved } from "@/api/e2e";
import { e2eActionLabel } from "@/utils/labels";
import WebAssetSelect from "./WebAssetSelect.vue";

const props = defineProps<{ chain?: boolean; projects: Project[]; projectId: number | null }>();
const emit = defineEmits<{ close: []; saved: [result: E2EDraftSaved, environment: number | null] }>();
type Preview = Parameters<typeof importE2eDraft>[0];
const visible = ref(true);
const project = ref(props.projectId && props.projectId > 0 ? props.projectId : null);
const requirement = ref<number | null>(null);
const environment = ref<number | null>(null);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const notice = ref("");
const preview = shallowRef<Preview>();
const parts = computed(() => {
  const draft = preview.value?.draft;
  if (!draft) return [];
  if (!("main" in draft)) return [{ title: "场景", part: draft }];
  return [
    ...(draft.setup ? [{ title: "前置", part: draft.setup }] : []),
    { title: "主体", part: draft.main },
    ...(draft.teardown ? [{ title: "清理", part: draft.teardown }] : []),
  ];
});

let turn = 0;
let request: AbortController | undefined;
function invalidate() {
  ++turn;
  request?.abort();
  if (loading.value || preview.value) notice.value = "已更换选择，请重新生成草稿。";
  loading.value = false;
  preview.value = undefined;
  error.value = "";
}
watch(project, () => { requirement.value = null; environment.value = null; }, { flush: "sync" });
watch([project, requirement, environment], invalidate, { flush: "sync" });
onBeforeUnmount(invalidate);

function close() {
  if (saving.value) return;
  invalidate();
  emit("close");
}

function current(input: Pick<Preview, "project_id" | "requirement_id" | "environment_id">) {
  return visible.value && input.project_id === project.value && input.requirement_id === requirement.value
    && input.environment_id === environment.value;
}
function problem(cause: unknown, fallback: string) {
  const response = (cause as { response?: { data?: { detail?: unknown } } })?.response;
  const detail = response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
}
async function generate() {
  if (loading.value || saving.value || !project.value || !requirement.value) return;
  invalidate();
  notice.value = "";
  const mine = turn;
  const source = { project_id: project.value, requirement_id: requirement.value, environment_id: environment.value };
  loading.value = true;
  request = new AbortController();
  const config = { silent: true, signal: request.signal };
  try {
    const draft = props.chain
      ? await generateE2eChainDraft(source.requirement_id, source.environment_id ?? undefined, config)
      : await generateE2eDraft(source.requirement_id, config);
    if (turn !== mine || !current(source)) return;
    if (!draft.preview_key || draft.project_id !== source.project_id || draft.requirement_id !== source.requirement_id
      || Boolean(props.chain) !== ("main" in draft) || ("main" in draft && draft.environment_id !== source.environment_id)) {
      error.value = "草稿来源不一致，请核对项目和需求后重新生成。";
      return;
    }
    preview.value = { ...source, kind: props.chain ? "chain" : "scenario", draft };
  } catch (cause) {
    if (turn === mine) error.value = problem(cause, "生成失败，请重试。");
  } finally {
    if (turn === mine) loading.value = false;
  }
}
async function save() {
  const input = preview.value;
  if (!input || saving.value || loading.value) return;
  if (!current(input)) return invalidate();
  const mine = turn;
  saving.value = true;
  try {
    const result = await importE2eDraft(input, { silent: true });
    if (turn !== mine) return;
    ElMessage.success("已导入 " + result.scenario_ids.length + " 个草稿场景，请核对后审核");
    emit("saved", result, input.environment_id);
  } catch (cause) {
    if (turn !== mine) return;
    const status = (cause as { response?: { status?: number } })?.response?.status;
    if (status === 409 || status === 422) preview.value = undefined;
    error.value = problem(cause, status ? "请核对生成内容后重新生成。" : "未能确认导入结果，请先查看项目中是否有同名草稿。");
  } finally {
    if (turn === mine) saving.value = false;
  }
}
</script>

<style scoped>
.draft-body { max-height: 64dvh; overflow-y: auto; padding: 0 4px; overflow-wrap: anywhere; line-height: 1.6; }
.draft-body :deep(.el-form-item) { margin: 0 0 14px; }
.draft-body :deep(.el-form-item__label) { height: auto; line-height: 1.5; margin-bottom: 5px; }
.preview { background: var(--el-fill-color-lighter); padding: 12px; border-radius: 8px; }
article { border-top: 1px solid var(--el-border-color-lighter); padding: 10px 0; margin-top: 6px; }
.heading, .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.heading span, summary { color: var(--el-color-primary); }
summary { cursor: pointer; }
ol, ul { margin: 4px 0; padding-left: 20px; }
p { margin: 8px 0; }
.meta { color: var(--app-text-secondary); font-size: 13px; }
.warning { color: var(--app-warning-text); }
.problem { color: var(--el-color-danger); }
.actions { justify-content: flex-end; }
.actions :deep(.el-button+.el-button) { margin: 0; }
</style>
