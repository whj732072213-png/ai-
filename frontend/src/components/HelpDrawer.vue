<script setup lang="ts">
import { computed, ref } from "vue";
import { allTerms } from "@/utils/glossary";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void }>();

const keyword = ref("");

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return allTerms();
  return allTerms().filter(
    (t) =>
      t.key.toLowerCase().includes(kw) ||
      t.label.toLowerCase().includes(kw) ||
      t.hint.toLowerCase().includes(kw)
  );
});

function close() {
  emit("update:modelValue", false);
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    title="帮助与术语"
    size="420px"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
  >
    <el-input v-model="keyword" placeholder="搜索术语（如：已失效 / 指纹 / 优先级）" clearable class="mb" />
    <p class="hint">术语解释与处理建议；完整使用说明见《平台使用说明》。</p>
    <el-scrollbar height="calc(100vh - 160px)">
      <div v-for="t in filtered" :key="t.key" class="term-item">
        <div class="term-label">
          {{ t.label }}
          <el-tag size="small" type="info" effect="plain" class="term-key">{{ t.key }}</el-tag>
        </div>
        <div class="term-hint">{{ t.hint }}</div>
        <div v-if="t.action" class="term-action">→ {{ t.action }}</div>
      </div>
      <el-empty v-if="filtered.length === 0" description="未找到匹配术语" />
    </el-scrollbar>
  </el-drawer>
</template>

<style scoped>
.mb {
  margin-bottom: 12px;
}
.hint {
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}
.term-item {
  padding: 10px 4px;
  border-bottom: 1px solid var(--el-border-color-lighter, #ebeef5);
}
.term-label {
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 8px;
}
.term-key {
  font-family: monospace;
}
.term-hint {
  margin-top: 4px;
  font-size: 13px;
  color: var(--el-text-color-regular, #606266);
}
.term-action {
  margin-top: 2px;
  font-size: 12px;
  color: var(--el-color-primary, #409eff);
}
</style>
