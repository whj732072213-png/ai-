<template>
  <div class="page">
    <div class="toolbar">
      <el-select v-model="projectId" placeholder="选择项目" style="width: 240px">
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="docTypeHint" style="width: 200px">
        <el-option label="自动识别" value="auto" />
        <el-option label="接口文档(Markdown/Word)" value="api" />
      </el-select>
      <el-upload
        :show-file-list="false"
        :http-request="handleUpload"
        accept=".md,.markdown,.txt,.pdf,.docx,.doc,.xlsx,.xlsm,.png,.jpg,.jpeg,.webp,.yaml,.yml,.json,.sql,.html,.htm,.zip"
      >
        <el-button type="primary" :loading="uploading" :disabled="!projectId" :title="projectId ? '上传文档' : '请先在「项目管理」创建/选择项目'">上传文档</el-button>
      </el-upload>
      <el-button @click="loadDocuments">刷新</el-button>
      <span class="muted">支持 Markdown/TXT/PDF/DOCX/DOC/图片(PNG/JPG)/XLSX/OpenAPI/SQL/HTML/ZIP 原型包；（图片需视觉模型）</span>
    </div>

    <el-table :data="documents" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" width="60" />
      <el-table-column prop="name" label="文档名称" min-width="180" show-overflow-tooltip />
      <el-table-column label="类型" width="160" show-overflow-tooltip>
        <template #default="{ row }">{{ docTypeLabel(row.doc_type) }}</template>
      </el-table-column>
      <el-table-column prop="version" label="版本" width="70" />
      <el-table-column label="大小" width="90">
        <template #default="{ row }">{{ formatSize(row.size_bytes) }}</template>
      </el-table-column>
      <el-table-column label="上传时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
      <el-table-column label="操作" width="330" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openVersions(row)">版本</el-button>
          <el-popover
            v-if="['openapi', 'api_markdown'].includes(row.doc_type)"
            :ref="setPointPopover"
            placement="left"
            width="280"
            trigger="click"
            @show="resetPointParams"
          >
            <template #reference>
              <!-- A2：同文档另一类生成任务运行时禁用并提示互斥 -->
              <el-button
                link
                type="primary"
                :loading="genJobsByDoc.get(row.id)?.kind === 'points'"
                :disabled="genJobBlockedFor(row.id, 'points')"
                :title="genJobBlockedFor(row.id, 'points') ? '已有生成任务进行中' : '生成测试点'"
              >
                生成测试点
              </el-button>
            </template>
            <div class="gen-params">
              <div class="gen-params-title">接口测试点生成参数</div>
              <div class="muted">默认：不限制前缀、全部方法、上限 50</div>
              <div class="gen-params-label">接口前缀</div>
              <el-input v-model="genPointPrefix" placeholder="如 /sys；留空 = 不限制" clearable size="small" />
              <div class="gen-params-label">HTTP 方法</div>
              <el-select v-model="genPointMethod" placeholder="全部方法" clearable size="small" style="width: 100%">
                <el-option v-for="m in ['GET', 'POST', 'PUT', 'DELETE', 'PATCH']" :key="m" :label="m" :value="m" />
              </el-select>
              <div class="gen-params-label">生成条数上限</div>
              <el-input-number v-model="genPointLimit" :min="0" :max="5000" controls-position="right" size="small" style="width: 100%" />
              <div class="muted" style="margin-top: 6px">上限 0 表示不限制</div>
              <el-button type="primary" size="small" style="width: 100%; margin-top: 8px" @click="generatePoints(row)">开始生成</el-button>
            </div>
          </el-popover>
          <el-popover
            v-if="['openapi', 'api_markdown'].includes(row.doc_type)"
            :ref="setCasePopover"
            placement="left"
            width="280"
            trigger="click"
            @show="resetCaseParams"
          >
            <template #reference>
              <!-- A2：同文档另一类生成任务运行时禁用并提示互斥 -->
              <el-button
                link
                type="primary"
                :loading="genJobsByDoc.get(row.id)?.kind === 'cases'"
                :disabled="genJobBlockedFor(row.id, 'cases')"
                :title="genJobBlockedFor(row.id, 'cases') ? '已有生成任务进行中' : '生成用例'"
              >
                生成用例
              </el-button>
            </template>
            <div class="gen-params">
              <div class="gen-params-title">接口用例生成参数</div>
              <div class="muted">默认：不限制前缀、全部方法、上限 50</div>
              <div class="gen-params-label">接口前缀</div>
              <el-input v-model="genCasePrefix" placeholder="如 /sys；留空 = 不限制" clearable size="small" />
              <div class="gen-params-label">HTTP 方法</div>
              <el-select v-model="genCaseMethod" placeholder="全部方法" clearable size="small" style="width: 100%">
                <el-option v-for="m in ['GET', 'POST', 'PUT', 'DELETE', 'PATCH']" :key="m" :label="m" :value="m" />
              </el-select>
              <div class="gen-params-label">生成条数上限</div>
              <el-input-number v-model="genCaseLimit" :min="0" :max="5000" controls-position="right" size="small" style="width: 100%" />
              <div class="muted" style="margin-top: 6px">上限 0 表示不限制</div>
              <el-button type="primary" size="small" style="width: 100%; margin-top: 8px" @click="generateCases(row)">开始生成</el-button>
            </div>
          </el-popover>
          <!-- A1：按钮文案统一「一致性分析」；A3：requirement_count=0 置灰并提示先做需求分析 -->
          <el-button
            link
            type="warning"
            :loading="ambJob?.docId === row.id"
            :disabled="(!!ambJob && ambJob.docId !== row.id) || row.requirement_count === 0"
            :title="row.requirement_count === 0 ? '请先进行需求分析' : ''"
            @click="ambiguityReview(row)"
          >
            一致性分析
          </el-button>
          <el-button
            v-if="reparsable(row)"
            link
            type="primary"
            :loading="reparseDocId === row.id"
            :disabled="reparseDocId !== null && reparseDocId !== row.id"
            title="重新解析会生成一个新版本（旧版本保留）"
            @click="reparse(row)"
          >
            重新解析
          </el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
          <div v-if="ambJob && ambJob.docId === row.id" style="margin-top: 4px">
            <el-progress :percentage="ambJob.progress" :stroke-width="6" />
            <div class="muted">
              <!-- A1：进度条文案统一「一致性分析」 -->
              一致性分析{{ ambJob.stageLabel ? " · " + ambJob.stageLabel : "" }}{{ ambJob.detail ? " · " + ambJob.detail : "" }} ·
              已用时 {{ formatMs(ambJob.elapsedMs) }} · 预计剩余 {{ formatMs(ambJob.etaMs) }}
              <el-button link type="warning" size="small" @click="cancelAmbJob">取消</el-button>
            </div>
          </div>
          <!-- A2：按文档展示其生成任务进度（同文档测试点/用例互斥，最多一个任务） -->
          <div v-if="genJobsByDoc.get(row.id)" style="margin-top: 4px">
            <el-progress :percentage="genJobsByDoc.get(row.id)?.progress ?? 0" :stroke-width="6" />
            <div class="muted">
              <!-- P2-1：规划阶段（0 完成）显示真实阶段与处理对象，不再显示 0/0 空窗 -->
              <template v-if="genJobsByDoc.get(row.id)?.stage === 'planning'">
                {{ genJobsByDoc.get(row.id)?.kind === "points" ? "测试点生成" : "用例生成" }} · {{
                  genJobsByDoc.get(row.id)?.stageLabel || "规划中"
                }}{{ (genJobsByDoc.get(row.id)?.done ?? 0) === 0 ? "（等待模型响应）" : `（已完成 ${genJobsByDoc.get(row.id)?.done ?? 0}/${genJobsByDoc.get(row.id)?.total ?? 0} 个接口）` }} · 已用时
                {{ formatMs(genJobsByDoc.get(row.id)?.elapsedMs ?? null) }}
              </template>
              <template v-else>
                {{ genJobsByDoc.get(row.id)?.kind === "points" ? "测试点生成" : "用例生成" }}：{{
                  genJobsByDoc.get(row.id)?.done ?? 0
                }}/{{ genJobsByDoc.get(row.id)?.total ?? 0 }} · 已用时
                {{ formatMs(genJobsByDoc.get(row.id)?.elapsedMs ?? null) }} · 预计剩余
                {{ formatMs(genJobsByDoc.get(row.id)?.etaMs ?? null) }}
              </template>
              <el-button link type="warning" size="small" @click="cancelGenJob(genJobsByDoc.get(row.id))">取消</el-button>
            </div>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty
          :description="projectId ? '暂无文档，先上传 PRD 或接口文档' : '还没有项目：请先到「项目管理」创建项目'"
          :image-size="70"
        >
          <el-button v-if="!projectId" size="small" type="primary" @click="router.push('/projects')">去创建项目</el-button>
        </el-empty>
      </template>
    </el-table>

    <el-drawer v-model="drawerVisible" :title="`版本历史 · ${currentDoc?.name || ''}`" size="50%">
      <el-table :data="versions" size="small" v-loading="versionsLoading">
        <el-table-column label="版本" width="110">
          <template #default="{ row }">
            v{{ row.version }}
            <el-tag v-if="currentDoc && Number(row.version) === currentDoc.version" size="small" type="success" style="margin-left: 4px">当前</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="content_hash" label="内容指纹" min-width="220" show-overflow-tooltip />
        <el-table-column label="时间" width="180">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button link type="primary" @click="selectVersion(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="selected" style="margin-top: 16px">
        <h4>诊断报告</h4>
        <pre class="json">{{ JSON.stringify(selected.diagnosis || {}, null, 2) }}</pre>
        <h4>解析结果</h4>
        <pre class="json">{{ JSON.stringify(selected.parsed, null, 2) }}</pre>
        <h4>原文</h4>
        <pre class="json">{{ selected.raw }}</pre>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import {
  deleteDocument,
  documentStats,
  generateApiCases,
  generateApiPoints,
  getDocumentVersion,
  listDocumentVersions,
  listProjectDocuments,
  reparseDocument,
  consistencyReviewDocument,
  uploadDocument,
  type DocumentItem,
} from "@/api/documents";
import { listProjects, type Project } from "@/api/projects";
import { cancelJob, getJob, listJobs, retryJob, type Job } from "@/api/jobs";
import { formatDateTime } from "@/utils/datetime";
import { docTypeLabel } from "@/utils/labels";

