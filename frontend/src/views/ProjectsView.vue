<template>
  <div class="page">
    <div class="toolbar project-tools">
      <el-input v-model="keyword" placeholder="按项目名搜索" aria-label="按项目名搜索" clearable @clear="search" @keyup.enter="search" />
      <el-button @click="search">查询</el-button>
      <el-button type="primary" @click="openCreate">新建项目</el-button>
    </div>

    <div v-if="loadFailed" class="notice" role="alert">
      项目列表读取失败，请检查连接后重试。
      <el-button :loading="loading" @click="loadEntry">重试</el-button>
    </div>
    <el-empty v-else-if="!loading && !projects.length" :description="applied ? '没有匹配的项目' : '暂无项目，点击「新建项目」开始'" :image-size="70">
      <el-button v-if="applied" @click="resetSearch">清空筛选</el-button>
    </el-empty>
    <div v-else-if="narrow" v-loading="loading" class="project-list">
      <article v-for="row in projects" :key="row.id" :aria-label="row.name">
        <div class="muted">项目 #{{row.id}}<span v-if="row.is_builtin"> · 内置项目，不可改名或归档</span></div>
        <h3>{{row.name}}</h3>
        <p v-if="row.description">{{row.description}}</p>
        <p v-if="row.system_url" class="muted">{{row.system_url}}</p>
        <div class="counts">
          <span>文档 {{row.documents}}</span><span>需求 {{row.requirements}}</span>
          <span>测试点 {{row.testpoints}}</span><span>用例 {{row.testcases}}</span>
        </div>
        <ProjectRowActions :builtin="row.is_builtin" @documents="goDocuments(row)" @edit="openEdit(row)" @archive="remove(row)" />
      </article>
    </div>
    <el-table v-else :data="projects" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column label="项目名称" min-width="200">
        <template #default="{ row }">
          <span>{{ row.name }}</span>
          <el-tooltip
            v-if="row.is_builtin"
            content="平台自身项目：承载平台自测资产、智能发现等平台能力的判定依据；不可改名、不可归档"
            placement="top"
          >
            <el-tag size="small" effect="plain" type="info" style="margin-left: 6px">内置</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column prop="description" label="描述" min-width="180" show-overflow-tooltip />
      <el-table-column prop="system_url" label="系统地址" min-width="160" show-overflow-tooltip />
      <el-table-column prop="documents" label="文档" width="80" />
      <el-table-column prop="requirements" label="需求" width="80" />
      <el-table-column prop="testpoints" label="测试点" width="90" />
      <el-table-column prop="testcases" label="用例" width="80" />
      <el-table-column label="操作" width="174" fixed="right">
        <template #default="{ row }">
          <ProjectRowActions :builtin="row.is_builtin" @documents="goDocuments(row)" @edit="openEdit(row)" @archive="remove(row)" />
        </template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-if="!loadFailed && total > pageSize"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      :layout="narrow ? 'prev, pager, next' : 'prev, pager, next, total'" :pager-count="5" :size="narrow ? 'small' : 'default'"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="load"
      @size-change="load"
    />

    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑项目' : '新建项目'"
      width="min(520px, calc(100vw - 24px))" align-center class="project-dialog"
      :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving"
      @opened="nameInput?.focus()">
      <el-form :model="form" :label-position="narrow ? 'top' : 'right'" label-width="90px" :disabled="saving" @submit.prevent="save">
        <el-form-item label="项目名称" required :error="nameError">
          <el-input ref="nameInput" v-model="form.name" aria-label="项目名称" :aria-invalid="!!nameError"
            @input="nameError = ''; saveError = ''" @keyup.enter="save" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" aria-label="描述" :rows="narrow ? 2 : 3" />
        </el-form-item>
        <el-form-item label="系统地址">
          <el-input v-model="form.system_url" aria-label="系统地址" placeholder="https://..." />
          <div class="muted" style="width: 100%; line-height: 1.6">
            仅作备注。执行目标请在「接口环境」或「测试环境」配置。
          </div>
        </el-form-item>
      </el-form>
      <div v-if="saveError" class="error" role="alert">{{saveError}}</div>
      <template #footer>
        <el-button :disabled="saving" @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import ProjectRowActions from "@/components/ProjectRowActions.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";

