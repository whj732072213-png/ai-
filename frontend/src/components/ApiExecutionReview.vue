<template>
  <section class="review" aria-label="接口复测与对比">
    <div class="actions">
      <el-button v-if="failed" type="primary" plain :disabled="running" @click="show('retry')">
        {{ mode === 'sequence' ? '复测整条业务链' : '复测失败与异常' }}
      </el-button>
      <el-button @click="show('compare')">对比上次执行</el-button>
      <el-button v-if="tab" link @click="close">收起</el-button>
    </div>
    <div v-if="tab" class="review-body" v-loading="busy">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <template v-if="info && tab === 'retry'">
        <strong>来自执行 #{{ id }} · 失败 {{ info.failed_count }} · 异常或阻断 {{ info.error_count }}</strong>
        <p>{{ mode === "sequence" ? "保留所有前置、重复和后续步骤，重跑可能再次写入数据。请先确认原数据已处理。" : "按整次执行提取失败与异常，包含当前筛选和分页以外的结果。" }}</p>
        <div v-if="info.retry_ids.length" class="ids">
          {{ info.retry_ids.length }} 项 · {{ info.retry_ids.map(id => '#' + id).join(mode === 'sequence' ? ' → ' : '、') }}
        </div>
        <p v-if="info.plan_id">沿用原版本清单。启动时必须再次填写实际构建号。</p>
        <el-alert v-for="text in restrictions" :key="text" type="warning" :closable="false" :title="text" />
        <el-checkbox v-if="info.changed_ids.length && !restrictions.length" v-model="accepted">
          {{ info.changed_ids.map(id => '#' + id).join('、') }} 已变更或原版本未知，接受使用当前版本
        </el-checkbox>
        <el-button :disabled="!!restrictions.length || running || busy || (!!info.changed_ids.length && !accepted)"
          type="primary" @click="emit('retry', info)">带入待执行清单</el-button>
        <span class="muted">只替换当前选例，仍需预演确认。</span>
      </template>
      <template v-if="info && tab === 'compare'">
        <p>在同项目、同环境的最近 100 次历史完成记录中选择基准。也可填写更早的执行编号。</p>
        <div class="baseline">
          <el-select v-model="against" aria-label="基准执行" placeholder="选择更早的执行" @change="compare">
            <el-option v-for="item in info.previous" :key="item.id" :value="String(item.id)"
              :label="'#' + item.id + ' · ' + (item.name || '历史执行') + ' · 失败 ' + item.failed + '/' + item.total" />
          </el-select>
          <el-input v-model.trim="against" placeholder="基准编号" aria-label="基准编号" @keyup.enter="compare" />
          <el-button :disabled="!against || busy" @click="compare">比较</el-button>
        </div>
        <template v-if="info.comparison.length && compared === against">
          <p>执行 #{{ compared }} → #{{ id }} · 按执行时版本和目标对照。恢复仅表示该项断言由失败转为通过。</p>
          <div class="filters">
            <el-button v-for="(name, key) in labels" :key="key" size="small" :type="state === key ? 'primary' : 'default'" :aria-pressed="state === key"
              @click="state = state === key ? '' : key">{{ name }} {{ counts[key] }}</el-button>
          </div>
          <div class="changes" tabindex="0">
            <div v-for="(row, i) in filtered" :key="i">
              <b>{{ row.step ? '第 ' + row.step + ' 步 · ' : '' }}用例 #{{ row.case_id ?? '未知' }}</b>
              <span>{{ label(row.previous_status) }} → {{ label(row.status) }}</span>
              <span :class="row.state">{{ labels[row.state] }}</span>
              <span v-if="row.reason" class="muted">{{ row.reason }}</span>
              <span class="inspect-links">
                <router-link v-if="row.previous_result_id && row.case_id" target="_blank" rel="noopener"
                  :to="{path:'/executions',query:{id:compared,project_id:project ?? -1,result_id:row.previous_result_id,result_case:row.case_id}}"
                  :aria-label="'查看基准结果，执行 #' + compared + '，结果 #' + row.previous_result_id + '，在新标签页打开'">
                  查看基准结果 <span aria-hidden="true">↗</span>
                </router-link>
                <el-button v-if="row.result_id" link type="primary" @click="locate(row)">查看本次结果</el-button>
              </span>
            </div>
            <p v-if="!filtered.length">此分类没有记录。再次点击分类可查看全部。</p>
          </div>
        </template>
        <p v-else-if="!busy && !info.previous.length && !error">暂无同范围记录。顺序链需步骤顺序一致，版本清单需同一份计划。</p>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { executionReview, type ExecutionChange, type ExecutionReview } from "@/api/executionReview";
import { readCandidate } from "@/utils/apiSelection";

