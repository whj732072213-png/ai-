<template>
  <div class="page">
    <el-tabs v-model="activeTab">
      <el-tab-pane label="评测概览" name="overview">
        <el-row :gutter="16">
          <el-col :span="6" v-for="card in overviewCards" :key="card.label">
            <el-card shadow="never">
              <el-statistic :title="card.label" :value="card.value" />
            </el-card>
          </el-col>
        </el-row>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>最近评测任务</template>
          <el-empty v-if="runs.length === 0" description="当前还没有评测记录。你可以选择一个项目中的测试用例生成批次，创建第一次 AI 质量评测。" />
          <el-table v-else :data="runs" v-loading="loading" size="small" @row-click="(row: any) => openRun(row)">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="total_samples" label="样本数" width="80" />
            <el-table-column label="进度" width="150">
              <template #default="{ row }">
                <el-progress :percentage="row.progress ?? 0" :status="row.status === 'failed' ? 'exception' : undefined" />
              </template>
            </el-table-column>
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button link type="primary" @click.stop="openRun(row)">查看</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>本版本评测说明</template>
          <div class="muted">
            第一版仅评测<strong>功能测试用例</strong>的规则型质量：结构完整性、需求/测试点关联、预期结果可验证性、重复用例、需求追溯。
            评测是<strong>只读</strong>的，不会修改正式用例；分数不可计算时显示「未计算/无基准」，不默认给 0 分或 100 分。
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="评测任务" name="tasks">
        <div class="toolbar">
          <el-select v-model="projectId" placeholder="选择项目" style="width: 220px">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
          <el-button type="primary" @click="openCreate">创建评测任务</el-button>
          <el-button @click="loadRuns">刷新</el-button>
        </div>
        <el-table :data="runs" v-loading="loading" size="small">
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
          <el-table-column label="来源" width="150">
            <template #default="{ row }">{{ sourceLabel(row.source_type) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="total_samples" label="样本数" width="80" />
          <el-table-column prop="failed_samples" label="失败" width="70" />
          <el-table-column label="操作" width="200">
            <template #default="{ row }">
              <el-button v-if="row.status === 'pending'" link type="primary" :loading="executingId === row.id" @click="execute(row)">执行评测</el-button>
              <el-button v-if="row.status === 'completed'" link type="primary" @click="openReport(row)">查看报告</el-button>
              <el-button link type="primary" @click="openRun(row)">详情</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-model:current-page="runsPage"
          v-model:page-size="runsSize"
          :total="runsListTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          size="small"
          style="margin-top: 8px; justify-content: flex-end"
          @current-change="loadRuns"
          @size-change="loadRuns"
        />
      </el-tab-pane>

      <el-tab-pane label="评测报告" name="report" :disabled="!currentRun">
        <template v-if="currentRun">
          <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="任务">{{ currentRun.name }}</el-descriptions-item>
            <el-descriptions-item label="状态">{{ statusLabel(currentRun.status) }}</el-descriptions-item>
            <el-descriptions-item label="样本">{{ currentRun.total_samples }}</el-descriptions-item>
            <el-descriptions-item label="失败">{{ currentRun.failed_samples }}</el-descriptions-item>
            <el-descriptions-item label="跳过">{{ currentRun.skipped_samples }}</el-descriptions-item>
            <el-descriptions-item label="错误">{{ currentRun.error_message || "无" }}</el-descriptions-item>
          </el-descriptions>

          <h4>指标明细（分子/分母/口径）</h4>
          <el-table :data="metricRows" size="small">
            <el-table-column prop="label" label="指标" width="180" />
            <el-table-column prop="numerator" label="通过/命中" width="100" />
            <el-table-column prop="denominator" label="参与样本" width="100" />
            <el-table-column label="结果" min-width="160">
              <template #default="{ row }">{{ row.text }}</template>
            </el-table-column>
          </el-table>

          <h4 style="margin-top: 16px">问题分布</h4>
          <el-empty v-if="issueRows.length === 0" description="无问题样本" :image-size="60" />
          <el-table v-else :data="issueRows" size="small">
            <el-table-column prop="code" label="问题类型" min-width="220" />
            <el-table-column prop="count" label="数量" width="90" />
          </el-table>

          <h4 style="margin-top: 16px">样本结果</h4>
          <div class="toolbar">
            <el-select v-model="sampleFilter" placeholder="结果状态" clearable size="small" style="width: 160px">
              <el-option label="通过" value="passed" />
              <el-option label="待复核" value="needs_review" />
              <el-option label="失败" value="failed" />
              <el-option label="跳过" value="skipped" />
            </el-select>
            <el-button size="small" @click="loadSamples">刷新</el-button>
          </div>
          <el-table :data="samples" size="small">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column label="用例标题" min-width="200" show-overflow-tooltip>
              <template #default="{ row }">{{ row.target_snapshot?.name || row.target_ref }}</template>
            </el-table-column>
            <el-table-column label="结果" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusType(row.overall_status)">{{ sampleStatusLabel(row.overall_status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="问题" min-width="200">
              <template #default="{ row }">{{ (row.issue_codes || []).map(issueCodeLabel).join("、") || "-" }}</template>
            </el-table-column>
            <el-table-column label="复核" width="90">
              <template #default="{ row }">{{ humanReviewStatusLabel(row.human_review_status) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="openSample(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-if="sampleTotal > sampleSize"
            v-model:current-page="samplePage"
            v-model:page-size="sampleSize"
            :total="sampleTotal"
            layout="prev, pager, next, total"
            style="margin-top: 8px; justify-content: flex-end"
            @current-change="loadSamples"
            @size-change="loadSamples"
          />
        </template>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="createVisible" title="创建评测任务" width="620px">
      <el-form :model="createForm" label-width="110px">
        <el-form-item label="项目" required>
          <el-select v-model="createForm.project_id" style="width: 100%">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="评测来源" required>
          <el-radio-group v-model="createForm.source_type">
            <el-radio value="generation_batch">生成批次</el-radio>
            <el-radio value="requirement">按需求</el-radio>
            <el-radio value="manual_selection">手动选择用例</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'generation_batch'" label="生成批次">
          <el-select v-model="createForm.batch_id" placeholder="选择生成批次" clearable style="width: 100%">
            <el-option v-for="item in batches" :key="item.id" :label="`批次 #${item.id} · ${item.sample_count} 条`" :value="item.id" />
          </el-select>
          <div v-if="batches.length === 0" class="muted" style="width: 100%; line-height: 1.6">
            该项目暂无功能用例生成批次（历史用例可能未关联批次），可改用「按需求」或「手动选择用例」。
          </div>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'requirement'" label="需求">
          <el-select v-model="createForm.source_ref" placeholder="选择需求" clearable style="width: 100%">
            <el-option v-for="item in requirements" :key="item.id" :label="item.title" :value="`requirement:${item.id}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'manual_selection'" label="选择用例">
          <el-select v-model="createForm.case_ids" multiple filterable style="width: 100%" placeholder="仅显示未删除、未失效的功能用例">
            <el-option v-for="item in functionalCases" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="评测指标">
          <el-checkbox-group v-model="createForm.metrics_list">
            <el-checkbox value="structure_completeness">结构完整性</el-checkbox>
            <el-checkbox value="association">需求/测试点关联</el-checkbox>
            <el-checkbox value="expected_verifiability">预期结果可验证</el-checkbox>
            <el-checkbox value="duplicate_detection">重复用例</el-checkbox>
            <el-checkbox value="traceability">需求追溯</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="任务名称">
          <el-input v-model="createForm.name" placeholder="留空自动生成" />
        </el-form-item>
      </el-form>
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 8px">
        规则评测不调用大模型、不产生费用；评测仅读取样本，不会修改正式用例；结果保存在本地数据库。
      </el-alert>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate(true)">创建并执行</el-button>
        <el-button :loading="creating" @click="submitCreate(false)">仅创建</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="sampleVisible" title="样本详情" size="55%">
      <template v-if="currentSample">
        <el-descriptions :column="2" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="用例标题" :span="2">{{ currentSample.target_snapshot?.name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="结果" :span="2">{{ sampleStatusLabel(currentSample.overall_status) }}</el-descriptions-item>
          <el-descriptions-item label="步骤" :span="2">{{ (currentSample.target_snapshot?.steps || []).join(" → ") || "-" }}</el-descriptions-item>
          <el-descriptions-item label="预期结果" :span="2">{{ currentSample.target_snapshot?.expected_result || "-" }}</el-descriptions-item>
        </el-descriptions>
        <h4>规则结果</h4>
        <el-table :data="ruleRows" size="small">
          <el-table-column prop="label" label="指标" width="180" />
          <el-table-column label="结果" width="110">
            <template #default="{ row }">{{ sampleStatusLabel(row.status) }}</template>
          </el-table-column>
          <el-table-column prop="issues" label="问题" min-width="200" />
        </el-table>
        <h4 style="margin-top: 16px">人工复核（仅修改评测记录，不改正式用例）</h4>
        <el-radio-group v-model="reviewForm.human_review_status" style="margin-bottom: 8px">
          <el-radio value="approved">认可结论</el-radio>
          <el-radio value="misreport">标记误报</el-radio>
          <el-radio value="missed_report">标记漏报</el-radio>
          <el-radio value="needs_info">需补充需求信息</el-radio>
        </el-radio-group>
        <el-input v-model="reviewForm.note" type="textarea" :rows="2" placeholder="备注（可选）" style="margin-bottom: 8px" />
        <el-button type="primary" size="small" @click="submitReview">保存复核</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";

import {
  createEvaluationRun,
  evaluationOverview,
  executeEvaluationRun,
  getEvaluationReport,
  getEvaluationRun,
  listEvaluationBatches,
  listEvaluationRuns,
  listEvaluationSamples,
  reviewEvaluationSample,
  type EvaluationRunSummary,
  type EvaluationSample,
} from "@/api/evaluations";
import { listProjects, type Project } from "@/api/projects";
import { listRequirements } from "@/api/requirements";
import { listTestcases } from "@/api/testcases";
import { humanReviewStatusLabel, issueCodeLabel } from "@/utils/labels";

const activeTab = ref("overview");
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const requirements = ref<any[]>([]);
const functionalCases = ref<any[]>([]);
const batches = ref<{ id: number; sample_count: number; started_at: string | null }[]>([]);
const runs = ref<EvaluationRunSummary[]>([]);
const loading = ref(false);
const creating = ref(false);
const executingId = ref<number | null>(null);
const runsPage = ref(1);
const runsSize = ref(20);
const runsListTotal = ref(0);
const createVisible = ref(false);
const currentRun = ref<EvaluationRunSummary | null>(null);
const samples = ref<EvaluationSample[]>([]);
const sampleFilter = ref("");
const samplePage = ref(1);
const sampleSize = ref(20);
const sampleTotal = ref(0);
const sampleVisible = ref(false);
const currentSample = ref<EvaluationSample | null>(null);
const reviewForm = ref({ human_review_status: "approved", note: "" });
const issueDistribution = ref<Record<string, number>>({});

const createForm = ref<any>({
  project_id: null,
  source_type: "generation_batch",
  source_ref: "",
  batch_id: null,
  case_ids: [],
  metrics_list: ["structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability"],
  name: "",
});

const overviewCards = computed(() => [
  { label: "累计评测任务", value: runs.value.length ? runsTotal.value : 0 },
  { label: "累计样本", value: totalSamples.value },
  { label: "最近任务状态", value: latestStatus.value },
]);
const runsTotal = ref(0);
const totalSamples = ref(0);
const latestStatus = ref("-");

const METRIC_LABELS: Record<string, string> = {
  structure_completeness: "结构完整率",
  association: "需求/测试点关联率",
  expected_verifiability: "预期结果可验证性",
  traceability: "需求追溯率",
  duplicate_detection: "重复用例率",
};

function statusLabel(status: string): string {
  const map: Record<string, string> = { pending: "待执行", running: "执行中", completed: "已完成", failed: "失败" };
  return map[status] || status;
}
function statusTagType(status: string): string {
  const map: Record<string, string> = { pending: "info", running: "warning", completed: "success", failed: "danger" };
  return map[status] || "info";
}
function sourceLabel(source: string): string {
  const map: Record<string, string> = { generation_batch: "生成批次", requirement: "按需求", manual_selection: "手动选择" };
  return map[source] || source;
}
function sampleStatusLabel(status: string): string {
  const map: Record<string, string> = { passed: "通过", needs_review: "待复核", failed: "失败", skipped: "跳过" };
  return map[status] || status;
}
function sampleStatusType(status: string): string {
  const map: Record<string, string> = { passed: "success", needs_review: "warning", failed: "danger", skipped: "info" };
  return map[status] || "info";
}

const metricRows = computed(() => {
  const summary = currentRun.value?.metric_summary || {};
  const rows: any[] = [];
  for (const [code, label] of Object.entries(METRIC_LABELS)) {
    const item = summary[code];
    if (!item) continue;
    if (code === "expected_verifiability") {
      rows.push({
        label,
        numerator: item.passed_count ?? "-",
        denominator: item.denominator ?? "-",
        text: `明确通过 ${item.passed_count} · 可疑 ${item.vague_count} · 明确失败 ${item.failed_count}（值=${item.value ?? "未计算"}%）`,
      });
    } else {
      rows.push({
        label,
        numerator: item.numerator ?? "-",
        denominator: item.denominator ?? "-",
        text: item.value == null ? "无可评测样本" : `${item.value}%`,
      });
    }
  }
  return rows;
});

const issueRows = computed(() =>
  Object.entries(issueDistribution.value)
    .map(([code, count]) => ({ code: issueCodeLabel(code), count }))
    .sort((a, b) => b.count - a.count),
);

const ruleRows = computed(() => {
  const results = currentSample.value?.rule_results || {};
  const rows: any[] = [];
  for (const [code, label] of Object.entries(METRIC_LABELS)) {
    const item = results[code];
    if (!item || typeof item === "boolean") continue;
    rows.push({
      label,
      status: sampleStatusLabel(item.status),
      issues: (item.issues || []).map((issue: string) => issueCodeLabel(issue)).join("、") || "-",
    });
  }
  if (results.duplicate_candidate) {
    rows.push({ label: "重复用例", status: "重复候选", issues: "与同任务其他样本内容完全相同" });
  }
  return rows;
});

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  projectId.value = page.items[0]?.id || null;
}

async function loadRuns() {
  loading.value = true;
  try {
    const page = await listEvaluationRuns({
      project_id: projectId.value || undefined,
      page: runsPage.value,
      size: runsSize.value,
    });
    runs.value = page.items;
    runsListTotal.value = page.total;
    const overview = await evaluationOverview(projectId.value || undefined);
    runsTotal.value = overview.total_runs;
    totalSamples.value = overview.total_samples;
    latestStatus.value = overview.latest_run ? statusLabel(overview.latest_run.status) : "-";
  } finally {
    loading.value = false;
  }
}

let pollTimer: number | null = null;
let pollInFlight = false;
let pollFailures = 0;

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function startPolling(runId: number) {
  stopPolling();
  pollFailures = 0;
  pollTimer = window.setInterval(async () => {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const run = await getEvaluationRun(runId);
      pollFailures = 0;
      const index = runs.value.findIndex((item) => item.id === runId);
      if (index >= 0) {
        runs.value[index] = { ...runs.value[index], ...run };
      }
      if (run.status !== "running") {
        stopPolling();
        if (run.status === "completed") {
          ElMessage.success(`评测完成：${run.total_samples} 条样本，失败 ${run.failed_samples} 条`);
        } else if (run.status === "failed") {
          ElMessage.error(`评测失败：${run.error_message || "未知错误"}`);
        }
        await loadRuns();
      }
    } catch {
      pollFailures += 1;
      if (pollFailures >= 3) {
        stopPolling();
        ElMessage.warning("评测进度拉取连续失败，请手动刷新");
      }
    } finally {
      pollInFlight = false;
    }
  }, 2000);
}

