<template>
  <el-dialog :model-value="true" :title="approve ? '批量通过审核 · 确认范围' : '批量驳回 · 确认范围'"
    width="min(640px, calc(100vw - 24px))" top="5vh" :close-on-click-modal="false"
    :show-close="!busy" :close-on-press-escape="!busy" @close="emit('close')">
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="!preview" class="muted" role="status">正在检查审核条件，尚未保存…</p>
    <template v-else>
      <div class="summary">
        <span>已选 {{ preview.total }} 个场景</span>
        <strong>将{{ verb }} {{ preview.affected.length }} 个</strong>
        <span v-if="preview.skipped.length">跳过 {{ preview.skipped.length }} 个</span>
      </div>
      <ul aria-label="核对所选场景" tabindex="0">
        <li v-for="row in selection" :key="row.id">
          <div>
            <b>{{ row.name }}</b>
            <div class="muted">#{{ row.id }} · v{{ row.current_version }} · {{ projectNameOf(row.project_id, projects) }}</div>
            <div v-if="skipped.has(row.id)" class="warning">{{ skipped.get(row.id) }}</div>
          </div>
          <el-tag size="small" :type="skipped.has(row.id) ? 'info' : approve ? 'success' : 'warning'">
            {{ skipped.has(row.id) ? "跳过" : verb }}
          </el-tag>
        </li>
      </ul>
      <el-input v-if="!approve && preview.affected.length" v-model="reason" type="textarea" :rows="2" maxlength="500"
        :disabled="busy" aria-label="驳回理由" placeholder="填写驳回理由，提交后回到草稿状态" />
      <p v-if="!preview.affected.length">所有场景均已跳过，请核对筛选和审核条件。</p>
    </template>
    <template #footer>
      <div class="buttons">
        <el-button :disabled="busy" @click="emit('close')">取消</el-button>
        <el-button v-if="error" type="primary" @click="emit('reload')">刷新并重新选择</el-button>
        <el-button v-else-if="preview?.affected.length" :type="approve ? 'primary' : 'danger'"
          :loading="busy" :disabled="!approve && !reason.trim()" @click="submit">
          确认{{ verb }}（{{ preview.affected.length }} 条）
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { bulkReviewE2eScenarios, type E2EBulkReview, type E2EScenarioRow } from "@/api/e2e";
import type { Project } from "@/api/projects";
import { projectNameOf } from "@/utils/projectScope";

const props = defineProps<{ rows: E2EScenarioRow[]; action: "approve" | "reject"; projects: Project[] }>();
const emit = defineEmits<{ close: []; reload: [] }>();
const approve = props.action === "approve";
const verb = approve ? "通过" : "驳回";
// 入窗即固定所选记录，预演和提交都不再读取列表当前勾选状态。
const selection = props.rows.map(({ id, name, project_id, current_version, updated_at }) =>
  ({ id, name, project_id, current_version, updated_at }));
const scope = {
  ids: selection.map(row => row.id), action: props.action,
  expected_revisions: selection.map(r => ({ id:r.id, version:r.current_version, updated_at:r.updated_at })),
};
const preview = ref<E2EBulkReview>();
const skipped = computed(() => new Map(preview.value?.skipped.map(item => [item.id, item.reason])));
const reason = ref("");
const busy = ref(false);
const error = ref("");
const ticket = new AbortController();
onBeforeUnmount(() => ticket.abort());
function fail(cause: unknown, message: string) {
  if (ticket.signal.aborted) return;
  preview.value = undefined;
  const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  error.value = typeof detail === "string" ? detail : message;
}
onMounted(async () => {
  try {
    const result = await bulkReviewE2eScenarios({ ...scope, dry_run:true }, { silent:true, signal:ticket.signal });
    if (ticket.signal.aborted) return;
    const ids = new Set([...result.affected, ...result.skipped.map(r => r.id)]);
    if (!result.preview_key || !result.dry_run || result.total !== selection.length
      || ids.size !== selection.length || scope.ids.some(id => !ids.has(id))) throw new Error();
    preview.value = result;
  } catch (cause) {
    fail(cause, "无法核对审核范围，请刷新列表后重试。");
  }
});
async function submit() {
  const key = preview.value?.preview_key;
  if (busy.value || !key || !preview.value?.affected.length || (!approve && !reason.value.trim())) return;
  busy.value = true;
  try {
    const result = await bulkReviewE2eScenarios({ ...scope, reason:reason.value.trim(), preview_key:key }, { silent:true });
    if (ticket.signal.aborted) return;
    ElMessage.success("已" + verb + " " + result.affected.length + " 个场景，跳过 " + result.skipped.length + " 个");
    emit("reload");
  } catch (cause) {
    fail(cause, "暂时无法确认审核结果，请刷新列表核对后再操作。");
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
.summary, .buttons, li { display: flex; align-items: center; gap: 8px 14px; line-height: 1.6; }
.summary, .buttons { flex-wrap: wrap; }
.buttons { justify-content: flex-end; }
.buttons :deep(.el-button+.el-button) { margin: 0; }
ul { max-height: 46dvh; overflow-y: auto; padding: 0; list-style: none; }
li { justify-content: space-between; padding: 7px 4px; border-top: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
li > div { min-width: 0; }
li :deep(.el-tag) { flex: none; }
.error { color: var(--el-color-danger); }
.warning { color: var(--app-warning-text); }
</style>
