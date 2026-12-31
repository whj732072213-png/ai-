<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { Search } from "@element-plus/icons-vue";

import {
  allTerms,
  termGroup,
  TERM_ALIASES,
  TERM_GROUP_HINT,
  TERM_GROUP_ORDER,
  type Term,
  type TermGroup,
} from "@/utils/glossary";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void }>();
const route = useRoute();

/** 当前页面优先展示的术语（仍全部来自 glossary 单一词典）。 */
const PAGE_TERMS: Record<string, string[]> = {
  dashboard: ["needs_review", "stale", "confidence", "priority"],
  projects: ["project_archive", "priority", "soft_delete", "downstream"],
  documents: ["design_source", "content_hash", "chunk", "checkpoint", "version", "soft_delete"],
  requirements: [
    "design_queue", "design_source", "test_preparation", "design_blocked", "design_conflict",
    "fixture_batch", "ci_handoff", "stale", "needs_review", "draft", "approved", "rejected",
    "explicit", "inferred", "unknown", "confidence", "evidence", "downstream", "priority",
  ],
  testpoints: [
    "design_queue", "design_blocked", "design_source", "design_conflict", "stale", "needs_review", "draft", "approved", "rejected",
    "confidence", "evidence", "rule_refs", "downstream", "priority",
  ],
  testcases: ["design_export", "design_queue", "design_blocked", "design_source", "design_conflict",
    "api_request", "api_selection", "draft", "needs_review", "approved", "rejected", "locked", "version", "assertion", "downstream", "priority"],
  evaluations: ["evaluation_selection", "evaluation_basis", "evaluation_review", "evaluation_recheck", "evaluation_document", "golden", "drift", "sampling", "calibration", "blind_review", "regression_constraint", "confidence"],
  reports: ["coverage_report", "quality_flow", "review_checklist", "delivery_report", "worksheet_blocked", "change_review", "design_queue",
    "ci_handoff", "coverage_state", "coverage_uncovered", "approved", "needs_review", "stale"],
  "e2e-environments": ["e2e_environment", "e2e_sandbox", "e2e_write", "e2e_cleanup"],
  "e2e-scenarios": ["e2e_scenario", "e2e_write", "e2e_cleanup", "e2e_wait_for", "e2e_variables"],
  "e2e-source": ["e2e_discovery", "e2e_scenario"],
  "e2e-suites": ["e2e_suite", "e2e_scenario", "e2e_cleanup"],
  "e2e-runs": ["e2e_run", "failure_triage", "e2e_scenario", "e2e_suite"],
  executions: ["api_selection", "assertion", "api_request", "failure_triage", "auth", "idempotency", "enum_value", "boundary", "recovery", "fuzz"],
  quality: ["quality_history", "quality_flow", "quality_recheck", "review_checklist", "confidence", "stale", "evidence", "soft_delete"],
  environments: ["auth", "assertion"],
  "ai-config": ["prompt_version", "calibration", "confidence"],
};

const keyword = ref("");
const activeFilter = ref("page");
const searchRef = ref<{ focus: () => void } | null>(null);

type IndexedTerm = Term & { group: TermGroup };
type GroupBlock = { key: string; label: string; hint: string; terms: IndexedTerm[] };

const pageKeys = computed(() => PAGE_TERMS[String(route.name || "")] || []);
const pageKeySet = computed(() => new Set(pageKeys.value));

const indexedTerms = computed<IndexedTerm[]>(() =>
  allTerms().map((item) => ({ ...item, group: termGroup(item.key) }))
);

const normalizedKeyword = computed(() => keyword.value.trim().toLowerCase());

const searched = computed(() => {
  const kw = normalizedKeyword.value;
  if (!kw) return indexedTerms.value;
  return indexedTerms.value.filter((item) => {
    const searchable = [
      item.label,
      item.hint,
      item.action || "",
      item.key,
      ...(TERM_ALIASES[item.key] || []),
    ]
      .join(" ")
      .toLowerCase();
    return searchable.includes(kw);
  });
});

const pageTerms = computed(() => {
  const rank = new Map(pageKeys.value.map((key, index) => [key, index]));
  return searched.value
    .filter((item) => rank.has(item.key))
    .sort((a, b) => (rank.get(a.key) ?? 0) - (rank.get(b.key) ?? 0));
});

function countFor(filter: string): number {
  if (filter === "all") return searched.value.length;
  if (filter === "page") return pageTerms.value.length;
  return searched.value.filter((item) => item.group === filter).length;
}

const filters = computed(() => [
  ...(pageKeys.value.length
    ? [{ key: "page", label: "本页相关", count: countFor("page") }]
    : []),
  { key: "all", label: "全部", count: countFor("all") },
  ...TERM_GROUP_ORDER.filter((group) => countFor(group) > 0 || group === activeFilter.value).map(
    (group) => ({ key: group, label: group, count: countFor(group) })
  ),
]);

const groups = computed<GroupBlock[]>(() => {
  if (activeFilter.value === "page") {
    return pageTerms.value.length
      ? [
          {
            key: "page",
            label: "本页会用到",
            hint: "当前页面最常出现这些状态与概念",
            terms: pageTerms.value,
          },
        ]
      : [];
  }
  if (activeFilter.value !== "all") {
    const items = searched.value.filter((item) => item.group === activeFilter.value);
    return items.length
      ? [
          {
            key: activeFilter.value,
            label: activeFilter.value,
            hint: TERM_GROUP_HINT[activeFilter.value as TermGroup] || TERM_GROUP_HINT.其他,
            terms: items,
          },
        ]
      : [];
  }
  return TERM_GROUP_ORDER.map((group) => ({
    key: group,
    label: group,
    hint: TERM_GROUP_HINT[group],
    terms: searched.value.filter((item) => item.group === group),
  })).filter((group) => group.terms.length > 0);
});

