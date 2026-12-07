
<template>
  <div class="page dashboard" v-loading="loading">
    <el-alert
      v-if="!aiConfigured"
      class="ai-alert"
      title="尚未配置 AI 模型：AI 需求分析、测试点补充与需求评审都不可用"
      type="warning"
      show-icon
      :closable="false"
    >
      <template #default>
        <el-button size="small" type="primary" @click="go('/ai-config')">去「AI 配置」填写 API Key</el-button>
      </template>
    </el-alert>

    <!-- 驾驶舱：总览 + 状态 + 数据链路 + 快捷入口 -->
    <section class="cockpit">
      <div class="cockpit-left">
        <div class="cockpit-kicker">{{ greeting }} · {{ todayText }}</div>
        <h2 class="cockpit-title">工作台概览</h2>
        <p class="cockpit-sub">需求分析 → 测试点 → 用例 → 执行，本地闭环管理测试资产。</p>
        <div class="cockpit-actions">
          <el-button class="cockpit-btn primary" @click="go('/documents')">
            <el-icon><Upload /></el-icon><span>上传文档</span>
          </el-button>
          <el-button class="cockpit-btn" @click="go('/requirements')">
            <el-icon><DataAnalysis /></el-icon><span>AI 需求分析</span>
          </el-button>
          <el-button class="cockpit-btn ghost" @click="go('/projects')">项目管理</el-button>
        </div>
      </div>
      <div class="cockpit-right">
        <div class="cockpit-meta">
          <span class="meta-dot" :class="{ warn: !aiConfigured }"></span>
          <span>{{ aiConfigured ? "AI 模型已配置" : "AI 模型未配置" }}</span>
          <span class="meta-sep"></span>
          <span>本地运行 127.0.0.1</span>
          <span class="meta-sep"></span>
          <span>运行中任务 {{ runningJobs.length }}</span>
        </div>
        <div class="cockpit-chain">
          <div
            v-for="(step, index) in pipeline"
            :key="step.label"
            class="chain-item"
            :class="{ active: index === activePipeIndex, done: step.value > 0 && index !== activePipeIndex }"
            role="button"
            tabindex="0"
            @click="go(step.route)"
            @keyup.enter="go(step.route)"
          >
            <span class="chain-mark">{{ step.value > 0 ? "✓" : index + 1 }}</span>
            <span class="chain-name">{{ step.label }}</span>
          </div>
        </div>
        <div class="cockpit-hint">{{ nextActions.length > 0 ? `建议下一步：${nextActions[0].label}` : "数据链路完整，待办已清空" }}</div>
      </div>
    </section>

    <!-- 指标 -->
    <section class="kpi-grid">
      <div
        v-for="card in cards"
        :key="card.label"
        class="kpi-card"
        role="button"
        tabindex="0"
        @click="go(card.route)"
        @keyup.enter="go(card.route)"
      >
        <div class="kpi-icon">
          <el-icon :size="18"><component :is="card.icon" /></el-icon>
        </div>
        <div class="kpi-body">
          <div class="kpi-label">{{ card.label }}</div>
          <div class="kpi-value">{{ card.value }}</div>
          <div class="kpi-sub">{{ card.sub }}</div>
        </div>
      </div>
    </section>

    <div class="main-grid">
      <div class="grid-col">
        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">下一步建议</span>
              <span class="panel-hint">{{ nextActions.length }} 条 · 按优先级排序</span>
            </div>
          </template>
          <div v-if="nextActions.length === 0" class="empty-text">当前没有阻塞项，状态很健康</div>
          <div v-else class="action-list">
            <div
              v-for="(action, index) in nextActions.slice(0, 4)"
              :key="action.label"
              class="action-row"
              :class="{ primary: index === 0 }"
              role="button"
              tabindex="0"
              @click="go(action.route)"
              @keyup.enter="go(action.route)"
            >
              <span class="action-index">{{ index + 1 }}</span>
              <span class="action-text">{{ action.label }}</span>
              <el-icon class="action-arrow"><ArrowRight /></el-icon>
            </div>
            <div v-if="nextActions.length > 4" class="panel-foot">还有 {{ nextActions.length - 4 }} 条建议，处理完当前项后自动更新</div>
          </div>
        </el-card>

        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">待办</span>
              <span class="panel-hint">共 {{ pendingTotal }} 项</span>
            </div>
          </template>
          <div class="todo-grid">
            <div
              v-for="todo in todos"
              :key="todo.label"
              class="todo-cell"
              :class="{ empty: todo.count === 0 }"
              role="button"
              tabindex="0"
              @click="todo.count > 0 && go(todo.route)"
              @keyup.enter="todo.count > 0 && go(todo.route)"
            >
              <div class="todo-label">{{ todo.label }}</div>
              <div class="todo-count">{{ todo.count }}</div>
              <div class="todo-foot">{{ todo.count > 0 ? "待处理" : "已清空" }}</div>
            </div>
          </div>
        </el-card>

        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">最近项目</span>
              <el-button link type="primary" size="small" @click="go('/projects')">全部项目</el-button>
            </div>
          </template>
          <el-table
            :data="projects.slice(0, 5)"
            size="small"
            class="project-table"
            @row-click="(row: any) => go(`/documents?projectId=${row.id}`)"
          >
            <el-table-column prop="name" label="项目" min-width="180" show-overflow-tooltip />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" effect="plain" :type="projectStatusTag(row.status)">{{ projectStatusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="documents" label="文档" width="70" />
            <el-table-column prop="requirements" label="需求" width="80" />
            <el-table-column prop="testpoints" label="测试点" width="80" />
            <el-table-column prop="testcases" label="用例" width="70" />
            <template #empty>
              <el-empty description="还没有项目，先去「项目管理」创建" :image-size="60" />
            </template>
          </el-table>
        </el-card>
      </div>

      <div class="grid-col">
        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">运行中任务</span>
              <span class="panel-hint" style="display: inline-flex; align-items: center; gap: 10px">
                <span>5 秒自动刷新</span>
                <!-- A4：手动刷新任务列表（可看到其他页面新发起的任务） -->
                <el-button link type="primary" size="small" :loading="jobsRefreshing" @click="refreshJobsNow">刷新</el-button>
              </span>
            </div>
          </template>
          <template v-if="runningJobs.length > 0">
            <div v-for="job in runningJobs" :key="job.id" class="job-row">
              <div class="job-head">
                <span class="job-name">{{ jobTypeLabel(job.type) }}</span>
                <span class="panel-hint">#{{ job.id }}</span>
              </div>
              <el-progress :percentage="job.progress ?? 0" :stroke-width="6" :show-text="false" />
              <div class="job-foot">
                <span class="panel-hint">{{ job.progress ?? 0 }}%</span>
                <el-button link type="primary" size="small" @click="go(jobRoute(job.type))">查看进度</el-button>
                <el-button v-if="!job.is_stalled" link type="warning" size="small" @click="cancelRunningJob(job)">取消</el-button>
              </div>
            </div>
          </template>
          <div v-else class="empty-text">暂无运行中的 AI 任务</div>
          <!-- A4：中断提示文案 + 按任务类型的恢复说明 -->
          <div v-if="stalledJobs.length > 0" class="stalled-text">
            <div>检测到任务可能已中断（可能原因：平台重启或任务进程异常退出）</div>
            <div v-for="job in stalledJobs" :key="job.id" class="stalled-row">
              #{{ job.id }} {{ jobTypeLabel(job.type) }} · {{ stalledRecoveryText(job.type) }}
            </div>
          </div>
        </el-card>

        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">最近执行</span>
              <el-button link type="primary" size="small" @click="go('/executions')">全部</el-button>
            </div>
          </template>
          <div v-if="recentExecutions.length > 0" class="exec-list">
            <div
              v-for="row in recentExecutions"
              :key="row.id"
              class="exec-row"
              role="button"
              tabindex="0"
              @click="go('/executions')"
              @keyup.enter="go('/executions')"
            >
              <div class="exec-left">
                <span class="status-dot" :class="executionDotClass(row.status)"></span>
                <div>
                  <div class="exec-title">执行 #{{ row.id }}</div>
                  <div class="panel-hint">{{ formatTimeAgo(row.started_at) }}</div>
                </div>
              </div>
              <div class="exec-right">
                <div class="exec-nums">
                  <span class="pass">{{ row.passed }}</span><span class="slash">/</span><span class="fail">{{ row.failed }}</span>
                </div>
                <div class="exec-bar">
                  <span class="bar-pass" :style="{ width: passRatio(row) }"></span>
                  <span class="bar-fail" :style="{ width: failRatio(row) }"></span>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="empty-text">暂无执行记录，先到「执行中心」跑一轮接口用例</div>
        </el-card>

        <el-card class="panel" shadow="never">
          <template #header>
            <div class="panel-head">
              <span class="panel-title">最近操作</span>
              <span class="panel-hint">操作与复核记录</span>
            </div>
          </template>
          <div v-if="recentActions.length > 0" class="timeline">
            <div v-for="item in recentActions.slice(0, 6)" :key="item.id" class="timeline-row">
              <span class="tl-dot" :class="actionDotClass(item.action)"></span>
              <div class="tl-body">
                <div class="tl-title">{{ targetTypeLabel(item.target_type) }} #{{ item.target_id }} · {{ actionLabel(item.action) }}</div>
                <div class="panel-hint">{{ reviewReasonLabel(item.reason) || "—" }} · {{ formatTimeAgo(item.created_at) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="empty-text">暂无复核/编辑记录</div>
        </el-card>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  ArrowRight,
  Bell,
  Clock,
  Collection,
  DataAnalysis,
  Document,
  Files,
  Folder,
  FolderOpened,
  Guide,
  Loading,
  Monitor,
  Tickets,
  Upload,
  VideoPlay,
  Warning,
} from "@element-plus/icons-vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, markRaw, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";

import { getAiConfig } from "@/api/ai";
import { documentsSummary } from "@/api/documents";
import { listExecutions, type ExecutionSummary } from "@/api/executions";
import { cancelJob, listJobs, type Job } from "@/api/jobs";
import { listProjects, type Project } from "@/api/projects";
import { clarificationSummary, listRequirements } from "@/api/requirements";
import { listReviewRecords, type ReviewRecordItem } from "@/api/reviews";
import { listTestcases } from "@/api/testcases";
import { listTestpoints } from "@/api/testpoints";
import { formatDateTime } from "@/utils/datetime";
import { executionStatusLabel, executionStatusType, projectStatusLabel, reviewReasonLabel } from "@/utils/labels";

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
// A4：中断任务明细（逐条给出按类型的恢复说明）
const stalledJobs = ref<Job[]>([]);
const jobsRefreshing = ref(false);
const recentExecutions = ref<ExecutionSummary[]>([]);
const allRecentExecutions = ref<ExecutionSummary[]>([]);
const executionTotal = ref(0);
const recentActions = ref<ReviewRecordItem[]>([]);
const docTypesByProject = ref<Record<number, string[]>>({});

// ---------------- 文案/时间 ----------------
const greeting = computed(() => {
  const hour = new Date().getHours();
  if (hour < 6) return "凌晨好";
  if (hour < 12) return "上午好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
});
const todayText = computed(() => {
  const date = new Date();
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${date.getMonth() + 1}月${date.getDate()}日 · 星期${weekdays[date.getDay()]}`;
});

function parseBackendDateTime(value: unknown): Date | null {
  if (value === null || value === undefined || value === "") return null;
  const text = String(value);
  const normalized = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(text) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? `${text}Z` : text;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}
function formatTimeAgo(value: unknown): string {
  const date = parseBackendDateTime(value);
  if (!date) return "—";
  const diff = Date.now() - date.getTime();
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return formatDateTime(value);
}

// ---------------- 指标 ----------------
const docsTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.documents || 0), 0));
const reqTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.requirements || 0), 0));
const tpTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.testpoints || 0), 0));
const caseTotal = computed(() => projects.value.reduce((sum, item) => sum + (item.testcases || 0), 0));
const activeProjects = computed(() => projects.value.filter((item) => item.status === "active").length);

const cards = computed(() => [
  {
    label: "项目",
    value: projects.value.length,
    sub: `${activeProjects.value} 个进行中 · 文档 ${docsTotal.value} 份`,
    route: "/projects",
    icon: markRaw(Folder),
    bg: "#eef4ff",
    color: "#3b82f6",
  },
  {
    label: "文档",
    value: docsTotal.value,
    sub: `覆盖 ${projects.value.length} 个项目`,
    route: "/documents",
    icon: markRaw(Files),
    bg: "#eef4ff",
    color: "#3b82f6",
  },
  {
    label: "需求",
    value: reqTotal.value,
    sub: pendingRequirements.value > 0 ? `待复核 ${pendingRequirements.value} 条` : "全部已处理",
    route: "/requirements",
    icon: markRaw(Document),
    bg: "#f3eeff",
    color: "#8b5cf6",
  },
  {
    label: "测试点",
    value: tpTotal.value,
    sub: pendingTestpoints.value > 0 ? `待复核 ${pendingTestpoints.value} 条` : "全部已处理",
    route: "/testpoints",
    icon: markRaw(Tickets),
    bg: "#ecfdf5",
    color: "#10b981",
  },
  {
    label: "用例",
    value: caseTotal.value,
    sub: pendingTestcases.value > 0 ? `待复核 ${pendingTestcases.value} 条` : `接口已通过 ${approvedApiCases.value} 条`,
    route: "/testcases",
    icon: markRaw(Collection),
    bg: "#fff7ed",
    color: "#f59e0b",
  },
]);

// ---------------- 数据链路进度 ----------------
const pipeline = computed(() => [
  { label: "文档", value: docsTotal.value, route: "/documents" },
  { label: "需求", value: reqTotal.value, route: "/requirements" },
  { label: "测试点", value: tpTotal.value, route: "/testpoints" },
  { label: "用例", value: caseTotal.value, route: "/testcases" },
  { label: "执行", value: executionTotal.value, route: "/executions" },
]);
// 高亮与「建议下一步」路由保持一致：用户看到的高亮就是当前该去的地方
const PIPE_ROUTE_INDEX: Record<string, number> = {
  "/documents": 0,
  "/requirements": 1,
  "/testpoints": 2,
  "/testcases": 3,
  "/executions": 4,
};
const activePipeIndex = computed(() => {
  const route = nextActions.value[0]?.route || "";
  return PIPE_ROUTE_INDEX[route.split("?")[0]] ?? -1;
});

// ---------------- 下一步建议 ----------------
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
    actions.push({ label: `处理 ${pendingClarifications.value} 条待澄清/质疑点`, route: "/requirements?project_id=0" });
  }
  if (pendingRequirements.value > 0) {
    actions.push({ label: `复核 ${pendingRequirements.value} 条待复核需求`, route: "/requirements?review_status=needs_review&project_id=0" });
  }
  if (reqTotal.value > 0 && tpTotal.value === 0) {
    actions.push({ label: "为需求生成测试点", route: "/testpoints?project_id=0" });
  }
  if (pendingTestpoints.value > 0) {
    actions.push({ label: `复核 ${pendingTestpoints.value} 条待复核测试点`, route: "/testpoints?review_status=needs_review&project_id=0" });
  }
  if (tpTotal.value > 0 && caseTotal.value === 0) {
    actions.push({ label: "由测试点生成功能用例", route: "/testpoints?project_id=0" });
  }
  if (pendingTestcases.value > 0) {
    actions.push({ label: `复核 ${pendingTestcases.value} 条待复核用例`, route: "/testcases?status=needs_review&project_id=0" });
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

const pendingTotal = computed(
  () =>
    pendingClarifications.value + pendingRequirements.value + pendingTestpoints.value + pendingTestcases.value,
);

const todos = computed(() => [
  { label: "待澄清质疑点", count: pendingClarifications.value, route: "/requirements?project_id=0", icon: markRaw(DataAnalysis) },
  { label: "待复核需求", count: pendingRequirements.value, route: "/requirements?review_status=needs_review&project_id=0", icon: markRaw(Document) },
  { label: "待复核测试点", count: pendingTestpoints.value, route: "/testpoints?review_status=needs_review&project_id=0", icon: markRaw(Tickets) },
  { label: "待复核用例", count: pendingTestcases.value, route: "/testcases?status=needs_review&project_id=0", icon: markRaw(Collection) },
]);

// ---------------- 展示辅助 ----------------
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
function projectStatusTag(status: string): "success" | "info" | "warning" | "danger" {
  if (status === "active") return "success";
  if (status === "archived") return "info";
  return "warning";
}
function executionDotClass(status: string): string {
  const map: Record<string, string> = { completed: "ok", running: "running", failed: "fail", pending: "pending" };
  return map[status] || "pending";
}
function actionDotClass(action: string): string {
  const map: Record<string, string> = { approve: "ok", reject: "fail", rollback: "info", merge: "info", delete: "muted" };
  return map[action] || "info";
}
function passRatio(row: ExecutionSummary): string {
  const total = (row.passed || 0) + (row.failed || 0);
  if (!total) return "0%";
  return `${Math.round(((row.passed || 0) * 100) / total)}%`;
}
function failRatio(row: ExecutionSummary): string {
  const total = (row.passed || 0) + (row.failed || 0);
  if (!total) return "0%";
  return `${Math.round(((row.failed || 0) * 100) / total)}%`;
}
function jobRoute(type: string): string {
  const map: Record<string, string> = {
    requirement_analysis: "/requirements",
    requirement_testpoint: "/requirements",
    functional_case: "/testcases",
    point_gen: "/documents",
    case_gen: "/documents",
    ambiguity_review: "/documents",
    consistency_review: "/documents",
  };
  return map[type] || "/requirements";
}

function jobTypeLabel(type: string): string {
  const map: Record<string, string> = {
    requirement_analysis: "需求分析",
    functional_case: "功能用例生成",
    point_gen: "接口测试点生成",
    case_gen: "接口用例生成",
    requirement_testpoint: "需求测试点生成",
    // A1：历史 ambiguity_review 任务标注旧版；新 consistency_review 任务显示「一致性分析」
    ambiguity_review: "歧义评审（旧版）",
    consistency_review: "一致性分析",
  };
  return map[type] || type;
}

/** A4：按任务类型给出中断恢复说明 */
function stalledRecoveryText(type: string): string {
  return type === "requirement_analysis" ? "可到需求页尝试断点恢复" : "可在状态与重试次数允许时重试";
}

async function cancelRunningJob(job: Job) {
  try {
    await ElMessageBox.confirm(`确认取消任务 #${job.id}（${jobTypeLabel(job.type)}）？已完成的子任务结果会保留。`, "取消任务确认", {
      type: "warning",
      confirmButtonText: "取消任务",
      cancelButtonText: "再想想",
    });
  } catch {
    return;
  }
  try {
    await cancelJob(job.id);
    ElMessage.info(`已请求取消任务 #${job.id}，将在当前步骤结束后生效`);
    await load();
  } catch {
    /* 全局拦截器已提示 */
  }
}

