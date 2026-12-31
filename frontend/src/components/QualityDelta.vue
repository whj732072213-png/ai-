<template>
  <section class="delta" aria-label="复查变化" v-loading="loading">
    <div class="heading">
      <strong>复查变化</strong>
      <span>报告 {{ delta.source_id }} → {{ report.id }}</span>
      <el-button link type="primary" @click="emit('previous',delta.source_id,0)">回看原报告</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="warning" :closable="false">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>
    <template v-else-if="source">
      <p v-if="!delta.before_complete || !delta.after_complete" class="warning">
        有报告未保留完整明细。仅对照已保存条目，无法确认的项目列为待核实。
      </p>
      <p v-else class="muted">按同一项目、对象和规则对照。本次未发现仅指这次检查未再报出，仍需人工核对修复。</p>
      <div class="options">
        <el-button v-for="(label,key) in labels" :key="key" size="small" :aria-pressed="state === key"
          :type="state === key ? 'primary' : 'default'" @click="state = state === key ? '' : key">
          {{ label }} {{ delta.items.filter(row=>row.state===key).length }}
        </el-button>
      </div>
      <div v-if="state" class="results">
        <div v-for="{row,issue} in visible" :key="String(row.after)+'-'+row.before" class="entry">
          <div>
            <strong>{{ qualityIssueTitle(issue) || qualityIssueType(issue.object_type) }} · 编号 {{ issue.object_id }}</strong>
            <div>{{ qualityMessage(issue.message) }} <small>{{ issue.code }}</small></div>
            <small v-if="row.reason">{{ row.reason }}</small>
          </div>
          <el-button v-if="row.after" link type="primary" @click="emit('select',row.after)">查看本次</el-button>
          <el-button v-if="row.before" link type="primary" @click="emit('previous',delta.source_id,row.before)">查看原项</el-button>
        </div>
        <p v-if="!visible.length">此类没有问题。</p>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { getQualityReport, type QualityChange, type QualityDelta, type QualityReport } from "@/api/quality";
import { qualityIssueTitle, qualityIssueType, qualityMessage } from "@/utils/qualityNavigation";
import { validateDelta } from "@/utils/qualityReview";

const props = defineProps<{report:QualityReport;delta:QualityDelta}>();
const emit = defineEmits<{previous:[id:number,position:number]; select:[position:number]}>();
const source = ref<QualityReport>();
const loading = ref(false), error = ref("");
const labels = {persistent:"仍有",new:"新增",gone:"本次未发现",unknown:"待核实"};
const state = ref<QualityChange["state"]|"">("");
const visible = computed(()=>props.delta.items.filter(row=>row.state===state.value).map(row=>({
  row,issue:row.after ? props.report.issues[row.after-1] : source.value!.issues[row.before!-1],
})));
let turn = 0;
async function load() {
  const seq = ++turn;
  loading.value = true;
  error.value = "";
  try {
    const id = props.delta.source_id;
    if (!Number.isSafeInteger(id) || id<1 || id>=props.report.id) throw new Error();
    const old = await getQualityReport(id);
    if (seq!==turn) return;
    if (!validateDelta(props.report,old,props.delta)) throw new Error();
    source.value = old;
  } catch {
    if (seq===turn) error.value = "原报告暂时无法核对，未展示复查结论。";
  } finally { if (seq===turn) loading.value = false; }
}
onMounted(load);
onUnmounted(()=>++turn);
</script>

<style scoped>
.delta { padding:14px 16px; margin:12px 0; border:1px solid var(--app-border); border-radius:10px; background:var(--el-bg-color); }
.heading,.options,.entry { display:flex; align-items:center; gap:6px 12px; flex-wrap:wrap; }
.heading span, small { color:var(--app-text-secondary); }
p { margin:6px 0 10px; font-size:13px; }
.results { margin-top:8px; max-height:32vh; overflow:auto; }
.entry { border-top:1px solid var(--el-border-color-lighter); padding:8px 0; font-size:13px; }
.entry > div { flex:1 1 280px; min-width:0; }
.el-button+.el-button { margin-left:0; }
.warning { color:var(--app-warning-text); }
</style>
