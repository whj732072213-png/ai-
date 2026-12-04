<template>
  <div class="page">
    <el-alert
      v-if="!aiConfigured"
      title="尚未配置 AI 模型：AI 需求分析、测试点补充与需求评审都不可用"
      type="warning"
      show-icon
      style="margin-bottom: 16px"
    >
      <el-button size="small" type="primary" @click="go('/ai-config')">去「AI 配置」填写 API Key</el-button>
    </el-alert>

    <el-row :gutter="16">
      <el-col :span="6" v-for="card in cards" :key="card.label">
        <el-card shadow="never">
          <el-statistic :title="card.label" :value="card.value" />
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" style="margin-top: 16px">
      <el-col :span="8">
        <el-card shadow="never">
          <template #header>下一步</template>
          <el-empty v-if="nextActions.length === 0" description="没有明确的下一步建议" :image-size="70" />
          <template v-else>
            <el-button
              type="primary"
              size="large"
              style="width: 100%; margin-bottom: 12px"
              @click="go(nextActions[0].route)"
            >
              {{ nextActions[0].label }}
            </el-button>
            <div
              v-for="action in nextActions.slice(1)"
              :key="action.label"
              class="next-item"
              role="button"
              tabindex="0"
              @click="go(action.route)"
              @keyup.enter="go(action.route)"
            >
              <span>{{ action.label }}</span>
              <el-icon><ArrowRight /></el-icon>
            </div>
          </template>
        </el-card>
      </el-col>

      <el-col :span="16">
        <el-card shadow="never">
          <template #header>待办</template>
          <el-row :gutter="12">
            <el-col :span="6" v-for="todo in todos" :key="todo.label">
              <div
                class="todo-item"
                :class="{ empty: todo.count === 0 }"
                role="button"
                tabindex="0"
                @click="todo.count > 0 && go(todo.route)"
                @keyup.enter="todo.count > 0 && go(todo.route)"
              >
                <div class="todo-label">{{ todo.label }}</div>
                <div class="todo-count" :class="{ empty: todo.count === 0 }">{{ todo.count }}</div>
              </div>
            </el-col>
          </el-row>
        </el-card>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>运行中任务</template>
          <el-empty v-if="runningJobs.length === 0" description="暂无运行中的 AI 任务" :image-size="60" />
          <el-table v-else :data="runningJobs" size="small">
            <el-table-column label="任务" min-width="120">
              <template #default="{ row }">{{ jobTypeLabel(row.type) }}</template>
            </el-table-column>
            <el-table-column label="进度" min-width="180">
              <template #default="{ row }">
                <el-progress :percentage="row.progress ?? 0" />
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>最近执行</template>
          <el-empty v-if="recentExecutions.length === 0" description="暂无执行记录" :image-size="60" />
          <el-table v-else :data="recentExecutions" size="small" @row-click="(row: any) => go(`/executions`)">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="executionStatusType(row.status)">{{ executionStatusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="通过/失败" width="120">
              <template #default="{ row }">{{ row.passed }}/{{ row.failed }}</template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>最近操作（审核审计）</template>
          <el-empty v-if="recentActions.length === 0" description="暂无审核/编辑记录" :image-size="60" />
          <el-table v-else :data="recentActions" size="small">
            <el-table-column label="对象" width="130">
              <template #default="{ row }">{{ targetTypeLabel(row.target_type) }} #{{ row.target_id }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">{{ actionLabel(row.action) }}</template>
            </el-table-column>
            <el-table-column label="原因" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">{{ reviewReasonLabel(row.reason) || "-" }}</template>
            </el-table-column>
            <el-table-column label="时间" width="170">
              <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never" style="margin-top: 16px">
      <template #header>最近项目</template>
      <el-table :data="projects" v-loading="loading" size="small">
        <el-table-column prop="name" label="项目" min-width="160" />
        <el-table-column prop="documents" label="文档" width="80" />
        <el-table-column prop="requirements" label="需求" width="80" />
        <el-table-column prop="testpoints" label="测试点" width="90" />
        <el-table-column prop="testcases" label="用例" width="80" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">{{ projectStatusLabel(row.status) }}</template>
        </el-table-column>
        <template #empty>
          <el-empty v-if="!loading && projects.length === 0" description="还没有项目，先去「项目管理」创建" :image-size="70" />
        </template>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ArrowRight } from "@element-plus/icons-vue";
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";

import { listExecutions, type ExecutionSummary } from "@/api/executions";
import { getAiConfig } from "@/api/ai";
import { documentsSummary } from "@/api/documents";
import { listJobs, type Job } from "@/api/jobs";
import { listProjects, type Project } from "@/api/projects";
import { clarificationSummary, listRequirements } from "@/api/requirements";
import { listReviewRecords, type ReviewRecordItem } from "@/api/reviews";
import { listTestcases } from "@/api/testcases";
import { listTestpoints } from "@/api/testpoints";
import { executionStatusLabel, executionStatusType, projectStatusLabel, reviewReasonLabel } from "@/utils/labels";
import { formatDateTime } from "@/utils/datetime";

const router = useRouter();
const loading = ref(false);
const projects = ref<Project[]>([]);
const pendingRequirements = ref(0);
const pendingTestpoints = ref(0);
const pendingTestcases = ref(0);
const approvedApiCases = ref(0);
const pendingClarifications = ref(0);
const aiConfigured = ref(true);
const runningJobs = ref<Job[]>([]);
const recentExecutions = ref<ExecutionSummary[]>([]);
const allRecentExecutions = ref<ExecutionSummary[]>([]);
const executionTotal = ref(0);
const recentActions = ref<ReviewRecordItem[]>([]);
const docTypesByProject = ref<Record<number, string[]>>({});

const TARGET_TYPE_LABELS: Record<string, string> = {
  requirement: "需求",
  test_point: "测试点",
  test_case: "用例",
  document: "文档",
  project: "项目",
};
const ACTION_LABELS: Record<string, string> = {
  approve: "通过",
  reject: "驳回",
  update: "编辑",
  merge: "合并",
  rollback: "回滚",
  delete: "删除",
  review: "评审",
};
function targetTypeLabel(type: string): string {
  return TARGET_TYPE_LABELS[type] || type;
}
function actionLabel(action: string): string {
  return ACTION_LABELS[action] || action;
}

const cards = computed(() => [
  { label: "项目数", value: projects.value.length },
  { label: "文档数", value: projects.value.reduce((sum, item) => sum + (item.documents || 0), 0) },
  { label: "测试点数", value: projects.value.reduce((sum, item) => sum + (item.testpoints || 0), 0) },
  { label: "用例数", value: projects.value.reduce((sum, item) => sum + (item.testcases || 0), 0) },
]);

const docsTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.documents || 0), 0));
const reqTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.requirements || 0), 0));
const tpTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.testpoints || 0), 0));
const caseTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.testcases || 0), 0));

