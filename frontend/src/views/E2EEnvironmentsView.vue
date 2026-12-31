<template>
  <div class="page">
    <E2EGuide :step="1" :project="projects.find(item => item.id === projectId)" />
    <el-alert v-if="linkError" :title="linkError" type="warning" :closable="false">
      <template v-if="canRetryLink">
        <el-button type="primary" link @click="openLink">重试加载详情</el-button>
        <el-button link @click="clearLink(); linkError = ''">返回列表</el-button>
      </template>
    </el-alert>
    <div v-if="linkLoading" role="status" class="muted">正在核对链接中的项目和编号…</div>
    <div class="toolbar">
      <ProjectFilter v-model="projectId" :default-scope="route.query.environment_id ? 'all' : 'first'" @ready="(list) => (projects = list)" />
      <el-input v-model="keyword" :disabled="projectId === null" clearable aria-label="搜索环境"
        placeholder="名称、标识、地址或 #编号" style="width: min(100%, 284px)" maxlength="255"
        @keyup.enter="search" @clear="search">
        <template #append><el-button aria-label="搜索" :disabled="projectId === null" :icon="Search" @click="search" /></template>
      </el-input>
      <el-button type="primary" :disabled="projectId === null" @click="openCreate">新建测试环境</el-button>
      <el-button :disabled="projectId === null" :loading="loading" @click="load">刷新</el-button>
      <span class="muted">点击、输入等主动操作需使用已隔离的测试环境。</span>
    </div>

    <AssetOwnershipReview v-if="projectId === -1" :projects="projects" kind="environments" @assigned="load" />

    <div v-if="recent" class="next-action" role="status">
      <span>已保存「{{ recent.name }}」{{ recent.enabled ? "，可先测试连接。" : "，当前已停用。" }}</span>
      <span v-if="targetReset">已清除原登录配置和额外来源，沙箱模式已关闭。</span>
      <el-button v-if="targetReset" link type="primary" @click="openEdit(recent)">配置新目标</el-button>
      <el-button v-if="recent.enabled" link type="primary" @click="createScene(recent)">去创建场景</el-button>
      <el-button link @click="recent = undefined">收起提示</el-button>
    </div>
    <el-alert v-if="listError" type="error" :closable="false" title="环境加载失败，请重试后核对地址。">
      <el-button link type="primary" @click="load">重新加载环境</el-button>
    </el-alert>
    <el-table v-else-if="projectId !== null" :data="items" v-loading="loading" size="small" row-key="id"
      :show-header="!narrow" :class="{ 'env-mobile': narrow }">
      <el-table-column label="环境" min-width="170">
        <template #default="{row}">
          <strong>{{ row.name }}</strong>
          <div class="muted">#{{ row.id }} · {{ row.code }}</div>
          <div v-if="narrow || projectId === 0" class="muted">{{ projectNameOf(row.project_id, projects) }}</div>
          <template v-if="narrow">
            <div>{{ row.base_url }}</div>
            <div class="muted">{{ authModeLabel(row.auth_config?.mode) }} · {{ row.isolated ? '隔离沙箱' : '非隔离环境' }} · {{ row.enabled ? '启用' : '停用' }}</div>
          </template>
          <div v-if="connections[row.id]?.version === row.updated_at && connections[row.id]"
            :class="connections[row.id].ok ? 'connected' : 'failed'" role="status">{{ connections[row.id].message }}</div>
          <div v-if="narrow" class="env-actions">
            <el-button link type="primary" :loading="testing.has(row.id)" @click="testConnection(row)">测试连接</el-button>
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" @click="remove(row)">删除</el-button>
          </div>
        </template>
      </el-table-column>
      <template v-if="!narrow">
        <el-table-column prop="base_url" label="被测网站地址" min-width="200" />
        <el-table-column label="访问方式" width="132">
          <template #default="{row}">
            <div>{{ authModeLabel(row.auth_config?.mode) }}</div>
            <el-tag v-if="row.isolated" size="small" type="warning">隔离沙箱</el-tag>
            <span v-else class="muted">非隔离环境</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="76">
          <template #default="{row}"><el-tag :type="row.enabled ? 'success' : 'info'" size="small">{{ row.enabled ? "启用" : "停用" }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="210">
          <template #default="{row}">
            <div class="env-actions">
              <el-button link type="primary" :loading="testing.has(row.id)" @click="testConnection(row)">测试连接</el-button>
              <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button link type="danger" @click="remove(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </template>
      <template #empty>
        <el-empty v-if="!loading && applied" description="没有找到匹配的环境" :image-size="68">
          <el-button @click="clearSearch">清除搜索</el-button>
        </el-empty>
        <el-empty v-else-if="!loading" description="先添加被测网站地址，再编写测试场景。" :image-size="68">
          <el-button type="primary" @click="openCreate">新建测试环境</el-button>
        </el-empty>
      </template>
    </el-table>

    <el-pagination v-if="total > size" :current-page="page" :page-size="size" :total="total" :small="narrow"
      :pager-count="narrow ? 5 : 7" :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'"
      style="margin-top: 12px; justify-content: flex-end" @current-change="changePage" />

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑测试环境' : '新建测试环境'"
      width="min(620px, calc(100vw - 24px))" top="4vh" :close-on-click-modal="false" destroy-on-close
      :close-on-press-escape="!saving" :show-close="!saving">
      <el-form class="env-fields" :model="form" label-width="120px" :label-position="narrow ? 'top' : 'right'"
        :disabled="saving" @submit.prevent>
        <el-form-item label="所属项目">
          <el-select v-model="form.project_id" aria-label="所属项目" placeholder="未归属" style="width: 100%" @change="onProjectChange">
            <el-option label="未归属" :value="null" />
            <el-option
              v-for="item in projects"
              :key="item.id"
              :label="item.name"
              :value="item.id"
              >
                <span style="display: inline-flex; align-items: center; gap: 6px">
                  {{ item.name }}
                  <el-tag v-if="item.is_builtin" size="small" effect="plain" type="info">内置</el-tag>
                </span>

              </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="环境名" required>
          <el-input v-model="form.name" aria-label="环境名" maxlength="200" placeholder="例如 订单预发布站" />
        </el-form-item>
        <el-form-item label="环境标识" required>
          <el-input v-model="form.code" aria-label="环境标识" maxlength="64" placeholder="唯一标识，如 hr-sandbox" />
        </el-form-item>
        <el-form-item label="被测网站地址" required>
          <el-input v-model="form.base_url" aria-label="被测网站地址" placeholder="http://127.0.0.1:8100" :aria-invalid="!!addressError" />
          <div v-if="addressError" class="failed" role="alert">{{ addressError }}</div>
          <div v-else-if="suggested && suggested === form.base_url" class="help">已带入项目地址，保存前请确认这是测试实例。</div>
        </el-form-item>
        <div v-if="targetChanged" class="target-warning" role="status">
          <strong>网站地址或所属项目已变化</strong>
          <template v-if="needsReset">
            <p>保存后将清除原登录配置、密码和额外允许的来源，关闭沙箱模式。旧密码无法恢复。取消后原设置不变。</p>
            <el-checkbox v-model="resetConfirmed">确认清除原目标设置</el-checkbox>
          </template>
          <p>新目标可在保存后重新配置登录和沙箱模式。</p>
        </div>
        <el-form-item v-else label="登录方式">
          <el-select v-model="form.auth_mode" aria-label="登录方式" style="width: 100%">
            <el-option label="无鉴权" value="none" />
            <el-option label="表单登录" value="form" />
            <el-option v-if="form.auth_mode === 'manual'" label="人工登录（未生效）" value="manual" disabled />
          </el-select>
        </el-form-item>
        <template v-if="!targetChanged && form.auth_mode === 'form'">
          <el-alert
            type="warning"
            :closable="false"
            show-icon
            title="在场景中配置登录步骤"
            description="登录场景里用 ${auth_username} / ${auth_password} 占位变量填入账号密码（密码不回显、加密保存）；配合业务链的会话复用，登录一次、后续场景不再重复登录。"
            style="margin-bottom: 12px"
          />
          <el-form-item label="用户名">
            <el-input v-model="form.auth_username" aria-label="登录用户名" autocomplete="off" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input
              v-model="form.auth_password"
              type="password" aria-label="登录密码" autocomplete="new-password" :disabled="clearPassword"
              show-password
              :placeholder="clearPassword ? '保存后清除旧密码' : loginChanged ? '请填写新密码' : form.has_password ? '已保存密码，留空保持不变' : '加密存于本机数据库'"
            />
          </el-form-item>
          <el-form-item label="登录页路径">
            <el-input v-model="form.login_url" placeholder="/login" />
          </el-form-item>
        </template>
        <el-form-item v-if="form.has_password && !targetChanged" label="已存密码">
          <el-checkbox v-model="clearPassword" @change="form.auth_password = ''">清除已保存的密码</el-checkbox>
          <div v-if="loginChanged && !clearPassword" class="help caution">
            {{ form.auth_mode === "form" ? "登录信息已变化，填写新密码或清除已保存的密码。" : "登录方式已变化，请确认清除已保存的密码。" }}
          </div>
        </el-form-item>
        <el-form-item label="沙箱模式">
          <el-switch v-model="isolated" aria-label="沙箱模式" :disabled="targetChanged" />
          <span class="help toggle-label">{{ isolated ? "允许主动交互和写操作" : "限制主动交互" }}</span>
          <div class="help" :class="{ caution: isolated }">
            开关只声明环境已隔离。请先确认网站使用独立测试数据，开启后操作会真实修改目标网站。
          </div>
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" aria-label="启用环境" />
          <span v-if="!form.enabled" class="help toggle-label">停用后无法选择此环境执行</span>
        </el-form-item>
        <details v-if="!targetChanged" :open="!!original?.allow_origins?.length">
          <summary>更多设置 · 额外允许的来源</summary>
          <el-form-item label="允许来源">
            <el-input v-model="form.allowOriginsText" aria-label="额外允许的来源" placeholder="例如 https://static.example.test" />
            <div class="help">被测网站的来源自动放行。仅在需要跳转或加载其他域名资源时填写，多个来源用逗号分隔。</div>
            <div v-if="originsError" class="failed" role="alert">{{ originsError }}</div>
          </el-form-item>
        </details>
        <p v-if="saveError" role="alert" class="failed">{{ saveError }}</p>
      </el-form>
      <template #footer>
        <div class="env-actions footer">
          <el-button :disabled="saving" @click="dialogVisible = false">取消</el-button>
          <el-button type="primary" :disabled="!canSave" :loading="saving" @click="save">保存</el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { projectNameOf } from "@/utils/projectScope";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import E2EGuide from "@/components/E2EGuide.vue";