async function loadRequirements() {
  if (!createForm.value.project_id) {
    requirements.value = [];
    return;
  }
  const page = await listRequirements({ project_id: createForm.value.project_id, page: 1, size: 500 });
  requirements.value = page.items;
}

async function loadBatches() {
  if (!createForm.value.project_id) {
    batches.value = [];
    return;
  }
  batches.value = await listEvaluationBatches(createForm.value.project_id);
}

async function loadFunctionalCases() {
  if (!createForm.value.project_id) {
    functionalCases.value = [];
    return;
  }
  const page = await listTestcases({ project_id: createForm.value.project_id, case_type: "functional", page: 1, size: 500 });
  functionalCases.value = page.items;
}

function openCreate() {
  createForm.value = {
    project_id: projectId.value,
    source_type: "generation_batch",
    source_ref: "",
    batch_id: null,
    case_ids: [],
    metrics_list: ["structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability"],
    name: "",
  };
  createVisible.value = true;
  loadBatches();
  loadRequirements();
  loadFunctionalCases();
}

async function submitCreate(executeAfter = false) {
  if (!createForm.value.project_id) {
    ElMessage.warning("请选择项目");
    return;
  }
  const metrics: Record<string, boolean> = {};
  for (const code of ["structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability"]) {
    metrics[code] = createForm.value.metrics_list.includes(code);
  }
  creating.value = true;
  try {
    const run = await createEvaluationRun({
      project_id: createForm.value.project_id,
      source_type: createForm.value.source_type,
      source_ref:
        createForm.value.source_type === "generation_batch"
          ? createForm.value.batch_id
            ? `generation_batch:${createForm.value.batch_id}`
            : undefined
          : createForm.value.source_ref || undefined,
      case_ids: createForm.value.case_ids,
      metrics,
      name: createForm.value.name,
    });
    ElMessage.success(`任务已创建：${run.total_samples} 条样本${executeAfter ? "，开始执行" : ""}`);
    createVisible.value = false;
    projectId.value = createForm.value.project_id;
    if (executeAfter) {
      await execute(run);
    }
    await loadRuns();
  } finally {
    creating.value = false;
  }
}