const INTERFACE_DOC_TYPES = new Set(["openapi", "api_markdown"]);

const nextActions = computed(() => {
  const actions: { label: string; route: string }[] = [];
  if (!aiConfigured.value) {
    actions.push({ label: "先配置 AI 模型", route: "/ai-config" });
    return actions;
  }
  if (projects.value.length === 0) {
    actions.push({ label: "创建第一个项目", route: "/projects" });
    return actions;
  }
  if (docsTotal.value === 0) {
    actions.push({ label: "上传第一份需求/接口文档", route: "/documents" });
    return actions;
  }
  if (reqTotal.value === 0) {
    const analysisTarget = projects.value.find((item) => {
      const types = docTypesByProject.value[item.id] || [];
      return types.some((type) => !INTERFACE_DOC_TYPES.has(type));
    });
    if (analysisTarget) {
      actions.push({ label: "对需求文档进行 AI 需求分析", route: `/requirements?project_id=${analysisTarget.id}` });
    } else {
      const interfaceTarget = projects.value.find((item) => {
        const types = docTypesByProject.value[item.id] || [];
        return types.length > 0 && types.every((type) => INTERFACE_DOC_TYPES.has(type));
      });
      if (interfaceTarget) {
        actions.push({ label: "接口文档：去生成接口测试点", route: `/documents?projectId=${interfaceTarget.id}` });
      }
    }
  }
  if (pendingClarifications.value > 0) {
    actions.push({
      label: `处理 ${pendingClarifications.value} 条待澄清/质疑点`,
      route: "/requirements?project_id=0",
    });
  }
  if (pendingRequirements.value > 0) {
    actions.push({
      label: `审核 ${pendingRequirements.value} 条待复核需求`,
      route: "/requirements?review_status=needs_review&project_id=0",
    });
  }
  if (reqTotal.value > 0 && tpTotal.value === 0) {
    actions.push({ label: "为需求生成测试点", route: "/testpoints?project_id=0" });
  }
  if (pendingTestpoints.value > 0) {
    actions.push({
      label: `审核 ${pendingTestpoints.value} 条待复核测试点`,
      route: "/testpoints?review_status=needs_review&project_id=0",
    });
  }
  if (tpTotal.value > 0 && caseTotal.value === 0) {
    actions.push({ label: "由测试点生成功能用例", route: "/testpoints?project_id=0" });
  }
  if (pendingTestcases.value > 0) {
    actions.push({
      label: `审核 ${pendingTestcases.value} 条待复核用例`,
      route: "/testcases?status=needs_review&project_id=0",
    });
  }
  if (approvedApiCases.value > 0 && executionTotal.value === 0) {
    actions.push({ label: "执行已通过的接口用例", route: "/executions" });
  }
  const latestFailed = allRecentExecutions.value.find((item) => (item.failed || 0) > 0);
  if (latestFailed) {
    actions.push({ label: `定位执行 #${latestFailed.id} 的 ${latestFailed.failed} 条失败`, route: "/executions" });
  }
  return actions;
});

