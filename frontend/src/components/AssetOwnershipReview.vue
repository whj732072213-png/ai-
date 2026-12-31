<template>
  <div class="ownership">
    <div class="scope">
      <strong>未归属{{ label }}</strong>
      <span>按全部未归属{{ label }}处理，不受搜索和分页影响。提交前可核对范围。</span>
    </div>
    <el-select v-model="target" placeholder="选择目标项目" aria-label="归属目标项目" :disabled="visible">
      <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id">
        {{ item.name }} <el-tag v-if="item.is_builtin" size="small" effect="plain" type="info">内置</el-tag>
      </el-option>
    </el-select>
    <el-button type="warning" :disabled="!target || visible" @click="preview()">
      {{ api ? "核对批量归属" : "批量归属到该项目" }}
    </el-button>
  </div>
  <el-dialog v-model="visible" title="核对批量归属" width="min(580px, calc(100vw - 24px))" top="6vh"
    :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving" @close="clear">
    <div class="review" :aria-busy="paging">
      <div v-if="error" role="alert" class="error">{{ error }}</div>
      <div v-else-if="!plan" role="status">正在核对全部未归属{{ label }}…</div>
      <template v-else-if="plan.total">
        <strong>全部 {{ plan.total }} 个未归属{{ label }} → {{ plan.project_name }}（#{{ plan.project_id }}）</strong>
        <div class="muted">包含其他分页和筛选条件之外的{{ label }}。历史执行记录保持不变。</div>
        <p v-if="plan.blocked" class="error" role="alert">{{ plan.blocked }} 个{{ label }}存在冲突，整批未修改。请处理后重新核对。</p>
        <p v-else-if="plan.protected_environments" class="warning">
          <template v-if="api">将关闭 {{ plan.writable_count }} 个环境的写权限，清除 {{ plan.token_count }} 个原令牌。</template>
          <template v-else>将清除下列 {{ plan.protected_environments }} 个环境的原目标设置。</template>
          清除后无法恢复，请在新项目中重新设置。
        </p>
        <ul v-if="plan.blocked || plan.protected_environments" :key="plan.page"
          :aria-label="plan.blocked ? '归属冲突' : '将清除的设置'" tabindex="0">
          <li v-for="issue in plan.blocked ? plan.issues : plan.resets" :key="issue.id">
            <router-link :to="{query:{project_id:'-1', [linkKey]:String(issue.id)}}" @click="visible = false">
              查看 #{{ issue.id }}
            </router-link>
            <b>{{ issue.name }}</b>
            <div>{{ issue.reason }}</div>
          </li>
        </ul>
        <div v-if="pages > 1" class="pages">
          <el-button :disabled="paging || saving || plan.page===1" @click="preview(plan.page-1)">上一页</el-button>
          <span role="status">{{ paging ? "核对中…" : plan.page + " / " + pages }}</span>
          <el-button :disabled="paging || saving || plan.page>=pages" @click="preview(plan.page+1)">下一页</el-button>
        </div>
        <el-checkbox v-if="!plan.blocked && plan.protected_environments" v-model="agreed" :disabled="saving || paging">
          确认清除原目标设置
        </el-checkbox>
      </template>
      <div v-else>当前没有未归属{{ label }}，无需提交。</div>
    </div>
    <template #footer>
      <div class="buttons">
        <el-button :disabled="saving" @click="visible=false">取消</el-button>
        <el-button v-if="error || plan?.blocked" type="primary" @click="preview()">重新核对</el-button>
        <el-button :disabled="!canSubmit" :loading="saving" :type="canSubmit ? plan?.protected_environments ? 'danger' : 'primary' : 'default'"
          @click="submit">确认归属</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";
import { previewE2eOwnership, assignE2eOwnership, type WebOwnershipKind, type E2EOwnershipPreview } from "@/api/e2e";
import { previewEnvironmentOwnership, assignEnvironmentOwnership } from "@/api/environments";
import type { Project } from "@/api/projects";

type Kind = WebOwnershipKind | "api";
type Plan = Omit<E2EOwnershipPreview, "asset_type"> & {
  asset_type: Kind; writable_count?: number; token_count?: number;
};
const props = defineProps<{ kind: Kind; projects: Project[] }>();
const api = props.kind === "api";
const emit = defineEmits<{ assigned: [] }>();
const label = { api:"环境", environments:"环境", scenarios:"场景", suites:"套件" }[props.kind];
const linkKey = { api:"environment_id", environments:"environment_id", scenarios:"scenario_id", suites:"suite_id" }[props.kind];
const target = ref<number>();
const visible = ref(false);
const saving = ref(false);
const agreed = ref(false);
const error = ref("");
const plan = ref<Plan>();
const paging = ref(false);
const pages = computed(() => plan.value ? Math.ceil((plan.value.blocked || plan.value.protected_environments) / plan.value.size) : 0);
const canSubmit = computed(() => !!(visible.value && !saving.value && !paging.value && plan.value?.total && !plan.value.blocked
  && plan.value.project_id === target.value && (!plan.value.protected_environments || agreed.value)));
