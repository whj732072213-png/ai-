<template>
  <div class="page">
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>模型配置</template>
      <el-form :model="config" label-width="130px" style="max-width: 720px">
        <el-form-item label="供应商">
          <el-select v-model="config.provider" style="width: 200px">
            <el-option label="DeepSeek" value="deepseek" />
            <el-option label="OpenAI 兼容" value="openai" />
          </el-select>
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="config.base_url" placeholder="https://api.deepseek.com/v1" />
        </el-form-item>
        <el-form-item label="模型名">
          <el-select
            v-model="config.model"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="从列表选择，或输入服务商支持的模型名"
            style="width: 100%"
          >
            <el-option v-for="item in modelOptions" :key="item" :label="item" :value="item" />
          </el-select>
          <div class="muted" style="width: 100%; line-height: 1.6">
            不同服务商支持的模型名不同；连接失败时会自动把服务端支持的模型名补充到下拉里。
          </div>
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="config.api_key" type="password" show-password :placeholder="hasKey ? '已配置，留空则保持不变' : '请输入 API Key'" />
        </el-form-item>
        <el-form-item label="Temperature">
          <el-input-number v-model="config.temperature" :min="0" :max="2" :step="0.1" />
        </el-form-item>
        <el-form-item label="Embedding 模型">
          <div style="display: flex; gap: 8px; width: 100%">
            <el-select
              v-model="config.embedding_model"
              filterable
              allow-create
              default-first-option
              clearable
              placeholder="留空 = 关闭语义去重；也可输入服务商支持的 embedding 模型名"
              style="flex: 1"
            >
              <el-option v-for="item in embeddingModelOptions" :key="item.name" :label="item.name" :value="item.name">
                <div style="display: flex; align-items: baseline; justify-content: space-between; gap: 16px; width: 100%">
                  <span style="flex: none">{{ item.name }}</span>
                  <span style="font-size: 11px; color: #909399; overflow: hidden; text-overflow: ellipsis; white-space: nowrap">{{ item.desc }}</span>
                </div>
              </el-option>
            </el-select>
            <el-button :loading="testingEmbedding" :disabled="!config.base_url" @click="testEmbedding">测试 Embedding</el-button>
          </div>
          <div class="muted" style="width: 100%; line-height: 1.7; margin-top: 4px">
            <div><b>用途</b>：需求分析后对相似需求做语义去重；<b>留空 = 关闭</b>，回退到字面相似度（漏检更多）。</div>
            <div>
              <b>怎么填</b>：与上方共用 Base URL / API Key，因此要求该服务商同时提供 chat 与 OpenAI 兼容的 <code>/embeddings</code> 接口；可点「测试 Embedding」验证（返回向量维度即成功）。
            </div>
            <div>
              <b>常见示例</b>：<code>text-embedding-3-small</code>（OpenAI，1536 维）、<code>bge-m3</code>（BAAI 开源，1024 维）、<code>nomic-embed-text</code>（Ollama 本地，768 维）。
              若当前服务商不支持 <code>/embeddings</code>（测试会明确报错），留空即可，不影响需求分析主流程。
            </div>
          </div>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" @click="save">保存配置</el-button>
          <el-button :loading="testing" @click="testConnection">测试连接</el-button>
        </el-form-item>
      </el-form>
      <span class="muted">API Key 加密存储、不回传前端；也可继续使用环境变量 ATP_LLM_API_KEY。</span>
    </el-card>

    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="toolbar" style="margin: 0">
          <span>Prompt 管理</span>
          <el-tag size="small" type="info" effect="plain">预留能力</el-tag>
          <el-button type="primary" size="small" @click="openPromptCreate">新建 Prompt</el-button>
        </div>
      </template>
      <div class="muted" style="margin-bottom: 8px; line-height: 1.6">
        当前生成链路使用内置 Prompt 模板（<code>backend/app/core/prompt.py</code>），本表保存的配置<strong>暂不生效</strong>，仅作后续版本预留。
      </div>
      <el-table :data="prompts" size="small">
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
          <span class="muted">共 {{ logsTotal }} 条</span>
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
      <el-table :data="logs" v-loading="logsLoading" size="small" max-height="480">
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
        <el-table-column label="成本(USD)" width="110">
          <template #default="{ row }">{{ Number(row.cost || 0) > 0 ? Number(row.cost).toFixed(5) : "0" }}</template>
        </el-table-column>
        <el-table-column prop="latency_ms" label="耗时(ms)" width="100" />
        <el-table-column label="时间" width="180">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-model:current-page="logPage"
        v-model:page-size="logSize"
        :total="logsTotal"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        size="small"
        style="margin-top: 8px; justify-content: flex-end"
        @current-change="loadLogs"
        @size-change="applyLogFilter"
      />
    </el-card>

    <el-dialog v-model="promptVisible" :title="promptForm.id ? '编辑 Prompt' : '新建 Prompt'" width="640px">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        title="提示：本表为预留能力，当前生成链路使用内置 Prompt 模板（backend/app/core/prompt.py），此处保存的配置暂不生效。"
      />
      <el-form :model="promptForm" label-width="100px">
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
        <el-form-item label="内容"><el-input v-model="promptForm.content" type="textarea" :rows="8" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="promptVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingPrompt" @click="savePrompt">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref } from "vue";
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
const dirty = computed(() => JSON.stringify(config.value) !== savedSnapshot.value);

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

