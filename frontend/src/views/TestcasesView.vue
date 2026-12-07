<template>
  <div class="page">
    <div class="toolbar">
      <el-select v-model="projectId" placeholder="选择项目" style="width: 180px">
        <el-option label="全部项目" :value="0" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="caseType" placeholder="类型" style="width: 150px">
        <el-option label="全部" value="" />
        <el-option label="功能用例" value="functional" />
        <el-option label="接口用例" value="api" />
      </el-select>
      <el-select v-model="requirementId" placeholder="来源需求" clearable style="width: 200px">
        <el-option v-for="item in requirements" :key="item.id" :label="item.title" :value="item.id" />
      </el-select>
      <el-select v-model="status" placeholder="复核状态" clearable style="width: 140px">
        <el-option label="草稿" value="draft" />
        <el-option label="待复核" value="needs_review" />
        <el-option label="已通过" value="approved" />
        <el-option label="已驳回" value="rejected" />
        <el-option label="AI 生成" value="generated" />
      </el-select>
      <el-button :type="status === 'needs_review' ? 'warning' : 'default'" @click="togglePendingOnly">
        {{ status === "needs_review" ? "仅看待复核 ✓" : "仅看待复核" }}
      </el-button>
      <el-select v-model="staleFilter" placeholder="数据状态" clearable style="width: 120px">
        <el-option label="仅已失效" :value="1" />
        <el-option label="生效中" :value="0" />
      </el-select>
      <el-button @click="loadCases">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
      <el-button type="success" :loading="exporting" @click="exportExcel">导出 Excel（已通过）</el-button>
      <el-tag v-if="testPointId" closable size="small" type="info" @close="clearTestPointFilter">
        仅测试点 #{{ testPointId }} 的用例
      </el-tag>
    </div>

    <div class="toolbar">
      <el-button size="small" :disabled="selection.length === 0" @click="bulk('approve')">批量通过</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulk('reject')">批量驳回</el-button>
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <span class="muted">已选 {{ selection.length }} 条</span>
    </div>
    <div v-if="status === 'needs_review'" class="toolbar" style="margin: 4px 0">
      <span class="muted">
        当前仅显示「待复核」——AI 标注需人工确认的条目优先处理；点「仅看待复核 ✓」或清空复核状态查看全部。
      </span>
    </div>

    <el-table :data="cases" v-loading="loading" size="small" @selection-change="(rows: any[]) => (selection = rows)">
      <el-table-column type="selection" width="44" />
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="name" label="用例标题" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          <span>{{ row.name }}</span>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="用例类型" width="100">
        <template #default="{ row }">{{ caseTypeLabel(row.case_type) }}</template>
      </el-table-column>
      <el-table-column prop="module_name" label="模块" width="110" />
      <el-table-column prop="level" label="优先级" width="70" />
      <el-table-column label="可信度" width="100">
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
      <el-table-column label="复核" width="150">
        <template #default="{ row }">
          <el-tag size="small" :type="reviewTagType(row.status)">{{ reviewLabel(row.status) }}</el-tag>
          <!-- A7 列表「已锁定」标记：锁定后重新生成不会覆盖 -->
          <el-tooltip v-if="row.locked" content="重新生成不会覆盖" placement="top">
            <el-tag size="small" type="success" effect="plain" style="margin-left: 4px">已锁定</el-tag>
          </el-tooltip>
          <el-tooltip v-if="row.review_reason" :content="reviewReasonLabel(row.review_reason)" placement="top">
            <el-tag size="small" type="warning" style="margin-left: 4px">原因</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="测试场景" width="100">
        <template #default="{ row }">{{ scenarioTypeLabel(row.scenario_type) }}</template>
      </el-table-column>
      <el-table-column prop="version" label="版本" width="60" />
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <!-- A8 列表空态加「清空筛选」（参考 TestpointsView 空态实现） -->
        <el-empty :description="emptyText" :image-size="70">
          <el-button v-if="hasFilters" size="small" @click="clearFilters">清空筛选</el-button>
        </el-empty>
      </template>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      layout="prev, pager, next, total"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="loadCases"
    />

    <el-drawer v-model="detailVisible" title="用例详情与编辑" size="60%">
      <template v-if="detail">
        <el-descriptions :column="2" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="来源需求">{{ detail.requirement_title || "-" }}</el-descriptions-item>
          <el-descriptions-item label="来源测试点">{{ detail.testpoint_title || "-" }}</el-descriptions-item>
          <el-descriptions-item label="场景类型">{{ scenarioTypeLabel(detail.scenario_type) }}</el-descriptions-item>
          <el-descriptions-item label="依据类型">
            <el-tooltip :content="reasoningHint(detail.reasoning_type)" placement="top">
              <el-tag size="small" :type="reasoningTagType(detail.reasoning_type)">
                {{ reasoningLabel(detail.reasoning_type) }}
              </el-tag>
            </el-tooltip>
          </el-descriptions-item>
          <el-descriptions-item label="待复核原因">{{ reviewReasonLabel(detail.review_reason) }}</el-descriptions-item>
          <el-descriptions-item label="复核状态">
            <el-tag size="small" :type="reviewTagType(detail.status)">{{ reviewLabel(detail.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="模块">{{ detail.module_name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="保护状态">
            {{ detail.locked ? "已锁定（重新生成不覆盖）" : detail.manual_edited ? "人工编辑" : "无" }}
          </el-descriptions-item>
        </el-descriptions>

        <template v-if="(detail.rule_refs || []).length">
          <h4>依据业务规则</h4>
          <el-tag v-for="ref in detail.rule_refs" :key="ref.rule_id" size="small" style="margin-right: 6px">
            {{ ref.name }}{{ ref.explicit ? "" : "（推断）" }}
          </el-tag>
        </template>

        <template v-if="(detail.evidence || []).length">
          <h4>来源证据</h4>
          <el-timeline>
            <el-timeline-item v-for="(item, index) in detail.evidence" :key="index">
              <div>{{ item.quote }}</div>
              <div class="muted">{{ item.section || "未标注章节" }}</div>
            </el-timeline-item>
          </el-timeline>
        </template>

        <template v-if="(detail.quality_issues || []).length">
          <h4>质量提示</h4>
          <el-alert
            v-for="(issue, index) in detail.quality_issues"
            :key="index"
            :title="issue"
            type="warning"
            show-icon
            :closable="false"
            style="margin-bottom: 6px"
          />
        </template>

        <!-- V1.0.0 收尾修复（UI 走查 P2-1）：接口用例详情展示请求与断言，保证断言来源可读 -->
        <template v-if="detail.case_type === 'api'">
          <h4>接口请求</h4>
          <el-descriptions :column="2" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="方法">{{ requestOf(detail).method || "-" }}</el-descriptions-item>
            <el-descriptions-item label="路径">{{ requestOf(detail).path || "-" }}</el-descriptions-item>
            <el-descriptions-item label="路径参数">{{ jsonText(requestOf(detail).path_params) }}</el-descriptions-item>
            <el-descriptions-item label="Query">{{ jsonText(requestOf(detail).query) }}</el-descriptions-item>
            <el-descriptions-item label="Headers">{{ jsonText(requestOf(detail).headers) }}</el-descriptions-item>
            <el-descriptions-item label="请求体">{{ jsonText(requestOf(detail).body) }}</el-descriptions-item>
          </el-descriptions>
          <h4>断言（{{ (detail.assertions || []).length }}）</h4>
          <el-table :data="detail.assertions || []" size="small" style="margin-bottom: 12px">
            <el-table-column prop="type" label="类型" width="140" />
            <el-table-column prop="path" label="路径" min-width="140">
              <template #default="{ row }">{{ row.path || "-" }}</template>
            </el-table-column>
            <el-table-column label="期望值" min-width="220">
              <template #default="{ row }">{{ expectText(row.expect) }}</template>
            </el-table-column>
          </el-table>
        </template>
      </template>
      <el-form :model="editForm" label-width="100px">
        <el-form-item label="标题"><el-input v-model="editForm.name" /></el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="editForm.level" style="width: 120px">
            <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
          </el-select>
        </el-form-item>
        <el-form-item label="前置条件">
          <el-input v-model="editForm.preconditionsText" type="textarea" :rows="2" placeholder="每行一条" />
        </el-form-item>
        <el-form-item label="测试步骤">
          <el-input v-model="editForm.stepsText" type="textarea" :rows="4" placeholder="每行一步" />
        </el-form-item>
        <el-form-item label="测试数据">
          <el-input v-model="editForm.testDataText" type="textarea" :rows="3" placeholder='JSON，例如 {"name":"张三"}' />
        </el-form-item>
        <el-form-item label="预期结果">
          <el-input v-model="editForm.expected_result" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="savingEdit" @click="saveEdit">保存修改</el-button>
        </el-form-item>
      </el-form>

      <h4>版本历史（{{ versions.length }}）</h4>
      <el-table :data="versions" size="small" max-height="320">
        <el-table-column prop="version" label="版本" width="60" />
        <el-table-column label="来源" width="100">
          <template #default="{ row }">{{ changeSourceLabel(row.change_source) }}</template>
        </el-table-column>
        <el-table-column label="原因" min-width="160">
          <template #default="{ row }">{{ versionReasonLabel(row.reason) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button
              link
              type="warning"
              :disabled="!detail || row.version === (detail as any).version"
              @click="rollbackTo(row.version)"
            >
              回滚
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="detail" class="toolbar" style="margin-top: 16px">
        <el-button
          type="success"
          :disabled="detail.status === 'approved'"
          :title="detail.status === 'approved' ? '已通过（已锁定，重新生成不覆盖）' : '通过后锁定，重新生成不会覆盖'"
          @click="reviewDetail('approve')"
        >
          {{ detail.status === "approved" ? "已通过" : "通过并锁定" }}
        </el-button>
        <el-button
          type="warning"
          :disabled="detail.status === 'rejected'"
          :title="detail.status === 'rejected' ? '已驳回' : '驳回后不会被重新生成覆盖'"
          @click="reviewDetail('reject')"
        >
          {{ detail.status === "rejected" ? "已驳回" : "驳回" }}
        </el-button>
        <span class="muted">修改用例内容会自动回到草稿并重新复核</span>
      </div>
    </el-drawer>

    <SampleReviewDialog v-model="sampleVisible" target-type="testcase" :project-id="projectId" @open="onSampleOpen" />
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { listProjects, type Project } from "@/api/projects";
import { listRequirements, type Requirement } from "@/api/requirements";
import {
  bulkDeleteTestcases,
  bulkReviewTestcases,
  listCaseVersions,
  rollbackCase,
  deleteTestcase,
  exportTestcasesExcelStream,
  getTestcase,
  listTestcases,
  patchTestcase,
  type TestCase,
  type TestCaseDetail,
} from "@/api/testcases";
import {
  caseTypeLabel,
  changeSourceLabel,
  credibilityLevel,
  reasoningHint,
  reasoningLabel,
  reasoningTagType,
  reviewLabel,
  reviewReasonLabel,
  reviewTagType,
  scenarioTypeLabel,
  versionReasonLabel,
} from "@/utils/labels";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";
import { listTestpoints } from "@/api/testpoints";

const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);

function resolveCaseType(query: Record<string, unknown>): string {
  // 深链带 case_type 时按 URL 取值；否则默认为空 = 显示全部（含接口用例）
  if (query.case_type !== undefined) {
    return typeof query.case_type === "string" ? query.case_type : "";
  }
  return "";
}

const caseType = ref(resolveCaseType(route.query as Record<string, unknown>));
// 深链（test_point_id/requirement_id）时展示全部，避免刚生成的草稿被默认待复核筛选挡住
const hasDeepLink = typeof route.query.test_point_id === "string" || typeof route.query.requirement_id === "string";
const status = ref((route.query.status as string) || (hasDeepLink ? "" : "needs_review"));
const staleFilter = ref<number | null>(null);
const requirementId = ref<number | null>(route.query.requirement_id ? Number(route.query.requirement_id) : null);
const testPointId = ref<number | null>(route.query.test_point_id ? Number(route.query.test_point_id) : null);
const requirements = ref<Requirement[]>([]);
const cases = ref<TestCase[]>([]);
const selection = ref<TestCase[]>([]);
const loading = ref(false);
const exporting = ref(false);
const page = ref(1);
const pageSize = ref(20);
const total = ref(0);
const detailVisible = ref(false);
const sampleVisible = ref(false);

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}
const editForm = ref<any>({
  id: 0,
  name: "",
  level: "P1",
  preconditionsText: "",
  stepsText: "",
  testDataText: "{}",
  expected_result: "",
});

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  const q = route.query.project_id;
  if (q !== undefined) {
    const value = Number(q);
    projectId.value = value === 0 ? 0 : page.items.some((item) => item.id === value) ? value : page.items[0]?.id || null;
  } else {
    projectId.value = page.items[0]?.id || null;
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
    if (requirementId.value && !page.items.some((item) => item.id === requirementId.value)) {
      // 深链兜底：目标需求可能不在项目前 500 条下拉选项里，按 ids 单独补齐
      try {
        const extra = await listRequirements({ ids: String(requirementId.value), page: 1, size: 500 });
        if (extra.items.length) {
          requirements.value = [...page.items, ...extra.items];
        } else {
          requirementId.value = null;
        }
      } catch {
        /* 补齐失败时保留 requirement_id，筛选仍然生效 */
      }
    }
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

// 列表请求序号：并发请求乱序返回时，丢弃过期响应，避免旧结果覆盖新结果
let casesReqSeq = 0;

/** docs/17 体验优化 B：默认减负视图——一键切换「仅看待复核 / 全部」 */
function togglePendingOnly() {
  status.value = status.value === "needs_review" ? "" : "needs_review";
}

async function loadCases() {
  const seq = ++casesReqSeq;
  loading.value = true;
  try {
    const result = await listTestcases({
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      test_point_id: testPointId.value || undefined,
      requirement_id: requirementId.value || undefined,
      case_type: caseType.value || undefined,
      status: status.value || undefined,
      stale: staleFilter.value === null ? undefined : staleFilter.value === 1,
      page: page.value,
      size: pageSize.value,
    });
    if (seq !== casesReqSeq) {
      return;
    }
    cases.value = result.items;
    total.value = result.total;
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    if (seq === casesReqSeq) {
      loading.value = false;
    }
  }
}

// 切换项目后原测试点过滤可能已不属于新项目，校验归属以免跨项目串数据
async function validateTestPointFilter() {
  if (!testPointId.value || projectId.value === null || projectId.value === 0) {
    return;
  }
  try {
    const page = await listTestpoints({ project_id: projectId.value, page: 1, size: 500 });
    if (!page.items.some((item) => item.id === testPointId.value)) {
      testPointId.value = null;
    }
  } catch {
    /* 校验失败时保持原过滤，由列表请求体现实际情况 */
  }
}

function clearTestPointFilter() {
  testPointId.value = null;
  loadCases();
}

// A8 空态「清空筛选」：任一筛选条件生效时显示入口；清空后回到全部
const hasFilters = computed(
  () =>
    Boolean(
      caseType.value ||
        status.value ||
        requirementId.value ||
        testPointId.value ||
        staleFilter.value !== null ||
        (projectId.value !== null && projectId.value !== 0),
    ),
);
const emptyText = computed(() =>
  hasFilters.value
    ? "当前筛选条件下没有用例，可清空筛选后查看全部"
    : "暂无用例：在「测试点管理」选择测试点生成功能用例",
);
function clearFilters() {
  projectId.value = 0;
  caseType.value = "";
  status.value = "";
  requirementId.value = null;
  testPointId.value = null;
  staleFilter.value = null;
  page.value = 1;
  loadCases();
}

const detail = ref<TestCaseDetail | null>(null);

function requestOf(item: TestCaseDetail): Record<string, unknown> {
  return (item.request || {}) as Record<string, unknown>;
}
function jsonText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
function expectText(value: unknown): string {
  if (value === null || value === undefined) return "-";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
const versions = ref<any[]>([]);

async function rollbackTo(version: number) {
  if (!detail.value) return;
  try {
    await ElMessageBox.confirm(
      `回滚到版本 v${version}？当前内容将被替换为该版本快照（回滚会生成一条新版本记录）。`,
      "回滚确认",
      { type: "warning", confirmButtonText: "回滚", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await rollbackCase(detail.value.id, version);
    ElMessage.success(`已回滚到 v${version}`);
    const row = { id: detail.value.id } as TestCase;
    await openDetail(row);
    await loadCases();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function openDetail(row: TestCase) {
  const data = await getTestcase(row.id);
  detail.value = data;
  versions.value = await listCaseVersions(row.id);  editForm.value = {
    id: data.id,
    name: data.name,
    level: data.level,
    preconditionsText: (data.preconditions || []).join("\n"),
    stepsText: (data.steps || []).join("\n"),
    testDataText: JSON.stringify(data.test_data || {}, null, 2),
    expected_result: data.expected_result || "",
  };
  detailVisible.value = true;
}

const savingEdit = ref(false);

async function saveEdit() {
  if (savingEdit.value) return;
  // A7 已通过用例编辑保存前提示：保存后回到草稿、锁定保留、需重新复核；取消则不保存
  if (detail.value?.status === "approved") {
    try {
      await ElMessageBox.confirm(
        "该用例已通过复核：保存后将回到草稿，锁定保留，需重新复核。确认保存？",
        "保存修改确认",
        { type: "warning", confirmButtonText: "继续保存", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  let testData: any = {};
  try {
    testData = JSON.parse(editForm.value.testDataText || "{}");
  } catch {
    ElMessage.error("测试数据不是合法 JSON");
    return;
  }
  savingEdit.value = true;
  try {
    await patchTestcase(editForm.value.id, {
      name: editForm.value.name,
      level: editForm.value.level,
      preconditions: editForm.value.preconditionsText.split("\n").filter((line: string) => line.trim()),
      steps: editForm.value.stepsText.split("\n").filter((line: string) => line.trim()),
      test_data: testData,
      expected_result: editForm.value.expected_result,
      reviewer: "ui",
      reason: "manual edit",
    });
    ElMessage.success("已保存");
    detailVisible.value = false;
    await loadCases();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    savingEdit.value = false;
  }
}

async function reviewDetail(action: "approve" | "reject") {
  if (!detail.value) return;
  const id = detail.value.id;
  // A7 单条复核确认：通过/驳回的后果文案区分说明（行内无复核入口，仅详情抽屉两按钮适用）
  try {
    await ElMessageBox.confirm(
      action === "approve"
        ? "通过将锁定该用例，重新生成不会覆盖。确认通过？"
        : "驳回不锁定，但该用例仍受保护（重新生成不会覆盖）。确认驳回？",
      `复核用例 #${id}`,
      {
        type: action === "approve" ? "success" : "warning",
        confirmButtonText: action === "approve" ? "确认通过" : "确认驳回",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }
  try {
    await bulkReviewTestcases({ ids: [id], action, reviewer: "ui", reason: action });
    detail.value.status = action === "approve" ? "approved" : "rejected";
    ElMessage.success(action === "approve" ? "已通过" : "已驳回");
    await loadCases();
    // docs/17 体验优化 D：连续复核流——审完自动跳本页下一条待复核
    const next = cases.value.find((item) => item.id !== id && item.status === "needs_review");
    if (next) {
      await openDetail(next);
      return;
    }
    detailVisible.value = false;
    ElMessage.info("本页待复核用例已处理完；点击刷新查看其余待复核（如有）");
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function bulk(action: "approve" | "reject") {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    // 先预演：看清有多少条待复核/已失效，再决定是否盖章
    const preview: any = await bulkReviewTestcases({
      ids,
      action,
      reviewer: "ui",
      reason: action,
      dry_run: true,
    });
    const pending = Number(preview?.needs_review || 0);
    const stale = Number(preview?.stale || 0);
    const parts = [`${action === "approve" ? "通过" : "驳回"} ${preview?.affected ?? ids.length} 条`];
    if (pending > 0) parts.push(`其中 ${pending} 条处于「待复核」`);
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
    await bulkReviewTestcases({ ids, action, reviewer: "ui", reason: action });
    ElMessage.success(`已${action === "approve" ? "通过" : "驳回"} ${ids.length} 条`);
    selection.value = [];
    await loadCases();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function bulkRemove() {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    const preview = await bulkDeleteTestcases(ids, false);
    const affected = preview.affected || {};
    try {
      await ElMessageBox.confirm(
        `将删除 ${affected.cases_removed ?? ids.length} 条用例（软删除）。确认？`,
        "批量删除确认",
        { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
    await bulkDeleteTestcases(ids, true);
    ElMessage.success("已删除");
    selection.value = [];
    await loadCases();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function remove(row: TestCase) {
  try {
    await ElMessageBox.confirm(`删除用例「${row.name}」？（行数据不物理删除，列表中不再显示）`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await deleteTestcase(row.id, true);
    ElMessage.success("已删除");
    await loadCases();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

// B4 导出范围确认 + 附件流下载：确认后把当前列表筛选作为参数传给导出，
// 始终排除已失效与已删除用例；文件名从 Content-Disposition 解析，计数取自响应头
async function exportExcel() {
  if (projectId.value === null) return;
  const scopeParts: string[] = [];
  const projectName =
    projectId.value === 0
      ? "全部项目"
      : projects.value.find((item) => item.id === projectId.value)?.name || `#${projectId.value}`;
  scopeParts.push(`项目：${projectName}`);
  scopeParts.push(`用例类型：${caseType.value ? caseTypeLabel(caseType.value) : "全部"}`);
  if (requirementId.value) {
    const req = requirements.value.find((item) => item.id === requirementId.value);
    scopeParts.push(`来源需求：${req ? req.title : `#${requirementId.value}`}`);
  }
  if (testPointId.value) {
    scopeParts.push(`测试点：#${testPointId.value}`);
  }
  try {
    await ElMessageBox.confirm(
      `复核状态：已通过。当前筛选条件：${scopeParts.join("；")}。始终排除已失效与已删除用例，失效数量将在结果中提示。确认导出？`,
      "导出范围确认",
      { type: "info", confirmButtonText: "导出", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  exporting.value = true;
  try {
    const result = await exportTestcasesExcelStream({
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      requirement_id: requirementId.value || undefined,
      test_point_id: testPointId.value || undefined,
      case_type: caseType.value || undefined,
    });
    const filename = result.filename || `testcases-${Date.now()}.xlsx`;
    const url = URL.createObjectURL(result.blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    if (result.count !== null) {
      const skippedText = result.skipped !== null ? `，跳过失效 ${result.skipped} 条` : "";
      ElMessage.success(`导出 ${result.count} 条${skippedText}`);
    } else {
      // 后端未提供 X-Export-Count 时只提示导出完成
      ElMessage.success("导出完成");
    }
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    exporting.value = false;
  }
}

watch([projectId, caseType, status, requirementId, testPointId], () => {
  page.value = 1;
  loadCases();
});
// A8 失效筛选切换时重置页码到 1，避免停留在空页
watch(staleFilter, () => {
  page.value = 1;
  loadCases();
});
watch(projectId, async () => {
  // 项目切换后由 loadRequirements 校验：需求不属于新项目才清空（不清掉深链带来的 requirement_id）
  await loadRequirements();
  await validateTestPointFilter();
});

watch([projectId, caseType, status, requirementId, testPointId], () => {
  const query: Record<string, string> = {};
  if (projectId.value !== null) {
    query.project_id = String(projectId.value);
  }
  if (caseType.value) {
    query.case_type = caseType.value;
  }
  if (status.value) {
    query.status = status.value;
  }
  if (requirementId.value) {
    query.requirement_id = String(requirementId.value);
  }
  if (testPointId.value) {
    query.test_point_id = String(testPointId.value);
  }
  const current = route.query;
  const same =
    (current.project_id ?? undefined) === query.project_id &&
    (current.case_type ?? undefined) === query.case_type &&
    (current.status ?? undefined) === query.status &&
    (current.requirement_id ?? undefined) === query.requirement_id &&
    (current.test_point_id ?? undefined) === query.test_point_id;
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
    const nextCaseType = resolveCaseType(q as Record<string, unknown>);
    if (nextCaseType !== caseType.value) {
      caseType.value = nextCaseType;
    }
    const nextStatus = typeof q.status === "string" ? q.status : "";
    if (nextStatus !== status.value) {
      status.value = nextStatus;
    }
    // URL 里带了 requirement_id 就应用；若不属于新项目，projectId watcher 的 loadRequirements 会校验并清空
    const nextRequirement = q.requirement_id !== undefined ? Number(q.requirement_id) : null;
    if (nextRequirement !== requirementId.value) {
      requirementId.value = nextRequirement;
    }
    const nextTestPoint = q.test_point_id !== undefined ? Number(q.test_point_id) : null;
    if (nextTestPoint !== testPointId.value) {
      testPointId.value = nextTestPoint;
    }
  },
);

onMounted(async () => {
  // projectId 由 loadProjects 赋值会触发 watch(projectId) → loadRequirements + loadCases；
  // 只在 projectId 未变化（无项目）时兜底加载，避免首屏双请求
  const before = projectId.value;
  await loadProjects();
  if (projectId.value === before) {
    await loadRequirements();
    await loadCases();
  }
});
</script>