const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const docTypeHint = ref("auto");
const DEFAULT_GEN_LIMIT = 50;
const genPointPrefix = ref("");
const genPointMethod = ref("");
const genPointLimit = ref<number>(DEFAULT_GEN_LIMIT);
const genCasePrefix = ref("");
const genCaseMethod = ref("");
const genCaseLimit = ref<number>(DEFAULT_GEN_LIMIT);

function resetPointParams() {
  genPointPrefix.value = "";
  genPointMethod.value = "";
  genPointLimit.value = DEFAULT_GEN_LIMIT;
}

function resetCaseParams() {
  genCasePrefix.value = "";
  genCaseMethod.value = "";
  genCaseLimit.value = DEFAULT_GEN_LIMIT;
}
const documents = ref<DocumentItem[]>([]);
const loading = ref(false);
const uploading = ref(false);
const drawerVisible = ref(false);
const versions = ref<Record<string, unknown>[]>([]);
const versionsLoading = ref(false);
const reparseDocId = ref<number | null>(null);
const selected = ref<Record<string, unknown> | null>(null);
const currentDoc = ref<DocumentItem | null>(null);

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  // 跳转统一用 project_id，保留旧键 projectId 兼容
  const fromQuery = Number(route.query.project_id || route.query.projectId || 0);
  projectId.value = fromQuery || page.items[0]?.id || null;
}

