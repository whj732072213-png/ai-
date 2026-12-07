<template>
  <div class="page">
    <div class="toolbar">
      <span class="muted">执行范围：</span>
      <el-select v-model="environmentId" placeholder="选择执行环境（可选）" clearable style="width: 240px">
        <el-option v-for="item in environments" :key="item.id" :label="`${item.name} · ${item.base_url}`" :value="item.id" />
      </el-select>
      <el-select v-model="levels" placeholder="优先级（可选）" multiple clearable style="width: 220px">
        <el-option v-for="level in ['P0', 'P1', 'P2', 'P3']" :key="level" :label="level" :value="level" />
      </el-select>
      <el-button type="primary" :loading="running" @click="run">开始执行</el-button>
      <el-button :loading="exporting" title="导出全部已通过的接口用例为 pytest 脚本" @click="exportScripts">导出 pytest 脚本（已通过接口用例）</el-button>
      <el-button @click="load">刷新</el-button>
      <span class="muted">执行在后台进行（最长约 2 小时，用例多时自动放宽），本页自动轮询进度</span>
    </div>

    <el-progress
      v-if="running && execProgress.total > 0"
      :percentage="execProgress.percent"
      :stroke-width="10"
      style="margin-bottom: 12px"
    >
      <template #default>
        <span class="muted">执行中：{{ execProgress.done }}/{{ execProgress.total }} 条用例已出结果</span>
      </template>
    </el-progress>

    <el-alert v-if="runResult" :title="runResult" :type="runResultType" show-icon :closable="true" style="margin-bottom: 12px" />

    <el-table :data="executions" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="name" label="执行名称" min-width="180" show-overflow-tooltip />
      <el-table-column prop="environment_name" label="环境" width="130" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="executionStatusType(row.status)">{{ executionStatusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="total" label="总数" width="70" />
      <el-table-column prop="passed" label="通过" width="70" />
      <el-table-column prop="failed" label="失败" width="70" />
      <el-table-column label="开始时间" width="180">
          <template #default="{ row }">{{ formatDateTime(row.started_at) }}</template>
        </el-table-column>
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button v-if="row.status === 'running'" link type="danger" @click="cancelExecutionRow(row)">取消</el-button>
        </template>
      </el-table-column>
        <template #empty>
          <el-empty v-if="!loading && executions.length === 0" description="暂无执行记录：先配置环境并确保有已通过的接口用例" :image-size="70" />
        </template>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      layout="prev, pager, next, total"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="load"
      @size-change="onSizeChange"
    />

    <el-drawer v-model="detailVisible" :title="`执行详情 · #${current?.id || ''}`" size="70%">
      <template v-if="detail">
        <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="状态">{{ executionStatusLabel(detail.execution.status) }}</el-descriptions-item>
          <el-descriptions-item label="通过">{{ detail.execution.passed }}</el-descriptions-item>
          <el-descriptions-item label="失败">{{ detail.execution.failed }}</el-descriptions-item>
          <el-descriptions-item v-if="(detail.execution.skipped_stale ?? 0) > 0 || (detail.execution.skipped_conflict ?? 0) > 0" label="跳过" :span="3">
            失效 {{ detail.execution.skipped_stale ?? 0 }} 条、冲突 {{ detail.execution.skipped_conflict ?? 0 }} 条（不参与执行）
          </el-descriptions-item>
          <el-descriptions-item label="Allure 报告" :span="3">
            <code>{{ detail.execution.allure_dir || "无" }}</code>
            <div class="muted">本地执行 <code>allure serve 该目录</code> 可查看报告</div>
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.execution.error_summary" label="失败原因" :span="3">
            <el-alert
              :title="`${detail.execution.error_code || '错误'}${detail.execution.return_code != null ? `（退出码 ${detail.execution.return_code}）` : ''}`"
              :description="detail.execution.error_summary"
              type="error"
              :closable="false"
              show-icon
            />
          </el-descriptions-item>
        </el-descriptions>

        <div class="toolbar" style="row-gap: 8px">
          <span class="muted">共 {{ detailTotal }} 条结果</span>
          <el-select v-model="detailStatus" placeholder="结果筛选" clearable size="small" style="width: 140px" @change="onDetailStatusChange">
            <el-option label="通过" value="passed" />
            <el-option label="失败" value="failed" />
            <el-option label="错误" value="error" />
            <el-option label="跳过" value="skipped" />
          </el-select>
        </div>
        <el-table :data="detailResults" size="small" max-height="480">
          <el-table-column prop="case_id" label="用例" width="70" />
          <el-table-column label="结果" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="resultStatusType(row.status)">{{ resultStatusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="level" label="等级" width="70" />
          <el-table-column prop="duration_ms" label="耗时(ms)" width="100" />
          <el-table-column prop="error_message" label="错误信息" min-width="200" show-overflow-tooltip />
          <el-table-column label="快照" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="showSnapshot(row)">查看</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-if="detailTotal > detailPageSize"
          v-model:current-page="detailPage"
          :page-size="detailPageSize"
          :total="detailTotal"
          layout="prev, pager, next, total"
          size="small"
          style="margin-top: 8px; justify-content: flex-end"
          @current-change="loadDetailResults"
        />
      </template>
    </el-drawer>

    <el-dialog v-model="snapshotVisible" :title="`请求/响应快照 · 用例 #${snapshotRow?.case_id}`" width="640px">
      <h4>请求</h4>
      <pre class="json">{{ JSON.stringify(snapshotRow?.request_snapshot || {}, null, 2) }}</pre>
      <h4>响应</h4>
      <pre class="json">{{ JSON.stringify(snapshotRow?.response_snapshot || {}, null, 2) }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref } from "vue";

import { formatDateTime } from "@/utils/datetime";
import { executionStatusLabel, executionStatusType } from "@/utils/labels";
import { listEnvironments, type Environment } from "@/api/environments";
import {
  cancelExecution,
  createExecution,
  exportPytestScript,
  getExecution,
  listExecutions,
  type ExecutionDetail,
  type ExecutionResult,
  type ExecutionSummary,
} from "@/api/executions";

const environments = ref<Environment[]>([]);
const environmentId = ref<number | null>(null);
const levels = ref<string[]>([]);
const executions = ref<ExecutionSummary[]>([]);
const page = ref(1);
const pageSize = ref(20);
const total = ref(0);
const loading = ref(false);
const running = ref(false);
const exporting = ref(false);
const runResult = ref("");
const runResultType = ref<"success" | "warning" | "error">("success");

const detailVisible = ref(false);
const detail = ref<ExecutionDetail | null>(null);
const current = ref<ExecutionSummary | null>(null);
const snapshotVisible = ref(false);
const snapshotRow = ref<ExecutionResult | null>(null);
const detailStatus = ref("");
const detailPage = ref(1);
const detailPageSize = 50;
const detailTotal = ref(0);
const detailResults = computed(() => detail.value?.results || []);

/** 加固批次：详情结果改为服务端分页+状态过滤（原全量加载在千级结果时点击卡顿） */
async function loadDetailResults() {
  if (!current.value) return;
  try {
    const data = await getExecution(current.value.id, {
      page: detailPage.value,
      size: detailPageSize,
      status: detailStatus.value || undefined,
    });
    detail.value = data;
    detailTotal.value = data.total_results ?? (data.results || []).length;
  } catch {
    /* 已由全局拦截器提示 */
  }
}

function onDetailStatusChange() {
  detailPage.value = 1;
  loadDetailResults();
}
const execProgress = ref({ done: 0, total: 0, percent: 0 });
let execPollTimer: number | null = null;

function stopExecPolling() {
  if (execPollTimer !== null) {
    clearInterval(execPollTimer);
    execPollTimer = null;
  }
}

function pollExecution(executionId: number, serverTimeoutSeconds?: number | null) {
  stopExecPolling();
  execProgress.value = { done: 0, total: 0, percent: 0 };
  let failures = 0;
  const startedAt = Date.now();
  // P1-2：轮询上限使用服务端动态超时（后端 = 用例数×(环境超时+5)+120，上限 7200s），加 60s 网络余量；
  // 服务端值缺失（历史执行行）才回退本地 37 秒/用例公式。
  let capMs: number | null =
    serverTimeoutSeconds != null && serverTimeoutSeconds > 0 ? (serverTimeoutSeconds + 60) * 1000 : null;
  execPollTimer = window.setInterval(async () => {
    if (capMs !== null && Date.now() - startedAt > capMs) {
      // 超过动态上限仍未收敛：任务仍在后台运行，不得报执行失败
      stopExecPolling();
      running.value = false;
      ElMessage.warning(
        `已停止本页等待：执行仍在后台运行（后台最长约 ${Math.max(11, Math.round((capMs - 60_000) / 60_000))} 分钟），可在列表点击「详情」继续查看或取消`,
      );
      await load();
      return;
    }
    try {
      const detailData = await getExecution(executionId, { size: 1 });
      failures = 0;
      const execution = detailData.execution;
      const done = detailData.total_results ?? (detailData.results || []).length;
      const serverTimeout = execution.timeout_seconds;
      if (typeof serverTimeout === "number" && serverTimeout > 0) {
        capMs = (serverTimeout + 60) * 1000;
      } else if (capMs === null) {
        capMs = Math.max(660_000, (execution.total || 0) * 37_000 + 120_000);
      }
      execProgress.value = {
        done,
        total: execution.total || 0,
        percent: execution.total > 0 ? Math.min(99, Math.round((done * 100) / execution.total)) : 0,
      };
      if (execution.status !== "running") {
        stopExecPolling();
        running.value = false;
        await load();
        if (execution.status === "cancelled") {
          ElMessage.info("执行已取消");
          return;
        }
        if (execution.status === "failed") {
          ElMessage.error(execution.error_summary ? `执行失败：${execution.error_summary}` : "执行失败，请打开详情查看错误");
          return;
        }
        runResult.value = `执行完成：共 ${execution.total} 条，通过 ${execution.passed}，失败 ${execution.failed}${skipNote(execution.skipped_stale, execution.skipped_conflict)}`;
        runResultType.value = execution.failed > 0 ? "warning" : "success";
        const row = executions.value.find((item) => item.id === executionId);
        if (row) {
          await openDetail(row);
        }
      }
    } catch {
      failures += 1;
      if (failures >= 3) {
        stopExecPolling();
        running.value = false;
        ElMessage.error("执行状态获取失败，请刷新页面后重新查看");
      }
    }
  }, 2000);
}

const resultStatusMap: Record<string, { label: string; type: string }> = {
  passed: { label: "通过", type: "success" },
  failed: { label: "失败", type: "danger" },
  error: { label: "错误", type: "danger" },
  skipped: { label: "跳过", type: "info" },
};

function resultStatusLabel(status: string): string {
  return resultStatusMap[status]?.label || status || "-";
}
function resultStatusType(status: string): string {
  return resultStatusMap[status]?.type || "info";
}

/** B2：把失效/冲突跳过数拼成一段「（另有 N 条失效用例、M 条冲突用例已跳过）」说明。 */
function skipNote(stale?: number | null, conflict?: number | null): string {
  const parts: string[] = [];
  if (stale) parts.push(`${stale} 条失效用例`);
  if (conflict) parts.push(`${conflict} 条冲突用例`);
  return parts.length ? `（另有 ${parts.join("、")}已跳过）` : "";
}

async function loadEnvironments() {
  try {
    environments.value = await listEnvironments();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

function onSizeChange() {
  page.value = 1;
  load();
}

async function load() {
  loading.value = true;
  try {
    const result = await listExecutions({ page: page.value, size: pageSize.value });
    executions.value = result.items;
    total.value = result.total;
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    loading.value = false;
  }
}

async function cancelExecutionRow(row: ExecutionSummary) {
  try {
    await ElMessageBox.confirm(
      `确认取消执行 #${row.id}？将终止正在运行的 pytest 进程（已出结果保留）。`,
      "取消执行",
      { type: "warning", confirmButtonText: "取消执行", cancelButtonText: "返回" },
    );
  } catch {
    return;
  }
  try {
    await cancelExecution(row.id);
    ElMessage.success(`执行 #${row.id} 已取消`);
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function run() {
  if (running.value) return;
  running.value = true;
  runResult.value = "";
  try {
    const result = await createExecution({
      environment_id: environmentId.value || null,
      levels: levels.value.length ? levels.value : null,
      wait: false,
    });
    if ((result.total ?? 0) === 0) {
      // 无 approved 接口用例时后端仍会建一条空执行记录，前端不能提示“已开始”误导用户
      running.value = false;
      const skipped = result.skipped_stale ?? 0;
      const conflict = result.skipped_conflict ?? 0;
      ElMessage.warning(
        skipped > 0 || conflict > 0
          ? `没有可执行的用例：${[skipped ? `${skipped} 条失效用例` : "", conflict ? `${conflict} 条冲突用例` : ""].filter(Boolean).join("、")}已安全跳过，请确认剩余用例已复核通过且无未解决冲突`
          : "没有可执行的用例：请先确认接口用例已复核通过，并在「环境管理」配置执行环境",
      );
      page.value = 1;
      await load();
      return;
    }
    if (result.status === "running" && result.execution_id) {
      // P2-4：启动提示披露失效/冲突用例跳过数，区分「未执行」与「执行失败」
      const skipped = result.skipped_stale ?? 0;
      const conflict = result.skipped_conflict ?? 0;
      const skipParts = [skipped ? `跳过失效 ${skipped} 条` : "", conflict ? `跳过冲突 ${conflict} 条` : ""].filter(Boolean).join("，");
      ElMessage.success(
        `执行已开始（后台）：共 ${result.total} 条用例${skipParts ? `，${skipParts}` : ""}`,
      );
      page.value = 1;
      await load();
      pollExecution(result.execution_id, result.timeout_seconds);
      return;
    }
    // 同步兜底（wait 路径）
    if (result.status === "failed") {
      ElMessage.error("执行失败，请打开详情查看错误");
    } else {
      runResult.value = `执行完成：共 ${result.total} 条，通过 ${result.passed ?? 0}，失败 ${result.failed ?? 0}${skipNote(result.skipped_stale, result.skipped_conflict)}`;
      runResultType.value = (result.failed ?? 0) > 0 ? "warning" : "success";
    }
    running.value = false;
    page.value = 1;
    await load();
    if (result.execution_id) {
      const row = executions.value.find((item) => item.id === result.execution_id);
      if (row) {
        await openDetail(row);
      }
    }
  } catch (error: any) {
    running.value = false;
    // 拦截器已提示具体错误（如 429 并发上限）；仅在未提示时兜底，避免双重泛化提示
    if (!error?.__apiMessageShown) ElMessage.error("执行失败，请查看后端日志");
  }
}

async function openDetail(row: ExecutionSummary) {
  current.value = row;
  detailStatus.value = "";
  detailPage.value = 1;
  detailTotal.value = 0;
  detail.value = null;
  detailVisible.value = true;
  await loadDetailResults();
}

function showSnapshot(row: ExecutionResult) {
  snapshotRow.value = row;
  snapshotVisible.value = true;
}

async function exportScripts() {
  exporting.value = true;
  try {
    const result = await exportPytestScript({
      output: "storage/exports/exported_tests.py",
      environment_id: environmentId.value || null,
    });
    ElMessage.success(`已导出 ${result.cases} 条到 ${result.output}`);
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    exporting.value = false;
  }
}

onMounted(async () => {
  await loadEnvironments();
  await load();
});

onUnmounted(stopExecPolling);
</script>
