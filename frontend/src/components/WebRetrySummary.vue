<template>
  <div class="retry-facts">
    <b>{{ plan.environment_name }} #{{ plan.environment_id }}</b>
    · {{ plan.isolated ? "隔离沙箱" : "非隔离环境" }}
    <div>{{ plan.target || "未配置网站地址" }}</div>
    <div class="muted">使用当前场景和环境 · 原 {{ plan.original_count }} 项<span v-if="plan.can_run">，本次 {{ ready.length }} 项</span></div>
    <div v-if="!plan.environment_recorded" class="notice">原报告未保存环境版本，请核对当前网站。</div>
    <div v-if="plan.changes.length" class="retry-changes notice" tabindex="0" aria-label="与原计划的差异">
      <div v-for="(text, index) in plan.changes" :key="index">{{ text }}</div>
    </div>
    <section class="policy" aria-label="本次执行策略">
      <div><b>{{ plan.execution_mode === "regression" ? "完整回归" : "冒烟检查" }} · {{ plan.headless ? "后台运行" : "显示浏览器" }}</b>
        <span>{{ source("headless") }}</span>
      </div>
      <div v-if="mains > 1">
        <span>{{ plan.policy.continue_on_failure ? "主体失败后继续" : "主体失败后停止其余主体" }}</span>
        <span>{{ source("continue_on_failure") }}</span>
      </div>
      <div v-if="(hasSetup || plan.policy.reuse_session) && ready.some(row => row.phase !== 'setup')">
        <span>{{ plan.policy.reuse_session ? "复用前置会话" : "不复用前置会话" }}</span>
        <span>{{ source("reuse_session") }}</span>
      </div>
      <div v-for="entry in timeouts" :key="entry.field">
        <span>{{ entry.description }}</span><span>{{ source(entry.field) }}</span>
      </div>
    </section>
    <div v-if="usesFallback" class="muted">历史设置不全，缺少的项目按上方来源补齐。</div>
    <div v-if="residue" class="problem" role="alert">上次清理结果未确认。请先回查测试数据，避免重复写入。</div>
    <div v-else-if="warning" class="notice">{{ warning }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { E2ERetryPreflight } from "@/api/e2e";

const props = defineProps<{ plan: E2ERetryPreflight; residue?: boolean; warning?: string }>();
const ready = computed(() => props.plan.items.filter(item => item.status === "ready"));
const mains = computed(() => ready.value.filter(item => item.phase === "main").length);
const hasSetup = computed(() => ready.value.some(item => item.phase === "setup"));
const labels = { original: "原报告", suite: "当前套件", default: "默认值" };
const source = (field: string) => labels[props.plan.policy.sources[field]];

const timeouts = computed(() => {
  const policy = props.plan.policy;
  const times = [];
  const chain = ready.value.filter(item => item.phase !== "teardown").length > 1;
  for (const [field, label] of [
    ["flow_overall_timeout_ms", "整链时限"], ["overall_timeout_ms", "单场景时限"],
    ["timeout_ms", "操作超时"], ["navigation_timeout_ms", "导航超时"],
  ] as const) {
    if (field === "flow_overall_timeout_ms" && !chain) continue;
    const ms = policy[field];
    if (ms == null) continue;
    const description = ms === 0 ? label.slice(0, -2) + "不限时"
      : label + " " + (ms % 1000 ? ms + " 毫秒" : ms / 1000 + " 秒");
    times.push({ field, description });
  }
  return times;
});
const usesFallback = computed(() => ["headless", ...(mains.value > 1 ? ["continue_on_failure"] : []),
  ...(hasSetup.value || props.plan.policy.reuse_session ? ["reuse_session"] : []), ...timeouts.value.map(t => t.field)]
  .some(key => props.plan.policy.sources[key] !== "original"));
</script>

<style scoped>
.retry-facts { overflow-wrap: anywhere; line-height: 1.55; }
.retry-changes { max-height: min(18vh, 144px); overflow: auto; margin-block: 4px; font-weight: 500; }
.policy { margin-block: 7px; padding: 6px 8px; background: var(--el-fill-color-lighter); border-radius: 6px; }
.policy > div { display:flex; justify-content:space-between; align-items:baseline; column-gap:6px; row-gap:2px; }
.policy > div > :last-child { font-size:12px; color:var(--app-text-secondary); flex:none; }
.notice { color: var(--app-warning-text); }
.problem { color: var(--app-danger-text); }
</style>