const total = computed(() => groups.value.reduce((sum, group) => sum + group.terms.length, 0));
const activeLabel = computed(() => {
  if (activeFilter.value === "page") return "本页相关";
  if (activeFilter.value === "all") return "全部术语";
  return activeFilter.value;
});
const isPageTerm = (key: string) => pageKeySet.value.has(key);

function focusSearch() {
  nextTick(() => searchRef.value?.focus());
}

function clearSearch() {
  keyword.value = "";
  activeFilter.value = pageKeys.value.length ? "page" : "all";
  focusSearch();
}

function chooseFilter(key: string) {
  if (key !== activeFilter.value && countFor(key) === 0) return;
  activeFilter.value = key;
}

function resetForPage() {
  keyword.value = "";
  activeFilter.value = pageKeys.value.length ? "page" : "all";
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) resetForPage();
  }
);

watch(keyword, (value) => {
  if (value.trim()) {
    if (activeFilter.value === "page") activeFilter.value = "all";
    return;
  }
  activeFilter.value = pageKeys.value.length ? "page" : "all";
});

watch(
  () => route.name,
  () => {
    if (props.modelValue) resetForPage();
  }
);
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    size="min(100vw, 480px)"
    class="help-drawer"
    :with-header="true"
    @opened="focusSearch"
    @update:model-value="(value: boolean) => emit('update:modelValue', value)"
  >
    <template #header>
      <div class="help-head">
        <div class="help-title">帮助与术语</div>
        <div class="help-sub">优先展示本页术语。输入关键词可查全部页面。</div>
      </div>
    </template>

    <div class="help-body">
      <div class="help-toolbar">
        <el-input
          ref="searchRef"
          v-model="keyword"
          placeholder="搜索术语、状态或操作"
          clearable
          aria-label="搜索术语"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <div class="help-chips" role="tablist" aria-label="术语分组">
          <button
            v-for="filter in filters"
            :key="filter.key"
            type="button"
            class="help-chip"
            :class="{ active: activeFilter === filter.key, empty: filter.count === 0 && activeFilter !== filter.key }"
            :disabled="filter.count === 0 && activeFilter !== filter.key"
            @click="chooseFilter(filter.key)"
          >
            {{ filter.label }}
            <span v-if="filter.count" class="chip-count">{{ filter.count }}</span>
          </button>
        </div>
      </div>

      <div class="help-scroll">
        <div class="help-meta">
          {{ total }} 条 · {{ activeLabel }}
          <span v-if="keyword.trim()"> · 搜索「{{ keyword.trim() }}」</span>
        </div>

        <section v-for="group in groups" :key="group.key" class="help-group">
          <div class="group-head">
            <h3>{{ group.label }}</h3>
            <p>{{ group.hint }}</p>
          </div>
          <article v-for="item in group.terms" :key="item.key" class="term-card">
            <div class="term-head">
              <span class="term-name">{{ item.label }}</span>
              <span v-if="isPageTerm(item.key) && activeFilter !== 'page'" class="term-badge">本页</span>
            </div>
            <p class="term-hint">{{ item.hint }}</p>
            <p v-if="item.action" class="term-action">
              <span class="action-label">怎么处理</span>
              <span>{{ item.action }}</span>
            </p>
          </article>
        </section>

        <el-empty
          v-if="total === 0"
          :description="keyword.trim() ? '没有匹配的术语，换个说法试试' : '当前分组暂无术语'"
        >
          <el-button v-if="keyword.trim()" type="primary" plain @click="clearSearch">清空搜索</el-button>
        </el-empty>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
:deep(.el-drawer__body) {
  padding: 0;
  overflow: hidden;
}
.help-head {
  padding-right: 12px;
}
.help-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.help-sub {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}
.help-body {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.help-toolbar {
  flex: none;
  padding: 4px 20px 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: var(--el-bg-color);
}
.help-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
  padding-bottom: 2px;
}
.help-chip {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 999px;
  background: var(--el-bg-color);
  color: var(--el-text-color-regular);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease;
}
.help-chip:hover:not(:disabled) {
  border-color: var(--el-color-primary-light-5);
  color: var(--el-color-primary);
}
.help-chip.active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}
.help-chip.empty {
  opacity: 0.45;
  cursor: not-allowed;
}
.chip-count {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 16px;
  text-align: center;
}
.help-chip.active .chip-count {
  background: var(--el-color-primary-light-7);
  color: var(--el-color-primary);
}
.help-scroll {
  flex: 1;
  min-height: 0;
  padding: 12px 20px 24px;
  overflow-y: auto;
}
.help-meta {
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.help-group + .help-group {
  margin-top: 8px;
}
.group-head h3 {
  margin: 14px 0 2px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.group-head p {
  margin: 0 0 8px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}
.term-card {
  padding: 12px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-bg-color);
}
.term-card + .term-card {
  margin-top: 8px;
}
.term-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.term-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.term-badge {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-size: 12px;
  line-height: 16px;
}
.term-hint {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--el-text-color-regular);
}
.term-action {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--el-text-color-secondary);
}
.action-label {
  flex: none;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  line-height: 18px;
}
@media (max-width: 520px) {
  .help-toolbar { padding: 0 0 10px; }
  .help-scroll { padding: 10px 4px 18px 0; overflow-wrap:anywhere; }
  .help-chip { padding: 5px 8px; min-height: 32px; }
  .term-action { flex-wrap: wrap; font-size: 13px; }
  .term-action span:last-child { flex: 1 1 170px; }
}
</style>
