<template>
  <section class="api-scope" aria-label="预演明细" @keydown.enter.stop>
    <div class="scope-inner">
      <div class="target">
        <span>{{ preview.project_name }}</span><strong>{{ preview.environment_name }}</strong>
        <el-tag :type="preview.allow_writes ? 'warning' : 'info'" size="small">
          {{ preview.allow_writes ? "隔离可写" : "仅只读方法" }}
        </el-tag>
      </div>
      <div class="address">{{ preview.base_url }}</div>
      <div v-if="plan" class="plan">
        清单 {{ plan.plan_id.slice(0,8) }} · 已核实构建 {{ build }}
        <div v-if="plan.probe_case_id">版本回查 #{{ plan.probe_case_id }} · 每步最多额外两次无凭据 GET，发现换版需重新冻结。</div>
      </div>
      <div class="counts">
        {{ sequential ? "顺序业务链，前置失败即阻断" : "独立用例" }} ·
        {{ preview.selection_mode === "explicit" ? "精确选择" : "按项目筛选" }}
        <span v-if="repeated"> · 含重复 {{ repeated }} 次</span>
      </div>
      <div v-if="preview.skipped_stale || preview.skipped_conflict" class="caution">
        已排除失效 {{ preview.skipped_stale }} 条、冲突 {{ preview.skipped_conflict }} 条
      </div>
      <div v-if="writes.size" class="caution">包含 {{ fmt(writes.size) }} 次写操作，请核对目标数据与清理步骤。</div>
      <div class="filters">
        <el-input v-model="term" aria-label="查找预演用例" maxlength="200" clearable
          placeholder="按名称或 #编号查找" @keydown.enter.stop.prevent />
        <el-button v-if="writes.size" size="small" :type="onlyWrites ? 'warning' : 'default'"
          :aria-pressed="onlyWrites" @click="onlyWrites = !onlyWrites">写操作 {{ fmt(writes.size) }}</el-button>
        <el-button v-if="gaps" size="small" :type="onlyGaps ? 'warning' : 'default'"
          :aria-pressed="onlyGaps" @click="onlyGaps = !onlyGaps">需补证 {{ fmt(gaps) }}</el-button>
      </div>
      <div v-if="gaps" class="meta">需补证的用例可检查请求，业务结果仍需核实。</div>
      <ol ref="list" aria-label="按原顺序查看" tabindex="0">
        <li v-for="row in rows" :key="row.position" :value="row.position">
          <div class="position">{{ row.position }}</div>
          <div class="check">
            <div class="case"><b>{{ row.item.name }}</b>
              <span v-if="row.write" class="caution">写操作</span>
              <span class="meta">#{{ row.item.id }} · v{{ row.item.version ?? "—" }} · {{ row.item.level }}</span>
            </div>
            <span v-if="row.item.outcome_warning" class="caution">{{ row.item.outcome_warning }}</span>
          </div>
        </li>
      </ol>
      <div v-if="!rows.length" class="empty">没有匹配的用例。清除筛选可查看完整范围。</div>
      <div v-if="last > 1" class="pages">
        <el-button size="small" :disabled="page === 1" @click="page = 1">首页</el-button>
        <el-button size="small" :disabled="page === 1" @click="page--">上一页</el-button>
        <span>{{ page }} / {{ last }}</span>
        <el-button size="small" :disabled="page === last" @click="page++">下一页</el-button>
        <el-button size="small" :disabled="page === last" @click="page = last">末页</el-button>
      </div>
    </div>
    <div v-if="filtering" class="view-count" role="status">
      <span>查到 {{ fmt(matching.length) }} 条</span>
      <el-button link type="primary" @click="clear">清除筛选</el-button>
    </div>
    <div class="commit-count">
      <span>{{ filtering ? "筛选仅影响查看，执行范围不变" : "已发出的请求无法撤回" }}</span>
      <strong>将执行 {{ fmt(preview.total) }} 条</strong>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { ExecutionPreview } from "@/api/executions";
import type { CandidatePlan } from "@/api/reports";

