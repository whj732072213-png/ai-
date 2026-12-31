<template>
  <section class="api-scope" aria-label="接口文档筛选">
    <strong>只看接口文档编号 {{ id }} 的{{ kind }}</strong>
    <el-button type="primary" link @click="router.push({
      path:'/documents',query:{project_id:String(projectId || 0),design_doc:String(id)}
    })">返回来源文档</el-button>
    <el-button link @click="$emit('clear')">清除文档筛选</el-button>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from "vue-router";
defineProps<{id:number;projectId:number|null;kind:string}>();
defineEmits<{clear:[]}>();
const router=useRouter();
</script>

<style scoped>
.api-scope { display:flex; align-items:center; flex-wrap:wrap; gap:8px 16px; padding:10px 14px; margin-bottom:12px;
  border-radius:8px; background:var(--app-card-bg); border:1px solid var(--app-border); font-size:14px; }
.api-scope .el-button { margin:0; }
</style>