import { Search } from "@element-plus/icons-vue";
import { matchesAsset, useWebAssetLink } from "@/composables/useWebAssetLink";
import { useAssetList } from "@/composables/useAssetList";
import AssetOwnershipReview from "@/components/AssetOwnershipReview.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import {
  type E2EEnvironment,
  createE2eEnvironment,
  deleteE2eEnvironment,
  getE2eEnvironment,
  listE2eEnvironments,
  testE2eEnvironmentConnection,
  updateE2eEnvironment,
} from "@/api/e2e";
import { type Project } from "@/api/projects";

const route = useRoute();
const router = useRouter();
const projectId = ref<number | null>(null);
const projects = ref<Project[]>([]);
const { keyword, applied, page, size, total, loading, listError, items, load, search, clearSearch, changePage, changeScope }
  = useAssetList(projectId, listE2eEnvironments);
const saving = ref(false);
const dialogVisible = ref(false);
const testing = reactive(new Set<number>());
const connections = reactive<Record<number, { ok: boolean; message: string; version: string | null }>>({});
const recent = ref<E2EEnvironment>();
const narrow = useNarrowLayout(1100);
const suggested = ref("");
const saveError = ref("");

const emptyForm = () => ({
  id: 0,
  updated_at: null as string | null,
  has_password: false,
  project_id: null as number | null,
  name: "",
  code: "",
  base_url: "",
  auth_mode: "none",
  auth_username: "",
  auth_password: "",
  login_url: "",
  allowOriginsText: "",
  isolated: false,
  enabled: true,
});
const form = reactive(emptyForm());
const original = ref<E2EEnvironment>();
const resetConfirmed = ref(false);
const targetReset = ref(false);
const clearPassword = ref(false);
const targetChanged = computed(() => !!original.value && (
  original.value.project_id !== form.project_id || original.value.base_url.trim() !== form.base_url.trim()
));
const needsReset = computed(() => {
  const prior = original.value;
  const auth = prior?.auth_config;
  return !!(targetChanged.value && prior && (prior.isolated || prior.allow_origins?.length || prior.has_password ||
    (auth?.mode && auth.mode !== "none") || auth?.username || auth?.login_url || auth?.success_locator));
});
const loginChanged = computed(() => {
  const auth = original.value?.auth_config;
  return !!(original.value?.has_password && !targetChanged.value && (
    (auth?.mode || "none") !== form.auth_mode || (auth?.username || "") !== form.auth_username ||
    (auth?.login_url || "") !== form.login_url
  ));
});
const isolated = computed({
  get: () => !targetChanged.value && form.isolated,
  set: (value: boolean) => { form.isolated = value; },
});
watch([() => form.base_url, () => form.project_id], ([address, pid], [previous, oldPid]) => {
  resetConfirmed.value = false;
  clearPassword.value = false;
  form.auth_password = "";
  if (!original.value && previous && (previous.trim() !== address.trim() || pid !== oldPid)) form.isolated = false;
});
watch(() => form.auth_mode, () => { form.auth_password = ""; clearPassword.value = false; });

