<template>
  <div class="page">
    <E2EGuide :step="2" />
    <div class="toolbar">
      <ProjectFilter v-model="projectId" strict-scope :show-unassigned="false" @ready="(list) => (projects = list)" />
      <el-input
        v-model="filterKeyword"
        :disabled="!canScan"
        placeholder="过滤候选（名称 / 接口路径）"
        clearable
        style="width: 220px"
      />
      <el-button type="primary" :loading="scanning" :disabled="!canScan || busy" @click="scan">开始扫描源码</el-button>
      <el-button :disabled="!canScan || busy" @click="load">刷新候选</el-button>
      <el-button v-if="mode === 'blocked'" type="warning" :disabled="busy" @click="openConfig">配置源码位置</el-button>
      <el-button v-else-if="mode === 'configured'" :disabled="busy" @click="openConfig">重新配置源码位置</el-button>
    </div>

    <el-alert v-if="failure" type="error" :closable="false" :title="failure">
      <el-button type="primary" plain size="small" @click="readProject">重试</el-button>
    </el-alert>
    <p v-else-if="mode === 'checking'" role="status">正在读取项目源码配置…</p>
    <!-- 内置项目 / 已配置项目：均可扫描（0030 多目标） -->
    <template v-else-if="canScan">
      <el-alert type="info" :closable="false" style="margin-bottom: 12px" :title="scanAlertTitle">
        <div style="font-size: 12px; line-height: 1.8">
          每个候选都标注了<b>代码位置</b>（哪个文件哪一行）和<b>不确定项</b>；点「导入」会生成一条<b>草稿场景</b>——
          请到「测试场景」页校对按钮文案、补充「验证：xxx」断言，<b>通过审核后才能执行</b>。会修改数据的候选需要你在沙箱环境执行。
          <template v-if="mode === 'configured'">
            如需调整扫描范围，点击上方「配置源码位置」重新配置。
          </template>
        </div>
      </el-alert>

      <el-alert
        v-if="scanInfo"
        type="success"
        :closable="false"
        style="margin-bottom: 12px"
        :title="`上次扫描 #${scanInfo.scan_id}（代码版本 ${String(scanInfo.commit).slice(0, 8)}，项目「${scanProjectName}」），发现 ${candidates.length} 条候选路径`"
      />

      <el-alert
        v-if="scanWarnings.length"
        type="warning"
        :closable="false"
        style="margin-bottom: 12px"
        title="扫描提示（结构层警告）"
      >
        <ul style="margin: 0; padding-left: 18px; font-size: 12px; line-height: 1.8">
          <li v-for="(item, index) in scanWarnings" :key="index">{{ item }}</li>
        </ul>
      </el-alert>

      <el-table :data="filteredCandidates" v-loading="loading" size="small">
        <el-table-column type="index" label="#" width="50" />
        <el-table-column prop="name" label="候选业务路径" min-width="220" show-overflow-tooltip />
        <el-table-column label="调用的后端接口" min-width="260">
          <template #default="{ row }">
            <el-tag size="small" type="info">{{ row.api.method }}</el-tag>
            <span style="margin-left: 6px">{{ row.api.path }}</span>
            <el-tooltip :content="row.api.backend_match ? '前端调用与后端注册精确对应' : '前端调用未在后端注册中找到对应接口，导入后需人工确认'">
              <el-tag :type="row.api.backend_match ? 'success' : 'warning'" size="small" style="margin-left: 8px">
                {{ row.api.backend_match ? "与后端接口匹配" : "接口未匹配" }}
              </el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="是否修改数据" width="130">
          <template #default="{ row }">
            <el-tooltip content="涉及新增/删除/状态变更：导入后需人工确认，且只能在沙箱环境执行" placement="top">
              <el-tag v-if="row.requires_review" size="small" type="warning">会修改（需确认）</el-tag>
              <span v-else class="muted">只读</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="代码位置" min-width="190">
          <template #default="{ row }">
            <span v-for="ref in row.source_refs.slice(0, 3)" :key="ref.kind" class="muted" style="margin-right: 8px; font-size: 12px">
              {{ ref.file }}:{{ ref.line }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.imported_scenario_id === null" link type="primary" :disabled="busy" @click="importCandidate(row)">导入为草稿</el-button>
            <el-tag v-else size="small" type="success">已导入 #{{ row.imported_scenario_id }}</el-tag>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty
            v-if="!loading"
            :description="candidates.length ? '没有匹配的候选，请调整过滤关键词' : scanInfo ? '上次扫描未发现候选，请核对扫描范围和提示' : '还没有扫描结果，点击「开始扫描源码」查找可测路径'"
            :image-size="70"
          >
            <el-button v-if="!candidates.length" type="primary" :disabled="busy" @click="scan">开始扫描源码</el-button>
            <el-button v-else @click="filterKeyword = ''">清除过滤</el-button>
          </el-empty>
        </template>
      </el-table>
    </template>

    <el-alert
      v-else-if="mode === 'blocked'"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      title="当前项目未配置源码自动发现"
    >
      <div style="font-size: 12px; line-height: 1.8">
        智能发现需要知道该项目的<b>源码位置</b>（仓库根、前端路由文件等）。点「配置源码位置」填写后即可对本项目源码自动发现冒烟路径；
        也可以在该项目手工创建场景，或切换到内置项目「自动化测试平台（自身）」扫描平台自身。
      </div>
    </el-alert>

    <el-empty v-if="!failure && (mode === 'empty' || mode === 'blocked')" :description="emptyDescription" :image-size="70">
      <el-button v-if="mode === 'blocked'" type="primary" :disabled="busy" @click="openConfig">配置源码位置</el-button>
      <el-button v-if="mode === 'empty' && builtinProjectId" type="primary" @click="goBuiltin">切换到内置项目使用智能发现</el-button>
      <el-button v-if="mode === 'blocked'" @click="$router.push({ path: '/e2e/scenarios', query: { project_id: projectId } })">手工创建场景</el-button>
    </el-empty>

    <!-- 源码位置配置弹窗（0030 多目标） -->
    <el-dialog v-model="configVisible" title="配置源码位置（智能发现）" width="min(620px, 96vw)"
      :show-close="!configSaving" :close-on-press-escape="!configSaving" :close-on-click-modal="!configSaving">
      <el-alert type="info" :closable="false" style="margin-bottom: 12px" title="只扫描仓库根内你指定的文件；路径在本机保存前会校验存在性">
        <div style="font-size: 12px; line-height: 1.8">
          适用于与本平台同构的前端工程（Vue3 + Vite：路由文件 + 视图/API 目录 + 后端路由注册文件）。
          其他结构的项目可能扫不出候选——候选永远只是草稿素材，不会自动执行。
        </div>
      </el-alert>
      <el-form :model="configForm" :disabled="configSaving" label-width="140px">
        <el-form-item label="仓库根目录" required>
          <el-input v-model="configForm.repo_root" placeholder="被测系统仓库的绝对路径，如 /Users/me/shop" />
        </el-form-item>
        <el-form-item label="前端路由文件" required>
          <el-input v-model="configForm.routes_file" placeholder="相对仓库根，如 frontend/src/router/routes.ts" />
        </el-form-item>
        <el-form-item label="前端视图目录">
          <el-input v-model="configForm.views_dir" placeholder="可选，如 frontend/src/views" />
        </el-form-item>
        <el-form-item label="前端 API 目录">
          <el-input v-model="configForm.api_dir" placeholder="可选，如 frontend/src/api" />
        </el-form-item>
        <el-form-item label="后端路由文件">
          <el-input
            v-model="configForm.backendText"
            type="textarea"
            :rows="3"
            placeholder="可选，每行一条「文件路径 前缀」，如：&#10;backend/app/api/routes.py /api"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="configSaving" @click="configVisible = false">取消</el-button>
        <el-button type="primary" :loading="configSaving" @click="saveConfig">保存配置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, reactive, ref, watch } from "vue";