import {
  createProject,
  deleteProject,
  getProject,
  listProjects,
  updateProject,
  type Project,
  type ProjectArchiveAffected,
} from "@/api/projects";

const route = useRoute();
const router = useRouter();
const narrow = useNarrowLayout();
const keyword = ref("");
const applied = ref("");
const loadFailed = ref(false);
let request = 0;
const nameError = ref("");
const saveError = ref("");
const nameInput = ref<{focus: () => void}>();
const loading = ref(false);
const saving = ref(false);
const projects = ref<Project[]>([]);
const page = ref(1);
const pageSize = ref(20);
const total = ref(0);
const dialogVisible = ref(false);
const editingId = ref<number | null>(null);
const form = ref({ name: "", description: "", system_url: "" });

function search() {
  applied.value = keyword.value.trim();
  page.value = 1;
  void load();
}

function resetSearch() {
  keyword.value = "";
  search();
}

async function load() {
  const seq = ++request;
  loading.value = true;
  try {
    const result = await listProjects({ keyword: applied.value || undefined, page: page.value, size: pageSize.value }, {silent:true});
    if (seq !== request) return;
    if (!Array.isArray(result?.items) || !Number.isInteger(result.total) || result.page !== page.value) throw Error();
    projects.value = result.items;
    total.value = result.total;
    loadFailed.value = false;
  } catch {
    if (seq === request) loadFailed.value = true;
  } finally {
    if (seq === request) loading.value = false;
  }
}

function openCreate() {
  nameError.value = saveError.value = "";
  editingId.value = null;
  form.value = { name: "", description: "", system_url: "" };
  dialogVisible.value = true;
}

function openEdit(row: Project) {
  if (row.is_builtin || dialogVisible.value) return;
  nameError.value = saveError.value = "";
  editingId.value = row.id;
  form.value = { name: row.name, description: row.description, system_url: row.system_url };
  dialogVisible.value = true;
}

async function save() {
  if (saving.value || !dialogVisible.value) return;
  nameError.value = saveError.value = "";
  if (!form.value.name.trim()) {
    nameError.value = "请填写项目名称";
    nameInput.value?.focus();
    return;
  }
  saving.value = true;
  try {
    const payload = { ...form.value, name: form.value.name.trim() };
    const saved = editingId.value ? await updateProject(editingId.value, payload, {silent:true})
      : await createProject(payload, {silent:true});
    if (!Number.isInteger(saved?.id) || saved.id <= 0 || saved.name !== payload.name ||
        (editingId.value && saved.id !== editingId.value)) throw Error();
    if (!editingId.value || !saved.name.includes(applied.value)) {
      applied.value = keyword.value = "";
      page.value = 1;
    }
    ElMessage.success({message:"保存成功", grouping:true});
    dialogVisible.value = false;
    await load();
  } catch (error) {
    const detail = (error as {response?:{data?:{detail?:unknown}}})?.response?.data?.detail;
    if (typeof detail === "string" && detail.includes("项目名称已存在")) {
      nameError.value = "项目名称已存在，请换一个名称";
      nameInput.value?.focus();
    } else {
      saveError.value = "未确认保存结果，填写内容已保留。请检查连接，重试前先核对列表以免重复。";
    }
  } finally {
    saving.value = false;
  }
}

