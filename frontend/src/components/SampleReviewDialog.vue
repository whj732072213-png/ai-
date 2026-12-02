<template>
  <el-dialog
    :model-value="modelValue"
    title="随机抽验"
    width="760px"
    @update:model-value="(value: boolean) => emit('update:modelValue', value)"
  >
    <el-alert
      type="info"
      show-icon
      :closable="false"
      title="随机抽取已通过条目复核：证据是否对得上原文、预期结果是否可验证。"
      style="margin-bottom: 12px"
    />
    <el-table :data="items" size="small" v-loading="loading">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column :prop="titleKey" label="标题" min-width="240" show-overflow-tooltip />
      <el-table-column label="依据" width="120">
        <template #default="{ row }">
          <el-tooltip v-if="row.reasoning_type" :content="reasoningHint(row.reasoning_type)" placement="top">
            <el-tag size="small" :type="reasoningTagType(row.reasoning_type)">{{ reasoningLabel(row.reasoning_type) }}</el-tag>
          </el-tooltip>
          <span v-else>-</span>
        </template>
      </el-table-column>
      <el-table-column label="优先级" width="90">
        <template #default="{ row }">{{ row.priority || row.level || "-" }}</template>
      </el-table-column>
      <el-table-column label="操作" width="110">
        <template #default="{ row }">
          <el-button link type="primary" @click="emit('open', row)">查看详情</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!loading && items.length === 0" description="没有可抽验的已通过条目" :image-size="60" />
    <template #footer>
      <el-button :loading="loading" @click="load">换一批</el-button>
      <el-button type="primary" @click="emit('update:modelValue', false)">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { sampleReviews, type SampleItem, type SampleTarget } from "@/api/sample";
import { reasoningHint, reasoningLabel, reasoningTagType } from "@/utils/labels";

const props = defineProps<{
  modelValue: boolean;
  targetType: SampleTarget;
  projectId?: number | null;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  (e: "open", row: SampleItem): void;
}>();

const items = ref<SampleItem[]>([]);
const loading = ref(false);
const titleKey = computed(() => (props.targetType === "testcase" ? "name" : "title"));

async function load() {
  loading.value = true;
  try {
    const result = await sampleReviews(props.targetType, 5, props.projectId);
    items.value = result.items;
  } catch {
    items.value = [];
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) load();
  },
);
</script>