import { isAxiosError } from "axios";
import { ElMessage } from "element-plus";
import { useRouter } from "vue-router";
import E2EGuide from "@/components/E2EGuide.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import {
  type E2ECandidate,
  type E2ECandidates,
  type E2ESourceConfig,
  getE2eSourceConfig,
  importE2eCandidate,
  listE2eSourceCandidates,
  saveE2eSourceConfig,
  scanE2eSource,
} from "@/api/e2e";
import { type Project } from "@/api/projects";

const router = useRouter();
const projectId = ref<number | null>(null);
const projects = ref<Project[]>([]);
const candidates = ref<E2ECandidate[]>([]);
const filterKeyword = ref("");
const scanInfo = ref<{ scan_id: number; commit: string; project_id: number | null; warnings: string[] } | null>(null);
const pending = ref<"config" | "candidates" | "scan" | "save" | "import" | null>(null);
const loading = computed(() => pending.value === "candidates");
const scanning = computed(() => pending.value === "scan");
const config = ref<E2ESourceConfig | null>(null);
const configVisible = ref(false);
const configSaving = computed(() => pending.value === "save");
const failure = ref("");
const busy = computed(() => pending.value !== null);
// 同一项目也可能被切走再切回，不能仅比较项目编号。
let version = 0;
const configForm = reactive({ repo_root: "", routes_file: "", views_dir: "", api_dir: "", backendText: "" });

