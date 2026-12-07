<script setup lang="ts">
import { computed } from "vue";
import { term } from "@/utils/glossary";

const props = defineProps<{ term: string; label?: string }>();

const info = computed(() => term(props.term));
const displayLabel = computed(() => props.label || info.value?.label || props.term);
const tooltip = computed(() =>
  info.value ? `${info.value.hint}${info.value.action ? `；${info.value.action}` : ""}` : ""
);
</script>

<template>
  <el-tooltip
    v-if="info"
    :content="tooltip"
    placement="top"
    :popper-style="{ maxWidth: '380px', whiteSpace: 'pre-wrap' }"
  >
    <span class="term-tip">
      <slot>{{ displayLabel }}</slot>
      <span class="term-tip-icon" aria-hidden="true">?</span>
    </span>
  </el-tooltip>
  <span v-else class="term-tip"><slot>{{ displayLabel }}</slot></span>
</template>

<style scoped>
.term-tip {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  cursor: help;
}
.term-tip-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  margin-left: 2px;
  border-radius: 50%;
  background: var(--el-color-info-light-7, #e9e9eb);
  color: var(--el-text-color-secondary, #909399);
  font-size: 11px;
  line-height: 1;
}
</style>
