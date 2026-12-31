<template>
  <div class="actions">
    <el-button link type="primary" @click="emit('documents')">文档</el-button>
    <el-button link type="primary" :disabled="builtin" :title="builtin ? '内置项目不可改名' : undefined"
      @click="emit('edit')">编辑</el-button>
    <el-button link type="danger" :disabled="builtin" :title="builtin ? '内置项目不可归档' : undefined"
      @click="emit('archive')">归档</el-button>
  </div>
</template>

<script setup lang="ts">
defineProps<{ builtin: boolean }>();
const emit = defineEmits<{ documents: []; edit: []; archive: [] }>();
</script>

<style scoped>
.actions { display: flex; align-items: center; gap: 16px; }
.actions .el-button { margin-left: 0; }
@media (max-width: 760px) {
  .actions { gap: 12px; }
  .actions .el-button { min-width: 48px; min-height: 40px; }
}
</style>
