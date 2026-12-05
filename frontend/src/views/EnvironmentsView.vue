<template>
  <div class="page">
    <div class="toolbar">
      <el-button type="primary" @click="openCreate">新建环境</el-button>
      <el-button @click="load">刷新</el-button>
      <span class="muted">Token 仅存本机数据库、不回显；留空则保持不变</span>
    </div>

    <el-table :data="environments" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="name" label="环境名" min-width="140" />
      <el-table-column prop="base_url" label="Base URL" min-width="220" show-overflow-tooltip />
      <el-table-column prop="allow_hosts" label="允许 Host" min-width="200">
        <template #default="{ row }">
          <el-tag v-for="host in row.allow_hosts || []" :key="host" size="small" style="margin-right: 4px">{{ host }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="timeout" label="超时(s)" width="90" />
      <el-table-column label="响应上限" width="130">
        <template #default="{ row }">{{ formatBytes(row.max_response_bytes) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
        </template>
      </el-table-column>
        <template #empty>
          <el-empty v-if="!loading && environments.length === 0" description="暂无环境，点击「新建环境」开始" :image-size="70" />
        </template>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑环境' : '新建环境'" width="560px">
      <el-form :model="form" label-width="130px">
        <el-form-item label="环境名" required>
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="form.base_url" placeholder="https://api.example.com" />
        </el-form-item>
        <el-form-item label="Token">
          <el-input
            v-model="form.token"
            type="password"
            show-password
            :placeholder="form.id ? '留空保持不变（当前版本不可清空）' : '可选；明文存于本机数据库，不回显'"
          />
          <div class="muted" style="width: 100%; line-height: 1.6">
            Token 会作为执行请求的 Bearer Token 注入；执行快照与导出均按值脱敏。
          </div>
        </el-form-item>
        <el-form-item label="允许 Host">
          <el-input v-model="form.allowHostsText" placeholder="逗号分隔，如 api.example.com,127.0.0.1" />
          <div class="muted" style="width: 100%; line-height: 1.6">
            除 Base URL 主机外，额外允许执行器访问的域名/IP（逗号分隔）；本地服务填 127.0.0.1。列出的主机显式放行，留空则仅允许 Base URL 主机。
          </div>
        </el-form-item>
        <el-form-item label="超时(秒)">
          <el-input-number v-model="form.timeout" :min="1" :max="600" />
          <div class="muted" style="width: 100%; line-height: 1.6">单个请求超时时间，超时判为执行失败。</div>
        </el-form-item>
        <el-form-item label="响应上限(字节)">
          <el-input-number v-model="form.max_response_bytes" :min="10000" :max="100000000" :step="100000" />
          <div class="muted" style="width: 100%; line-height: 1.6">
            当前约 {{ formatBytes(form.max_response_bytes) }}；超过即中断读取，避免大响应拖慢执行。
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { onMounted, ref } from "vue";

import { listEnvironments, saveEnvironment, type Environment } from "@/api/environments";

const loading = ref(false);
const saving = ref(false);
const environments = ref<Environment[]>([]);
const dialogVisible = ref(false);
const form = ref<any>({ id: 0, name: "", base_url: "", token: "", allowHostsText: "", timeout: 30, max_response_bytes: 2000000 });

function formatBytes(value: number): string {
  const n = Number(value || 0);
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

async function load() {
  loading.value = true;
  try {
    environments.value = await listEnvironments();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  form.value = { id: 0, name: "", base_url: "", token: "", allowHostsText: "", timeout: 30, max_response_bytes: 2000000 };
  dialogVisible.value = true;
}

function openEdit(row: Environment) {
  form.value = {
    id: row.id,
    name: row.name,
    base_url: row.base_url,
    token: "",
    allowHostsText: (row.allow_hosts || []).join(", "),
    timeout: row.timeout ?? 30,
    max_response_bytes: row.max_response_bytes ?? 2000000,
  };
  dialogVisible.value = true;
}

async function save() {
  const name = (form.value.name || "").trim();
  if (!name) {
    ElMessage.warning("请填写环境名");
    return;
  }
  const baseUrl = (form.value.base_url || "").trim();
  if (baseUrl && !/^https?:\/\//i.test(baseUrl)) {
    ElMessage.warning("Base URL 必须以 http:// 或 https:// 开头");
    return;
  }
  if (!form.value.id) {
    const duplicate = environments.value.find((item) => item.name === name);
    if (duplicate) {
      try {
        await ElMessageBox.confirm(
          `已存在同名环境「${duplicate.name}」，继续保存会覆盖它的 Base URL / Token / 白名单 / 超时等配置。确认覆盖？`,
          "同名环境",
          { type: "warning", confirmButtonText: "覆盖保存", cancelButtonText: "取消" },
        );
      } catch {
        return;
      }
    }
  }
  const payload: Record<string, unknown> = {
    name,
    base_url: baseUrl,
    allow_hosts: form.value.allowHostsText.split(/[,，\s]+/).filter(Boolean),
    timeout: form.value.timeout,
    max_response_bytes: form.value.max_response_bytes,
  };
  // 编辑态必须带 id：否则后端按名字 upsert，改名会被当成新建，产生重复环境记录
  if (form.value.id) {
    payload.id = form.value.id;
  }
  if (form.value.token) {
    payload.token = form.value.token;
  }
  saving.value = true;
  try {
    await saveEnvironment(payload);
    ElMessage.success("已保存");
    dialogVisible.value = false;
    await load();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>
