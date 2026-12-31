<template>
  <div class="page api-environments">
    <div class="toolbar">
      <el-button :disabled="projectId === null" :icon="ArrowLeft" @click="returnToRun">返回接口回归</el-button>
      <ProjectFilter v-model="projectId" :default-scope="route.query.environment_id ? 'all' : 'first'"
        @ready="(list) => projects = list" />
      <el-input v-model="keyword" class="env-search" clearable aria-label="查找接口环境"
        placeholder="名称、地址或 #编号" :disabled="projectId === null" maxlength="255"
        @keyup.enter="search" @clear="search">
        <template #append><el-button aria-label="搜索" :icon="Search" :disabled="projectId === null" @click="search" /></template>
      </el-input>
      <el-button type="primary" :disabled="projectId === null || locating" @click="openCreate">新建环境</el-button>
      <el-button :loading="loading" :disabled="projectId === null" @click="load">刷新</el-button>
    </div>

    <AssetOwnershipReview v-if="projectId === -1" :projects="projects" kind="api" @assigned="recent=undefined; load()" />

    <div v-if="recent" class="next-action" role="status">
      <span>已保存「{{ recent.name }}」 · {{ access(recent) }}</span>
      <el-button v-if="canChoose(recent)" link type="primary" @click="useTarget(recent)">使用此环境回归</el-button>
      <el-button link @click="recent = undefined">收起提示</el-button>
    </div>
    <div v-if="notice" class="notice" role="alert">
      <span>{{ notice }}</span>
      <el-button v-if="route.query.environment_id" link type="primary" @click="locate">重新查找</el-button>
    </div>
    <el-alert v-if="listError" type="error" :closable="false" title="接口环境加载失败，搜索条件已保留。">
      <el-button link type="primary" @click="load">重试加载接口环境</el-button>
    </el-alert>
    <section v-else-if="projectId !== null" aria-label="接口环境列表">
      <div class="list-info muted">
        <span>{{ applied ? "查到" : "共" }} {{ total }} 个环境</span>
        <el-button v-if="applied" link type="primary" @click="clearSearch">清除搜索</el-button>
        <span v-if="lockedReturn">原任务的执行环境已指定，请返回接口回归核对。</span>
      </div>
      <el-table v-loading="loading" :data="items" row-key="id" size="small" :show-header="!narrow">
        <el-table-column label="接口环境" min-width="184">
          <template #default="{row}">
            <strong>{{ row.name }}</strong>
            <div class="muted">#{{ row.id }} · {{ row.project_name || "未归属" }}{{ row.project_status === "archived" ? "（已归档）" : "" }}</div>
            <template v-if="narrow">
              <div class="address">{{ row.base_url || "未设置地址" }}</div>
              <details class="muted">
                <summary>{{ access(row) }} · {{ row.timeout }} 秒 · {{ formatBytes(row.max_response_bytes) }}</summary>
                额外允许的主机 {{ hosts(row) }}
              </details>
              <div class="row-actions">
                <el-button v-if="canChoose(row)" link type="primary" @click="useTarget(row)">用于回归</el-button>
                <el-button link type="primary" :disabled="locating" @click="openEdit(row)">编辑</el-button>
                <el-button link type="danger" @click="remove(row)">删除</el-button>
              </div>
            </template>
          </template>
        </el-table-column>
        <template v-if="!narrow">
          <el-table-column label="基础地址与额外允许的主机" min-width="215">
            <template #default="{row}">
              <div class="address">{{ row.base_url || "未设置地址" }}</div>
              <div class="muted">额外允许 {{ hosts(row) }}</div>
            </template>
          </el-table-column>
          <el-table-column label="请求权限与限制" width="176">
            <template #default="{row}">
              <el-tag size="small" :type="row.allow_writes ? 'warning' : 'info'">{{ access(row) }}</el-tag>
              <div class="muted">{{ row.timeout }} 秒 · {{ formatBytes(row.max_response_bytes) }}</div>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="196">
            <template #default="{row}">
              <div class="row-actions">
                <el-button v-if="canChoose(row)" link type="primary" @click="useTarget(row)">用于回归</el-button>
                <el-button link type="primary" :disabled="locating" @click="openEdit(row)">编辑</el-button>
                <el-button link type="danger" @click="remove(row)">删除</el-button>
              </div>
            </template>
          </el-table-column>
        </template>
        <template #empty>
          <el-empty v-if="!loading" :image-size="68" :description="applied ? '没有匹配的接口环境' :
            projectId === -1 ? '没有未归属环境' : '先新建接口环境，填写测试服务的基础地址。'" />
        </template>
      </el-table>
      <el-pagination v-if="total > size" :current-page="page" :page-size="size" :total="total" :small="narrow"
        :pager-count="narrow ? 5 : 7" layout="prev,pager,next" @current-change="changePage" />
    </section>

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑环境' : '新建环境'" width="min(630px, calc(100vw - 24px))"
      top="4vh" class="api-config-editor" :close-on-click-modal="false" destroy-on-close
      :close-on-press-escape="!saving" :show-close="!saving" @close="closeForm">
      <el-form :model="form" label-position="top" :disabled="saving" @submit.prevent>
        <div class="pair">
          <el-form-item label="所属项目">
            <el-select v-model="form.project_id" :value-on-clear="null" placeholder="未归属" @change="onProjectChange">
              <el-option label="未归属" :value="null" />
              <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="环境名" required>
            <el-input v-model="form.name" aria-label="环境名" maxlength="128" placeholder="例如 订单回归沙箱" />
          </el-form-item>
        </div>
        <el-form-item label="基础地址（Base URL）" required>
          <el-input v-model="form.base_url" aria-label="基础地址" placeholder="https://api.example.com" maxlength="512" />
        </el-form-item>
        <el-form-item label="允许写请求">
          <el-checkbox v-model="form.allow_writes" :disabled="targetChanged">确认是可写的隔离测试环境</el-checkbox>
          <div class="hint" :class="{ caution:targetChanged }">
            {{ targetChanged ? "地址或项目已变化。保存后会清除旧令牌并关闭写权限，请重新编辑授权。" :
              "默认仅允许 GET、HEAD 和 OPTIONS。请核实目标接口没有副作用。" }}
          </div>
        </el-form-item>
        <el-form-item label="访问令牌（Token，可选）">
          <el-input v-model="form.token" aria-label="访问令牌" type="password" autocomplete="new-password" show-password maxlength="1024"
            :disabled="targetChanged" :placeholder="targetChanged ? '更换目标后请重新编辑' : form.id ? '留空保留原令牌' : '按需填写 Bearer Token'" />
          <div class="hint">明文存于本机数据库，接口请求时自动添加。已保存的令牌不会回显。</div>
        </el-form-item>
        <details class="advanced" :open="form.showAdvanced">
          <summary>额外主机、超时与响应上限 · {{ form.timeout }} 秒 · {{ formatBytes(form.max_response_bytes) }}</summary>
          <el-form-item label="额外允许的主机">
            <el-input v-model="form.allowHostsText" placeholder="例如 api.example.com,127.0.0.1" />
            <div class="hint">留空仅允许基础地址的主机。多个域名或 IP 用逗号分隔，请核实授权范围。</div>
          </el-form-item>
          <div class="pair">
            <el-form-item label="单次请求超时（秒）"><el-input-number v-model="form.timeout" :min="1" :max="600" /></el-form-item>
            <el-form-item label="响应上限（字节）">
              <el-input-number v-model="form.max_response_bytes" :min="1024" :max="100000000" :step="100000" :precision="0" />
            </el-form-item>
          </div>
        </details>
      </el-form>
      <template #footer>
        <div v-if="formError" class="notice" role="alert">
          <span>{{ formError }}</span>
          <el-button v-if="stale" link type="primary" :loading="saving" @click="reloadLatest">载入最新配置</el-button>
        </div>
        <el-button :disabled="saving" @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="stale" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Search } from "lucide-vue-next";
