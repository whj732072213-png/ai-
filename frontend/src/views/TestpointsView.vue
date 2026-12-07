<template>
  <div class="page">
    <div class="toolbar">
      <el-select v-model="projectId" placeholder="选择项目" style="width: 180px">
        <el-option label="全部项目" :value="0" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select
        v-model="requirementIds"
        placeholder="按需求筛选测试点（可搜索/多选）"
        multiple
        filterable
        collapse-tags
        collapse-tags-tooltip
        clearable
        style="width: 300px"
      >
        <el-option v-for="item in requirements" :key="item.id" :label="item.title" :value="item.id" />
      </el-select>
      <el-select v-model="reviewStatus" placeholder="复核状态" clearable style="width: 140px">
        <el-option label="草稿" value="draft" />
        <el-option label="待复核" value="needs_review" />
        <el-option label="已通过" value="approved" />
        <el-option label="已驳回" value="rejected" />
        <el-option label="AI 生成" value="generated" />
      </el-select>
      <el-button
        :type="reviewStatus === 'needs_review' ? 'warning' : 'default'"
        @click="togglePendingOnly"
      >
        {{ reviewStatus === 'needs_review' ? "仅看待复核 ✓" : "仅看待复核" }}
      </el-button>
      <el-select v-model="staleFilter" placeholder="数据状态" clearable style="width: 120px">
        <el-option label="生效中" :value="false" />
        <el-option label="仅已失效" :value="true" />
      </el-select>
      <el-button
        type="primary"
        :disabled="selection.length === 0"
        :loading="generatingCases || caseJobRunning"
        title="为勾选的测试点批量生成功能用例（已有生成任务进行中时不可重复提交）"
        @click="generateCases()"
      >
        批量生成功能用例
      </el-button>
      <el-button type="success" :disabled="selection.length === 0" @click="bulk('approve')">批量通过</el-button>
      <el-button type="warning" :disabled="selection.length === 0" @click="bulk('reject')">批量驳回</el-button>
      <el-button @click="loadPoints">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
    </div>

    <div class="toolbar">
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <span class="muted">已选 {{ selection.length }} 条</span>
    </div>
    <div v-if="reviewStatus === 'needs_review'" class="toolbar" style="margin: 4px 0">
      <span class="muted">
        当前仅显示「待复核」——AI 标注需人工确认的条目优先处理；点「仅看待复核 ✓」或清空复核状态查看全部。
      </span>
    </div>

    <el-card v-if="caseJobId !== null && caseJobStatus === 'running'" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin-bottom: 8px">
        <span>用例生成进度</span>
        <el-tag size="small" type="info">后台生成中</el-tag>
      </div>
      <el-progress :percentage="caseJobProgress" />
      <div class="muted" style="margin-top: 6px">
        测试点 {{ caseJobDone }}/{{ caseJobTotal }} · 已用时 {{ formatDuration(caseJobElapsedMs) }} · 预计剩余
        {{ caseJobEtaMs == null ? "估算中…" : `约 ${formatDuration(caseJobEtaMs)}` }}
      </div>
    </el-card>

    <el-table
      :data="points"
      v-loading="loading"
      size="small"
      max-height="calc(100vh - 330px)"
      @selection-change="(rows: any[]) => (selection = rows)"
    >
      <!-- B2 批量复核跳过失效：失效（stale）行不可勾选，批量通过/驳回不再误操作 -->
      <el-table-column type="selection" width="40" :selectable="(row: TestPoint) => !row.stale" />
      <el-table-column prop="id" label="ID" width="64" />
      <el-table-column prop="title" label="测试点" min-width="190" show-overflow-tooltip>
        <template #default="{ row }">
          <span>{{ row.title }}</span>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="module_name" label="模块" width="90" show-overflow-tooltip />
      <el-table-column label="类型" width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ categoryLabel(row.category) }}</template>
      </el-table-column>
      <el-table-column prop="priority" label="优先级" width="80" />
      <el-table-column label="可信度" width="90">
        <template #default="{ row }">
          <el-tooltip placement="top">
            <template #content>
              <div style="max-width: 320px">
                <div>{{ credibilityLevel(row).hint }}</div>
                <div class="muted" style="margin-top: 4px">下一步：{{ credibilityLevel(row).action }}</div>
              </div>
            </template>
            <el-tag size="small" :type="credibilityLevel(row).type">{{ credibilityLevel(row).label }}</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="复核" width="110">
        <template #default="{ row }">
          <el-tooltip
            :disabled="!row.review_reason"
            placement="top"
            :content="row.review_reason ? `待复核原因：${reviewReasonLabel(row.review_reason)}` : ''"
          >
            <el-tag
              size="small"
              :type="reviewTagType(row.review_status)"
              :style="row.review_reason ? 'cursor: help' : ''"
            >
              {{ reviewLabel(row.review_status) }}{{ row.review_reason ? " ⓘ" : "" }}
            </el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="来源" width="80">
        <template #default="{ row }">{{ sourceLabel(row.source) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="230" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <!-- P2-3：失效（stale）测试点不可发起用例生成（后端也会过滤），禁用并给出原因与指引 -->
          <el-tooltip
            :disabled="!row.stale"
            content="已失效测试点不会生成任何用例：请先在文档中心重新生成测试点，或查看失效原因"
            placement="top"
          >
            <span>
              <el-button
                link
                type="primary"
                :disabled="generatingCases || caseJobRunning || row.stale"
                @click="generateCases([row.id])"
                >生成用例</el-button
              >
            </span>
          </el-tooltip>
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :description="testpointEmptyText" :image-size="70">
          <el-button v-if="hasTestpointFilters" size="small" @click="clearTestpointFilters">清空筛选</el-button>
        </el-empty>
      </template>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      :page-sizes="[20, 50, 100]"
      layout="sizes, prev, pager, next, total"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="loadPoints"
      @size-change="onSizeChange"
    />

    <el-dialog v-model="editVisible" title="编辑测试点" width="560px">
      <el-form :model="editForm" label-width="90px">
        <el-form-item label="标题"><el-input v-model="editForm.title" /></el-form-item>
        <el-form-item label="模块"><el-input v-model="editForm.module_name" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="editForm.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="预期行为"><el-input v-model="editForm.expected_behavior" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="前置条件"><el-input v-model="editForm.preconditionsText" type="textarea" :rows="2" placeholder="每行一条" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="editForm.category" filterable allow-create default-first-option style="width: 180px">
            <el-option label="正向" value="positive" />
            <el-option label="负向" value="negative" />
            <el-option label="边界" value="boundary" />
            <el-option label="权限" value="permission" />
            <el-option label="状态流转" value="state" />
            <el-option label="幂等" value="idempotent" />
            <el-option label="业务" value="business" />
            <el-option label="鉴权" value="auth" />
            <el-option label="缺失" value="missing" />
            <el-option label="类型" value="type" />
            <el-option label="枚举" value="enum" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="editForm.priority" style="width: 120px">
            <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
          </el-select>
        </el-form-item>
        <el-form-item label="复核状态">
          <el-select v-model="editForm.review_status" style="width: 160px">
            <el-option label="草稿" value="draft" />
            <el-option label="待复核" value="needs_review" />
            <el-option label="已通过" value="approved" />
            <el-option label="已驳回" value="rejected" />
          </el-select>
        </el-form-item>
        <!-- B3 编辑补复核原因：仅「待复核」可编辑；其他状态已有原因只读展示、无原因隐藏 -->
        <el-form-item v-if="reviewReasonVisible" label="复核原因">
          <el-input
            v-if="reviewReasonEditable"
            v-model="editForm.review_reason"
            type="textarea"
            :rows="2"
            placeholder="例如：依据不足/规则未确认等，保存后展示在详情"
          />
          <span v-else class="muted">{{ reviewReasonLabel(editForm.review_reason) }}</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingEdit" @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="测试点详情" size="55%">
      <template v-if="detail">
        <div class="toolbar" style="margin-bottom: 8px">
          <el-button
            v-if="detail.review_status !== 'approved'"
            size="small"
            type="success"
            @click="quickReview('approve')"
          >
            通过并锁定
          </el-button>
          <el-button
            v-if="detail.review_status !== 'rejected'"
            size="small"
            type="danger"
            plain
            @click="quickReview('reject')"
          >
            驳回
          </el-button>
          <el-button size="small" @click="openEdit(detail)">编辑</el-button>
        </div>
        <el-descriptions :column="2" border size="small" label-width="100px" style="margin-bottom: 12px">
          <el-descriptions-item label="标题" :span="2">{{ detail.title }}</el-descriptions-item>
          <el-descriptions-item label="来源需求">{{ detail.requirement_title || "-" }}</el-descriptions-item>
          <el-descriptions-item label="模块">{{ detail.module_name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="类型">{{ categoryLabel(detail.category) }}</el-descriptions-item>
          <el-descriptions-item label="优先级">{{ detail.priority }}</el-descriptions-item>
          <el-descriptions-item label="来源">{{ (detail.sources || []).map(sourceLabel).join("、") || sourceLabel(detail.source) }}</el-descriptions-item>
          <el-descriptions-item label="依据类型">
            <el-tag size="small" :type="reasoningTagType(detail.reasoning_type)">
              {{ reasoningLabel(detail.reasoning_type) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="版本">v{{ detail.version ?? 1 }}</el-descriptions-item>
          <el-descriptions-item label="复核状态">
            <el-tag size="small" :type="reviewTagType(detail.review_status)">{{ reviewLabel(detail.review_status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="描述" :span="2">{{ detail.description || "-" }}</el-descriptions-item>
          <el-descriptions-item label="预期行为" :span="2">{{ detail.expected_behavior || "-" }}</el-descriptions-item>
          <el-descriptions-item label="前置条件" :span="2">
            {{ (detail.preconditions || []).join("；") || "-" }}
          </el-descriptions-item>
        </el-descriptions>

        <h4>关联业务规则</h4>
        <el-empty v-if="(detail.rule_refs || []).length === 0" description="未关联具体业务规则" :image-size="60" />
        <el-table v-else :data="detail.rule_refs" size="small">
          <el-table-column prop="name" label="规则" min-width="220" />
          <el-table-column label="依据" width="100">
            <template #default="{ row }">{{ row.explicit ? "明确" : "推断" }}</template>
          </el-table-column>
        </el-table>

        <h4>来源证据</h4>
        <el-empty v-if="(detail.evidence || []).length === 0" description="无证据（推断内容需人工确认）" :image-size="60" />
        <el-timeline v-else>
          <el-timeline-item v-for="(item, index) in detail.evidence" :key="index">
            <div>{{ item.quote }}</div>
            <div class="muted">{{ item.section || "-" }} 第{{ item.page ?? "-" }}页</div>
          </el-timeline-item>
        </el-timeline>
      </template>
    </el-drawer>

    <SampleReviewDialog v-model="sampleVisible" target-type="testpoint" :project-id="projectId" @open="onSampleOpen" />
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { getJob } from "@/api/jobs";
import { runQualityCheck } from "@/api/quality";
import { listProjects, type Project } from "@/api/projects";
import { listRequirements, type Requirement } from "@/api/requirements";
import {
  bulkDeleteTestpoints,
  bulkReviewTestpoints,
  deleteTestpoint,
  generateFunctionalCases,
  getTestpoint,
  listTestpoints,
  patchTestpoint,
  type TestPoint,
  type TestPointDetail,
} from "@/api/testpoints";
import {
  categoryLabel,
  credibilityLevel,
  reasoningLabel,
  reasoningTagType,
  reviewLabel,
  reviewReasonLabel,
  reviewTagType,
  sourceLabel,
} from "@/utils/labels";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";

const router = useRouter();
const route = useRoute();

const projects = ref<Project[]>([]);
const requirements = ref<Requirement[]>([]);
const projectId = ref<number | null>(null);
const requirementIds = ref<number[]>([]);
// 深链（requirement_id/requirement_ids）时展示全部，避免刚生成的草稿被默认待复核筛选挡住
const hasDeepLink = typeof route.query.requirement_id === "string" || typeof route.query.requirement_ids === "string";
const reviewStatus = ref(
  typeof route.query.review_status === "string" ? route.query.review_status : hasDeepLink ? "" : "needs_review",
);
const points = ref<TestPoint[]>([]);
const selection = ref<TestPoint[]>([]);
const page = ref(1);
const pageSize = ref(20);
const staleFilter = ref<boolean | null>(null);
const hasTestpointFilters = computed(
  () => Boolean(requirementIds.value.length || reviewStatus.value || staleFilter.value !== null || (projectId.value && projectId.value !== 0)),
);
const testpointEmptyText = computed(() =>
  hasTestpointFilters.value
    ? "当前筛选条件下没有测试点，可清空筛选后查看全部"
    : "暂无测试点：请前往「AI 需求分析」页按需求生成测试点",
);
function clearTestpointFilters() {
  projectId.value = 0;
  requirementIds.value = [];
  reviewStatus.value = "";
  staleFilter.value = null;
  page.value = 1;
  void loadPoints();
}
const total = ref(0);
// 路由状态初始化完成标记：首屏 hydration 期间禁止把默认项目/空 requirement_ids 写回 URL，
// 否则深链（?project_id=3&requirement_ids=2842）会被默认值覆盖丢失参数（DEF-014）。
const hydrated = ref(false);

const detailVisible = ref(false);
const sampleVisible = ref(false);

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}
const detail = ref<TestPointDetail | null>(null);
const loading = ref(false);
const generatingCases = ref(false);

const editVisible = ref(false);
const editForm = ref<any>({
  id: 0,
  title: "",
  expected_behavior: "",
  category: "",
  priority: "P1",
  review_status: "draft",
  review_reason: "",
});
// B3 复核原因展示/编辑规则：仅「待复核」可编辑；其他状态有原因时只读展示，无原因时隐藏
const reviewReasonEditable = computed(() => editForm.value.review_status === "needs_review");
const reviewReasonVisible = computed(() => reviewReasonEditable.value || Boolean(editForm.value.review_reason));

const caseJobId = ref<number | null>(null);
const caseJobStatus = ref("");
const caseJobRunning = computed(() => caseJobId.value !== null && caseJobStatus.value === "running");
const caseJobProgress = ref(0);
const caseJobDone = ref(0);
const caseJobTotal = ref(0);
const caseJobElapsedMs = ref<number | null>(null);
const caseJobEtaMs = ref<number | null>(null);
let casePollTimer: number | null = null;

function formatDuration(ms: number | null): string {
  if (ms == null || ms <= 0) return "0s";
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const minutes = Math.floor(totalSec / 60);
  const seconds = totalSec % 60;
  return `${minutes} 分 ${seconds} 秒`;
}

function stopCasePolling() {
  if (casePollTimer !== null) {
    clearInterval(casePollTimer);
    casePollTimer = null;
  }
}

function gotoTestcases(query: Record<string, string | number | undefined>) {
  router.push({ path: "/testcases", query });
}

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  const queryProjectId = route.query.project_id;
  if (queryProjectId !== undefined) {
    const value = Number(queryProjectId);
    projectId.value = value === 0 ? 0 : page.items.some((item) => item.id === value) ? value : page.items[0]?.id || null;
  } else {
    projectId.value = page.items[0]?.id || null;
  }
}

function initRequirementIdsFromQuery() {
  const raw = route.query.requirement_ids ?? route.query.requirement_id;
  if (typeof raw === "string" && raw.trim()) {
    requirementIds.value = raw
      .split(",")
      .map((item) => Number(item))
      .filter((item) => !Number.isNaN(item));
  } else {
    requirementIds.value = [];
  }
}

async function loadRequirements() {
  if (!projectId.value) {
    requirements.value = [];
    return;
  }
  try {
    const page = await listRequirements({ project_id: projectId.value, page: 1, size: 500 });
    requirements.value = page.items;
    if (requirementIds.value.length) {
      // 深链兜底：目标需求可能不在项目前 500 条下拉选项里，按 ids 单独补齐，避免筛选被清空
      const known = new Set(page.items.map((item) => item.id));
      const missing = requirementIds.value.filter((id) => !known.has(id));
      if (missing.length) {
        try {
          const extra = await listRequirements({ ids: missing.join(","), page: 1, size: 500 });
          requirements.value = [...page.items, ...extra.items];
        } catch {
          /* 补齐失败时保留已加载选项，不阻断列表 */
        }
      }
      const available = new Set(requirements.value.map((item) => item.id));
      requirementIds.value = requirementIds.value.filter((id) => available.has(id));
    }
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

// 列表请求序号：并发请求乱序返回时丢弃过期响应，避免旧结果覆盖新结果
let pointsReqSeq = 0;

function onSizeChange() {
  page.value = 1;
  void loadPoints();
}

async function loadPoints() {
  const seq = ++pointsReqSeq;
  loading.value = true;
  try {
    const result = await listTestpoints({
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      requirement_ids: requirementIds.value.length ? requirementIds.value.join(",") : undefined,
      review_status: reviewStatus.value || undefined,
      stale: staleFilter.value === null ? undefined : staleFilter.value,
      page: page.value,
      size: pageSize.value,
    });
    if (seq !== pointsReqSeq) {
      return;
    }
    points.value = result.items;
    total.value = result.total;
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    if (seq === pointsReqSeq) {
      loading.value = false;
    }
  }
}

function showCaseStats(stats: Record<string, any>, partial = false) {
  const parts = [`新增 ${stats.inserted || 0}，更新 ${stats.updated || 0}，跳过受保护 ${stats.skipped_protected || 0}`];
  if (stats.skipped_by_status) parts.push(`跳过（状态不允许）${stats.skipped_by_status}`);
  if (stats.failed) parts.push(`失败 ${stats.failed}`);
  if (stats.rules_total) {
    parts.push(`规则覆盖 ${stats.rules_covered}/${stats.rules_total}`);
    const uncovered = stats.uncovered_rules || [];
    if (uncovered.length) {
      const detail = uncovered
        .map((item: any) => `测试点 #${item.point_id} 未覆盖：${(item.rules || []).join("、")}`)
        .join("；");
      ElMessage.warning(`规则覆盖不足：${detail}`);
    }
  }
  const errors = stats.errors || [];
  if (errors.length) {
    const byCode: Record<string, string> = {};
    for (const item of errors) {
      byCode[item.error_code] = item.message;
    }
    for (const [code, message] of Object.entries(byCode)) {
      if (code === "llm_unavailable") ElMessage.warning(`模型不可用：${message}`);
      else if (code === "llm_invalid_output") ElMessage.warning(`模型输出校验失败：${message}`);
      else if (code === "point_rejected") ElMessage.info(`${message}（测试点 #${errors.find((e: any) => e.error_code === code)?.point_id}）`);
      else ElMessage.info(message);
    }
  }
  if (partial) {
    ElMessage.warning(`用例生成（部分失败）：${parts.join("；")}，请检查失败明细`);
  } else {
    ElMessage.success(`用例生成：${parts.join("；")}`);
  }
}

async function startCasePolling(jobId: number, query: Record<string, string | number | undefined>) {
  stopCasePolling();
  caseJobId.value = jobId;
  caseJobStatus.value = "running";
  caseJobProgress.value = 0;
  caseJobDone.value = 0;
  caseJobTotal.value = 0;
  caseJobElapsedMs.value = null;
  caseJobEtaMs.value = null;
  let consecutiveFailures = 0;
  let inFlight = false;
  casePollTimer = window.setInterval(async () => {
    if (inFlight) return;
    inFlight = true;
    try {
      const job = await getJob(jobId);
      consecutiveFailures = 0;
      caseJobStatus.value = job.status;
      caseJobProgress.value = job.progress ?? 0;
      const result = job.result || {};
      caseJobDone.value = result.done ?? result.chunks_done ?? 0;
      caseJobTotal.value = result.total ?? result.chunks_total ?? 0;
      caseJobElapsedMs.value = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      caseJobEtaMs.value = typeof result.eta_ms === "number" ? result.eta_ms : null;
      if (job.status === "running" && job.is_stalled) {
        stopCasePolling();
        caseJobStatus.value = "failed";
        ElMessage.error("用例生成任务已中断（后台进程可能已重启或平台被关闭），请重新生成");
        return;
      }
      if (job.status !== "running") {
        stopCasePolling();
        const stats = result;
        if (job.status === "failed") {
          ElMessage.error(`用例生成失败：${job.error || "未知错误"}`);
          return;
        }
        // P0 质量校验自动触发：功能用例生成完成后执行一次用例校验（幂等：同 job 只留一条记录）
        runQualityCheck({
          project_id: projectId.value || null,
          scope: "test_case",
          job_id: jobId,
          trigger: "auto",
        }).catch(() => {});
        if (job.status === "partial_succeeded") {
          showCaseStats(stats, true);
          try {
            await ElMessageBox.confirm(
              "功能用例已生成，但部分测试点失败，是否前往「测试用例管理」查看？",
              "生成完成（部分失败）",
              { type: "warning", confirmButtonText: "查看用例", cancelButtonText: "留在本页" },
            );
            gotoTestcases(query);
          } catch {
            /* 留在本页 */
          }
          return;
        }
        showCaseStats(stats);
        try {
          await ElMessageBox.confirm(
            "功能用例已生成，是否前往「测试用例管理」查看？",
            "生成完成",
            { type: "success", confirmButtonText: "查看用例", cancelButtonText: "留在本页" },
          );
          gotoTestcases(query);
        } catch {
          /* 留在本页 */
        }
      }
    } catch {
      // 连续失败达到阈值才停止轮询并提示，避免一次网络抖动就丢失生成结果
      consecutiveFailures += 1;
      if (consecutiveFailures >= 3) {
        stopCasePolling();
        caseJobStatus.value = "failed";
        ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
      }
    } finally {
      inFlight = false;
    }
  }, 2000);
}

/** docs/17 体验优化 D：详情快捷复核 + 连续复核流（审完自动跳本页下一条待复核） */
async function quickReview(action: "approve" | "reject") {
  if (!detail.value) return;
  const id = detail.value.id;
  const label = action === "approve" ? "通过" : "驳回";
  try {
    await ElMessageBox.confirm(
      `确认${label}该测试点？${action === "approve" ? "通过后将锁定，重新生成不会覆盖。" : "驳回后不会被重新生成覆盖。"}`,
      `复核测试点 #${id}`,
      { type: action === "approve" ? "success" : "warning", confirmButtonText: `确认${label}`, cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  await patchTestpoint(id, { review_status: action === "approve" ? "approved" : "rejected", reviewer: "ui" });
  ElMessage.success(`已${label}测试点 #${id}`);
  await loadPoints();
  const next = points.value.find((item) => item.id !== id && item.review_status === "needs_review");
  if (next) {
    await openDetail(next);
    return;
  }
  detailVisible.value = false;
  ElMessage.info("本页待复核测试点已处理完；点击刷新查看其余待复核（如有）");
}

/** docs/17 体验优化 B：默认减负视图——一键切换「仅看待复核 / 全部」 */
function togglePendingOnly() {
  reviewStatus.value = reviewStatus.value === "needs_review" ? "" : "needs_review";
}

/** docs/17 体验优化 B：生成前预期管理——会话内首次生成时说明「LLM 产出需人工复核」的机制 */
let genExpectationShown = false;

async function ensureGenerationExpectation() {
  if (genExpectationShown) return;
  try {
    await ElMessageBox.confirm(
      "AI 将生成功能用例：无依据 / 推断 / 覆盖不足的用例会被标记为「待复核」，需人工确认后才建议批量通过。",
      "生成前说明",
      { type: "info", confirmButtonText: "继续生成", cancelButtonText: "取消" },
    );
    genExpectationShown = true;
  } catch {
    throw new Error("cancelled");
  }
}

async function generateCases(ids?: number[]) {
  // 防重：生成任务可能持续数十秒，期间再次点击会重复提交（行内按钮原先无 loading，
  // 双击会起两个 job，test_case 无 (test_point_id, fingerprint) 唯一约束，存在重复落库风险）。
  if (generatingCases.value) return;
  // 防御：模板里若把方法名直接绑给事件（@click="generateCases"），Vue 会把
  // MouseEvent 当第一个参数传进来，请求体 test_point_ids 会变成对象 → 后端 422。
  // 只有真正的 id 数组才采信，否则回落到当前勾选行。
  const target = Array.isArray(ids) ? ids : selection.value.map((item) => item.id);
  if (target.length === 0) return;
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown) return;
  generatingCases.value = true;
  try {
    const result = await generateFunctionalCases(target);
    if (!result.job_id) {
      showCaseStats(result.stats || {});
      return;
    }
    const query: Record<string, string | number | undefined> = {
      project_id: projectId.value ?? undefined,
      case_type: "functional",
    };
    if (target.length === 1) {
      query.test_point_id = target[0];
    } else if (requirementIds.value.length === 1) {
      query.requirement_id = requirementIds.value[0];
    }
    await startCasePolling(result.job_id, query);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    generatingCases.value = false;
  }
}

async function openDetail(row: TestPoint) {
  detail.value = await getTestpoint(row.id);
  detailVisible.value = true;
}

function openEdit(row: TestPoint) {
  editForm.value = { ...row, preconditionsText: (row.preconditions || []).join("\n") };
  editVisible.value = true;
}

const savingEdit = ref(false);

async function saveEdit() {
  if (savingEdit.value) return;
  savingEdit.value = true;
  try {
    // B3 仅「待复核」状态随保存提交复核原因；其他状态不传该字段，避免清空已有原因
    const payload: Record<string, unknown> = {
      title: editForm.value.title,
      module_name: editForm.value.module_name,
      description: editForm.value.description,
      expected_behavior: editForm.value.expected_behavior,
      preconditions: (editForm.value.preconditionsText || "").split("\n").filter((line: string) => line.trim()),
      category: editForm.value.category,
      priority: editForm.value.priority,
      review_status: editForm.value.review_status,
      reviewer: "ui",
      reason: "manual edit",
    };
    if (reviewReasonEditable.value) {
      payload.review_reason = editForm.value.review_reason || "";
    }
    await patchTestpoint(editForm.value.id, payload);
    ElMessage.success("已保存");
    editVisible.value = false;
    await loadPoints();
    if (detailVisible.value && detail.value?.id === editForm.value.id) {
      detail.value = await getTestpoint(editForm.value.id);
    }
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    savingEdit.value = false;
  }
}

async function bulk(action: "approve" | "reject") {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    // 先预演：看清有多少条处于待复核（低可信）/ 已失效，再决定是否盖章
    const preview: any = await bulkReviewTestpoints({
      ids,
      action,
      reviewer: "ui",
      reason: action,
      dry_run: true,
    });
    const pending = Number(preview?.needs_review || 0);
    const stale = Number(preview?.stale || 0);
    const parts = [`${action === "approve" ? "通过" : "驳回"} ${preview?.affected ?? ids.length} 条`];
    if (pending > 0) parts.push(`其中 ${pending} 条处于「待复核」（依据不足或规则未确认）`);
    if (stale > 0) parts.push(`${stale} 条已失效`);
    if (action === "approve" && pending > 0) {
      parts.push("通过后会被锁定，重新生成不再覆盖，请确认已人工核对");
    }
    try {
      await ElMessageBox.confirm(`${parts.join("，")}。确认继续？`, "批量复核确认", {
        type: "warning",
        confirmButtonText: "确认",
        cancelButtonText: "取消",
      });
    } catch {
      return;
    }
    // B2 成功提示改用后端返回的实际 affected 与 skipped：「通过/驳回 N 条，跳过失效 M 条」
    const result: any = await bulkReviewTestpoints({ ids, action, reviewer: "ui", reason: action });
    const affected = Number(result?.affected ?? 0);
    const skipped = Number(result?.skipped ?? 0);
    const label = action === "approve" ? "通过" : "驳回";
    ElMessage.success(`${label} ${affected} 条，跳过失效 ${skipped} 条`);
    selection.value = [];
    await loadPoints();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function bulkRemove() {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    const preview = await bulkDeleteTestpoints(ids, false);
    const affected = preview.affected || {};
    try {
      await ElMessageBox.confirm(
        `将删除 ${affected.testpoints_removed ?? ids.length} 条测试点，影响用例 ${affected.cases_removed ?? 0}（整链软删除）。确认？`,
        "批量删除确认",
        { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
    await bulkDeleteTestpoints(ids, true);
    ElMessage.success("已删除");
    selection.value = [];
    await loadPoints();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function remove(row: TestPoint) {
  let affected: Record<string, number> = {};
  try {
    const preview = await deleteTestpoint(row.id, false);
    affected = (preview.affected as Record<string, number>) || {};
  } catch {
    return;
  }
  const detail =
    `将删除测试点「${row.title}」，同时整链软删除其用例 ${affected.cases ?? 0} 条` +
    "（含已复核资产，行数据不物理删除）。确认？";
  try {
    await ElMessageBox.confirm(detail, "删除确认", { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" });
  } catch {
    return;
  }
  try {
    await deleteTestpoint(row.id, true);
    ElMessage.success("已删除");
    await loadPoints();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

watch(projectId, async () => {
  page.value = 1;
  await loadRequirements();
  await loadPoints();
});
watch(requirementIds, () => {
  page.value = 1;
  loadPoints();
});
watch(staleFilter, () => {
  page.value = 1;
  void loadPoints();
});
watch(reviewStatus, () => {
  page.value = 1;
  loadPoints();
});

watch([projectId, requirementIds, reviewStatus], () => {
  if (!hydrated.value) return;
  const query: Record<string, string> = {};
  if (projectId.value !== null) {
    query.project_id = String(projectId.value);
  }
  if (requirementIds.value.length) {
    query.requirement_ids = requirementIds.value.join(",");
  }
  if (reviewStatus.value) {
    query.review_status = reviewStatus.value;
  }
  const current = route.query;
  const same =
    (current.project_id ?? undefined) === query.project_id &&
    (current.requirement_ids ?? undefined) === query.requirement_ids &&
    (current.review_status ?? undefined) === query.review_status;
  if (!same) {
    router.replace({ query });
  }
});

watch(
  () => route.query,
  () => {
    const q = route.query;
    let nextProject: number | null = null;
    if (q.project_id !== undefined) {
      const value = Number(q.project_id);
      nextProject = value === 0 ? 0 : projects.value.some((item) => item.id === value) ? value : projectId.value;
    }
    if (nextProject !== projectId.value) {
      projectId.value = nextProject;
    }
    const nextReviewStatus = typeof q.review_status === "string" ? q.review_status : "";
    if (nextReviewStatus !== reviewStatus.value) {
      reviewStatus.value = nextReviewStatus;
    }
    const rawIds = q.requirement_ids ?? q.requirement_id;
    const nextIds =
      typeof rawIds === "string" && rawIds.trim()
        ? rawIds.split(",").map((item) => Number(item)).filter((item) => !Number.isNaN(item))
        : [];
    const sameIds =
      nextIds.length === requirementIds.value.length && nextIds.every((id, index) => id === requirementIds.value[index]);
    if (!sameIds) {
      const canApply =
        nextIds.length === 0 ||
        (!projectId.value || projectId.value === 0
          ? nextIds.every((id) => !Number.isNaN(id))
          : nextIds.every((id) => requirements.value.some((item) => item.id === id)));
      if (canApply) {
        requirementIds.value = nextIds;
      }
    }
  },
);

onMounted(async () => {
  initRequirementIdsFromQuery();
  await loadProjects();
  await loadRequirements();
  await loadPoints();
  // hydration 完成后才允许 state→URL 回写，避免深链参数被默认值覆盖
  hydrated.value = true;
});

onUnmounted(() => {
  stopCasePolling();
});
</script>
