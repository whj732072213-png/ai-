<template>
  <el-select v-model="status" class="primary-filter review-filter" aria-label="复核状态"
    placeholder="全部复核状态" clearable :value-on-clear="''" style="width: 154px">
    <el-option value="" label="全部复核状态" />
    <el-option value="unreviewed" label="未审（含草稿）" />
    <el-option v-for="(item, key) in REVIEW_STATUS_MAP" :key="key" :value="key"
      :label="key === 'needs_review' ? '仅看待复核' : item.label" />
  </el-select>
  <el-button v-if="!hideShortcut" class="primary-filter pending-toggle" type="primary" link
    @click="status = status === 'unreviewed' ? '' : 'unreviewed'">
    {{ status === 'unreviewed' ? '看全部状态' : status === 'needs_review' ? '一起看草稿' : '看未审（含草稿）' }}
  </el-button>
</template>

<script setup lang="ts">
import { REVIEW_STATUS_MAP } from "@/utils/labels";
defineProps<{ hideShortcut?:boolean }>();
const status = defineModel<string>({ required: true });
</script>