import { ElMessage, ElMessageBox } from "element-plus";
import { apiExecutionReturnTarget } from "@/utils/apiSelection";
import { useAssetList } from "@/composables/useAssetList";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { deleteEnvironment, environmentById, pageEnvironments,
  saveEnvironment, type Environment, type EnvironmentRow } from "@/api/environments";
import type { Project } from "@/api/projects";
import AssetOwnershipReview from "@/components/AssetOwnershipReview.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";

const route = useRoute(), router = useRouter();
const narrow = useNarrowLayout(1010);
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const { keyword, applied, page, size, total, loading, listError, items, load, search,
  clearSearch, changePage, changeScope } = useAssetList(projectId, pageEnvironments);
const recent = ref<Environment>();
const notice = ref("");
const locating = ref(false), saving = ref(false);
const dialogVisible = ref(false), stale = ref(false), formError = ref("");
const form = ref(makeForm());
let lookup = 0, edit = 0, scope = 0;
const access = (row: Environment) => row.allow_writes ? "隔离可写" : "仅只读方法";
const hosts = (row: Environment) => row.allow_hosts?.join("、") || "无";
const returnPath = computed(() => apiExecutionReturnTarget(route.query.return_to, projectId.value));
const lockedReturn = computed(() => {
  const params = new URLSearchParams(returnPath.value?.split("?")[1]);
  return ["candidate", "retry_of", "id", "delivery"].some(key => params.has(key));
});

