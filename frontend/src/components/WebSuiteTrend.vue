<template>
  <el-drawer :model-value="!!suite" title="执行趋势" size="min(540px, 100vw)" destroy-on-close
    @update:model-value="open => { if (!open) emit('close'); }">
    <section v-if="suite" class="trend" :aria-busy="loading" aria-label="当前套件执行趋势">
      <h3>{{ suite.name }}</h3>
      <div class="meta">#{{ suite.id }} · {{ projectName }}</div>
      <p v-if="loading" role="status">正在读取已结束的执行记录…</p>
      <div v-else-if="error" class="warning" role="alert">
        <p>{{ error }}</p>
        <el-button @click="load">重新加载趋势</el-button>
      </div>
      <template v-else-if="data && data.items.length">
        <div class="stats">
          <div>近 {{ data.summary.runs }} 次通过率<strong>{{ rate }}</strong></div>
          <div>平均耗时<strong>{{ duration(data.summary.avg_duration_ms) }}</strong></div>
        </div>
        <div class="meta">{{ passed }} 次通过 · {{ failed }} 次失败或异常 · {{ cancelled }} 次取消</div>
        <p class="hint">按执行编号从新到旧统计已结束记录，取消也计入总数。报告在新标签页打开。</p>
        <ol aria-label="近期执行记录">
          <li v-for="row in data.items" :key="row.id">
            <div class="heading">
              <router-link :to="{path:'/e2e/runs',query:{id:row.id, project_id:suite.project_id ?? -1}}"
                target="_blank" rel="noopener" :aria-label="'查看执行报告 #' + row.id">报告 #{{ row.id }} ↗</router-link>
              <el-tag :type="e2eRunStatusType(row.status)" size="small">{{ e2eRunStatusLabel(row.status) }}</el-tag>
              <span>{{ row.mode === "regression" ? "回归" : row.mode === "smoke" ? "冒烟" : "模式未记录" }}</span>
              <span>{{ duration(row.duration_ms) }}</span>
            </div>
            <div class="details">
              <span>通过 {{ row.passed }}</span><span>失败 {{ row.failed }}</span>
              <span v-if="row.error">异常 {{ row.error }}</span>
              <span v-if="row.blocked">阻塞 {{ row.blocked }}</span>
              <span v-if="row.skipped">跳过 {{ row.skipped }}</span>
              <time v-if="row.created_at">{{ formatDateTime(row.created_at) }}</time>
            </div>
          </li>
        </ol>
      </template>
      <el-empty v-else description="当前项目下，这条业务链还没有已结束的执行记录。" :image-size="70" />
    </section>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { getE2eSuiteTrend, type E2ESuite } from "@/api/e2e";
import { e2eRunStatusLabel, e2eRunStatusType } from "@/utils/labels";
import { formatDateTime } from "@/utils/datetime";

const props = defineProps<{ suite?: E2ESuite; projectName: string }>();
const emit = defineEmits<{ close: [] }>();
const loading = ref(false);
const error = ref("");
const data = shallowRef<Awaited<ReturnType<typeof getE2eSuiteTrend>>>();
const passed = computed(() => data.value?.items.filter(row => row.status === "passed").length || 0);
const failed = computed(() => data.value?.items.filter(row => row.status === "failed" || row.status === "error").length || 0);
const cancelled = computed(() => data.value?.items.filter(row => row.status === "cancelled").length || 0);
const rate = computed(() => {
  const fraction = data.value?.summary.pass_rate;
  return fraction == null ? "—" : Number((fraction * 100).toFixed(1)) + "%";
});
function duration(value: number | null) {
  if (value == null) return "—";
  if (value < 100) return value + " 毫秒";
  return (value / 1000).toFixed(1) + " 秒";
}

let request: AbortController | undefined;
async function load() {
  request?.abort();
  const suite = props.suite;
  data.value = undefined;
  error.value = "";
  loading.value = !!suite;
  if (!suite) return;
  const task = new AbortController();
  request = task;
  try {
    const response = await getE2eSuiteTrend(suite.id, 10, suite.project_id ?? -1, {signal:task.signal, silent:true});
    if (!task.signal.aborted) data.value = response;
  } catch (problem) {
    if (task.signal.aborted) return;
    error.value = (problem as {response?: {status?:number}})?.response?.status === 404
      ? "套件已删除或项目归属已变化，请关闭并刷新套件列表。" : "执行趋势读取失败，请重试。";
  } finally {
    if (!task.signal.aborted) loading.value = false;
  }
}
watch(() => props.suite, load, {immediate:true});
onBeforeUnmount(() => request?.abort());
</script>

<style scoped>
.trend { font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
h3 { margin:0 0 4px; font-size:17px; }
.meta, .hint, .details { color:var(--app-text-secondary); font-size:13px; }
.stats { margin:18px 0 10px; display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; }
.stats > div { padding:10px 14px; background:var(--el-fill-color-light); border-radius:8px; }
.stats strong { display:block; font-size:22px; }
.hint { margin:4px 0 14px; }
.warning { color:var(--app-warning-text); }
ol { padding:0; margin:0; list-style:none; }
li { border-top:1px solid var(--el-border-color-lighter); padding:10px 0; }
.heading, .details { display:flex; gap:4px 12px; align-items:center; flex-wrap:wrap; }
.heading a { color:var(--el-color-primary-dark-2); min-height:32px; font-weight:600; display:inline-flex; align-items:center; }
.heading span:last-child, time { margin-left:auto; }
@media (max-width: 400px) { time { width:100%; } }
</style>
