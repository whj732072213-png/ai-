<template>
  <div ref="notice" class="draft-conflict" role="alert">
    保存未完成，输入仍在本页。请对照最新版，复制要保留的修改，再重新打开这条记录。
    <router-link :to="{ path:route.path, query:{ ...route.query, [field]:String(id) } }"
      target="_blank" rel="noopener">另页查看最新版</router-link>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute } from "vue-router";

defineProps<{ field:"requirement_id" | "testpoint_id" | "case_id"; id:number }>();
const route = useRoute();
const notice = ref<HTMLElement>();
onMounted(() => notice.value?.scrollIntoView({ block: "nearest" }));
</script>

<style scoped>
.draft-conflict {
  padding: 10px 12px;
  margin-bottom: 10px;
  scroll-margin-bottom: 12px;
  background: var(--el-color-warning-light-9);
  color: var(--app-text-primary);
  text-align: left;
  font-size: 14px;
  line-height: 1.6;
}
.draft-conflict a { display:inline-block; color:var(--el-color-primary-dark-2); text-decoration:underline; }
</style>
