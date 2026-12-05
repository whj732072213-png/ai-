<template>
  <div class="page">
    <div class="toolbar">
      <el-select v-model="projectId" placeholder="选择项目（可空=全部）" clearable style="width: 240px">
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="scope" style="width: 160px">
        <el-option label="全部资产" value="all" />
        <el-option label="仅需求" value="requirement" />
        <el-option label="仅测试点" value="test_point" />
        <el-option label="仅测试用例" value="test_case" />
      </el-select>
      <el-button type="primary" :loading="checking" @click="runCheck">执行质量检查</el-button>
      <el-button @click="loadReports">刷新</el-button>
      <span class="muted">确定性规则校验（无 LLM 调用）；每次检查独立留存历史记录</span>
    </div>

    <el-alert
      v-if="current"
      :title="`总体检查状态：${statusLabel(current.status)}（${current.failed_count} 个阻断 · ${current.warning_count} 个警告 · ${current.passed_count} 个通过）`"
      :type="current.status === 'failed' ? 'error' : current.status === 'warning' ? 'warning' : 'success'"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <el-row v-if="current" :gutter="12" style="margin-bottom: 12px">
      <el-col :span="6" v-for="section in sectionCards" :key="section.key">
        <el-card shadow="never">
          <div class="muted">{{ section.label }}</div>
          <div style="font-size: 22px; font-weight: 600">
            {{ section.score === null || section.score === undefined ? "未计算" : section.score }}
          </div>
          <div class="muted">
            通过 {{ section.passed }} · 警告 {{ section.warning }} · 阻断 {{ section.failed }}
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row v-if="current" :gutter="12" style="margin-bottom: 12px">
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>关联率（仅数据关联情况，不代表业务测试覆盖率）</template>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="需求→测试点">
              {{ linkStats.req_rate === null || linkStats.req_rate === undefined ? "无数据" : `${linkStats.req_rate}%` }}
              （{{ linkStats.req_linked ?? 0 }}/{{ linkStats.req_total ?? 0 }}）
            </el-descriptions-item>
            <el-descriptions-item label="测试点→用例">
              {{ linkStats.point_rate === null || linkStats.point_rate === undefined ? "无数据" : `${linkStats.point_rate}%` }}
              （{{ linkStats.point_linked ?? 0 }}/{{ linkStats.point_total ?? 0 }}）
            </el-descriptions-item>
            <el-descriptions-item label="接口链未覆盖（不在本次范围）">
              测试点 {{ linkStats.api_chain_points_excluded ?? 0 }} · 用例 {{ linkStats.api_chain_cases_excluded ?? 0 }}
            </el-descriptions-item>
          </el-descriptions>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>
            疑似遗漏（按需求）<span class="muted"> · 共 {{ missedIssues.length }} 条</span>
          </template>
          <el-empty v-if="missedIssues.length === 0" description="无遗漏信号" :image-size="60" />
          <el-table v-else :data="missedIssues" size="small" max-height="220">
            <el-table-column label="需求" min-width="160" show-overflow-tooltip>
              <template #default="{ row }">#{{ row.requirement_id }} {{ row.requirement_title }}</template>
            </el-table-column>
            <el-table-column label="信号" min-width="240" show-overflow-tooltip>
              <template #default="{ row }">{{ row.message }}</template>
            </el-table-column>
            <el-table-column label="操作" width="70">
              <template #default="{ row }">
                <el-button link type="primary" @click="locate(row)">定位</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>

    <el-card v-if="current" shadow="never" style="margin-bottom: 12px">
      <template #header>问题明细（阻断 / 警告 / 提示）</template>
      <div class="toolbar">
        <el-select v-model="levelFilter" placeholder="等级" clearable size="small" style="width: 120px">
          <el-option label="阻断" value="error" />
          <el-option label="警告" value="warning" />
          <el-option label="提示" value="info" />
        </el-select>
        <el-select v-model="typeFilter" placeholder="对象类型" clearable size="small" style="width: 140px">
          <el-option label="需求" value="requirement" />
          <el-option label="测试点" value="test_point" />
          <el-option label="测试用例" value="test_case" />
        </el-select>
        <el-input v-model="keyword" placeholder="按规则码/关键词过滤" clearable size="small" style="width: 220px" />
        <span class="muted">共 {{ filteredIssues.length }} 条{{ current.truncated ? "（已截断，优先保留阻断/警告）" : "" }}</span>
      </div>
      <el-table :data="pagedIssues" size="small">
        <el-table-column label="等级" width="70">
          <template #default="{ row }">
            <el-tag size="small" :type="row.level === 'error' ? 'danger' : row.level === 'warning' ? 'warning' : 'info'">
              {{ levelLabel(row.level) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="对象" width="160">
          <template #default="{ row }">
            {{ objectTypeLabel(row.object_type) }} #{{ row.object_id }}
            <div class="muted">需求 #{{ row.requirement_id ?? "-" }} {{ row.requirement_title }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="code" label="规则码" width="230" />
        <el-table-column prop="message" label="问题" min-width="220" show-overflow-tooltip />
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button link type="primary" @click="locate(row)">定位</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-if="filteredIssues.length > issuePageSize"
        v-model:current-page="issuePage"
        v-model:page-size="issuePageSize"
        :total="filteredIssues.length"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        size="small"
        style="margin-top: 8px; justify-content: flex-end"
      />
    </el-card>

    <el-card shadow="never">
      <template #header>历史报告（每次检查独立留存）</template>
      <el-table :data="reports" v-loading="loading" size="small" @row-click="(row: any) => openReport(row.id)">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column label="范围" width="110">
          <template #default="{ row }">{{ scopeLabel(row.scope) }}</template>
        </el-table-column>
        <el-table-column label="触发" width="80">
          <template #default="{ row }">{{ row.trigger === "auto" ? "自动" : "手动" }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'failed' ? 'danger' : row.status === 'warning' ? 'warning' : 'success'">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="分节评分" min-width="180">
          <template #default="{ row }">
            <span v-for="(value, key) in row.scores" :key="key" class="muted" style="margin-right: 8px">
              {{ sectionName(String(key)) }} {{ value === null ? "未计算" : value }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openReport(row.id)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";

import { listProjects, type Project } from "@/api/projects";
import {
  getQualityReport,
  listQualityReports,
  runQualityCheck,
  type QualityIssue,
  type QualityReport,
} from "@/api/quality";
import { formatDateTime } from "@/utils/datetime";

const router = useRouter();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const scope = ref("all");
const checking = ref(false);
const loading = ref(false);
const reports = ref<QualityReport[]>([]);
const current = ref<QualityReport | null>(null);
const levelFilter = ref("");
const typeFilter = ref("");
const keyword = ref("");
const issuePage = ref(1);
const issuePageSize = ref(20);

// 改筛选后必须回第 1 页：否则第 2+ 页筛选后可能为空，用户会误以为检查结果丢失
watch([levelFilter, typeFilter, keyword], () => {
  issuePage.value = 1;
});

const SECTION_NAMES: Record<string, string> = { requirement: "需求", test_point: "测试点", test_case: "用例" };
const OBJECT_TYPES: Record<string, string> = { requirement: "需求", test_point: "测试点", test_case: "用例" };

function sectionName(key: string): string {
  return SECTION_NAMES[key] || key;
}
function objectTypeLabel(type: string): string {
  return OBJECT_TYPES[type] || type;
}
function statusLabel(status: string): string {
  return { passed: "通过", warning: "待优化", failed: "质量检查不通过" }[status] || status;
}
function levelLabel(level: string): string {
  return { error: "阻断", warning: "警告", info: "提示" }[level] || level;
}
function scopeLabel(value: string): string {
  return { all: "全部", requirement: "需求", test_point: "测试点", test_case: "用例" }[value] || value;
}

const sectionCards = computed(() => {
  if (!current.value) return [];
  return Object.entries(SECTION_NAMES).map(([key, label]) => {
    const section = current.value?.sections[key];
    return {
      key,
      label,
      score: current.value?.scores[key],
      passed: section?.passed ?? 0,
      warning: section?.warning ?? 0,
      failed: section?.failed ?? 0,
    };
  });
});

const linkStats = computed(() => current.value?.link_stats || {});
const missedCodes = new Set(["REQ_NO_TESTPOINT", "REQ_RULE_NOT_COVERED", "REQ_DIMENSION_MISSING", "TP_NO_CASE"]);
const missedIssues = computed(() => (current.value?.issues || []).filter((item) => missedCodes.has(item.code)));

const filteredIssues = computed(() => {
  let items: QualityIssue[] = current.value?.issues || [];
  if (levelFilter.value) items = items.filter((item) => item.level === levelFilter.value);
  if (typeFilter.value) items = items.filter((item) => item.object_type === typeFilter.value);
  if (keyword.value.trim()) {
    const text = keyword.value.trim().toLowerCase();
    items = items.filter(
      (item) => item.code.toLowerCase().includes(text) || item.message.toLowerCase().includes(text),
    );
  }
  return items;
});

const pagedIssues = computed(() => {
  const start = (issuePage.value - 1) * issuePageSize.value;
  return filteredIssues.value.slice(start, start + issuePageSize.value);
});

function locate(row: QualityIssue) {
  const query: Record<string, string> = {};
  if (projectId.value) query.project_id = String(projectId.value);
  if (row.object_type === "requirement") {
    router.push({ path: "/requirements", query });
  } else if (row.object_type === "test_point") {
    if (row.requirement_id) query.requirement_id = String(row.requirement_id);
    router.push({ path: "/testpoints", query });
  } else {
    if (row.requirement_id) query.requirement_id = String(row.requirement_id);
    if (row.test_point_id) query.test_point_id = String(row.test_point_id);
    router.push({ path: "/testcases", query });
  }
}

async function runCheck() {
  if (checking.value) return;
  checking.value = true;
  try {
    const result = await runQualityCheck({
      project_id: projectId.value || null,
      scope: scope.value,
      trigger: "manual",
    });
    if (result.reused) {
      ElMessage.info("该检查记录已存在（幂等复用）");
    } else {
      ElMessage.success("质量检查完成");
    }
    current.value = result;
    levelFilter.value = "";
    typeFilter.value = "";
    keyword.value = "";
    issuePage.value = 1;
    await loadReports();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    checking.value = false;
  }
}

async function openReport(id: number) {
  try {
    current.value = await getQualityReport(id);
    // 新报告沿用旧筛选会看起来像“点击没反应”，重置筛选并回到页面顶部
    levelFilter.value = "";
    typeFilter.value = "";
    keyword.value = "";
    issuePage.value = 1;
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function loadReports() {
  loading.value = true;
  try {
    const page = await listQualityReports({
      project_id: projectId.value || undefined,
      page: 1,
      size: 50,
    });
    reports.value = page.items;
    // 首次进入页面自动展示最新报告，避免上半屏空白
    if (!current.value && reports.value.length > 0) {
      await openReport(reports.value[0].id);
    }
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    loading.value = false;
  }
}

async function loadProjects() {
  try {
    const page = await listProjects({ page: 1, size: 500 });
    projects.value = page.items;
  } catch {
    /* 已由全局拦截器提示 */
  }
}

onMounted(async () => {
  await loadProjects();
  await loadReports();
});
</script>

<style scoped>
.muted {
  color: #909399;
  font-size: 12px;
}
</style>