function validAddress(text: string) {
  if (!/^https?:\/\/[^/\s]/i.test(text) || /\s/.test(text)) return false;
  try {
    const address = new URL(text);
    return !!address.hostname && !address.username && !address.password;
  } catch { return false; }
}
const addressError = computed(() => form.base_url.trim() && !validAddress(form.base_url.trim())
  ? "请输入以 http:// 或 https:// 开头的完整地址，账号密码请另填。" : "");
const origins = computed(() => form.allowOriginsText.split(/[,，\n]/).map(item => item.trim()).filter(Boolean));
const originsError = computed(() => origins.value.some(item => !validAddress(item))
  ? "请为每个来源填写完整地址，多个来源用逗号分隔。" : "");
const canSave = computed(() => !!(form.name.trim() && form.code.trim() && form.base_url.trim()
  && !addressError.value && (targetChanged.value || !originsError.value) && !saving.value
  && (!needsReset.value || resetConfirmed.value)
  && (!loginChanged.value || clearPassword.value || (form.auth_mode === "form" && form.auth_password.trim()))));

function authModeLabel(mode: string | undefined) {
  if (mode === "form") return "表单登录";
  if (mode === "manual") return "人工登录（未生效）";
  return "无鉴权";
}

watch(projectId, () => {
  recent.value = undefined;
  void changeScope();
});
watch(dialogVisible, visible => {
  saveError.value = "";
  if (!visible) {
    form.auth_password = "";
    if (!canRetryLink.value) clearLink();
  }
});