function go(path: string) {
  router.push(path);
}

// ---------------- 数据加载 ----------------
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
    const running = jobs.filter((job) => job.status === "running");
    runningJobs.value = running.filter((job) => !job.is_stalled);
    stalledJobs.value = running.filter((job) => job.is_stalled);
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

// A4：手动刷新（重新拉取任务列表，可看到其他页面新发起的任务）
async function fetchJobsState() {
  try {
    const jobs = await listJobs(10);
    const running = jobs.filter((job) => job.status === "running");
    runningJobs.value = running.filter((job) => !job.is_stalled);
    stalledJobs.value = running.filter((job) => job.is_stalled);
  } catch {
    /* 单次失败忽略，下一轮再试 */
  }
}

async function refreshJobs() {
  if (runningJobs.value.length === 0) return;
  await fetchJobsState();
}

async function refreshJobsNow() {
  if (jobsRefreshing.value) return;
  jobsRefreshing.value = true;
  try {
    await fetchJobsState();
  } finally {
    jobsRefreshing.value = false;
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
/* ---------- 驾驶舱 ---------- */
.cockpit {
  display: flex;
  gap: 32px;
  justify-content: space-between;
  padding: 26px 28px;
  margin-bottom: 18px;
  border-radius: 12px;
  background: linear-gradient(120deg, #1f2d3d 0%, #243b53 55%, #1e3a5f 100%);
  box-shadow: 0 10px 24px rgba(31, 45, 61, 0.18);
  color: #fff;
}
.cockpit-left {
  flex: 1 1 auto;
  min-width: 0;
}
.cockpit-kicker {
  font-size: 12px;
  letter-spacing: 0.3px;
  color: rgba(255, 255, 255, 0.62);
}
.cockpit-title {
  margin: 6px 0 0;
  font-size: 22px;
  line-height: 1.3;
  font-weight: 600;
  color: #fff;
}
.cockpit-sub {
  margin: 8px 0 18px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.72);
}
.cockpit-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.cockpit-actions :deep(.el-button) {
  height: 34px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(255, 255, 255, 0.24);
  color: #fff;
}
.cockpit-actions :deep(.el-button:hover) {
  background: rgba(255, 255, 255, 0.18);
  border-color: rgba(255, 255, 255, 0.36);
  color: #fff;
}
.cockpit-actions :deep(.el-button--primary) {
  background: #fff;
  border-color: #fff;
  color: #1f2d3d;
  font-weight: 500;
}
.cockpit-actions :deep(.el-button--primary:hover) {
  background: #eef4ff;
  border-color: #eef4ff;
  color: #1d4ed8;
}
.cockpit-actions :deep(.el-button .el-icon) {
  margin-right: 4px;
}
.cockpit-actions :deep(.el-button.is-text) {
  background: transparent;
  border-color: transparent;
  color: rgba(255, 255, 255, 0.85);
}
.cockpit-right {
  flex: 0 1 520px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 12px;
  min-width: 0;
}
.cockpit-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.7);
}
.meta-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #34d399;
  box-shadow: 0 0 0 3px rgba(52, 211, 153, 0.18);
}
.meta-dot.warn {
  background: #fbbf24;
  box-shadow: 0 0 0 3px rgba(251, 191, 36, 0.18);
}
.meta-sep {
  width: 1px;
  height: 10px;
  background: rgba(255, 255, 255, 0.2);
}
.cockpit-chain {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.chain-item {
  flex: 1 1 0;
  min-width: 64px;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.06);
  color: rgba(255, 255, 255, 0.82);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.16s ease;
}
.chain-item:hover {
  background: rgba(255, 255, 255, 0.14);
}
.chain-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex: none;
  font-size: 10px;
  border: 1px solid rgba(255, 255, 255, 0.36);
  border-radius: 50%;
}
.chain-item.done .chain-mark {
  background: #34d399;
  border-color: #34d399;
  color: #0f172a;
}
.chain-item.active {
  background: #fff;
  border-color: #fff;
  color: #1f2d3d;
  font-weight: 600;
}
.chain-item.active .chain-mark {
  background: #2563eb;
  border-color: #2563eb;
  color: #fff;
}
.cockpit-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.68);
}