async function execute(row: EvaluationRunSummary) {
  if (executingId.value !== null) return;
  executingId.value = row.id;
  try {
    await executeEvaluationRun(row.id);
    ElMessage.success("评测已开始（后台执行）");
    await startPolling(row.id);
  } catch {
    /* 拦截器已提示 */
  } finally {
    executingId.value = null;
  }
}

async function openRun(row: EvaluationRunSummary) {
  currentRun.value = await getEvaluationReport(row.id);
  issueDistribution.value = (currentRun.value as any).issue_distribution || {};
  activeTab.value = "report";
  await loadSamples();
}

async function openReport(row: EvaluationRunSummary) {
  await openRun(row);
}

async function loadSamples() {
  if (!currentRun.value) return;
  const page = await listEvaluationSamples(currentRun.value.id, {
    overall_status: sampleFilter.value || undefined,
    page: samplePage.value,
    size: sampleSize.value,
  });
  samples.value = page.items;
  sampleTotal.value = page.total;
}

function openSample(row: EvaluationSample) {
  currentSample.value = row;
  reviewForm.value = { human_review_status: row.human_review_status || "approved", note: row.human_review_note || "" };
  sampleVisible.value = true;
}

async function submitReview() {
  if (!currentSample.value || !currentRun.value) return;
  await reviewEvaluationSample(currentRun.value.id, currentSample.value.id, reviewForm.value);
  ElMessage.success("复核已保存");
  sampleVisible.value = false;
  await loadSamples();
}

watch(projectId, () => {
  runsPage.value = 1;
  void loadRuns();
});
watch(sampleFilter, () => {
  samplePage.value = 1;
  void loadSamples();
});

onMounted(async () => {
  await loadProjects();
  await loadRuns();
});

onUnmounted(() => {
  stopPolling();
});
</script>