function createScene(env: E2EEnvironment) {
  void router.push({ path: "/e2e/scenarios", query: { project_id: env.project_id ?? -1 } });
}

function openCreate() {
  cancelLink();
  linkError.value = "";
  original.value = undefined;
  clearPassword.value = false;
  resetConfirmed.value = false;
  Object.assign(form, emptyForm());
  // 43 号 P2：新建默认带入当前筛选项目
  form.project_id = projectId.value && projectId.value > 0 ? projectId.value : null;
  suggested.value = "";
  onProjectChange(form.project_id);
  dialogVisible.value = true;
}

/** 选中项目且 Base URL 为空时，用项目被测地址预填 */
function onProjectChange(value: number | null) {
  if (form.id || (form.base_url && form.base_url !== suggested.value)) return;
  suggested.value = projects.value.find(item => item.id === value)?.system_url?.trim() || "";
  form.base_url = suggested.value;
}

function openEdit(row: E2EEnvironment) {
  cancelLink();
  linkError.value = "";
  suggested.value = "";
  original.value = row;
  clearPassword.value = false;
  resetConfirmed.value = false;
  Object.assign(form, emptyForm(), {
    id: row.id,
    updated_at: row.updated_at,
    has_password: row.has_password,
    project_id: row.project_id,
    name: row.name,
    code: row.code,
    base_url: row.base_url,
    auth_mode: (row.auth_config?.mode as string) || "none",
    auth_username: (row.auth_config?.username as string) || "",
    login_url: (row.auth_config?.login_url as string) || "",
    allowOriginsText: (row.allow_origins || []).join(","),
    isolated: row.isolated,
    enabled: row.enabled,
  });
  dialogVisible.value = true;
}