/* ---------- 指标 ---------- */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 16px;
  margin-bottom: 18px;
}
.kpi-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 18px 20px;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 10px;
  cursor: pointer;
  transition: all 0.18s ease;
}
.kpi-card:hover {
  border-color: #c7d7ee;
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.06);
  transform: translateY(-1px);
}
.kpi-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  flex: none;
  border-radius: 10px;
  background: #eff6ff;
  color: #2563eb;
}
.kpi-body {
  min-width: 0;
}
.kpi-label {
  font-size: 13px;
  color: #606266;
}
.kpi-value {
  margin-top: 2px;
  font-size: 26px;
  line-height: 1.15;
  font-weight: 700;
  color: #1f2d3d;
  font-variant-numeric: tabular-nums;
}
.kpi-sub {
  margin-top: 2px;
  font-size: 12px;
  color: #909399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 主体两栏 ---------- */
.main-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(320px, 1fr);
  gap: 16px;
  align-items: start;
}
.grid-col {
  min-width: 0;
}
.panel {
  margin-bottom: 16px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.panel-title {
  font-size: 15px;
  font-weight: 600;
  color: #1f2d3d;
}
.panel-hint {
  font-size: 13px;
  font-weight: 400;
  color: #909399;
}
.panel-foot {
  margin-top: 10px;
  font-size: 12px;
  color: #909399;
  text-align: right;
}

/* 下一步建议 */
.action-list {
  display: flex;
  flex-direction: column;
}
.action-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 10px;
  font-size: 14px;
  color: #606266;
  border-bottom: 1px solid #f2f4f7;
  border-radius: 6px;
  cursor: pointer;
}
.action-row:last-of-type {
  border-bottom: none;
}
.action-row:hover {
  background: #f7f9fc;
}
.action-row.primary {
  background: #f5f9ff;
  color: #1d4ed8;
  font-weight: 500;
  border-bottom-color: transparent;
}
.action-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  flex: none;
  font-size: 12px;
  color: #909399;
  background: #f2f4f7;
  border-radius: 50%;
  font-variant-numeric: tabular-nums;
}
.action-row.primary .action-index {
  color: #1d4ed8;
  background: #dbeafe;
}
.action-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.action-arrow {
  margin-left: auto;
  color: #c0c4cc;
}

