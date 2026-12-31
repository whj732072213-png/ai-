<template>
  <div>
    <div v-if="issues.length > size" class="lookup">
      <el-input v-model="term" clearable maxlength="160" aria-label="查找断言问题"
        placeholder="名称、错误原因或 #编号" @keydown.enter.stop.prevent />
      <span role="status">查到 {{ matched.length.toLocaleString("zh-CN") }} 条</span>
      <el-button v-if="term" size="small" @click="term = ''">清除搜索</el-button>
    </div>
    <p v-if="!matched.length">没有匹配的断言问题。清除搜索可查看全部待修正用例。</p>
    <ol v-else ref="list" tabindex="0" aria-label="待修正用例">
      <li v-for="item in shown" :key="item.id">
        <div>
          <b>{{ sequence ? "第 " + item.steps.join("、") + " 步 · " : "" }}{{ item.name }}</b>
          <p>{{ item.reason }}</p>
        </div>
        <router-link :to="target(item.id)">核对用例 #{{ item.id }}</router-link>
      </li>
    </ol>
    <div v-if="last > 1" class="pages" role="group" aria-label="断言问题翻页">
      <el-button size="small" :disabled="page <= 1" @click="page = 1">首页</el-button>
      <el-button size="small" :disabled="page <= 1" @click="page--">上一页</el-button>
      <span aria-live="polite">{{ page }} / {{ last }}</span>
      <el-button size="small" :disabled="page >= last" @click="page++">下一页</el-button>
      <el-button size="small" :disabled="page >= last" @click="page = last">末页</el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { RouteLocationRaw } from "vue-router";

export type AssertionIssue = { id: number; name: string; reason: string; steps: number[] };
const props = defineProps<{issues: AssertionIssue[]; sequence: boolean; target: (id:number) => RouteLocationRaw}>();
const term = ref("");
const page = ref(1);
const size = 12;
const list = ref<HTMLOListElement>();
const matched = computed(() => {
  const query = term.value.trim().toLowerCase();
  if (!query) return props.issues;
  const exact = /^#\d+$/.test(query);
  return props.issues.filter(item => exact ? "#" + item.id === query :
    item.name.toLowerCase().includes(query) || item.reason.toLowerCase().includes(query));
});
const last = computed(() => Math.max(1, Math.ceil(matched.value.length / size)));
const shown = computed(() => matched.value.slice((page.value-1)*size, page.value*size));
watch(() => props.issues, () => { term.value = ""; page.value = 1; });
watch(term, () => { page.value = 1; });
watch([page, term], () => { list.value?.scrollTo({top:0}); }, {flush:"post"});
</script>

<style scoped>
.lookup, .pages { display:flex; flex-wrap:wrap; gap:6px 8px; align-items:center; font-size:13px; margin-top:10px; }
.lookup .el-input { max-width:330px; flex:1 1 230px; }
.pages { justify-content:center; }
.pages :deep(.el-button) { margin-left:0; }
ol { list-style:none; margin:8px 0 0; padding:0; max-height:35vh; overflow:auto; }
li { display:flex; gap:6px 14px; flex-wrap:wrap; align-items:center; padding-top:8px; font-size:14px; border-top:1px solid var(--el-color-danger-light-7); }
li > div { flex:1 1 240px; min-width:0; }
p { margin:3px 0; font-size:13px; }
a { color:var(--el-color-primary-dark-2); min-height:30px; display:inline-flex; align-items:center; }
@media (max-width: 480px) {
  .lookup .el-input { flex-basis:100%; }
  .pages { gap:4px; }
  .pages :deep(.el-button) { min-height:32px; padding:4px 7px; }
}
</style>
