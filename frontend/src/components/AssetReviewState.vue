<template>
  <el-tooltip placement="top">
    <template #content>
      <div v-if="row.newer_document">仅为文档第 {{row.newer_document.previous}} 版记录，需对照第 {{row.newer_document.current}} 版重新核对。</div>
      <div v-else style="max-width:320px">
        {{ level.hint }}
        <div>{{ level.action }}</div>
        <div v-if="row.locked">已锁定，重新生成时保留</div>
      </div>
    </template>
    <div class="review-state" tabindex="0">
      <el-tag v-if="row.newer_document" size="small" type="info">旧版 · {{reviewLabel(status)}}</el-tag>
      <el-tag v-else size="small" :type="reviewTagType(status)">{{reviewLabel(status)}}</el-tag>
      <span v-if="row.locked" class="lock-text">已锁定</span>
      <div v-if="row.newer_document">依据已换版</div>
      <div v-else-if="row.stale">已失效</div>
      <div v-else-if="status==='needs_review'">
        {{ row.review_reason==='assistant_question' ? '风险假设' : row.reasoning_type ? reasoningLabel(row.reasoning_type) : '核对依据' }}
      </div>
      <div v-else>{{level.label}}</div>
    </div>
  </el-tooltip>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { credibilityLevel, reviewLabel, reviewTagType, reasoningLabel } from "@/utils/labels";

const props=defineProps<{row:{
  status?:string; review_status?:string; locked?:boolean; stale?:boolean;
  newer_document?:{previous:number;current:number};
  review_reason?:string | null; reasoning_type?:string;
}}>();
const status=computed(()=>props.row.review_status ?? props.row.status ?? "");
const level=computed(()=>credibilityLevel(props.row));
</script>

<style scoped>
.review-state { cursor: help; color: var(--app-text-secondary); line-height: 1.6; font-size: 12px; }
.lock-text { font-size: 11px; margin-inline-start: 5px; }
</style>