let task: AbortController | undefined;
function clear() {
  task?.abort();
  paging.value = false;
  plan.value = undefined;
  agreed.value = false;
  error.value = "";
}
onBeforeUnmount(clear);

function fail(cause: unknown, fallback: string) {
  const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  plan.value = undefined;
  agreed.value = false;
  error.value = typeof detail === "string" ? detail : fallback;
}
async function readPlan(id:number, page:number, signal:AbortSignal): Promise<Plan> {
  const config = { signal, silent:true };
  if (props.kind !== "api") return previewE2eOwnership(id, props.kind, page, config);
  const result = await previewEnvironmentOwnership(id, page, config);
  return { ...result, asset_type:"api", blocked:0, issues:[], preview_key:result.revision };
}

async function preview(page = 1) {
  const id = target.value;
  if (!id || saving.value || paging.value) return;
  const previous = plan.value;
  if (previous && page !== previous.page) {
    task?.abort();
    paging.value = true;
  } else clear();
  const ticket = new AbortController();
  task = ticket;
  visible.value = true;
  try {
    const result = await readPlan(id, page, ticket.signal);
    if (ticket.signal.aborted) return;
    if (result.project_id !== id || result.asset_type !== props.kind || !result.preview_key
      || !Number.isSafeInteger(result.total) || result.total < 0 || result.page !== page || result.size < 1) throw new Error();
    if (paging.value && result.preview_key !== previous?.preview_key) {
      fail(null, "归属清单已变化，请重新核对全部范围。");
      return;
    }
    const count = result.blocked || result.protected_environments;
    const rows = result.blocked ? result.issues : result.resets;
    if (!Number.isSafeInteger(count) || count < 0 || count > result.total
      || rows.length !== Math.min(count - result.size * (page - 1), result.size)) throw new Error();
    plan.value = result;
  } catch (e) {
    if (!ticket.signal.aborted) fail(e, "无法核对归属范围，尚未提交。请重试。");
  } finally {
    if (task === ticket) paging.value = false;
  }
}
async function assign(scope:Plan) {
  if (scope.asset_type === "api") {
    const result = await assignEnvironmentOwnership(scope.project_id, scope.preview_key, { silent:true });
    return result.assigned;
  }
  const result = await assignE2eOwnership(scope.project_id, [scope.asset_type], scope.preview_key,
    !!scope.protected_environments, { silent:true });
  return result.assigned[scope.asset_type];
}

async function submit() {
  const scope = plan.value;
  const ticket = task;
  if (!scope || !ticket || !canSubmit.value) return;
  saving.value = true;
  try {
    const assigned = await assign(scope);
    if (ticket.signal.aborted) return;
    const reset = scope.protected_environments;
    ElMessage.success("已将 " + assigned + " 个" + label + "归属到「" + scope.project_name
      + "」" + (reset ? "，已清除 " + reset + " 个环境的原目标设置" : ""));
    visible.value = false;
    target.value = undefined;
    emit("assigned");
  } catch (e) {
    if (!ticket.signal.aborted) fail(e, "未能确认提交结果，请先核对最新范围。");
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.ownership, .buttons { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.ownership { padding: 14px; border-radius: 8px; background: var(--el-fill-color-light); }
.scope { flex: 1 1 300px; font-size: 14px; line-height: 1.65; }
.scope strong { display: block; }
.ownership .el-select { width: min(100%, 220px); }
.buttons { justify-content: flex-end; }
.buttons :deep(.el-button+.el-button) { margin-left: 0; }
.review { line-height: 1.7; overflow-wrap: anywhere; }
.review strong { line-height: 2; color: var(--el-text-color-primary); font-size: 16px; }
.review ul { max-height: min(28dvh, 280px); overflow: auto; margin: 8px 0; padding: 0; list-style: none; }
.review li { padding: 8px 0; border-top: 1px solid var(--el-border-color-lighter); }
.pages { display:flex; flex-wrap:wrap; align-items:center; gap:6px; justify-content:center; }
.pages .el-button { padding:8px; }
.review a { margin-right: 10px; color: var(--el-color-primary); }
.error { color: var(--el-color-danger); }
.warning { color: var(--app-warning-text); margin-bottom: 2px; }
@media (max-width: 540px) {
  .ownership .el-select, .ownership .el-button { width: 100%; }
  .buttons .el-button { padding: 8px 10px; }
}
</style>
