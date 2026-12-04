<template>
  <div class="page">
    <div class="toolbar">
      <el-input v-model="keyword" placeholder="按项目名搜索" clearable style="width: 240px" @keyup.enter="search" />
      <el-button @click="search">查询</el-button>
      <el-button type="primary" @click="openCreate">新建项目</el-button>
    </div>

    <el-table :data="projects" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="name" label="项目名称" min-width="160" />
      <el-table-column prop="description" label="描述" min-width="180" show-overflow-tooltip />
      <el-table-column prop="system_url" label="系统地址" min-width="160" show-overflow-tooltip />
      <el-table-column prop="documents" label="文档" width="80" />
      <el-table-column prop="requirements" label="需求" width="80" />
      <el-table-column prop="testpoints" label="测试点" width="90" />
      <el-table-column prop="testcases" label="用例" width="80" />
      <el-table-column label="操作" width="240" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="goDocuments(row)">文档</el-button>
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
        <template #empty>
          <el-empty v-if="!loading && projects.length === 0" description="暂无项目，点击「新建项目」开始" :image-size="70" />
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
      @size-change="load"
    />

    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑项目' : '新建项目'" width="520px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="项目名称" required>
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="系统地址">
          <el-input v-model="form.system_url" placeholder="https://..." />
          <div class="muted" style="width: 100%; line-height: 1.6">
            仅备注展示，不参与 AI 分析与执行；执行目标在「环境管理」配置。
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
import { useRouter } from "vue-router";

import { createProject, deleteProject, listProjects, updateProject, type Project } from "@/api/projects";

const router = useRouter();
const keyword = ref("");
const loading = ref(false);
const saving = ref(false);
const projects = ref<Project[]>([]);
const page = ref(1);
const pageSize = ref(20);
const total = ref(0);
const dialogVisible = ref(false);
const editingId = ref<number | null>(null);
const form = ref({ name: "", description: "", system_url: "" });

function search() {
  page.value = 1;
  void load();
}

async function load() {
  loading.value = true;
  try {
    const result = await listProjects({ keyword: keyword.value || undefined, page: page.value, size: pageSize.value });
    projects.value = result.items;
    total.value = result.total;
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  form.value = { name: "", description: "", system_url: "" };
  dialogVisible.value = true;
}

function openEdit(row: Project) {
  editingId.value = row.id;
  form.value = { name: row.name, description: row.description, system_url: row.system_url };
  dialogVisible.value = true;
}

async function save() {
  if (!form.value.name.trim()) {
    ElMessage.warning("请填写项目名称");
    return;
  }
  saving.value = true;
  try {
    if (editingId.value) {
      await updateProject(editingId.value, form.value);
    } else {
      await createProject(form.value);
    }
    ElMessage.success("保存成功");
    dialogVisible.value = false;
    await load();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    saving.value = false;
  }
}

async function remove(row: Project) {
  let affected: Record<string, number> = {};
  try {
    const preview = await deleteProject(row.id, false);
    affected = (preview.affected as Record<string, number>) || {};
  } catch {
    return;
  }
  const detail =
    `将归档项目「${row.name}」并整链软删除其文档 ${affected.documents ?? 0} 份、需求 ${affected.requirements ?? 0} 条、` +
    `测试点 ${affected.testpoints ?? 0} 条、用例 ${affected.testcases ?? 0} 条（行数据不物理删除）。确认？`;
  try {
    await ElMessageBox.confirm(detail, "删除确认", { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" });
  } catch {
    return;
  }
  try {
    await deleteProject(row.id, true);
    ElMessage.success("已删除");
    if (projects.value.length === 1 && page.value > 1) {
      page.value -= 1;
    }
    await load();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

function goDocuments(row: Project) {
  router.push({ path: "/documents", query: { projectId: String(row.id) } });
}

onMounted(load);
</script>