/* 待办 */
.todo-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.todo-cell {
  padding: 14px 16px;
  border-right: 1px solid #f0f2f5;
  border-radius: 6px;
  cursor: pointer;
}
.todo-cell:first-child {
  padding-left: 0;
}
.todo-cell:last-child {
  border-right: none;
}
.todo-cell:hover {
  background: #fafbfc;
}
.todo-cell.empty {
  cursor: default;
  opacity: 0.72;
}
.todo-label {
  font-size: 13px;
  color: #606266;
}
.todo-count {
  margin-top: 4px;
  font-size: 26px;
  line-height: 1.15;
  font-weight: 700;
  color: #1f2d3d;
  font-variant-numeric: tabular-nums;
}
.todo-cell.empty .todo-count {
  color: #c0c4cc;
}
.todo-foot {
  margin-top: 2px;
  font-size: 12px;
  color: #909399;
}
.todo-cell:not(.empty) .todo-foot {
  color: #e6a23c;
}

/* 最近项目 */
.project-table :deep(.el-table__row) {
  cursor: pointer;
}

/* 运行中任务 */
.job-row {
  padding: 10px 0;
  border-bottom: 1px solid #f2f4f7;
}
.job-row:last-child {
  border-bottom: none;
  padding-bottom: 0;
}
.job-row:first-child {
  padding-top: 0;
}
.job-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 13px;
  color: #606266;
}
.job-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
}