async function save() {
  if (!canSave.value) return;
  saving.value = true;
  saveError.value = "";
  try {
    const payload = {
      project_id: form.project_id,
      name: form.name.trim(),
      code: form.code.trim(),
      base_url: form.base_url.trim(),
      auth_mode: targetChanged.value ? "none" : form.auth_mode,
      ...(needsReset.value ? {reset_target_settings:true} : {}),
      ...(!targetChanged.value && clearPassword.value ? {clear_saved_password:true} : {}),
      ...(!targetChanged.value && form.auth_mode === "form" ? {
        auth_username: form.auth_username,
        auth_password: form.auth_password,
        login_url: form.login_url,
      } : {}),
      allow_origins: targetChanged.value ? [] : origins.value,
      isolated: isolated.value,
      enabled: form.enabled,
    };
    const saved = form.id
      ? await updateE2eEnvironment(form.id, { ...payload, expected_updated_at: form.updated_at })
      : await createE2eEnvironment(payload);
    delete connections[saved.id];
    dialogVisible.value = false;
    const scope = saved.project_id ?? -1;
    if (projectId.value && scope !== projectId.value) {
      keyword.value = "";
      await router.replace({ query: { project_id: scope } });
    } else if (!form.id) await clearSearch();
    else await load();
    targetReset.value = !!payload.reset_target_settings;
    recent.value = saved;
  } catch (cause) {
    const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
    saveError.value = typeof detail === "string" ? detail : "未能保存环境，请检查地址和允许的来源后重试。";
  } finally {
    saving.value = false;
  }
}

async function testConnection(row: E2EEnvironment) {
  if (testing.has(row.id)) return;
  testing.add(row.id);
  delete connections[row.id];
  try {
    const result = await testE2eEnvironmentConnection(row.id);
    connections[row.id] = { ok: result.ok, message: result.message, version: row.updated_at };
  } catch {
    connections[row.id] = { ok: false, message: "无法获取检测结果，请重试。", version: row.updated_at };
  } finally {
    testing.delete(row.id);
  }
}

async function remove(row: E2EEnvironment) {
  try {
    await ElMessageBox.confirm(`确认删除环境「${row.name}」？删除为软删，可同名重建。`, "删除环境", { type: "warning" });
  } catch {
    return;
  }
  try {
    await deleteE2eEnvironment(row.id);
    if (recent.value?.id === row.id) recent.value = undefined;
    delete connections[row.id];
    ElMessage.success("已删除");
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

const { linkError, linkLoading, canRetryLink, openLink, clearLink, cancelLink } = useWebAssetLink({
  project:projectId, key:"environment_id", label:"Web 环境",
  async read(id, scope, config) {
    const row = await getE2eEnvironment(id, config);
    return matchesAsset(row, id, scope) ? row : undefined;
  },
  open:openEdit,
  close() { dialogVisible.value = false; },
});
</script>

<style scoped>
.toolbar :deep(.el-button + .el-button) { margin-left: 0; }
.next-action, .env-actions { display: flex; flex-wrap: wrap; gap: 5px 12px; align-items: center; }
.next-action { background: var(--el-color-success-light-9); padding: 9px 12px; margin: 0 0 12px; border-radius: 6px; overflow-wrap: anywhere; }
.env-actions :deep(.el-button+.el-button) { margin: 0; }
.footer { justify-content: flex-end; }
.env-fields { max-height: 67dvh; padding: 4px; overflow-y: auto; }
.env-fields :deep(.el-form-item) { margin-bottom: 14px; }
.env-fields :deep(.el-form-item__label) { height: auto; }
.env-fields summary { color: var(--el-color-primary); padding: 5px; margin-bottom: 6px; cursor: pointer; }
.help, .connected, .failed { line-height: 1.6; font-size: 13px; color: var(--app-text-secondary); overflow-wrap: anywhere; }
.target-warning { padding: 12px; background: var(--el-color-warning-light-9); color:var(--app-warning-text); margin:0 0 14px; line-height:1.6; border-radius:6px; }
.target-warning p { margin:4px 0; font-size:13px; }
.toggle-label { margin-left: 8px; }
.connected { color: var(--el-color-success-dark-2); }
.failed { color: var(--el-color-danger); }
.caution { color: var(--app-warning-text); font-weight: 500; }
:deep(.el-table .cell) { overflow-wrap: anywhere; word-break: normal; }
.env-mobile :deep(.cell) { padding: 8px 10px; font-size: 14px; line-height: 1.65; white-space: normal; }
.env-mobile .env-actions .el-button { min-height: 36px; font-size: 14px; }
</style>