async function loadDocuments() {
  if (!projectId.value) {
    documents.value = [];
    return;
  }
  loading.value = true;
  try {
    documents.value = await listProjectDocuments(projectId.value);
  } finally {
    loading.value = false;
  }
}

async function handleUpload(options: any) {
  if (!projectId.value) {
    ElMessage.warning("请先选择项目");
    options.onError?.(new Error("请先选择项目"));
    return;
  }
  const form = new FormData();
  form.append("file", options.file);
  form.append("project_id", String(projectId.value));
  if (docTypeHint.value === "api") {
    form.append("doc_type_hint", "api");
  }
  uploading.value = true;
  let result: Record<string, any>;
  try {
    result = (await uploadDocument(form)) as Record<string, any>;
  } catch (error) {
    uploading.value = false;
    options.onError?.(error as Error);
    return;
  }
  uploading.value = false;
  await loadDocuments();
  options.onSuccess?.(result);
  try {
    await guideAfterUpload(result);
  } catch {
    /* 引导失败不影响已完成的上传 */
  }
}

async function guideAfterUpload(result: Record<string, any>) {
  const docType = result?.doc_type;
  const specs = Number(result?.specs || 0);
  if (docType === "openapi" || docType === "api_markdown") {
    if (specs > 0) {
      let confirmed = false;
      try {
        await ElMessageBox.confirm(`接口文档解析完成，识别 ${specs} 个接口。是否现在生成接口测试点？`, "上传成功", {
          type: "success",
          confirmButtonText: "生成测试点",
          cancelButtonText: "稍后",
        });
        confirmed = true;
      } catch {
        /* 用户取消 */
      }
      if (confirmed) {
        const row = documents.value.find((item) => item.id === result.document_id);
        if (row) {
          try {
            await generatePoints(row);
          } catch {
            /* 失败已由全局拦截器提示 */
          }
        }
      }
    } else {
      ElMessage.success("上传成功（未解析出接口）");
    }
    return;
  }
  if (!docType || !result?.document_id) {
    ElMessage.success("上传成功");
    return;
  }
  let confirmed = false;
  try {
    await ElMessageBox.confirm("上传成功。是否现在进行 AI 需求分析？", "上传成功", {
      type: "success",
      confirmButtonText: "去分析",
      cancelButtonText: "稍后",
    });
    confirmed = true;
  } catch {
    /* 用户取消 */
  }
  if (confirmed) {
    router.push({
      path: "/requirements",
      query: { project_id: String(projectId.value ?? 0), document_id: String(result.document_id) },
    });
  }
}