/* 空态/提示 */
.empty-text {
  padding: 14px 0;
  font-size: 13px;
  color: #909399;
  text-align: center;
}
.stalled-text {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #ebeef5;
  font-size: 12px;
  line-height: 1.7;
  color: #b45309;
}
.stalled-row {
  margin-top: 4px;
}

/* 最近执行 */
.exec-list {
  display: flex;
  flex-direction: column;
}
.exec-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 8px;
  border-bottom: 1px solid #f2f4f7;
  border-radius: 6px;
  cursor: pointer;
}
.exec-row:last-child {
  border-bottom: none;
}
.exec-row:hover {
  background: #f7f9fc;
}
.exec-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #c0c4cc;
  flex: none;
}
.status-dot.ok {
  background: #67c23a;
}
.status-dot.running {
  background: #e6a23c;
}
.status-dot.fail {
  background: #f56c6c;
}
.exec-title {
  font-size: 13px;
  color: #303133;
}
.exec-right {
  text-align: right;
}
.exec-nums {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.exec-nums .pass {
  color: #67c23a;
}
.exec-nums .slash {
  margin: 0 2px;
  color: #c0c4cc;
}
.exec-nums .fail {
  color: #f56c6c;
}
.exec-bar {
  display: flex;
  width: 90px;
  height: 4px;
  margin-top: 5px;
  overflow: hidden;
  background: #f0f2f5;
  border-radius: 2px;
}
.bar-pass {
  background: #67c23a;
}
.bar-fail {
  background: #f56c6c;
}

/* 最近操作 */
.timeline {
  display: flex;
  flex-direction: column;
}
.timeline-row {
  display: flex;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid #f2f4f7;
}
.timeline-row:last-child {
  border-bottom: none;
  padding-bottom: 0;
}
.timeline-row:first-child {
  padding-top: 0;
}
.tl-dot {
  width: 7px;
  height: 7px;
  margin-top: 5px;
  flex: none;
  border-radius: 50%;
  background: #c0c4cc;
}
.tl-dot.ok {
  background: #67c23a;
}
.tl-dot.fail {
  background: #f56c6c;
}
.tl-dot.info {
  background: #409eff;
}
.tl-dot.muted {
  background: #dcdfe6;
}
.tl-body {
  min-width: 0;
}
.tl-title {
  font-size: 13px;
  color: #303133;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1199px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .cockpit {
    flex-direction: column;
    gap: 20px;
  }
  .cockpit-right {
    flex: 1 1 auto;
  }
  .main-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 767px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .cockpit {
    padding: 20px;
  }
  .cockpit-title {
    font-size: 20px;
  }
  .todo-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .todo-cell:nth-child(2) {
    border-right: none;
  }
  .todo-cell:nth-child(-n + 2) {
    border-bottom: 1px solid #f0f2f5;
  }
}
</style>