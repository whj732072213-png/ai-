<template>
  <el-button :disabled="!projectId || projectId < 1" title="请选择一个具体项目" @click="open">版本核验</el-button>
  <el-drawer v-model="visible" title="版本核验 · 接口试点" @closed="$emit('closed')" size="min(620px, 96vw)" append-to-body destroy-on-close>
    <div class="candidate">
      <p>只统计从本清单发起的接口执行。普通回归和其他清单的结果不计入。构建号由人核实，核验结果仅供评审，不能自动放行。</p>
      <el-form v-if="!plan" label-position="top" @submit.prevent>
        <el-form-item label="接口环境">
          <ApiEnvironmentSelect v-if="visible" v-model="environment" :project="projectId" label="接口环境" :disabled="busy" />
        </el-form-item>
        <el-form-item label="执行前核实的构建号">
          <el-input v-model.trim="build" placeholder="例如 RC-12" maxlength="120" />
        </el-form-item>
        <el-form-item label="范围确认人">
          <el-input v-model.trim="owner" maxlength="80" />
        </el-form-item>
        <div class="between">
          <strong>已选 {{ selected.length }} 项必测接口</strong>
          <el-button link @click="selected = []">清空选择</el-button>
        </div>
        <p>仅列出已审、生效的用例。每项都需有内容断言。下方编号按用例计数，不能代替业务规则覆盖率。</p>
        <el-checkbox-group v-model="selected" :max="200" class="cases">
          <el-checkbox v-for="c in cases" :key="c.id" :value="c.id" :title="c.name">#{{ c.id }} · v{{ c.version }}　{{ c.name }}</el-checkbox>
        </el-checkbox-group>
        <el-empty v-if="!cases.length && !busy" :image-size="60" description="本项目还没有已审接口用例" />
        <el-pagination v-if="total > 20" :current-page="page" :total="total" :page-size="20"
          layout="prev, pager, next" @current-change="loadCases" />
        <el-form-item label="版本回查（可选）">
          <el-select v-model="probeCaseId" clearable :disabled="!selected.length" placeholder="仅人工核实，或从已选用例中指定公开 GET">
            <el-option v-for="id in selected" :key="id" :value="id"
              :label="'#' + id + ' · ' + (cases.find(c => c.id === id)?.name || '已选用例')" />
          </el-select>
        </el-form-item>
        <p v-if="probeCaseId">每步前后读取公开版本，不带凭据。用例只填 GET 和固定路径，断言 HTTP 200 及顶层 version、build、build_id、revision 或 commit 等于构建号。无法读取或不匹配会停止后续步骤。</p>
        <p>清单保留在当前标签页。服务重启后需重新冻结和执行。</p>
        <el-button type="primary" :loading="busy" :disabled="!environment || !selected.length || !build || !owner"
          @click="freeze">冻结必测清单</el-button>
      </el-form>
      <template v-else>
        <div class="between">
          <strong>{{ plan.build }} · 环境 #{{ plan.environment_id }} · {{ plan.owner }}</strong>
          <el-button link :disabled="busy" @click="reset">重新选定范围</el-button>
        </div>
        <p>清单 {{ plan.plan_id.slice(0, 8) }} · 冻结于 {{ displayTime(plan.frozen_at) }}</p>
        <p v-if="plan.probe_case_id">版本回查 #{{ plan.probe_case_id }} · 仅反映采样时刻。发现换版后请核查已发请求、完成清理并重新冻结。</p>
        <div class="cases">
          <div v-for="c in plan.inputs" :key="c.id" class="between member">
            <span>接口 #{{ c.id }} · v{{ c.version }}</span>
            <span v-if="result">{{ labels[statusByCase.get(c.id)?.status || ''] }}</span>
            <el-button v-if="statusByCase.get(c.id)?.execution_id" link type="primary"
              @click="goRecord(statusByCase.get(c.id)?.execution_id)">执行 #{{ statusByCase.get(c.id)?.execution_id }}</el-button>
            <el-button v-if="statusByCase.get(c.id)?.failure_id && statusByCase.get(c.id)?.failure_id !== statusByCase.get(c.id)?.execution_id"
              link type="danger" @click="goRecord(statusByCase.get(c.id)?.failure_id)">原失败 #{{ statusByCase.get(c.id)?.failure_id }}</el-button>
            <el-button v-if="plan.inputs.length > 1" link @click="goRun(c.id)">单项补跑</el-button>
            <small v-if="statusByCase.get(c.id)?.observation" class="receipt">
              执行时人工填报 {{ statusByCase.get(c.id)?.observation?.build }} ·
              {{ displayTime(statusByCase.get(c.id)!.observation!.observed_at) }}
            </small>
            <small v-if="statusByCase.get(c.id)?.build_checks" class="receipt">
              执行前 {{ sampleText(statusByCase.get(c.id)?.build_checks?.before) }} ·
              执行后 {{ sampleText(statusByCase.get(c.id)?.build_checks?.after) }}
            </small>
          </div>
        </div>
        <el-button plain @click="goRun()">带清单去接口回归</el-button>
        <p>执行前请核对实际构建号。有前置依赖的步骤请按顺序整链执行。完成后回到本项目的版本核验，核实部署标识和清理情况。</p>
        <el-form label-position="top" :disabled="busy" @submit.prevent @input="result = null">
          <el-form-item label="执行后观察到的构建号">
            <el-input v-model.trim="observed" maxlength="120" placeholder="重新核实部署标识后填写" />
          </el-form-item>
          <el-form-item label="复核人">
            <el-input v-model.trim="reviewer" maxlength="80" placeholder="未签署时可先查看缺口" />
          </el-form-item>
          <el-checkbox v-model="clean" @change="result = null">已确认数据清理完成或本次无需清理</el-checkbox>
        </el-form>
        <el-button type="primary" :loading="busy" @click="assess">核对本轮证据</el-button>
        <div v-if="result" role="status" class="result">
          <strong>{{ labels[result.state] }} · 通过 {{ result.passed }}/{{ result.total }}</strong>
          <p>核对时间 {{ displayTime(result.verified_at) }}，仅代表本次人工确认的接口清单。</p>
          <ul><li v-for="item in result.reasons" :key="item">{{ item }}</li></ul>
          <el-button size="small" @click="download">保存核验记录</el-button>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import ApiEnvironmentSelect from "./ApiEnvironmentSelect.vue";