const props = defineProps<{id:number; project:number|null; mode:string; failed:boolean; running:boolean}>();
const emit = defineEmits<{retry:[record:ExecutionReview]; locate:[result:number, position:number, caseId:number|null]}>();
const tab = ref<"retry"|"compare"|"">("");
const busy = ref(false), accepted = ref(false);
const against = ref(""), compared = ref(""), error = ref("");
const info = ref<ExecutionReview>();
const labels = {new_failure:"新增失败", persistent:"仍失败", recovered:"已恢复", unverified:"待核实", passed:"持续通过"};
const state = ref<ExecutionChange["state"]|"">("");
const counts = computed(() => {
  const totals = {new_failure:0, persistent:0, recovered:0, unverified:0, passed:0};
  for (const item of info.value?.comparison || []) totals[item.state]++;
  return totals;
});
const filtered = computed(() => (info.value?.comparison || []).filter(r => !state.value || state.value === r.state));
const restrictions = computed(() => {
  const data = info.value;
  if (!data) return [];
  const issues = [...data.blocked];
  if (data.plan_id && readCandidate(data.project_id ?? -1)?.plan_id !== data.plan_id)
    issues.push("本标签页没有可核对的原清单，请返回报告重新冻结。");
  return issues;
});
const label = (status:string) => ({passed:"通过", failed:"失败", error:"异常", skipped:"跳过"} as Record<string,string>)[status] || "无记录";
let turn = 0;
function close() { ++turn; tab.value = ""; info.value = undefined; busy.value = false; }
function locate(row: ExecutionChange) {
  const index = info.value?.comparison.findIndex(item => item.result_id === row.result_id);
  if (row.result_id && index !== undefined && index >= 0) emit("locate", row.result_id, index, row.case_id);
}
async function show(next:"retry"|"compare") {
  tab.value = next;
  const before = turn;
  accepted.value = false;
  against.value = compared.value = "";
  await read();
  if (turn === before + 1 && !error.value && tab.value === "compare" && !against.value && info.value?.previous?.length) {
    against.value = String(info.value.previous[0].id);
    await compare();
  }
}
async function compare() {
  const id = Number(against.value);
  if (!/^[1-9]\d*$/.test(against.value) || !Number.isSafeInteger(id) || id >= props.id) {
    error.value = "请输入更早的有效执行编号";
    return;
  }
  await read(id);
}
async function read(baseline?:number) {
  const seq = ++turn;
  if (baseline === undefined) info.value = undefined;
  busy.value = true;
  error.value = "";
  state.value = "";
  try {
    const data = await executionReview(props.id, baseline);
    if (seq !== turn) return;
    if (data.id !== props.id || data.project_id !== props.project || data.mode !== props.mode) throw new Error();
    info.value = data;
    compared.value = baseline ? String(baseline) : "";
  } catch (e:any) {
    if (seq === turn) {
      compared.value = "";
      const detail = e?.response?.data?.detail;
      error.value = typeof detail === "string" ? detail : "核对失败，请重试。未改变选例或发起执行。";
    }
  } finally { if (seq === turn) busy.value = false; }
}
watch(() => props.id, close);
onUnmounted(() => { ++turn; });
</script>

<style scoped>
.review { margin: 10px 0; font-size:13px; }
.actions, .filters, .changes > div { display:flex; gap: 6px 12px; flex-wrap:wrap; align-items:center; }
.review .el-button + .el-button { margin:0; }
.review-body { min-height: 48px; border:1px solid var(--app-border); padding:12px; border-radius:8px; margin-top:8px; line-height:1.6; overflow-wrap:anywhere; }
.review-body p { margin: 6px 0; }
.review-body :deep(.el-checkbox__label) { white-space:normal; line-height:1.5; }
.review-body .el-checkbox { display:flex; margin:6px 0; height:auto; }
.review-body > .muted { display:block; margin-top:5px; }
.ids, .changes { max-height: 230px; overflow:auto; margin:8px 0; }
.baseline { display:grid; grid-template-columns:minmax(0,1fr) 116px auto; gap:8px; }
.changes > div { padding:8px 0; border-bottom:1px solid var(--app-border); }
.changes b { min-width: 112px; }
.inspect-links { margin-left:auto; display:flex; flex-wrap:wrap; align-items:center; gap:4px 14px; }
.inspect-links a { color:var(--el-color-primary-dark-2); text-decoration:none; padding:5px 0; }
.inspect-links a:hover { text-decoration:underline; }
.inspect-links a:focus-visible { outline:2px solid currentColor; outline-offset:2px; }
.changes .el-button { min-height:30px; }
.new_failure, .persistent { color:var(--el-color-danger); }
.recovered { color: var(--app-success-text); }
.unverified { color:var(--app-warning-text); }
@media(max-width:600px) {
  .baseline { grid-template-columns:1fr auto; }
  .baseline .el-select { grid-column:1/-1; }
  .changes > div { gap:4px 8px; }
  .inspect-links { flex-basis:100%; justify-content:space-between; }
}
</style>
