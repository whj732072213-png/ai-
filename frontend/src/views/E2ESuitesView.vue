<template>
  <div class="page">
    <E2EGuide :step="3" :project="currentProject" />
    <el-alert v-if="linkError" :title="linkError" type="warning" :closable="false">
      <template v-if="canRetryLink">
        <el-button type="primary" link @click="openLink">重试加载详情</el-button>
        <el-button link @click="clearLink(); linkError = ''">返回列表</el-button>
      </template>
    </el-alert>
    <div v-if="linkLoading" role="status" class="muted">正在核对链接中的项目和编号…</div>
    <div class="toolbar">
      <ProjectFilter v-model="projectId" :default-scope="route.query.suite_id ? 'all' : 'first'" @ready="(list) => (projects = list)" />
      <el-input v-model="keyword" :disabled="projectId === null" clearable aria-label="搜索套件"
        placeholder="名称、描述或 #编号" style="width: min(100%, 284px)" maxlength="255"
        @keyup.enter="search" @clear="search">
        <template #append><el-button aria-label="搜索" :disabled="projectId === null" :icon="Search" @click="search" /></template>
      </el-input>
      <el-button type="primary" :disabled="projectId === null" @click="openCreate">新建业务链</el-button>
      <el-button :disabled="projectId === null" @click="aiChainVisible = true">AI 从需求生成业务链</el-button>
      <el-button :disabled="projectId === null" :loading="loading" @click="load">刷新</el-button>
      <span class="muted">套件按前置、主体、清理执行。只选主体即可开始编排。</span>
    </div>

    <AssetOwnershipReview v-if="projectId === -1" :projects="projects" kind="suites" @assigned="load" />

    <el-alert v-if="listError" type="error" :closable="false" title="套件加载失败，暂时无法核对列表。">
      <el-button link type="primary" @click="load">重新加载套件</el-button>
    </el-alert>
    <el-table v-else-if="projectId !== null" :data="items" v-loading="loading" size="small" :show-header="!narrow"
      :class="{ 'suite-mobile': narrow }" row-key="id">
      <template v-if="!narrow">
        <el-table-column prop="id" label="ID" width="65" />
        <el-table-column label="测试套件" min-width="180">
          <template #default="{ row }">
            <span>{{ row.name }}</span>
            <el-tag v-if="recentId === row.id" size="small" class="recent">刚保存</el-tag>
            <div class="muted" v-if="projectId === 0">{{ projectLabel(row.project_id) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="前置 / 主体 / 清理" width="140">
          <template #default="{ row }">{{ phaseCounts(row) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="74">
          <template #default="{ row }">
            <el-tag :type="row.enabled ? 'success' : 'info'" size="small">{{ row.enabled ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
      </template>
      <el-table-column label="操作" :width="narrow ? undefined : 326" :fixed="narrow ? false : 'right'">
        <template #default="{ row }">
          <template v-if="narrow">
            <strong>{{ row.name }}</strong>
            <el-tag v-if="recentId === row.id" size="small" class="recent">刚保存</el-tag>
            <div class="muted">#{{ row.id }} · {{ projectLabel(row.project_id) }} · {{ row.enabled ? "启用" : "停用" }}</div>
            <div>前置 / 主体 / 清理　{{ phaseCounts(row) }}</div>
          </template>
          <div class="suite-actions">
            <el-button link type="success" :disabled="!row.enabled" @click="quickRun(row)">一键回归</el-button>
            <el-button link type="primary" @click="reviewSuite(row)">逐条审核</el-button>
            <el-button link type="info" @click="trendSuite = row">趋势</el-button>
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" @click="remove(row)">删除</el-button>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty v-if="!loading && applied" description="没有找到匹配的套件" :image-size="70">
          <el-button @click="clearSearch">清除搜索</el-button>
        </el-empty>
        <el-empty v-else-if="!loading" description="还没有测试套件。选择主体场景就能组成一条业务链。" :image-size="70">
          <el-button v-if="currentProject?.e2e_scenarios === 0" type="primary"
            @click="router.push({path: '/e2e/scenarios', query: {project_id: projectId}})">先创建测试场景</el-button>
          <el-button v-else type="primary" @click="openCreate">新建业务链</el-button>
        </el-empty>
      </template>
    </el-table>
    <el-pagination v-if="!listError && total > size" :small="narrow" :current-page="page" :page-size="size" :total="total"
      :pager-count="narrow ? 5 : 7" :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'"
      style="margin-top: 12px; justify-content: flex-end" @current-change="changePage" />

    <WebSuiteEditor v-if="dialogVisible" :key="editing?.id || 0" :suite="editing" :projects="projects" :project="projectId"
      @close="closeEditor" @saved="saved" />

    <WebSuiteTrend :suite="trendSuite" :project-name="projectLabel(trendSuite?.project_id ?? null)" @close="trendSuite = undefined" />

    <WebDraftDialog v-if="aiChainVisible" chain :projects="projects" :project-id="projectId"
      @close="aiChainVisible = false" @saved="chainSaved" />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import WebSuiteTrend from "@/components/WebSuiteTrend.vue";
import WebSuiteEditor from "@/components/WebSuiteEditor.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { suiteQueue } from "@/utils/webSuite";
import E2EGuide from "@/components/E2EGuide.vue";
import { Search } from "@element-plus/icons-vue";
import { matchesAsset, useWebAssetLink } from "@/composables/useWebAssetLink";
import { useAssetList } from "@/composables/useAssetList";
import WebDraftDialog from "@/components/WebDraftDialog.vue";
import AssetOwnershipReview from "@/components/AssetOwnershipReview.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import {
  type E2EDraftSaved,
  type E2ESuite,
  deleteE2eSuite,
  getE2eSuite,
  listE2eSuites,
} from "@/api/e2e";
import { useRoute, useRouter } from "vue-router";
import type { Project } from "@/api/projects";

const projectId = ref<number | null>(null);
const projects = ref<Project[]>([]);
const { keyword, applied, page, size, total, loading, listError, items, load, search, clearSearch, changePage, changeScope }
  = useAssetList(projectId, listE2eSuites);
const dialogVisible = ref(false);
const editing = ref<E2ESuite>();
const recentId = ref<number>();
const narrow = useNarrowLayout(1100);
const currentProject = computed(() => projects.value.find(p => p.id === projectId.value));
function phaseCounts(row: E2ESuite) {
  return [row.setup_refs, row.scenario_refs, row.teardown_refs].map(refs => refs?.length || 0).join(" / ");
}
function projectLabel(id: number | null) {
  return id ? projects.value.find(p => p.id === id)?.name || "项目 #" + id : "未归属";
}

const trendSuite = ref<E2ESuite>();
const router = useRouter();
const route = useRoute();

function reviewSuite(row: E2ESuite) {
  const first = suiteQueue(row)[0];
  if (!first) return ElMessage.warning("请先编辑业务链，添加场景");
  void router.push({ path: "/e2e/scenarios", query: {
    project_id: row.project_id ?? -1, scenario_id: first.id, review_suite: row.id, check_mode: "regression",
  } });
}

function quickRun(row: E2ESuite) {
  // 一键回归：跳到执行页并预选该链，选好环境即可执行（环境不可自动选：写链必须落在沙箱）
  router.push({ path: "/e2e/runs", query: { suite: String(row.id), project_id: row.project_id ?? -1 } });
}

const aiChainVisible = ref(false);

watch(projectId, () => {
  trendSuite.value = undefined;
  void changeScope();
});

function openCreate() {
  cancelLink();
  linkError.value = "";
  editing.value = undefined;
  dialogVisible.value = true;
}

function openEdit(row: E2ESuite) {
  cancelLink();
  linkError.value = "";
  editing.value = row;
  dialogVisible.value = true;
}

function closeEditor() {
  dialogVisible.value = false;
  editing.value = undefined;
  if (!canRetryLink.value) clearLink();
}

function saved(id: number, project: number | null) {
  const wasNew = !editing.value;
  closeEditor();
  recentId.value = id;
  if (wasNew || (projectId.value && projectId.value !== (project ?? -1))) {
    keyword.value = "";
    page.value = 1;
    if (projectId.value && projectId.value !== (project ?? -1)) {
      projectId.value = project ?? -1;
      return;
    }
  }
  void load();
}

async function chainSaved(result: E2EDraftSaved, environment: number | null) {
  aiChainVisible.value = false;
  await router.push({ path: "/e2e/scenarios", query: {
    project_id: result.project_id, scenario_id: result.scenario_ids[0], review_suite: result.suite_id,
    check_mode: "regression", check_env: environment || undefined,
  } });
}

async function remove(row: E2ESuite) {
  try {
    await ElMessageBox.confirm(`确认删除业务链「${row.name}」？`, "删除业务链", { type: "warning" });
  } catch {
    return;
  }
  try {
    await deleteE2eSuite(row.id);
    ElMessage.success("已删除");
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

const { linkError, linkLoading, canRetryLink, openLink, clearLink, cancelLink } = useWebAssetLink({
  project:projectId, key:"suite_id", label:"测试套件",
  async read(id, scope, config) {
    const row = await getE2eSuite(id, config);
    return matchesAsset(row, id, scope) ? row : undefined;
  },
  open:openEdit,
  close() { dialogVisible.value = false; editing.value = undefined; },
});
</script>

<style scoped>
.toolbar :deep(.el-button + .el-button) { margin-left: 0; }
.recent { margin-left: 6px; }
.suite-mobile :deep(.cell) { white-space: normal; overflow-wrap: anywhere; line-height: 1.6; padding: 8px 10px; font-size: 14px; }
.suite-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px; }
.suite-actions .el-button { margin: 0; }
.suite-mobile .suite-actions { margin-top: 4px; }
.suite-mobile .suite-actions .el-button { min-height: 36px; font-size: 14px; }
</style>