import { listTestcases, type TestCase } from "@/api/testcases";
import { assessCandidate, freezeCandidate, type CandidatePlan, type CandidateResult, type BuildSample } from "@/api/reports";
import { readCandidate, saveApiSelection } from "@/utils/apiSelection";

const props = defineProps<{ projectId: number | null }>();
const router = useRouter();
const labels: Record<string, string> = { passed: "检查通过", blocked: "阻断", insufficient: "证据不足", needs_review: "待复核" };
const visible = ref(false);
const busy = ref(false);
const environment = ref<number | null>(null);
const build = ref("");
const owner = ref("");
const observed = ref("");
const reviewer = ref("");
const clean = ref(false);
const selected = ref<number[]>([]);
const probeCaseId = ref<number>();
watch(selected, ids => {
  if (probeCaseId.value && !ids.includes(probeCaseId.value)) probeCaseId.value = undefined;
}, { deep: true });
const cases = ref<TestCase[]>([]);
const page = ref(1);
const total = ref(0);
const plan = ref<CandidatePlan | null>(null);
const result = ref<CandidateResult | null>(null);
const statusByCase = computed(() => new Map(result.value?.items.map(i => [i.id, i])));
const storageKey = () => "api-candidate:" + props.projectId;
const displayTime = (iso: string) => new Date(iso + "Z").toLocaleString("zh-CN", { hour12: false });
function sampleText(sample?: BuildSample) {
  if (!sample) return "缺少记录";
  return ({ matched: "一致", mismatch: "不一致", unavailable: "无法读取" })[sample.status] + " " + displayTime(sample.at);
}
let seq = 0;

watch(() => props.projectId, () => {
  ++seq;
  visible.value = false;
  busy.value = false;
  plan.value = null;
  result.value = null;
  cases.value = [];
  selected.value = [];
  environment.value = null;
  build.value = owner.value = "";
});

