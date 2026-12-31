<template>
  <section class="e2e-guide" aria-label="Web 测试操作导航">
    <div class="guide-head">
      <strong>Web 冒烟测试 · 上手四步</strong>
      <span class="guide-desc">{{ expanded ? "用浏览器检查页面操作、数据保存和刷新后的结果。" : `第 ${props.step} 步 · ${steps[props.step - 1].title}` }}</span>
      <el-button link type="primary" :aria-expanded="expanded" @click="toggle">
        {{ expanded ? "收起" : "展开" }}
      </el-button>
    </div>
    <ol v-if="expanded" class="guide-steps">
      <li v-for="item in steps" :key="item.no" class="guide-step" :class="{ active:item.active }"
        :aria-current="item.active ? 'step' : undefined">
        <span class="step-no">{{ item.no }}</span>
        <span v-if="item.active" class="step-title">{{ item.title }}</span>
        <router-link v-else class="step-title" :to="{ path:item.to, query:projectQuery }">{{ item.title }}</router-link>
        <span class="step-tip">{{ item.tip }}</span>
        <span v-if="counts[item.no - 1] != null" class="step-tip step-count">进入时 {{ counts[item.no - 1] }} {{ units[item.no - 1] }}</span>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { useNarrowLayout } from "@/composables/useNarrowLayout";

import type { Project } from "@/api/projects";
const props = defineProps<{ step: 1 | 2 | 3 | 4; project?: Project }>();
const units = ["个环境", "个场景", "个套件", "份报告"];
const counts = computed(() => [props.project?.e2e_environments, props.project?.e2e_scenarios, props.project?.e2e_suites, props.project?.e2e_runs]);
const route = useRoute();
const projectQuery = computed(() => route.query.project_id != null ? { project_id:route.query.project_id } : {});
const narrow = useNarrowLayout(900);
const preferenceKey = "atp.web.guide.expanded";
function savedPreference() {
  try {
    const saved = sessionStorage.getItem(preferenceKey);
    return saved === "1" ? true : saved === "0" ? false : null;
  } catch { return null; }
}
const preference = ref<boolean | null>(savedPreference());
function toggle() {
  preference.value = !expanded.value;
  try { sessionStorage.setItem(preferenceKey, preference.value ? "1" : "0"); } catch { /* 仅当前页生效 */ }
}
const expanded = computed(() => preference.value ?? !narrow.value);

const steps = computed(() => [
  {
    no: 1,
    title: "配置测试环境",
    tip: "先选所属项目（被测系统），再配置被测网站地址与访问方式",
    to: "/e2e/environments",
    active: props.step === 1,
  },
  {
    no: 2,
    title: "编写或发现测试场景",
    tip: "手动编写步骤，或「智能发现」从源码自动提出",
    to: "/e2e/scenarios",
    active: props.step === 2,
  },
  {
    no: 3,
    title: "组成测试套件",
    tip: "按需添加前置、主体和清理，核对执行顺序",
    to: "/e2e/suites",
    active: props.step === 3,
  },
  {
    no: 4,
    title: "执行并查看报告",
    tip: "步骤级结果、截图、操作回放与 AI 失败分析",
    to: "/e2e/runs",
    active: props.step === 4,
  },
]);

</script>

<style scoped>
.e2e-guide { background:var(--app-card-bg); border:1px solid var(--app-border); border-radius:var(--radius-lg); padding:10px 14px; margin-bottom:14px; }
.guide-head { display:grid; grid-template-columns:auto 1fr auto; align-items:center; gap:4px 12px; }
.guide-head strong { color:var(--app-text-primary); font-size:14px; }
.guide-head .el-button { min-height:32px; }
.guide-desc, .step-tip { color:var(--app-text-secondary); font-size:12px; line-height:1.5; }
.guide-steps { list-style:none; display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); margin:8px 0 0; padding:0; gap:8px; }
.guide-step { display:grid; grid-template-columns:auto 1fr; gap:4px 8px; align-content:start; background:var(--app-fill); border:1px solid transparent; border-radius:var(--radius-md); padding:10px; }
.guide-step.active { border-color:var(--el-color-primary); background:var(--el-color-primary-light-9); }
.step-no { width:21px; height:21px; border-radius:50%; display:grid; place-items:center; background:var(--app-text-hint); color:var(--app-on-brand); font-size:12px; }
.active .step-no { background:var(--el-color-primary); }
.step-title { font-size:14px; font-weight:600; line-height:21px; color:var(--app-text-primary); }
a.step-title { text-decoration:none; }
a.step-title:focus-visible, a.step-title:hover { color:var(--el-color-primary); text-decoration:underline; }
.active .step-title { color:var(--el-color-primary); }
.step-tip { grid-column:2; }
.step-count { font-weight: 500; color: var(--app-text-primary); }
@media(max-width:1150px) {
  .guide-steps { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
@media(max-width:760px) {
  .guide-head { grid-template-columns:1fr auto; }
  .guide-desc { grid-column:1; grid-row:2; }
  .guide-head .el-button { grid-row:1/3; grid-column:2; }
  .guide-steps { grid-template-columns:1fr; }
}
</style>