async function openVersions(row: DocumentItem) {
  currentDoc.value = row;
  selected.value = null;
  versions.value = [];
  drawerVisible.value = true;
  versionsLoading.value = true;
  try {
    versions.value = await listDocumentVersions(row.id);
  } finally {
    versionsLoading.value = false;
  }
}

async function selectVersion(row: Record<string, unknown>) {
  if (!currentDoc.value) {
    return;
  }
  selected.value = await getDocumentVersion(currentDoc.value.id, Number(row.version));
}

function reparsable(row: DocumentItem): boolean {
  // 仅文本类文档支持重新解析；OpenAPI/接口 Markdown 解析结果依赖源文件，二进制文档只存解析文本。
  // HTML 存解码后的原始源码、HTML 原型包存页面源码清单（docs/plans/31），重新解析生成新版本。
  return ["text", "markdown", "db_schema", "html", "html_zip"].includes(row.doc_type);
}

async function reparse(row: DocumentItem) {
  // A11：维持「重新解析」文案，确认弹窗已说明生成新版本并保留旧版本（见下方文案）
  try {
    await ElMessageBox.confirm(
      `将重新解析文档「${row.name}」并生成新版本（旧版本与旧分析结果保留）。确认继续？`,
      "重新解析确认",
      { type: "warning", confirmButtonText: "重新解析", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  reparseDocId.value = row.id;
  try {
    const result: any = await reparseDocument(row.id);
    ElMessage.success(result.message || `重新解析完成（新版本 v${result.version ?? ""}）`);
    await loadDocuments();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    reparseDocId.value = null;
  }
}

interface AmbJobState {
  docId: number;
  jobId: number;
  progress: number;
  chunkDone: number;
  chunkTotal: number;
  stageLabel: string;
  detail: string;
  elapsedMs: number | null;
  etaMs: number | null;
}

const ambJob = ref<AmbJobState | null>(null);
let ambPollTimer: number | null = null;

function stopAmbPolling() {
  if (ambPollTimer !== null) {
    clearInterval(ambPollTimer);
    ambPollTimer = null;
  }
}

/** v1.2 T1-4：重试歧义评审终态任务 */
async function restartAmbJob(oldJobId: number, docId: number) {
  try {
    const retried = await retryJob(oldJobId);
    ambJob.value = {
      docId,
      jobId: retried.job_id,
      progress: 0,
      chunkDone: 0,
      chunkTotal: 0,
      stageLabel: "启动中",
      detail: "",
      elapsedMs: null,
      etaMs: null,
    };
    await pollAmbJob();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

/** v1.2 T1-4：请求取消歧义评审任务（协作式，块边界生效） */
async function cancelAmbJob() {
  if (!ambJob.value) return;
  const jobId = ambJob.value.jobId;
  try {
    await cancelJob(jobId);
  } catch {
    return;
  }
  stopAmbPolling();
  ambJob.value = null;
  ElMessage.info("已请求取消一致性分析任务，将在当前块结束后生效"); // A1：文案统一「一致性分析」
}

/** docs/17 阶段四：歧义评审改为后台任务 + 轮询（长文档 7 块 × 约 50s，同步必超时） */
async function showAmbiguitySummary(result: Record<string, any>) {
  // v1.2 阶段 2：一致性分析口径；兼容旧歧义评审响应（无 coverage 时用旧字段）
  const coverage = result.coverage;
  if (coverage) {
    const summary = [
      `发现 ${result.findings_total || 0} 个问题（确定性 ${result.deterministic || 0} + LLM 确认 ${result.llm_issues || 0} + 低置信待复核 ${
        result.uncertain || 0
      }），新增澄清 ${result.inserted || 0} 条`,
      `覆盖：${coverage.total_requirements} 条需求 → 有事实 ${coverage.with_facts} → 进入候选 ${coverage.requirements_in_candidates}（无候选 ${coverage.requirements_no_candidate}）→ 精审 ${coverage.judged}/${coverage.candidates_total}（待精审 ${coverage.pending}）`,
      `候选来源：规则 ${coverage.candidate_types?.fact_conflict || 0} / 术语 ${coverage.candidate_types?.term_conflict || 0} / 语义 ${
        coverage.candidate_types?.semantic || 0
      }`,
    ].join("\n");
    if (result.degraded) {
      await ElMessageBox.alert(`${summary}\n\n${result.degraded_message || ""}`, "一致性分析完成（降级）", {
        confirmButtonText: "知道了",
      });
    } else {
      ElMessageBox.alert(summary, "一致性分析完成", { confirmButtonText: "知道了" });
    }
    return;
  }
  const totalRequirements = Number(result.total_requirements || 0);
  const reviewedCount = Number(result.reviewed_count || 0);
  const llmCount = (result.total || 0) - (result.deterministic || 0);
  const summary = `发现 ${result.total || 0} 个问题（确定性 ${result.deterministic || 0} + LLM ${llmCount}），新增澄清 ${
    result.inserted || 0
  } 条（LLM 已评审 ${reviewedCount}/${totalRequirements} 条需求）`;
  if (result.degraded) {
    await ElMessageBox.alert(`${summary}\n\n${result.degraded_message || ""}`, "一致性分析完成（降级）", { // A1
      confirmButtonText: "知道了",
    });
  } else {
    ElMessage.success(summary);
  }
}

async function pollAmbJob() {
  if (!ambJob.value) return;
  const jobId = ambJob.value.jobId;
  stopAmbPolling();
  let failures = 0;
  ambPollTimer = window.setInterval(async () => {
    if (!ambJob.value || ambJob.value.jobId !== jobId) return;
    try {
      const job = await getJob(jobId);
      failures = 0;
      const result: Record<string, any> = job.result || {};
      ambJob.value.progress = job.progress ?? 0;
      ambJob.value.chunkDone = Number(result.chunk_done ?? result.done ?? 0);
      ambJob.value.chunkTotal = Number(result.chunk_total ?? result.total ?? 0);
      ambJob.value.stageLabel = result.stage_label || "";
      ambJob.value.detail = result.stage === "judging"
        ? `精审候选 ${result.done ?? 0}/${result.total ?? 0}`
        : result.stage === "extracting_facts"
          ? `事实抽取 ${result.processed ?? 0}/${result.total ?? 0} 条需求`
          : "";
      ambJob.value.elapsedMs = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      ambJob.value.etaMs = typeof result.eta_ms === "number" ? result.eta_ms : null;
      if (job.status === "running" && job.is_stalled) {
        stopAmbPolling();
        const oldJobId = ambJob.value.jobId;
        const docId = ambJob.value.docId;
        ambJob.value = null;
        try {
          await ElMessageBox.confirm(
            "一致性分析任务已中断（后台进程可能已重启或平台被关闭）。是否重试？", // A1
            "任务已中断",
            { type: "warning", confirmButtonText: "重试", cancelButtonText: "关闭" },
          );
        } catch {
          return;
        }
        await restartAmbJob(oldJobId, docId);
        return;
      }
      if (job.status === "succeeded" || job.status === "failed") {
        stopAmbPolling();
        const oldJobId = ambJob.value.jobId;
        const docId = ambJob.value.docId;
        ambJob.value = null;
        if (job.status === "failed") {
          try {
            await ElMessageBox.confirm(`一致性分析失败：${job.error || "未知错误"}。是否重试？`, "任务失败", { // A1
              type: "warning",
              confirmButtonText: "重试",
              cancelButtonText: "关闭",
            });
          } catch {
            return;
          }
          await restartAmbJob(oldJobId, docId);
          return;
        }
        await showAmbiguitySummary(result);
      }
    } catch {
      failures += 1;
      if (failures >= 3) {
        stopAmbPolling();
        ambJob.value = null;
        ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
      }
    }
  }, 1500);
}

async function ambiguityReview(row: DocumentItem) {
  if (ambJob.value) {
    ElMessage.warning("已有一致性分析任务进行中，请等待完成"); // A1
    return;
  }
  try {
    const started = await consistencyReviewDocument(row.id);
    if (!started?.job_id) {
      ElMessage.error("未获取到评审任务编号");
      return;
    }
    ambJob.value = {
      docId: row.id,
      jobId: started.job_id,
      progress: 0,
      chunkDone: 0,
      chunkTotal: 0,
      stageLabel: "启动中",
      detail: "",
      elapsedMs: null,
      etaMs: null,
    };
    if (started.reused) ElMessage.info("该文档已有评审任务在运行，已接续展示进度");
    await pollAmbJob();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

// A2：生成任务多任务映射（taskId → 状态）：同文档测试点/用例互斥、跨文档并行、页面重进重新挂接
interface GenJobState {
  taskId: number; // AiJob 任务 ID（映射键）
  docId: number;
  kind: "points" | "cases";
  progress: number;
  done: number;
  total: number;
  elapsedMs: number | null;
  etaMs: number | null;
  status: string;
  stage: string; // P2-1：后端汇报的当前阶段（planning/generating），规划期不再显示 0/0 空窗
  stageLabel: string;
}

const genJobs = ref<Map<number, GenJobState>>(new Map());
let genPollTimer: number | null = null;
let genPollBusy = false; // 轮询轮次互斥：避免请求/弹窗期间重叠
const genPollFailures = new Map<number, number>(); // taskId → 连续失败次数
// 生成参数弹层：点击「开始生成」后自动关闭，方便直接看到行内进度条
let activePointPopover: { hide: () => void } | null = null;
let activeCasePopover: { hide: () => void } | null = null;
const setPointPopover = (el: unknown) => {
  activePointPopover = (el as { hide: () => void } | null) || null;
};
const setCasePopover = (el: unknown) => {
  activeCasePopover = (el as { hide: () => void } | null) || null;
};

/** A2：docId → 该文档当前唯一的生成任务（同文档互斥保证最多一个） */
const genJobsByDoc = computed(() => {
  const byDoc = new Map<number, GenJobState>();
  for (const job of genJobs.value.values()) {
    if (!byDoc.has(job.docId)) byDoc.set(job.docId, job);
  }
  return byDoc;
});

/** A2：文档已有另一类生成任务运行时，该入口禁用（提示「已有生成任务进行中」） */
function genJobBlockedFor(docId: number, kind: "points" | "cases"): boolean {
  const job = genJobsByDoc.value.get(docId);
  return !!job && job.kind !== kind;
}

function formatMs(ms: number | null): string {
  if (ms === null || ms === undefined || ms <= 0) return "估算中";
  const totalSeconds = Math.round(ms / 1000);
  if (totalSeconds < 60) return `${totalSeconds} 秒`;
  return `${Math.floor(totalSeconds / 60)} 分 ${totalSeconds % 60} 秒`;
}

function formatSize(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return "-";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(1)} MB`;
}

function stopGenPolling() {
  if (genPollTimer !== null) {
    clearInterval(genPollTimer);
    genPollTimer = null;
  }
}

/** v1.2 T1-4：重试终态任务（同参数新任务，retry_count+1 幂等）；A2：新任务按新 ID 入映射 */
async function restartGenJob(oldJobId: number, kind: "points" | "cases", docId: number) {
  try {
    const retried = await retryJob(oldJobId);
    genJobs.value.set(retried.job_id, {
      taskId: retried.job_id,
      docId,
      kind,
      progress: 0,
      done: 0,
      total: 0,
      elapsedMs: null,
      etaMs: null,
      status: "running",
      stage: "",
      stageLabel: "",
    });
    startGenPolling();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

/** v1.2 T1-4：请求取消生成任务（协作式）；A2：按任务 ID 从映射移除 */
async function cancelGenJob(task: GenJobState | null | undefined) {
  if (!task) return;
  const taskId = task.taskId;
  try {
    await cancelJob(taskId);
  } catch {
    return;
  }
  await removeGenTask(taskId);
  ElMessage.info("已请求取消生成任务，将在当前步骤结束后生效");
}

/** A2：任务结束（非 running）后从映射移除，映射为空则停轮询 */
async function removeGenTask(taskId: number) {
  genPollFailures.delete(taskId);
  genJobs.value.delete(taskId);
  if (genJobs.value.size === 0) stopGenPolling();
}

/** A2：全局轮询入口：按任务 ID 各自 getJob 更新进度；无任务自动停发 */
function startGenPolling() {
  if (genPollTimer !== null || genJobs.value.size === 0) return;
  genPollTimer = window.setInterval(() => void pollGenJobs(), 2000);
}

async function pollGenJobs() {
  if (genPollBusy) return; // 上一轮仍在进行，跳过本轮避免请求/弹窗重叠
  const taskIds = Array.from(genJobs.value.keys());
  if (taskIds.length === 0) {
    stopGenPolling();
    return;
  }
  genPollBusy = true;
  try {
    for (const taskId of taskIds) {
      await pollOneGenTask(taskId);
    }
  } finally {
    genPollBusy = false;
  }
}

function buildGenJobState(
  taskId: number,
  docId: number,
  kind: "points" | "cases",
  status: string,
  result: Record<string, any>,
): GenJobState {
  return {
    taskId,
    docId,
    kind,
    progress: 0,
    done: Number(result.done ?? 0),
    total: Number(result.total ?? 0),
    elapsedMs: typeof result.elapsed_ms === "number" ? result.elapsed_ms : null,
    etaMs: typeof result.eta_ms === "number" ? result.eta_ms : null,
    status,
    stage: String(result.stage ?? ""),
    stageLabel: String(result.stage_label ?? ""),
  };
}

async function pollOneGenTask(taskId: number) {
  if (!genJobs.value.has(taskId)) return;
  let job: Job;
  try {
    job = await getJob(taskId);
  } catch {
    const failures = (genPollFailures.get(taskId) ?? 0) + 1;
    if (failures >= 3) {
      genPollFailures.delete(taskId);
      genJobs.value.delete(taskId);
      if (genJobs.value.size === 0) stopGenPolling();
      ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
    } else {
      genPollFailures.set(taskId, failures);
    }
    return;
  }
  genPollFailures.delete(taskId);
  const state = genJobs.value.get(taskId);
  if (!state) return; // 轮询期间任务已被取消/移除
  const result: Record<string, any> = job.result || {};
  state.progress = job.progress ?? 0;
  state.done = Number(result.done ?? 0);
  state.total = Number(result.total ?? 0);
  state.elapsedMs = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
  state.etaMs = typeof result.eta_ms === "number" ? result.eta_ms : null;
  state.status = job.status;
  state.stage = String(result.stage ?? state.stage);
  state.stageLabel = String(result.stage_label ?? state.stageLabel);

  if (job.status === "running" && job.is_stalled) {
    await removeGenTask(taskId);
    const { kind, docId } = state;
    try {
      await ElMessageBox.confirm(
        "生成任务已中断（后台进程可能已重启或平台被关闭）。是否重试？",
        "任务已中断",
        { type: "warning", confirmButtonText: "重试", cancelButtonText: "关闭" },
      );
    } catch {
      return;
    }
    await restartGenJob(taskId, kind, docId);
    return;
  }
  if (["succeeded", "partial_succeeded", "failed"].includes(job.status)) {
    await removeGenTask(taskId);
    const { kind, docId } = state;
    if (job.status === "failed") {
      try {
        await ElMessageBox.confirm(`生成失败：${job.error || "未知错误"}。是否重试？`, "任务失败", {
          type: "warning",
          confirmButtonText: "重试",
          cancelButtonText: "关闭",
        });
      } catch {
        await loadDocuments(); // A2：终态后刷新列表
        return;
      }
      await restartGenJob(taskId, kind, docId);
    } else {
      await showGenJobSummary(kind, docId, job.status === "partial_succeeded", result);
    }
    await loadDocuments(); // A2：任务结束（非 running）后从映射移除并刷新
  }
}

/** 生成任务成功/部分成功的汇总提示（沿用原 pollGenJob 的统计口径）
 *  P0-2：llm_status=partial 时明确展示失败接口数与路径，不再只显示普通成功；
 *  规则/fuzz 资产已保留，并给出重试入口（点击重新生成，重试不重复插入已有指纹点）。 */
async function showGenJobSummary(kind: "points" | "cases", docId: number, partial: boolean, result: Record<string, any>) {
  const stats: any = result;
  if (kind === "points") {
    const llmPartial = stats.llm_status === "partial";
    const failedApis: string[] = Array.isArray(stats.llm_errors) ? stats.llm_errors : [];
    if (llmPartial) {
      ElMessage.warning(
        `测试点生成部分完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${
          stats.to_skip_protected || 0
        }；${failedApis.length} 个接口 LLM 生成失败：${failedApis.slice(0, 3).join("；")}${
          failedApis.length > 3 ? " 等" : ""
        }。规则/fuzz 测试点已保留，可点击「生成测试点」重试（不会重复插入已有测试点）`
      );
    } else if (partial) {
      ElMessage.warning(
        `测试点生成完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${
          stats.to_skip_protected || 0
        }（部分失败 ${(stats.errors || []).length} 条）`
      );
    } else {
      ElMessage.success(
        `测试点生成完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${stats.to_skip_protected || 0}`
      );
    }
    const brief: any = await documentStats(docId);
    ElMessage.info(
      `统计：测试点 ${brief.points_total || 0}（规则 ${brief.points_by_source?.rule || 0} / fuzz ${
        brief.points_by_source?.schemathesis || 0
      } / LLM ${brief.points_by_source?.llm || 0}）`
    );
  } else if (partial || stats.llm_status === "partial" || stats.llm_status === "unavailable" || stats.llm_status === "error") {
    const llmFailed = Array.isArray(stats.llm_errors) ? stats.llm_errors : [];
    const llmText =
      stats.llm_status === "unavailable" || stats.llm_status === "error"
        ? "LLM 不可用/生成失败：本次无 LLM 用例产出"
        : llmFailed.length > 0
          ? `${llmFailed.length} 个接口 LLM 生成失败：${llmFailed.slice(0, 2).join("；")}`
          : "";
    ElMessage.warning(
      `用例生成部分完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}${
        (stats.errors || []).length > 0 ? `，失败 ${(stats.errors || []).length} 条` : ""
      }${llmText ? `；${llmText}` : ""}。结构化/规则用例已保留，可重试（不会重复插入已有用例）`
    );
  } else {
    ElMessage.success(
      `用例生成完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${stats.to_skip_protected || 0}`
    );
  }
  if (stats.llm_status === "unavailable") {
    ElMessage.warning("LLM 不可用，本次仅产出规则/fuzz 测试点（已降级）");
  }
}

async function generatePoints(row: DocumentItem) {
  if (genJobsByDoc.value.get(row.id)) {
    // A2：同一文档已有生成任务运行中（入口已禁用，此处兜底弹层已打开等场景）
    ElMessage.warning("已有生成任务进行中");
    return;
  }
  activePointPopover?.hide();
  const result: any = await generateApiPoints(row.id, true, true, {
    prefix: genPointPrefix.value || undefined,
    method: genPointMethod.value || undefined,
    limit: genPointLimit.value > 0 ? genPointLimit.value : undefined,
    wait: false,
  });
  if (result.job_id) {
    genJobs.value.set(result.job_id, buildGenJobState(result.job_id, row.id, "points", "running", {})); // A2
    startGenPolling();
    return;
  }
  // 同步返回兜底（wait 路径）
  const stats = result.stats || result;
  ElMessage.success(
    `测试点生成完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${stats.to_skip_protected || 0}`
  );
  const brief: any = await documentStats(row.id);
  ElMessage.info(
    `统计：测试点 ${brief.points_total || 0}（规则 ${brief.points_by_source?.rule || 0} / fuzz ${brief.points_by_source?.schemathesis || 0} / LLM ${brief.points_by_source?.llm || 0}）`
  );
}

async function generateCases(row: DocumentItem) {
  if (genJobsByDoc.value.get(row.id)) {
    // A2：同一文档已有生成任务运行中（入口已禁用，此处兜底弹层已打开等场景）
    ElMessage.warning("已有生成任务进行中");
    return;
  }
  activeCasePopover?.hide();
  const result: any = await generateApiCases(row.id, true, {
    prefix: genCasePrefix.value || undefined,
    method: genCaseMethod.value || undefined,
    limit: genCaseLimit.value > 0 ? genCaseLimit.value : undefined,
    wait: false,
  });
  if (result.job_id) {
    genJobs.value.set(result.job_id, buildGenJobState(result.job_id, row.id, "cases", "running", {})); // A2
    startGenPolling();
    return;
  }
  // 同步返回兜底（wait 路径）
  const stats = result.stats || result;
  ElMessage.success(
    `用例生成完成：新增 ${stats.to_insert || 0}，更新 ${stats.to_update || 0}，跳过受保护 ${stats.to_skip_protected || 0}`
  );
}

async function remove(row: DocumentItem) {
  let affected: Record<string, number> = {};
  try {
    const preview = await deleteDocument(row.id, false);
    affected = (preview.affected as Record<string, number>) || {};
  } catch {
    return;
  }
  const detail =
    `将删除文档「${row.name}」，同时整链软删除其需求 ${affected.requirements ?? 0} 条、` +
    `测试点 ${affected.testpoints ?? 0} 条、用例 ${affected.testcases ?? 0} 条（含已审核资产，行数据不物理删除）。确认？`;
  try {
    await ElMessageBox.confirm(detail, "删除确认", { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" });
  } catch {
    return;
  }
  await deleteDocument(row.id, true);
  ElMessage.success("已删除");
  await loadDocuments();
}

/** A2：页面重新进入时挂接运行中的生成任务（point_gen/case_gen 且 params.document_id 存在），恢复独立轮询 */
async function reattachRunningGenJobs() {
  try {
    const jobs = await listJobs(100);
    for (const job of jobs) {
      if (job.type !== "point_gen" && job.type !== "case_gen") continue;
      if (job.status !== "running") continue;
      const docId = Number(job.params?.document_id);
      if (!docId) continue;
      if (genJobs.value.has(job.id)) continue;
      const state = buildGenJobState(
        job.id,
        docId,
        job.type === "point_gen" ? "points" : "cases",
        job.status,
        job.result || {},
      );
      state.progress = job.progress ?? 0;
      genJobs.value.set(job.id, state);
    }
    startGenPolling();
  } catch {
    /* 挂接失败不阻塞页面加载 */
  }
}

watch(projectId, loadDocuments);
onMounted(async () => {
  // projectId 由 loadProjects 赋值会触发 watch(projectId) → loadDocuments；
  // 只在值未变化（无项目）时兜底显式加载，避免首屏重复请求
  const before = projectId.value;
  await loadProjects();
  if (projectId.value === before) {
    await loadDocuments();
  }
  // A2：重新进入页面时挂接运行中的生成任务（恢复进度轮询）
  await reattachRunningGenJobs();
});
onUnmounted(() => {
  stopGenPolling();
  stopAmbPolling();
});
</script>

<style scoped>
.gen-params {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gen-params-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 2px;
}
</style>