const todos = computed(() => [
  {
    label: "待澄清质疑点",
    count: pendingClarifications.value,
    route: "/requirements?project_id=0",
  },
  {
    label: "待复核需求",
    count: pendingRequirements.value,
    route: "/requirements?review_status=needs_review&project_id=0",
  },
  {
    label: "待复核测试点",
    count: pendingTestpoints.value,
    route: "/testpoints?review_status=needs_review&project_id=0",
  },
  {
    label: "待复核用例",
    count: pendingTestcases.value,
    route: "/testcases?status=needs_review&project_id=0",
  },
]);

function jobTypeLabel(type: string): string {
  const map: Record<string, string> = {
    requirement_analysis: "需求分析",
    functional_case: "功能用例生成",
    point_gen: "接口测试点生成",
    case_gen: "接口用例生成",
    requirement_testpoint: "需求测试点生成",
  };
  return map[type] || type;
}

function go(path: string) {
  router.push(path);
}

async function load() {
  loading.value = true;
  try {
    // 每个请求独立降级：任一失败不影响其他卡片数据（此前 Promise.all 单点故障会让整页空白）
    const safe = <T,>(promise: Promise<T>, fallback: T) => promise.catch(() => fallback);
    const [projectPage, pendingReqs, pendingPoints, pendingCases, approvedApi, jobs, aiConfig, clarSummary, executions, actions] =
      await Promise.all([
        safe(listProjects({ page: 1, size: 500 }), { items: [] as any[], total: 0, page: 1, size: 500 }),
        safe(listRequirements({ review_status: "needs_review", page: 1, size: 1 }), { items: [], total: 0, page: 1, size: 1 }),
        safe(listTestpoints({ review_status: "needs_review", page: 1, size: 1 }), { items: [], total: 0, page: 1, size: 1 }),
        safe(listTestcases({ status: "needs_review", page: 1, size: 1 }), { items: [], total: 0, page: 1, size: 1 }),
        safe(listTestcases({ status: "approved", case_type: "api", page: 1, size: 1 }), { items: [], total: 0, page: 1, size: 1 }),
        safe(listJobs(10), []),
        safe(getAiConfig(), null),
        safe(clarificationSummary(), null),
        safe(listExecutions({ page: 1, size: 20 }), { items: [], total: 0, page: 1, size: 20 }),
        safe(listReviewRecords(10), []),
      ]);
    projects.value = projectPage.items;
    pendingRequirements.value = pendingReqs.total ?? 0;
    pendingTestpoints.value = pendingPoints.total ?? 0;
    pendingTestcases.value = pendingCases.total ?? 0;
    approvedApiCases.value = approvedApi.total ?? 0;
    pendingClarifications.value = clarSummary?.pending ?? 0;
    // 未配置 AI Key 时给出明确引导，避免用户只看到英文报错
    aiConfigured.value = aiConfig ? Boolean(aiConfig.has_key) : true;
    runningJobs.value = jobs.filter((job) => job.status === "running");
    recentActions.value = actions;
    allRecentExecutions.value = executions.items;
    recentExecutions.value = executions.items.slice(0, 5);
    executionTotal.value = (executions as { total?: number }).total ?? executions.items.length;
    if (reqTotal.value === 0 && docsTotal.value > 0) {
      const candidates = projects.value.filter((item) => (item.documents || 0) > 0);
      const summary = await safe(documentsSummary(candidates.map((item) => item.id)), { projects: {} });
      const map: Record<number, string[]> = {};
      candidates.forEach((item) => {
        map[item.id] = (summary.projects[String(item.id)] || []).map((doc) => doc.doc_type || "");
      });
      docTypesByProject.value = map;
    } else {
      docTypesByProject.value = {};
    }
  } finally {
    loading.value = false;
  }
}

onMounted(load);

// 运行中任务卡片自动刷新（5s）：仅在存在运行中任务时轮询，任务结束后自动停发；
// 重新进入页面（load 重新设置 runningJobs）后可恢复
let jobsTimer: number | null = null;
async function refreshJobs() {
  if (runningJobs.value.length === 0) return;
  try {
    const jobs = await listJobs(10);
    runningJobs.value = jobs.filter((job) => job.status === "running");
  } catch {
    /* 单次失败忽略，下一轮再试 */
  }
}

function startJobsAutoRefresh() {
  if (jobsTimer !== null) return;
  jobsTimer = window.setInterval(refreshJobs, 5000);
}

function stopJobsAutoRefresh() {
  if (jobsTimer !== null) {
    clearInterval(jobsTimer);
    jobsTimer = null;
  }
}

onMounted(startJobsAutoRefresh);
onUnmounted(stopJobsAutoRefresh);
</script>

<style scoped>
.next-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  margin-bottom: 8px;
  cursor: pointer;
  font-size: 13px;
}
.next-item:hover {
  border-color: #409eff;
  color: #409eff;
}
.todo-item {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 14px;
  text-align: center;
  cursor: pointer;
}
.todo-item.empty {
  cursor: default;
  opacity: 0.55;
}
.todo-item:not(.empty):hover {
  border-color: #409eff;
}
.todo-label {
  font-size: 12px;
  color: #909399;
  margin-bottom: 6px;
}
.todo-count {
  font-size: 24px;
  font-weight: 600;
  color: #e6a23c;
}
.todo-count.empty {
  color: #c0c4cc;
}
</style>
