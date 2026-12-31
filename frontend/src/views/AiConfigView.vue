<template>
  <div class="page ai-settings">
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>模型配置</template>
      <div v-if="configFailed" role="alert" class="retry">
        未能读取已有配置。请先重试，避免覆盖原有设置。
        <el-button :loading="configLoading" @click="loadConfig">重新读取配置</el-button>
      </div>
      <div v-else-if="configLoading" role="status" class="muted">正在读取模型配置…</div>
      <el-form :model="config" :disabled="!ready || saving" :label-position="narrow ? 'top' : 'right'"
        label-width="130px" style="max-width: 720px" @submit.prevent>
        <el-form-item label="供应商">
          <el-select v-model="config.provider" aria-label="供应商" style="width: min(100%, 220px)">
            <el-option label="DeepSeek" value="deepseek" />
            <el-option label="OpenAI 兼容" value="openai" />
          </el-select>
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="config.base_url" aria-label="Base URL" placeholder="https://api.deepseek.com/v1" />
        </el-form-item>
        <el-form-item label="模型名">
          <el-select
            v-model="config.model"
            aria-label="模型名"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择或输入模型名"
            style="width: 100%"
          >
            <el-option v-for="item in modelOptions" :key="item" :label="item" :value="item" />
          </el-select>
          <div class="muted" style="width: 100%; line-height: 1.6">
            可输入自定义模型名后按回车。连接测试若返回可选模型，列表会自动补充。
          </div>
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="config.api_key" aria-label="API Key" type="password" autocomplete="off" show-password
            :placeholder="hasKey ? '已配置，留空则保持不变' : '请输入 API Key'" />
        </el-form-item>
        <el-form-item label="Temperature">
          <el-input-number v-model="config.temperature" :min="0" :max="2" :step="0.1" />
        </el-form-item>
        <el-form-item label="Embedding 模型">
          <div class="embedding">
            <el-select
              v-model="config.embedding_model"
              aria-label="Embedding 模型"
              filterable
              allow-create
              default-first-option
              clearable
              placeholder="留空关闭语义去重"
              style="width:100%;min-width:0"
            >
              <el-option v-for="item in embeddingModelOptions" :key="item.name" :label="item.name" :value="item.name">
                <div class="model-option">
                  <span>{{ item.name }}</span>
                  <span v-if="!narrow" class="muted">{{ item.desc }}</span>
                </div>
              </el-option>
            </el-select>
            <el-button
              :loading="testingEmbedding"
              :disabled="!ready || saving || !config.base_url || testing"
              :title="config.base_url ? '测试 Embedding 连通性（返回向量维度即成功）' : '请先填写上方 Base URL'"
              @click="testEmbedding"
              >测试 Embedding</el-button
            >
          </div>
          <div class="muted embed-help">
            <div v-if="config.embedding_model">已选 {{ config.embedding_model }}</div>
            选填。留空按文字相似度去重，不影响需求分析。可输入模型名后按回车。
            <details><summary>如何选择模型</summary>
              与上方共用 Base URL 和 API Key。服务商需支持 <code>/embeddings</code> 接口。
              <div v-for="item in embeddingModelOptions" :key="item.name">{{ item.name }} · {{ item.desc }}</div>
            </details>
          </div>
          <div v-if="embeddingNote" class="result" :role="embeddingNote.ok ? 'status' : 'alert'">{{embeddingNote.text}}</div>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" :disabled="!ready || testing || testingEmbedding" @click="save">保存配置</el-button>
          <el-button :loading="testing" :disabled="!ready || saving || testingEmbedding" @click="testConnection">测试连接</el-button>
          <div v-if="configNote" class="result" :role="configNote.ok ? 'status' : 'alert'">{{configNote.text}}</div>
        </el-form-item>
      </el-form>
      <span class="muted">API Key 加密存储，不回传前端。连接测试会向填写的服务地址发出请求，保存配置不会自动测试。</span>
    </el-card>

    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="toolbar" style="margin: 0">
          <span>Prompt 管理</span>
          <el-tag size="small" type="info" effect="plain">预留能力</el-tag>
          <el-button type="primary" size="small" :disabled="promptsFailed || promptsLoading" @click="openPromptCreate">新建 Prompt</el-button>
        </div>
      </template>
      <div class="muted" style="margin-bottom: 8px; line-height: 1.6">
        当前生成链路使用内置 Prompt 模板（<code>backend/app/core/prompt.py</code>），本表保存的配置<strong>暂不生效</strong>，仅作后续版本预留。
      </div>
      <div v-if="promptsFailed" class="retry" role="alert">
        无法读取 Prompt 列表。<el-button @click="loadPrompts">重新读取列表</el-button>
      </div>
      <el-table v-else :data="prompts" size="small" v-loading="promptsLoading">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="name" label="名称" width="160" />
        <el-table-column label="任务类型" width="180">
          <template #default="{ row }">{{ llmTaskTypeLabel(row.task_type) }}</template>
        </el-table-column>
        <el-table-column prop="version" label="版本" width="90" />
        <el-table-column prop="is_active" label="启用" width="80">
          <template #default="{ row }">{{ row.is_active ? "是" : "否" }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button link type="primary" @click="openPromptEdit(row)">编辑</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="toolbar" style="margin: 0; flex-wrap: wrap; row-gap: 8px">
          <span>调用日志</span>
          <span v-if="!logsFailed && !logsLoading" class="muted">共 {{ logsTotal }} 条</span>
          <el-select v-model="logTaskType" placeholder="任务类型" clearable style="width: 200px" @change="applyLogFilter">
            <el-option label="需求抽取" value="requirement_extraction" />
            <el-option label="功能用例生成" value="functional_case" />
            <el-option label="需求评审" value="requirement_review" />
            <el-option label="需求测试点生成" value="requirement_testpoint" />
            <el-option label="文档歧义评审" value="document_ambiguity_review" />
            <el-option label="评测 LLM 评审" value="evaluation_judge" />
          </el-select>
          <el-select v-model="logStatus" placeholder="状态" clearable style="width: 140px" @change="applyLogFilter">
            <el-option label="成功" value="ok" />
            <el-option label="缓存命中" value="cache_hit" />
            <el-option label="错误" value="error" />
            <el-option label="结构错误" value="schema_invalid" />
          </el-select>
          <el-button :loading="logsLoading" @click="loadLogs">刷新</el-button>
        </div>
      </template>
      <div v-if="logsFailed" class="retry" role="alert">调用日志读取失败，请点击「刷新」重试。</div>
      <el-table v-else :data="logs" v-loading="logsLoading" size="small" max-height="480">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column label="任务" width="170">
          <template #default="{ row }">{{ llmTaskTypeLabel(row.task_type) || "-" }}</template>
        </el-table-column>
        <el-table-column label="模型" width="150">
          <template #default="{ row }">{{ row.model || "-" }}</template>
        </el-table-column>
        <el-table-column prop="prompt_version" label="Prompt" width="90" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="llmLogStatusTagType(row.status)">{{ llmLogStatusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="tokens_in" label="入 Tokens" width="100" />
        <el-table-column prop="tokens_out" label="出 Tokens" width="100" />
        <el-table-column width="124">
          <template #header>
            <el-tooltip content="平台按每千输入 0.001、每千输出 0.002 美元固定估算，未区分模型或实际折扣。日志缺失时总量可能偏低，实际费用请核对服务商账单。">
              <span>估算成本 (USD)</span>
            </el-tooltip>
          </template>
          <template #default="{ row }">{{ Number(row.cost || 0) > 0 ? Number(row.cost).toFixed(5) : "0" }}</template>
        </el-table-column>
        <el-table-column prop="latency_ms" label="耗时(ms)" width="100" />
        <el-table-column label="时间" width="180">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-if="!logsFailed && (logsTotal > 20 || logPage > 1)"
        v-model:current-page="logPage"
        v-model:page-size="logSize"
        :total="logsTotal"
        :page-sizes="[20, 50, 100]"
        :layout="narrow ? 'prev, pager, next' : 'total, sizes, prev, pager, next'" :pager-count="5"
        size="small"
        style="margin-top: 8px; justify-content: flex-end"
        @current-change="loadLogs"
        @size-change="applyLogFilter"
      />
    </el-card>

    <el-dialog v-model="promptVisible" :title="promptForm.id ? '编辑 Prompt' : '新建 Prompt'"
      class="prompt-dialog" width="min(640px, calc(100vw - 24px))" align-center
      :close-on-click-modal="false" :show-close="!savingPrompt" :close-on-press-escape="!savingPrompt">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        title="仅保存模板。当前生成仍使用内置 Prompt。"
      />
      <el-form :model="promptForm" :disabled="savingPrompt" :label-position="narrow ? 'top' : 'right'" label-width="100px">
        <el-form-item label="名称"><el-input v-model="promptForm.name" /></el-form-item>
        <el-form-item label="任务类型">
          <el-select
            v-model="promptForm.task_type"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择或输入任务类型"
            style="width: 100%"
          >
            <el-option v-for="(label, value) in LLM_TASK_TYPE_MAP" :key="value" :label="`${label}（${value}）`" :value="value" />
          </el-select>
        </el-form-item>
        <el-form-item label="版本"><el-input v-model="promptForm.version" /></el-form-item>
        <el-form-item label="启用"><el-switch v-model="promptForm.is_active" /></el-form-item>
        <el-form-item label="内容"><el-input v-model="promptForm.content" type="textarea" :rows="narrow ? 4 : 8" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="savingPrompt" @click="promptVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingPrompt" @click="savePrompt">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { onBeforeRouteLeave } from "vue-router";

import { formatDateTime } from "@/utils/datetime";
import { LLM_TASK_TYPE_MAP, llmLogStatusLabel, llmLogStatusTagType, llmTaskTypeLabel } from "@/utils/labels";
import {
  createPrompt,
  getAiConfig,
  listCallLogs,
  listPrompts,
  saveAiConfig,
  testAiConnection,
  testAiEmbedding,
  updatePrompt,
} from "@/api/ai";

const config = ref<any>({ provider: "deepseek", base_url: "", model: "", api_key: "", temperature: 0, embedding_model: "" });
const hasKey = ref(false);
const narrow = useNarrowLayout(680);
type Note = {ok:boolean; text:string};
const configNote = ref<Note>();
const embeddingNote = ref<Note>();
const configLoading = ref(false);
const configFailed = ref(false);
const promptsLoading = ref(false);
const promptsFailed = ref(false);
const logsFailed = ref(false);
const quiet = {silent:true,timeout:30000};
let logsRequest = 0;
let edit = 0;
const modelOptions = ref<string[]>(["deepseek-chat", "deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro"]);
const embeddingModelOptions = ref<{ name: string; desc: string }[]>([
  { name: "text-embedding-3-small", desc: "OpenAI · 1536 维 · 通用便宜" },
  { name: "text-embedding-3-large", desc: "OpenAI · 3072 维 · 精度更高" },
  { name: "bge-m3", desc: "BAAI 开源 · 1024 维 · 多语言" },
  { name: "bge-large-zh-v1.5", desc: "BAAI 开源 · 1024 维 · 中文" },
  { name: "nomic-embed-text", desc: "Ollama 本地 · 768 维" },
]);
const saving = ref(false);
const testing = ref(false);
const testingEmbedding = ref(false);
const prompts = ref<any[]>([]);
const logs = ref<any[]>([]);
const logsTotal = ref(0);
const logsLoading = ref(false);
const logPage = ref(1);
const logSize = ref(20);
const logTaskType = ref("");
const logStatus = ref("");
const promptVisible = ref(false);
const promptForm = ref<any>({ id: 0, name: "", task_type: "", version: "v1", content: "", is_active: true });

// 快照比较：deep watch 的微任务复位时序会误报 dirty，改为与已保存快照做序列化比较
const savedSnapshot = ref("");
const ready = computed(() => !!savedSnapshot.value && !configFailed.value && !configLoading.value);
const dirty = computed(() => ready.value && JSON.stringify(config.value) !== savedSnapshot.value);
watch(config, () => {
  edit++;
  configNote.value = embeddingNote.value = undefined;
}, {deep:true,flush:"sync"});

onBeforeRouteLeave(async () => {
  if (!dirty.value) return true;
  try {
    await ElMessageBox.confirm("AI 配置有未保存的修改，确定离开吗？", "未保存修改", {
      type: "warning",
      confirmButtonText: "离开",
      cancelButtonText: "留在本页",
    });
    return true;
  } catch {
    return false;
  }
});

function beforeUnloadHandler(event: BeforeUnloadEvent) {
  if (dirty.value) {
    event.preventDefault();
    event.returnValue = "";
  }
}

onMounted(() => {
  window.addEventListener("beforeunload", beforeUnloadHandler);
});
onUnmounted(() => {
  window.removeEventListener("beforeunload", beforeUnloadHandler);
});

function validConfig(data: Record<string,unknown>) {
  return typeof data?.has_key === "boolean" && typeof data.is_active === "boolean" &&
    typeof data.provider === "string" && typeof data.base_url === "string" && typeof data.model === "string" &&
    Number.isFinite(data.temperature) && (data.embedding_model == null || typeof data.embedding_model === "string");
}

async function loadConfig() {
  if (configLoading.value) return;
  configLoading.value = true;
  try {
    const data = await getAiConfig(quiet);
    if (!validConfig(data)) throw Error();
    acceptConfig(data);
    configFailed.value = false;
  } catch {
    configFailed.value = true;
  } finally {
    configLoading.value = false;
  }
}

// 只接收服务端的公开字段。保存回执即为已提交的配置，避免再次读取覆盖新输入。
function acceptConfig(data: Record<string,any>) {
  config.value = {
    provider: data.provider || "deepseek",
    base_url: data.base_url || "https://api.deepseek.com/v1",
    model: data.model || "deepseek-chat",
    api_key: "",
    temperature: data.temperature ?? 0,
    embedding_model: data.embedding_model || "",
  };
  hasKey.value = data.has_key;
  if (data.model && !modelOptions.value.includes(data.model)) modelOptions.value.push(data.model);
  if (data.embedding_model && !embeddingModelOptions.value.some((item) => item.name === data.embedding_model)) {
    embeddingModelOptions.value.push({ name: data.embedding_model, desc: "已保存的自定义模型" });
  }
  savedSnapshot.value = JSON.stringify(config.value);
}

function inputProblem(embedding=false) {
  if (!config.value.base_url?.trim()) return "请填写 Base URL";
  if (embedding && !config.value.embedding_model?.trim()) return "请先选择或填写 Embedding 模型";
  if (!embedding && !config.value.model?.trim()) return "请填写模型名";
  if (!hasKey.value && !config.value.api_key?.trim()) return "请填写 API Key";
  if (config.value.api_key && !config.value.api_key.trim()) return "API Key 不能只含空格。保留原值请清空输入框。";
  return "";
}

function connectionFields() {
  const {base_url,api_key} = config.value;
  return { base_url:base_url.trim(), ...(api_key ? {api_key:api_key.trim()} : {}) };
}

async function save() {
  if (!ready.value || saving.value || testing.value || testingEmbedding.value) return;
  const issue = inputProblem();
  if (issue || !Number.isFinite(config.value.temperature)) {
    configNote.value = {ok:false,text:issue || "请填写 Temperature"};
    return;
  }
  const form = config.value;
  const payload = {
    ...connectionFields(),provider:form.provider, model:form.model.trim(),temperature:form.temperature,
    embedding_model:form.embedding_model?.trim() || "",
  };
  saving.value = true;
  configNote.value = undefined;
  try {
    const data = await saveAiConfig(payload, quiet);
    if (!validConfig(data) || !data.has_key || !data.is_active || data.provider !== payload.provider ||
        data.base_url !== payload.base_url || data.model !== payload.model ||
        data.temperature !== payload.temperature || (data.embedding_model || "") !== payload.embedding_model) throw Error();
    acceptConfig(data);
    configNote.value = {ok:true,text:"配置已保存。可点击「测试连接」核实服务是否可用。"};
  } catch {
    configNote.value = {ok:false,text:"未确认保存结果，填写内容已保留。请核对服务地址和连接后重试。"};
  } finally {
    saving.value = false;
  }
}

function describeFailure(reason?: string) {
  const message = typeof reason === "string" ? reason.slice(0,500) : "";
  const key = config.value.api_key?.trim();
  return (key ? message.split(key).join("***") : message) || "响应不完整，请核对地址和模型名后再试。";
}

function suggestModels(message: string) {
  if (!message.includes("模型名不受支持")) return;
  const candidates = (message.split("请改用：")[1] || "").split(/[、,，\s]+/);
  for (const name of candidates) {
    if (/^[\w./:-]{1,100}$/.test(name) && !modelOptions.value.includes(name)) modelOptions.value.push(name);
  }
}

function validLatency(ms: number) {
  return Number.isFinite(ms) && ms >= 0;
}

async function testConnection() {
  if (!ready.value || saving.value || testing.value || testingEmbedding.value) return;
  const issue = inputProblem();
  if (issue) {
    configNote.value = {ok:false,text:issue};
    return;
  }
  const started = edit;
  testing.value = true;
  configNote.value = undefined;
  try {
    const result = await testAiConnection({...connectionFields(),model:config.value.model.trim()},quiet);
    if (started !== edit) return;
    if (result?.ok === true && validLatency(result.latency_ms)) {
      configNote.value = {ok:true,text:"连接成功，耗时 " + result.latency_ms + " 毫秒。" +
        (dirty.value ? "本次仅测试，修改还未保存。" : "")};
    } else {
      const message = describeFailure(result?.error);
      configNote.value = {ok:false,text:"连接失败。"+message};
      suggestModels(message);
    }
  } catch {
    if (started === edit) configNote.value = {ok:false,text:"未收到连接测试结果。请检查网络后重新测试。"};
  } finally {
    testing.value = false;
  }
}

async function loadPrompts() {
  if (promptsLoading.value) return;
  promptsLoading.value = true;
  try {
    const entries = await listPrompts(undefined,quiet);
    if (!Array.isArray(entries)) throw Error();
    prompts.value = entries;
    promptsFailed.value = false;
  } catch {
    promptsFailed.value = true;
  } finally {
    promptsLoading.value = false;
  }
}

async function loadLogs() {
  const seq = ++logsRequest;
  logsLoading.value = true;
  logs.value = [];
  try {
    const page = await listCallLogs({
      task_type: logTaskType.value || undefined,
      status: logStatus.value || undefined,
      page: logPage.value,
      size: logSize.value,
    },quiet);
    if (seq !== logsRequest) return;
    if (!Array.isArray(page?.items) || !Number.isInteger(page.total) || page.total < page.items.length ||
        page.page !== logPage.value || page.size !== logSize.value) throw Error();
    logs.value = page.items;
    logsTotal.value = page.total;
    logsFailed.value = false;
  } catch {
    if (seq === logsRequest) logsFailed.value = true;
  } finally {
    if (seq === logsRequest) logsLoading.value = false;
  }
}

function applyLogFilter() {
  logPage.value = 1;
  void loadLogs();
}

async function testEmbedding() {
  if (!ready.value || saving.value || testing.value || testingEmbedding.value) return;
  const issue = inputProblem(true);
  if (issue) {
    embeddingNote.value = {ok:false,text:issue};
    return;
  }
  const started = edit;
  const model = config.value.embedding_model.trim();
  testingEmbedding.value = true;
  embeddingNote.value = undefined;
  try {
    const result = await testAiEmbedding({...connectionFields(),embedding_model:model},quiet);
    if (started !== edit) return;
    if (result?.ok === true && result.model === model && Number.isSafeInteger(result.dimension) &&
        result.dimension > 0 && validLatency(result.latency_ms)) {
      embeddingNote.value = {ok:true,text:model + " 返回 " + result.dimension + " 维向量，耗时 " +
        result.latency_ms + " 毫秒。" + (dirty.value ? "本次仅测试，修改还未保存。" : "")};
    } else {
      embeddingNote.value = {ok:false,text:"Embedding 测试失败。"+describeFailure(result?.error)};
    }
  } catch {
    if (started === edit) embeddingNote.value = {ok:false,text:"未收到 Embedding 测试结果。请检查网络后重新测试。"};
  } finally {
    testingEmbedding.value = false;
  }
}

function openPromptCreate() {
  promptForm.value = { id: 0, name: "", task_type: "", version: "v1", content: "", is_active: true };
  promptVisible.value = true;
}

function openPromptEdit(row: any) {
  promptForm.value = { ...row };
  promptVisible.value = true;
}

const savingPrompt = ref(false);

async function savePrompt() {
  if (savingPrompt.value) return;
  const payload = {
    name: promptForm.value.name,
    task_type: promptForm.value.task_type,
    version: promptForm.value.version,
    content: promptForm.value.content,
    is_active: promptForm.value.is_active,
  };
  savingPrompt.value = true;
  try {
    if (promptForm.value.id) {
      await updatePrompt(promptForm.value.id, payload);
    } else {
      await createPrompt(payload);
    }
    // A6：明示当前生成链路不使用该 Prompt 配置（预留能力），避免「已保存」误导
    ElMessage.success("已保存，当前生成链路暂不使用（预留能力）");
    promptVisible.value = false;
    await loadPrompts();
  } catch {
    // 全局提示返回错误，保留输入供更正。
  } finally {
    savingPrompt.value = false;
  }
}

onMounted(() => {
  void loadConfig();
  void loadPrompts();
  void loadLogs();
});
</script>

<style scoped>
.ai-settings { overflow-wrap: anywhere; }
.ai-settings .el-card { min-width: 0; }
.embedding { display: grid; gap: 8px; grid-template-columns: minmax(0, 1fr) auto; width: 100%; }
.embed-help { margin-top: 6px; width: 100%; line-height: 1.6; }
.embed-help summary { cursor: pointer; color: var(--el-color-primary); padding: 3px 0; }
.model-option { display: flex; justify-content: space-between; gap: 14px; }
.model-option .muted { min-width: 0; text-overflow: ellipsis; overflow: hidden; }
.retry, .result { color: var(--app-danger-text); line-height: 1.5; padding: 6px 0; }
.retry { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.result { flex-basis: 100%; }
.result[role=status] { color: var(--app-text-primary); }
:deep(.prompt-dialog) { max-height: calc(100dvh - 24px); display: flex; flex-direction: column; }
:deep(.prompt-dialog .el-dialog__body) { min-height: 0; overflow-y: auto; }
:deep(.prompt-dialog .el-form-item:last-child) { margin-bottom: 0; }
@media (max-width: 680px) {
  .embedding { grid-template-columns: minmax(0, 1fr); }
  .ai-settings :deep(.el-form-item__content) { min-width: 0; }
  .ai-settings :deep(.el-card__body), .ai-settings :deep(.el-card__header) { padding: 14px; }
  .ai-settings :deep(.el-input-number) { max-width: 100%; }
  .ai-settings :deep(.el-pagination) { white-space: normal; }
}
</style>