async function loadConfig() {
  const data = await getAiConfig();
  config.value = {
    provider: data.provider || "deepseek",
    base_url: data.base_url || "https://api.deepseek.com/v1",
    model: data.model || "deepseek-chat",
    api_key: "",
    temperature: data.temperature ?? 0,
    embedding_model: data.embedding_model || "",
  };
  hasKey.value = Boolean(data.has_key);
  if (data.embedding_model && !embeddingModelOptions.value.some((item) => item.name === data.embedding_model)) {
    embeddingModelOptions.value.push({ name: data.embedding_model, desc: "已保存的自定义模型" });
  }
  savedSnapshot.value = JSON.stringify(config.value);
}

function validate(): boolean {
  if (!(config.value.base_url || "").trim()) {
    ElMessage.warning("请填写 Base URL");
    return false;
  }
  if (!(config.value.model || "").trim()) {
    ElMessage.warning("请填写模型名");
    return false;
  }
  if (!hasKey.value && !(config.value.api_key || "").trim()) {
    ElMessage.warning("请填写 API Key");
    return false;
  }
  return true;
}

async function save() {
  if (!validate()) return;
  saving.value = true;
  try {
    const payload: Record<string, unknown> = {
      provider: config.value.provider,
      base_url: config.value.base_url,
      model: config.value.model,
      temperature: config.value.temperature,
      embedding_model: config.value.embedding_model || "",
    };
    if (config.value.api_key) {
      payload.api_key = config.value.api_key;
    }
    await saveAiConfig(payload);
    ElMessage.success("配置已保存");
    savedSnapshot.value = JSON.stringify(config.value);
    await loadConfig();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    saving.value = false;
  }
}

async function testConnection() {
  if (!validate()) return;
  testing.value = true;
  try {
    const payload: Record<string, unknown> = {
      base_url: config.value.base_url,
      model: config.value.model,
    };
    if (config.value.api_key) {
      payload.api_key = config.value.api_key;
    }
    const result = await testAiConnection(payload);
    if (result.ok) {
      ElMessage.success(`连接成功，耗时 ${result.latency_ms}ms；如需生效请点击「保存配置」`);
    } else {
      ElMessage.error(`连接失败：${result.error}`);
      if (result.error && result.error.includes("模型名不受支持")) {
        const suggested = (result.error.split("请改用：")[1] || "")
          .split(/[、,，\s]+/)
          .map((item) => item.trim())
          .filter(Boolean);
        for (const name of suggested) {
          if (!modelOptions.value.includes(name)) {
            modelOptions.value.push(name);
          }
        }
      }
    }
  } finally {
    testing.value = false;
  }
}

async function loadPrompts() {
  prompts.value = await listPrompts();
}

async function loadLogs() {
  logsLoading.value = true;
  try {
    const page = await listCallLogs({
      task_type: logTaskType.value || undefined,
      status: logStatus.value || undefined,
      page: logPage.value,
      size: logSize.value,
    });
    logs.value = page.items;
    logsTotal.value = page.total;
  } finally {
    logsLoading.value = false;
  }
}

function applyLogFilter() {
  logPage.value = 1;
  void loadLogs();
}

async function testEmbedding() {
  if (!(config.value.base_url || "").trim()) {
    ElMessage.warning("请先填写 Base URL");
    return;
  }
  if (!(config.value.embedding_model || "").trim()) {
    ElMessage.warning("请先填写 Embedding 模型（留空表示关闭语义去重）");
    return;
  }
  if (!hasKey.value && !(config.value.api_key || "").trim()) {
    ElMessage.warning("请先填写 API Key");
    return;
  }
  const payload: Record<string, unknown> = {
    base_url: config.value.base_url,
    embedding_model: config.value.embedding_model,
  };
  if (config.value.api_key) {
    payload.api_key = config.value.api_key;
  }
  testingEmbedding.value = true;
  try {
    const result = await testAiEmbedding(payload);
    if (result.ok) {
      ElMessage.success(
        `Embedding 可用：${result.model || config.value.embedding_model} 返回 ${result.dimension} 维向量，耗时 ${result.latency_ms}ms；保存配置后生效`,
      );
    } else {
      ElMessage.error(`Embedding 测试失败：${result.error || "未知错误"}`);
    }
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
  } finally {
    savingPrompt.value = false;
  }
}

onMounted(async () => {
  await loadConfig();
  await loadPrompts();
  await loadLogs();
});
</script>