function formatBytes(n: number) {
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(1) + " KB";
  return (n || 0) + " B";
}
function returnToRun() {
  void router.push(returnPath.value || {path:"/executions", query:{project_id:String(projectId.value ?? 0)}});
}
function canChoose(row: Environment) {
  return !lockedReturn.value && !!row.base_url && row.project_status !== "archived" &&
    (projectId.value === 0 || (row.project_id ?? -1) === projectId.value);
}
function useTarget(row: Environment) {
  if (!canChoose(row)) return;
  const query = returnPath.value ? router.resolve(returnPath.value).query : {project_id:String(row.project_id ?? -1)};
  void router.push({path:"/executions", query:{...query, environment_id:String(row.id)}});
}
function makeForm(row?: EnvironmentRow) {
  const project = row ? row.project_id : projectId.value && projectId.value > 0 ? projectId.value : null;
  const defaults = projects.value.find(p => p.id === project);
  return {
    id:row?.id || 0, project_id:project, name:row?.name || "", base_url:row?.base_url ?? defaults?.system_url ?? "",
    allow_writes:!!row?.allow_writes, token:"", allowHostsText:(row?.allow_hosts || []).join(", "),
    showAdvanced:!!row?.allow_hosts.length,
    timeout:row?.timeout ?? 30, max_response_bytes:row?.max_response_bytes ?? 2000000,
    originalUrl:row?.base_url || "", originalProject:project, revision:row?.revision,
  };
}
const targetChanged = computed(() => Boolean(form.value.id) && (
  form.value.project_id !== form.value.originalProject || form.value.base_url.trim() !== form.value.originalUrl
));
watch(() => form.value.base_url, (next, previous) => {
  if (!form.value.id && previous && next.trim() !== previous.trim()) {
    form.value.allow_writes = false;
    form.value.token = "";
  }
});
watch(targetChanged, changed => {
  if (!changed) return;
  form.value.allow_writes = false;
  form.value.token = "";
});
function onProjectChange(value: number | null) {
  const current = form.value;
  if (!current.id) {
    const previous = projects.value.find(item => item.id === current.originalProject);
    if (current.base_url === previous?.system_url) current.base_url = "";
    current.originalProject = value;
    current.allow_writes = false;
    current.token = "";
  }
  if (value === null || current.base_url) return;
  current.base_url = projects.value.find(item => item.id === value)?.system_url || "";
}
function begin(row?: EnvironmentRow) {
  ++edit;
  ++lookup;
  locating.value = false;
  notice.value = "";
  recent.value = undefined;
  stale.value = false;
  saving.value = false;
  formError.value = "";
  form.value = makeForm(row);
  dialogVisible.value = true;
}
function openCreate() {
  if (projectId.value !== null && !locating.value) begin();
}
function openEdit(row: EnvironmentRow) {
  if (!locating.value) begin(row);
}
function stripId() {
  if (route.name === "environments" && route.query.environment_id !== undefined)
    void router.replace({query:{...route.query, environment_id:undefined}});
}
function closeForm() {
  ++edit;
  form.value.token = "";
  saving.value = false;
  if (route.query.environment_id === String(form.value.id)) stripId();
}
async function locate() {
  const seq = ++lookup;
  locating.value = false;
  notice.value = "";
  const raw = route.query.environment_id;
  const pid = projectId.value;
  if (pid === null || raw === undefined) return;
  if (typeof raw !== "string" || !/^[1-9]\d*$/.test(raw) || !Number.isSafeInteger(Number(raw)) ||
      (route.query.project_id !== undefined && route.query.project_id !== String(pid))) {
    notice.value = "无法确认环境编号或项目，请在当前范围重新查找。";
    stripId();
    return;
  }
  locating.value = true;
  try {
    const found = await environmentById(pid, Number(raw));
    if (seq !== lookup) return;
    if (found) begin(found);
    else {
      notice.value = "当前范围找不到指定的接口环境，请检查项目、编号或删除状态。";
      stripId();
    }
  } catch {
    if (seq === lookup) notice.value = "接口环境详情加载失败，请重新查找。";
  } finally {
    if (seq === lookup) locating.value = false;
  }
}
watch(projectId, () => {
  ++scope;
  ++edit;
  dialogVisible.value = false;
  recent.value = undefined;
  void changeScope();
});
watch([projectId, () => route.query.environment_id], ([,id], [,previous]) => {
  if (id !== undefined || previous === undefined) void locate();
  else {
    ++lookup;
    locating.value = false;
    if (dialogVisible.value && previous === String(form.value.id)) dialogVisible.value = false;
  }
});
onBeforeUnmount(() => { ++lookup; ++edit; ++scope; });