const currentProject = computed(() => projects.value.find((item) => item.id === projectId.value) ?? null);
const isBuiltin = computed(() => currentProject.value?.is_builtin === true);
/** 0030：内置项目（平台默认布局）与已配置源码位置的项目均可扫描 */
const mode = computed(() => {
  if (!currentProject.value) return "empty";
  if (pending.value === "config") return "checking";
  if (failure.value) return "failed";
  if (isBuiltin.value) return "builtin";
  return config.value ? "configured" : "blocked";
});
const canScan = computed(() => mode.value === "builtin" || mode.value === "configured");
const scanAlertTitle = computed(() => {
  if (mode.value === "builtin") return "智能发现：扫描平台自己的前端源码，自动找出「页面按钮 → 处理逻辑 → 后端接口」的可测路径";
  return `智能发现：扫描项目「${currentProject.value?.name ?? ""}」配置的源码（仓库根 ${config.value?.repo_root ?? ""}）`;
});
const scanWarnings = computed(() => scanInfo.value?.warnings ?? []);
const scanProjectName = computed(() => {
  const pid = scanInfo.value?.project_id;
  if (pid == null) return "未归属";
  const project = projects.value.find((item) => item.id === pid);
  return project ? project.name : `项目 #${pid}`;
});
const emptyDescription = computed(() => {
  if (mode.value === "empty") return "请选择具体项目。可使用内置项目，也可选择已配置源码位置的项目。";
  return "该项目未配置源码自动发现，可配置源码位置或手工创建场景";
});

/** 一键切换到内置项目：经 URL 深链触发 ProjectFilter 同步，避免父子状态失配 */
const builtinProjectId = computed(() => projects.value.find((item) => item.is_builtin)?.id ?? null);
function goBuiltin() {
  const pid = builtinProjectId.value;
  if (pid == null) return;
  router.push({ path: "/e2e/source", query: { project_id: String(pid) } });
}

const filteredCandidates = computed(() => {
  const kw = filterKeyword.value.trim().toLowerCase();
  if (!kw) return candidates.value;
  return candidates.value.filter(
    (item) => item.name.toLowerCase().includes(kw) || item.api.path.toLowerCase().includes(kw),
  );
});

function readFailure(error: unknown, target: "源码配置" | "候选"): string {
  const response = isAxiosError<{ detail?: unknown }>(error) ? error.response : undefined;
  const emptyDetail = target === "源码配置" ? "该项目未配置源码自动发现" : "该项目没有源码扫描记录（请先执行扫描）";
  if (response?.status === 404 && response.data?.detail === emptyDetail) return "";
  const status = response?.status;
  const advice = status === 401 || status === 403 ? "请确认登录状态和项目权限后重试" : "请检查连接后重试";
  return `${target}读取失败${status ? "（HTTP " + status + "）" : ""}，${advice}`;
}

function matchesProject(actual: number | null, expected: number) {
  if (actual === expected) return true;
  failure.value = "返回数据与所选项目不一致，已停止显示。请重新读取。";
  return false;
}

function acceptConfig(saved: E2ESourceConfig, pid: number) {
  if (!matchesProject(saved.project_id, pid)) return false;
  if (typeof saved.repo_root !== "string" || !saved.repo_root.trim()
    || typeof saved.routes_file !== "string" || !saved.routes_file.trim()
    || !Array.isArray(saved.backend_route_files)
    || !saved.backend_route_files.every(route => typeof route?.file === "string"
      && (route.prefix == null || typeof route.prefix === "string"))) {
    failure.value = "源码配置读取失败，返回数据不完整。请重试。";
    return false;
  }
  config.value = saved;
  return true;
}

// 下标是导入协议的一部分。任一行损坏时拒绝整批，避免过滤坏行后导入别的候选。
function readableCandidates(data: E2ECandidates) {
  return Number.isSafeInteger(data.scan_id) && data.scan_id > 0 && typeof data.commit === "string"
    && Array.isArray(data.warnings) && data.warnings.every(item => typeof item === "string")
    && Array.isArray(data.candidates) && data.candidates.every(row =>
      typeof row?.name === "string" && typeof row.api?.path === "string" && typeof row.api.method === "string"
      && typeof row.requires_review === "boolean" && typeof row.api.backend_match === "boolean"
      && (row.imported_scenario_id === null || (Number.isSafeInteger(row.imported_scenario_id) && row.imported_scenario_id > 0))
      && Array.isArray(row.source_refs) && row.source_refs.every(item => typeof item?.file === "string"));
}