async function remove(row: Project) {
  if (row.is_builtin) return;
  let affected: ProjectArchiveAffected = {
    documents: 0,
    requirements: 0,
    testpoints: 0,
    testcases: 0,
    environments: 0,
    e2e_environments: 0,
    e2e_scenarios: 0,
    e2e_suites: 0,
  };
  try {
    const preview = await deleteProject(row.id, false);
    affected = preview.affected;
  } catch {
    return;
  }
  const detail =
    `归档「${row.name}」后，将软删除文档 ${affected.documents} 份、需求 ${affected.requirements} 条、` +
    `测试点 ${affected.testpoints} 条、用例 ${affected.testcases} 条、接口环境 ${affected.environments} 个、` +
    `Web 环境 ${affected.e2e_environments} 个、场景 ${affected.e2e_scenarios} 个、套件 ${affected.e2e_suites} 个。` +
    ("fixture_batches" in affected && typeof affected.fixture_batches === "number" && affected.fixture_batches > 0
      ? "将回收本项目剩余隔离样本，隐藏 " + affected.fixture_batches + " 批数据记录。" : "") +
    ("worksheets" in affected && typeof affected.worksheets === "number" && affected.worksheets > 0
      ? "另有人工核验单 " + affected.worksheets + " 份及其记录将一并隐藏。" : "") +
    "源码扫描配置会清除，历史执行记录保留。界面内无法撤销。";
  try {
    await ElMessageBox.confirm(detail, "确认归档项目", { type: "warning", confirmButtonText: "确认归档", cancelButtonText: "取消" });
  } catch {
    return;
  }
  try {
    await deleteProject(row.id, true);
    ElMessage.success("已归档");
    if (projects.value.length === 1 && page.value > 1) {
      page.value -= 1;
    }
    await load();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

function goDocuments(row: Project) {
  router.push({ path: "/documents", query: { projectId: String(row.id) } });
}

/** 方案 71：?project_id= 对象深链（工作台最近操作/全部记录）→ 打开项目编辑；不存在则提示并清理参数。 */
function stripQueryKey(key: string) {
  const query = { ...(route.query as Record<string, unknown>) };
  delete query[key];
  void router.replace({ query: query as Record<string, string> });
}

async function openProjectFromQuery() {
  const raw = route.query.project_id;
  if (raw === undefined) return;
  const id = Number(Array.isArray(raw) ? raw[0] : raw);
  if (!Number.isSafeInteger(id) || id <= 0) {
    stripQueryKey("project_id");
    return;
  }
  let found = projects.value.find((item) => item.id === id);
  if (!found) {
    try {
      const target = await getProject(id, {silent:true});
      if (target?.id !== id || !target.status) throw Error();
      if (target.status !== "archived") found = target;
    } catch (error) {
      if ((error as {response?:{status?:number}})?.response?.status !== 404) {
        loadFailed.value = true;
        return;
      }
    }
  }
  if (found?.is_builtin) {
    ElMessage.info("内置项目不可改名或归档");
    stripQueryKey("project_id");
    return;
  }
  if (found) {
    openEdit(found);
    return;
  }
  ElMessage.warning(`项目 #${id} 不存在、已归档或已删除，已显示项目列表`);
  stripQueryKey("project_id");
}

async function loadEntry() {
  await load();
  if (!loadFailed.value) await openProjectFromQuery();
}
onMounted(loadEntry);
</script>

<style scoped>
.project-tools .el-input { width: 240px; }
.project-tools .el-button { margin: 0; }
.project-list { min-height: 100px; display: grid; gap: 12px; }
.project-list article { padding: 14px 16px 4px; border: 1px solid var(--app-border); background: var(--el-bg-color); border-radius: 10px; overflow-wrap: anywhere; }
.project-list h3 { font-size: 16px; line-height: 1.45; margin: 6px 0; }
.project-list p { margin: 6px 0; line-height: 1.5; }
.counts { display: flex; flex-wrap: wrap; gap: 6px 12px; border-bottom: 1px solid var(--app-border); padding: 4px 0 12px; font-size: 13px; }
.notice { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.error { color: var(--app-danger-text); }
:deep(.project-dialog) { max-height: calc(100dvh - 24px); display: flex; flex-direction: column; }
:deep(.project-dialog .el-dialog__body) { overflow-y: auto; min-height: 0; }
:deep(.project-dialog .el-form-item:last-child) { margin-bottom: 0; }
@media (max-width: 600px) {
  .project-tools { display: grid; grid-template-columns: 1fr auto; gap: 10px; }
  .project-tools .el-input { width: 100%; min-width: 0; }
  .project-tools .el-button:last-child { grid-column: 1 / -1; }
}
</style>