async function reloadLatest() {
  if (saving.value || projectId.value === null || !form.value.id) return;
  const seq = ++edit;
  saving.value = true;
  try {
    const target = await environmentById(projectId.value, form.value.id);
    if (seq !== edit) return;
    if (!target) {
      formError.value = "该接口环境已移出当前范围或已删除，请关闭后重新查找。";
      return;
    }
    begin(target);
    void load();
  } catch {
    if (seq === edit) formError.value = "最新配置加载失败，原表单已保留，请重试。";
  } finally {
    if (seq === edit) saving.value = false;
  }
}

function validBase(value: string) {
  if (!/^https?:\/\/[^/\s]/i.test(value) || /[\s\\?#]/.test(value)) return false;
  try {
    const url = new URL(value);
    return !!url.hostname && !url.username && !url.password;
  } catch { return false; }
}
async function save() {
  if (saving.value || stale.value || !dialogVisible.value) return;
  const current = form.value;
  const name = current.name.trim(), base = current.base_url.trim();
  if (!name) { formError.value = "请填写环境名。"; return; }
  if (!validBase(base)) {
    formError.value = "请填写有效的 HTTP 或 HTTPS 基础地址，去掉凭据、查询参数和片段。";
    return;
  }
  if (!Number.isFinite(current.timeout) || !Number.isInteger(current.max_response_bytes)) {
    formError.value = "请展开额外设置，核对请求超时和响应上限。";
    return;
  }
  if (current.id && !current.revision) {
    formError.value = "缺少当前配置的版本，请载入最新配置。";
    stale.value = true;
    return;
  }
  const payload = {
    ...(current.id ? { id:current.id, expected_revision:current.revision } : {create_only:true}),
    name, project_id:current.project_id, base_url:base, allow_writes:!targetChanged.value && current.allow_writes,
    allow_hosts:[...new Set(current.allowHostsText.split(/[,，\s]+/).filter(Boolean))],
    timeout:current.timeout, max_response_bytes:current.max_response_bytes,
    ...(current.token && !targetChanged.value ? {token:current.token} : {}),
  };
  const seq = ++edit;
  saving.value = true;
  formError.value = "";
  try {
    const result = await saveEnvironment(payload);
    if (seq !== edit) return;
    recent.value = result;
    dialogVisible.value = false;
    if (current.id) void load();
    else void clearSearch();
  } catch (error) {
    if (seq !== edit) return;
    const response = (error as {response?: { status:number; data?:{detail?:unknown} }})?.response;
    stale.value = !!current.id && (response?.status === 409 || response?.status === 404);
    const detail = response?.data?.detail;
    formError.value = response?.status === 404 ? "该接口环境已删除，请关闭后重新查找。" :
      typeof detail === "string" ? detail : "接口环境保存失败，输入已保留。请核对配置后重试。";
  } finally {
    if (seq === edit) saving.value = false;
  }
}
async function remove(row: EnvironmentRow) {
  const seq = scope;
  if (!row.revision) { ElMessage.warning("请刷新后重新核对配置。"); return; }
  try {
    await ElMessageBox.confirm("删除环境 #" + row.id + "「" + row.name + "」？执行历史会保留，可同名重建。",
      "删除环境", { type:"warning", confirmButtonText:"删除环境", cancelButtonText:"取消" });
  } catch { return; }
  if (seq !== scope) return;
  try {
    await deleteEnvironment(row.id, row.revision);
    if (seq !== scope) return;
    if (recent.value?.id === row.id) recent.value = undefined;
    ElMessage.success("已删除环境，执行历史已保留。");
  } catch { /* 请求失败由全局拦截器显示，随后同步最新列表。 */ }
  if (seq === scope) await load();
}
</script>

<style scoped>
.api-environments { min-width: 0; }
.env-search { max-width: 100%; width: 255px; }
.api-environments .toolbar, .row-actions, .list-info, .notice, .next-action {
  display: flex; flex-wrap: wrap; gap: 10px; align-items: center; overflow-wrap: anywhere;
}
.api-environments :deep(.el-button + .el-button) { margin-left: 0; }
.api-environments :deep(.el-table .cell) { word-break: normal; overflow-wrap: anywhere; line-height: 1.6; }
.address, .row-actions { overflow-wrap: anywhere; }
.list-info { margin: 6px 0 10px; }
.api-environments :deep(.el-pagination) { margin-top: 12px; justify-content: flex-end; }
.notice, .next-action { padding: 10px 12px; margin: 0 0 10px; border-radius: 6px; text-align: left; line-height: 1.6; }
.notice { background: var(--el-color-warning-light-9); color: var(--app-warning-text); }
.next-action { background: var(--el-color-primary-light-9); }
.api-environments :deep(.api-config-editor) { display: flex; flex-direction: column; max-height: 92dvh; margin-bottom: 4vh; }
.api-environments :deep(.api-config-editor .el-dialog__body) { overflow-y: auto; overscroll-behavior: contain; padding-right: 3px; }
.api-environments :deep(.api-config-editor .el-dialog__footer) { flex-shrink: 0; }
.api-environments :deep(.api-config-editor .el-dialog__footer > .el-button + .el-button) { margin-left: 10px; }
.pair { display: grid; gap: 0 14px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.pair .el-input-number { width: 100%; }
.hint { font-size: 12px; line-height: 1.6; color: var(--app-text-secondary); width: 100%; margin-top: 3px; }
.caution { color: var(--app-warning-text); }
summary { cursor: pointer; overflow-wrap: anywhere; }
.advanced summary { line-height: 1.6; margin-bottom: 10px; color: var(--el-color-primary); }
@media (max-width: 1010px) {
  .api-environments :deep(.el-table .cell) { padding: 6px 12px; font-size: 14px; }
  .row-actions { margin: 6px 0 0; gap: 12px; }
  .row-actions :deep(.el-button) { min-height: 36px; min-width: 52px; font-size: 14px; }
  .row-actions :deep(.el-button:last-child) { margin-left: auto; }
  .api-environments :deep(.el-table summary) { min-height: 30px; line-height: 30px; }
  .address { margin: 3px 0; }
}
@media (max-width: 660px) {
  .pair { grid-template-columns: minmax(0, 1fr); }
  .api-environments .toolbar :deep(.el-select), .env-search { width: 100% !important; }
  .api-environments .toolbar .el-button { flex: 1; }
  .api-environments :deep(.el-pagination) { justify-content: center; }
}
</style>