async function readProject() {
  const request = ++version;
  const project = currentProject.value;
  config.value = null;
  configVisible.value = false;
  scanInfo.value = null;
  candidates.value = [];
  pending.value = null;
  failure.value = "";
  if (!project) return;
  if (!project.is_builtin) {
    pending.value = "config";
    try {
      const saved = await getE2eSourceConfig(project.id, { silent: true });
      if (version !== request || !acceptConfig(saved, project.id)) return;
    } catch (error) {
      if (version === request) failure.value = readFailure(error, "源码配置");
      return;
    } finally {
      if (version === request) pending.value = null;
    }
  }
  await load();
}

async function load() {
  const pid = projectId.value;
  if (!pid || !canScan.value || loading.value) return;
  const request = version;
  pending.value = "candidates";
  candidates.value = [];
  scanInfo.value = null;
  try {
    const data = await listE2eSourceCandidates(undefined, { params: { project_id: pid }, silent: true });
    if (version !== request || !matchesProject(data.project_id, pid)) return;
    if (!readableCandidates(data)) {
      failure.value = "候选读取失败，返回数据不完整。请重试。";
      return;
    }
    candidates.value = data.candidates;
    scanInfo.value = { scan_id: data.scan_id, commit: data.commit, project_id: pid, warnings: data.warnings ?? [] };
  } catch (error) {
    if (version === request) failure.value = readFailure(error, "候选");
  } finally {
    if (version === request) pending.value = null;
  }
}

async function scan() {
  const pid = projectId.value;
  if (!pid || !canScan.value || busy.value) return;
  const request = version;
  pending.value = "scan";
  try {
    const result = await scanE2eSource(pid);
    if (version !== request || !matchesProject(result.project_id, pid)) return;
    ElMessage.success(`扫描完成：${result.candidate_count} 个候选路径（项目「${currentProject.value?.name ?? ""}」）`);
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    if (version === request) pending.value = null;
  }
}

async function importCandidate(row: E2ECandidate) {
  const pid = projectId.value;
  if (!pid || busy.value || !canScan.value || scanInfo.value?.project_id !== pid || row.imported_scenario_id !== null) return;
  // 候选按客户端过滤展示：导入下标须换算回原始候选列表位置
  const index = candidates.value.findIndex((item) => item === row);
  if (index < 0) return;
  const request = version;
  pending.value = "import";
  try {
    const scenario = await importE2eCandidate(scanInfo.value.scan_id, index);
    if (version !== request || !matchesProject(scenario.project_id, pid)) return;
    ElMessage.success(`已导入为草稿场景 #${scenario.id}（补充断言并审核后可执行）`);
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    if (version === request) pending.value = null;
  }
}

function openConfig() {
  if (busy.value || (mode.value !== "blocked" && mode.value !== "configured")) return;
  configForm.repo_root = config.value?.repo_root ?? "";
  configForm.routes_file = config.value?.routes_file ?? "";
  configForm.views_dir = config.value?.views_dir ?? "";
  configForm.api_dir = config.value?.api_dir ?? "";
  configForm.backendText = (config.value?.backend_route_files ?? [])
    .map((item) => `${item.file} ${item.prefix}`.trim())
    .join("\n");
  configVisible.value = true;
}

async function saveConfig() {
  const pid = projectId.value;
  if (!pid || !configVisible.value || busy.value) return;
  const request = version;
  if (!configForm.repo_root.trim() || !configForm.routes_file.trim()) {
    ElMessage.warning("仓库根目录与前端路由文件必填");
    return;
  }
  const backendFiles = configForm.backendText
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const parts = line.split(/\s+/);
      return { file: parts[0], prefix: parts.slice(1).join(" ") };
    });
  pending.value = "save";
  try {
    const saved = await saveE2eSourceConfig({
      project_id: pid,
      repo_root: configForm.repo_root.trim(),
      routes_file: configForm.routes_file.trim(),
      views_dir: configForm.views_dir.trim(),
      api_dir: configForm.api_dir.trim(),
      backend_route_files: backendFiles,
    });
    if (version !== request) return;
    configVisible.value = false;
    if (!acceptConfig(saved, pid)) return;
    ElMessage.success(`源码配置已保存（仓库根 ${saved.repo_root}），现在可以扫描该项目`);
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    if (version === request) pending.value = null;
  }
}

watch(currentProject, () => {
  filterKeyword.value = "";
  void readProject();
}, { flush: "sync" });
onUnmounted(() => { version++; });
</script>