const props = defineProps<{ preview: ExecutionPreview; plan?: CandidatePlan | null; build: string }>();
const fmt = (n: number) => n.toLocaleString("zh-CN");
const sequential = props.preview.execution_mode === "sequence";
const repeated = props.preview.total - new Set(props.preview.case_ids).size;
const writes = new Set(props.preview.write_positions || []);
const indexed = props.preview.cases.map((item, i) => ({ item, position: i + 1, write: writes.has(i + 1) }));
const gaps = indexed.filter(row => row.item.outcome_warning).length;
const term = ref("");
const onlyGaps = ref(false);
const onlyWrites = ref(false);
const page = ref(1);
const size = 12;
const list = ref<HTMLOListElement>();
const filtering = computed(() => !!(term.value.trim() || onlyGaps.value || onlyWrites.value));
// 保留原始位置和重复项。仅在这里筛选显示，父组件始终提交原预演的输入和摘要。
const matching = computed(() => {
  if (!filtering.value) return indexed;
  const query = term.value.trim().toLowerCase();
  const exact = /^#\d+$/.test(query);
  return indexed.filter(({ item, write }) =>
    (!onlyGaps.value || item.outcome_warning) && (!onlyWrites.value || write)
    && (exact ? "#" + item.id === query : item.name.toLowerCase().includes(query)));
});
const last = computed(() => Math.max(1, Math.ceil(matching.value.length / size)));
const rows = computed(() => matching.value.slice((page.value-1)*size, page.value*size));
watch([term, onlyGaps, onlyWrites], () => { page.value = 1; });
watch(rows, () => { if (list.value) list.value.scrollTop = 0; }, { flush: "post" });
function clear() {
  term.value = "";
  onlyGaps.value = false;
  onlyWrites.value = false;
}
</script>

<style scoped>
:global(.api-scope-box.el-message-box) { width: min(710px, calc(100vw - 22px)); max-width: none; }
:global(.api-scope-box .el-message-box__message) { width: 100%; min-width: 0; }
:global(.api-scope-box .el-message-box__btns) { padding-top: 4px; }
.api-scope { font-size: 14px; line-height: 1.52; min-width: 0; overflow-wrap: anywhere; }
.scope-inner { max-height: min(62dvh, 590px); overflow-y: auto; padding-right: 3px; }
.target,.counts,.case,.filters,.view-count,.commit-count,.pages {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 9px;
}
.target strong,.case b,.commit-count strong { color: var(--app-text-primary); }
.address,.meta,.position { color: var(--app-text-secondary); font-size: 13px; }
.plan,.counts,.filters { margin-top: 7px; }
.plan { background: var(--el-color-primary-light-9); padding: 6px; }
.filters :deep(.el-input) { flex: 1 1 180px; }
.api-scope :deep(.el-button+.el-button) { margin: 0; }
.caution { color: var(--app-warning-text); font-size: 13px; }
ol { overflow-y: auto; padding: 0; list-style: none; max-height: min(31dvh, 300px); margin: 7px 0; }
li { display: grid; grid-template-columns: 44px minmax(0,1fr); gap: 8px; padding: 5px 4px; border-top: 1px solid var(--app-border); }
.position { font-variant-numeric: tabular-nums; text-align: center; }
.pages { justify-content: center; gap: 4px; font-size: 13px; }
.view-count,.commit-count { justify-content: space-between; font-size: 13px; }
.view-count { margin-top: 8px; }
.commit-count { margin-top: 6px; padding-top: 9px; border-top: 1px solid var(--app-border); }
.commit-count strong { font-size: 16px; margin-left: auto; }
.empty { margin: 5px 0; text-align: center; }
@media(max-width:540px) {
  .scope-inner { max-height: min(55dvh, 470px); }
  .pages :deep(.el-button) { padding: 5px; }
  .target,.case,.counts { gap: 3px 6px; }
  .filters :deep(.el-input) { flex-basis: 100%; }
  .position { font-size: 12px; }
  li { grid-template-columns: 31px minmax(0,1fr); padding: 6px 0; }
  ol { max-height: 23dvh; }
}
@media(max-height:540px) {
  .scope-inner { max-height: max(80px, calc(100dvh - 225px)); }
}
</style>