defineEmits<{closed:[]}>();
defineExpose({open});
async function open() {
  if (!props.projectId || props.projectId < 1) return;
  if (busy.value) return;
  visible.value = true;
  observed.value = reviewer.value = "";
  clean.value = false;
  result.value = null;
  plan.value = readCandidate(props.projectId);
  if (!plan.value) await loadCases(1);
}
async function loadCases(next: number) {
  const id = ++seq;
  busy.value = true;
  try {
    const list = await listTestcases({
      project_id: props.projectId, case_type: "api", status: "approved", stale: false, page: next, size: 20,
    });
    if (seq !== id) return;
    cases.value = list.items;
    page.value = next;
    total.value = list.total;
  } catch { /* 接口错误由公共拦截器展示 */ }
  finally { if (seq === id) busy.value = false; }
}
async function freeze() {
  const id = ++seq;
  busy.value = true;
  try {
    const frozen = await freezeCandidate({project_id: props.projectId!, environment_id: environment.value!,
      case_ids: selected.value, probe_case_id: probeCaseId.value || undefined, owner: owner.value, build: build.value});
    if (seq !== id) return;
    try { sessionStorage.setItem(storageKey(), JSON.stringify(frozen)); }
    catch { ElMessage.error("标签页存储不可用，未保存清单"); return; }
    plan.value = frozen;
    observed.value = reviewer.value = "";
    clean.value = false;
  } catch { /* 接口错误由公共拦截器展示 */ }
  finally { if (seq === id) busy.value = false; }
}
async function assess() {
  if (!plan.value) return;
  const id = ++seq;
  busy.value = true;
  result.value = null;
  try {
    const report = await assessCandidate({plan: plan.value, observed_build: observed.value,
      reviewer: reviewer.value, cleanup_confirmed: clean.value});
    if (id === seq) result.value = report;
  } catch { /* 接口错误由公共拦截器展示 */ }
  finally { if (seq === id) busy.value = false; }
}
async function reset() {
  try { await ElMessageBox.confirm("新清单只统计再次冻结后的执行。需要保留本次结论时请先保存核验记录。", "重新选定范围"); }
  catch { return; }
  sessionStorage.removeItem(storageKey());
  plan.value = result.value = null;
  selected.value = [];
  await loadCases(1);
}
function goRun(caseId?: number) {
  if (!plan.value) return;
  const { project_id, environment_id, case_ids } = plan.value;
  try {
    const selection_ref = saveApiSelection(project_id, caseId ? [caseId] : case_ids, plan.value.plan_id);
    router.push({ path: "/executions", query: { project_id, environment_id, selection_ref, candidate: "1" } });
  } catch { ElMessage.error("无法传递选例，请检查标签页存储"); }
}
function goRecord(id?: number | null) {
  if (id) router.push({path:"/executions", query:{ id, project_id:props.projectId }});
}
function download() {
  const url = URL.createObjectURL(new Blob([JSON.stringify(result.value, null, 2)], {type:"application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "candidate-" + props.projectId + "-" + Date.now() + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
</script>

<style scoped>
.candidate { font-size: 14px; line-height: 1.6; }
.candidate p { color: var(--el-text-color-regular); margin: 8px 0 16px; }
.candidate .between { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.candidate .cases, .candidate .result {
  border: 1px solid var(--el-border-color); border-radius: 8px; padding: 12px 16px;
  margin: 12px 0; max-height: 280px; overflow: auto;
}
.candidate .member + .member { border-top: 1px solid var(--el-border-color-lighter); margin-top: 10px; padding-top: 10px; }
.candidate .member :deep(.el-button + .el-button) { margin-left: 0; }
.candidate .receipt { flex-basis: 100%; color: var(--el-text-color-regular); }
.candidate .cases .el-checkbox { width: 100%; display: flex; margin: 0; }
.candidate .cases :deep(.el-checkbox__label) { overflow: hidden; text-overflow: ellipsis; }
.candidate .result { background: var(--el-fill-color-light); }
.candidate .el-form { margin: 16px 0; }
</style>
