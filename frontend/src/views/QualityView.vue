<template>
  <div class="page">
    <QualityFlow v-model:project="projectId" @ready="projects=$event">
      <template v-if="narrow && projectId!==null" #shortcuts><el-button link type="primary" @click="jumpHistory">查历史报告</el-button></template>
      <span class="new-check">新检查</span>
      <el-select v-model="scope" aria-label="质量检查范围" :disabled="checking" class="scope-picker">
        <el-option v-for="value in historyScopes" :key="value" :label="scopeOption(value)" :value="value" />
      </el-select>
      <el-button type="primary" :loading="checking" :disabled="loading || opening" @click="runCheck()">执行质量检查</el-button>
      <el-button :disabled="checking || loading || opening" @click="refresh">刷新</el-button>
      <el-button v-if="!narrow" link type="primary" @click="jumpHistory">查历史报告</el-button>
    </QualityFlow>

    <ReviewReturn v-if="sourceRequirement" />
    <p v-if="contextNote" class="notice" role="status">{{ contextNote }}</p>
    <p v-if="sourceRequirement" class="source-note">
      来自需求 {{ sourceRequirement }}。新检查仍会检查本项目所选范围的全部对象。
      <span v-if="current && !current.issues.length">当前报告未保存关联问题，不能据此判定这条需求通过。</span>
    </p>
    <section v-if="current" ref="overview" tabindex="-1" class="quality-overview" aria-label="正在查看的质量报告">
      <div class="report-title">
        <strong>正在查看　{{ projectName(current.project_id) }} · {{ scopeOption(current.scope) }}</strong>
        <span class="muted">报告编号 {{ current.id }} · {{ formatDateTime(current.created_at) }}</span>
        <div class="report-actions">
          <el-button v-if="current.issues.length" size="small" :disabled="checking || loading || opening"
            @click="issues?.focusSearch()">查找问题</el-button>
          <el-button class="retry" size="small" type="primary" plain :disabled="checking || loading || opening"
            @click="runCheck(current)">按原范围复查</el-button>
        </div>
      </div>
      <div class="verdict" :class="statusTone(current)">
        <h2>{{ conclusion }}</h2>
        <span>{{ summaryTitle(current) }}</span>
      </div>
      <p v-if="!current.sections.issue_summary" class="muted">
        历史统计保留原值，警告和阻断可能重复，明细可能不全。需要核对当前数量时请重新检查。
      </p>
      <p class="next-action" v-if="nextAdvice">
        <strong>下一步</strong><span>{{ nextAdvice }}</span>
        <el-button v-if="current.scope!=='all' && projectId===current.project_id" link type="primary"
          :disabled="loading || checking || opening" @click="findFullReport">查看最近的全部资产报告</el-button>
      </p>
      <details class="details" :key="current.id" @toggle="expanded=($event.target as HTMLDetailsElement).open">
        <summary>分项评分、关联率与疑似遗漏
          <span>{{ scoreSummary }}</span>
        </summary>
        <div v-if="expanded" class="score-grid">
          <el-row :gutter="12" class="report-row">
            <el-col :span="8" v-for="section in sectionCards" :key="section.key">
              <el-card shadow="never">
                <div class="muted">{{ section.label }}</div>
                <div class="score">{{ section.scoreLabel }}</div>
                <div v-if="section.total" class="muted counts">
                  <span>通过 {{ section.passed }}</span>
                  <span>警告 {{ section.warning }}</span>
                  <span>阻断 {{ section.failed }}</span>
                </div>
              </el-card>
            </el-col>
          </el-row>

          <el-row :gutter="12" class="report-row">
            <el-col :span="narrow ? 24 : 12">
              <el-card shadow="never">
                <template #header>关联率 <span class="muted">项目内的数据关联比例，不代表业务覆盖率</span></template>
                <el-descriptions :column="narrow ? 1 : 2" border size="small">
                  <el-descriptions-item label="需求→测试点">
                    {{ linkStats.req_rate === null || linkStats.req_rate === undefined ? "无数据" : `${linkStats.req_rate}%` }}
                    （{{ linkStats.req_linked ?? 0 }}/{{ linkStats.req_total ?? 0 }}）
                  </el-descriptions-item>
                  <el-descriptions-item label="测试点→用例">
                    {{ linkStats.point_rate === null || linkStats.point_rate === undefined ? "无数据" : `${linkStats.point_rate}%` }}
                    （{{ linkStats.point_linked ?? 0 }}/{{ linkStats.point_total ?? 0 }}）
                  </el-descriptions-item>
                  <el-descriptions-item label="未检查的接口链">
                    测试点 {{ linkStats.api_chain_points_excluded ?? 0 }} · 用例 {{ linkStats.api_chain_cases_excluded ?? 0 }}
                  </el-descriptions-item>
                </el-descriptions>
              </el-card>
            </el-col>
            <el-col :span="narrow ? 24 : 12">
              <el-card shadow="never">
                <template #header>
                  疑似遗漏<span class="muted"> · 明细中有 {{ missedIssues.length }} 条建议</span>
                </template>
                <el-empty v-if="missedIssues.length === 0" description="已保存的明细中暂无遗漏信号" :image-size="60" />
                <div v-else class="missed">
                  <article v-for="{row,n} in missedIssues.slice(0,shownMissed)" :key="n">
                    <QualityReference :issue="row" :project-id="current.project_id" :origin="origin(n)" @select="issues?.select(n)" />
                    <div>{{ qualityMessage(row.message) }}</div>
                  </article>
                  <el-button v-if="shownMissed<missedIssues.length" size="small" @click="shownMissed+=20">
                    再看 {{ Math.min(missedIssues.length-shownMissed,20) }} 条
                  </el-button>
                </div>
              </el-card>
            </el-col>
          </el-row>
        </div>
      </details>
    </section>
    <p v-else-if="checking || loading || opening" role="status">正在读取检查结果…</p>
    <el-empty v-else-if="projectId !== null && !reports.length && !reportError && !listError"
      :description="emptyHistory" :image-size="70">
      <el-button v-if="historyScope || historyId" @click="resetHistory(true)">查看各范围的历史报告</el-button>
    </el-empty>
    <el-alert v-if="reportError" :title="reportError" type="warning" :closable="false" show-icon />
    <QualityDelta v-if="current?.sections.recheck" :key="current.id" :report="current" :delta="current.sections.recheck"
      @previous="showSource" @select="issues?.select($event)" />
    <QualityIssues v-if="current && projectId!==null && current.issues.length" :key="current.id" ref="issues"
      :report="current" :project="projectId" :history="historyPage" :initial="initial" :restore="restore"
      :requirement="sourceRequirement" />

    <el-card v-if="projectId!==null" shadow="never" class="history" v-loading="loading">
      <template #header>
        <div ref="history" class="history-tools" tabindex="-1">
          <div class="history-head">
            <strong>历史报告 · {{ total }} 份</strong>
            <el-button v-if="current" link type="primary" @click="returnToReport">回到报告 {{ current.id }}</el-button>
          </div>
          <el-select v-model="filterScope" aria-label="历史报告范围" placeholder="不限范围" class="scope-picker" :disabled="loading || checking">
            <el-option label="不限范围" value="" />
            <el-option v-for="value in historyScopes" :key="value" :label="scopeOption(value)" :value="value" />
          </el-select>
          <el-input v-model="filterId" placeholder="输入报告编号" aria-label="查找报告编号" inputmode="numeric"
            clearable :disabled="loading || checking" @keyup.enter="searchHistory" @clear="searchHistory" />
          <el-button :disabled="loading || checking" @click="searchHistory">查找报告</el-button>
          <el-button v-if="historyId || historyScope || filterId || filterScope" link type="primary" :disabled="checking || loading"
            @click="resetHistory(false)">清除条件</el-button>
        </div>
        <span v-if="filterError" class="notice" role="alert">{{ filterError }}</span>
        <span v-else-if="current" class="muted">查找只筛选下方列表，点「查看」切换上方报告。</span>
      </template>
      <el-alert v-if="listError" :title="listError" type="warning" :closable="false" />
      <div v-else-if="!reports.length" class="muted">{{ loading ? "正在加载…" : "没有符合条件的历史报告" }}</div>
      <div v-else-if="narrow">
        <article v-for="row in reports" :key="row.id">
          <strong>{{ projectName(row.project_id) }} · {{ scopeOption(row.scope) }}</strong>
          <span v-if="current?.id===row.id" class="selected-report">正在查看</span>
          <div class="muted">编号 {{ row.id }} · {{ formatDateTime(row.created_at) }}</div>
          <div class="muted">{{ historyCounts(row) }}</div>
          <div>{{ row.trigger === "auto" ? "自动" : "手动" }} · {{ historyStatus(row) }}
            <el-button link type="primary" @click="viewHistory(row)">查看</el-button>
          </div>
        </article>
      </div>
      <el-table v-else :data="reports" size="small" @row-click="viewHistory($event)">
        <el-table-column label="项目与检查范围" min-width="160">
          <template #default="{ row }">
            {{ projectName(row.project_id) }} · {{ scopeOption(row.scope) }}
            <div class="muted">编号 {{ row.id }} <span v-if="current?.id===row.id" class="selected-report">正在查看</span></div>
          </template>
        </el-table-column>
        <el-table-column label="触发" width="80">
          <template #default="{ row }">{{ row.trigger === "auto" ? "自动" : "手动" }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="tagTone(row)">
              {{ historyStatus(row) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="检查对象" min-width="180">
          <template #default="{ row }">{{ historyCounts(row) }}</template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="viewHistory(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-if="total > historySize" :current-page="historyPage" :page-size="historySize"
        :total="total" layout="prev, pager, next" :pager-count="5" size="small" @current-change="changeHistoryPage" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import QualityDelta from "@/components/QualityDelta.vue";
import QualityIssues from "@/components/QualityIssues.vue";
import { qualityOrigin } from "@/utils/qualityReview";

import QualityFlow from "@/components/QualityFlow.vue";
import ReviewReturn from "@/components/ReviewReturn.vue";
import { draftReportId, historyScopes, qualityDetailProblem } from "@/utils/qualityFlow";
import { readTrail } from "@/utils/coverageWork";
import QualityReference from "@/components/QualityReference.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import type { Project } from "@/api/projects";
import {
  getQualityReport,
  listQualityReports,
  runQualityCheck,
  type QualityReport,
  type QualitySection,
} from "@/api/quality";
import { formatDateTime } from "@/utils/datetime";
import { qualityMessage } from "@/utils/qualityNavigation";

const router = useRouter();
const narrow = useNarrowLayout(900);
const historySize = 20;
const historyPage = ref(1);
const total = ref(0);
const listError = ref("");
const reportError = ref("");
const opening = ref(false);
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const scope = ref("all");
const checking = ref(false);
const loading = ref(false);
const reports = ref<QualityReport[]>([]);
const current = ref<QualityReport | null>(null);
const issues = ref<InstanceType<typeof QualityIssues>>();
const initial = ref(0), restore = ref(false);
const route = useRoute();
const history = ref<HTMLElement>();
const overview = ref<HTMLElement>();
const filterId = ref(""), filterScope = ref(""), filterError = ref("");
const historyScope = ref(""), historyId = ref<number>();
const sourceRequirement = ref<number>();
const sourceRef = ref("");
const contextNote = ref("");
const expanded = ref(false);
const emptyHistory = computed(()=>historyScope.value==="all" && !historyId.value
  ? "本项目暂无全部资产报告，可选择上方范围后执行质量检查。"
  : historyScope.value || historyId.value ? "没有符合条件的历史报告" : "当前项目暂无报告，可执行质量检查");

function jumpHistory() {
  history.value?.focus({preventScroll:true});
  history.value?.scrollIntoView({block:"start"});
}
async function changeHistoryPage(page:number) {
  if (page===historyPage.value || loading.value) return;
  const version=listVersion+1;
  await loadReports(page,false);
  if (version===listVersion && historyPage.value===page) jumpHistory();
}
function returnToReport() {
  if (issues.value?.focusCurrent()) return;
  overview.value?.focus({preventScroll:true});
  overview.value?.scrollIntoView({block:"start"});
}
function viewHistory(row:QualityReport) {
  if (current.value?.id===row.id) returnToReport();
  else if (!checking.value && !loading.value) void openReport(row);
}
function applyFilters(value:string,id?:number) {
  historyScope.value=filterScope.value=value;
  historyId.value=id;
  filterId.value=id ? String(id) : "";
  filterError.value="";
}
function searchHistory() {
  if (loading.value || checking.value) return;
  const id=draftReportId(filterId.value);
  if (id===null) { filterError.value="请输入有效的报告编号，例如 23。"; return; }
  applyFilters(filterScope.value,id);
  void loadReports(1,false);
}
function resetHistory(selectLatest=false) {
  applyFilters("");
  void loadReports(1,selectLatest);
}
async function findFullReport() {
  if (!current.value || current.value.project_id!==projectId.value || checking.value || opening.value || loading.value) return;
  const selected=selectionVersion;
  applyFilters("all");
  await loadReports(1,false);
  if (selected!==selectionVersion || listError.value || historyScope.value!=="all") return;
  if (reports.value.length) await openReport(reports.value[0]);
  else contextNote.value="本项目还没有全部资产报告，保留当前报告。要新建报告，请在上方选择全部资产。";
}

const SECTION_NAMES: Record<string, string> = { requirement: "需求", test_point: "测试点", test_case: "功能用例" };
function projectName(id: number | null) {
  if (!id) return "全部项目";
  return projects.value.find(item => item.id === id)?.name || "项目编号 " + id;
}

function statusLabel(status: string): string {
  return { passed: "通过", warning: "待优化", failed: "质量检查不通过" }[status] || status;
}
function scopeLabel(value: string): string {
  return { all: "全部", requirement: "需求", test_point: "测试点", test_case: "功能用例" }[value] || value;
}

function scopeOption(value:string) {
  return value==="all" ? "全部资产" : "仅"+scopeLabel(value);
}
function historyStatus(report:QualityReport) {
  if (report.status==="failed") return "有阻断";
  return !report.total_count && report.status==="passed" ? "无对象" : statusLabel(report.status);
}
function historyCounts(report:QualityReport) {
  return report.total_count ?
    `共 ${report.total_count} 个 · 阻断 ${report.failed_count} · 警告 ${report.warning_count}` : "本次无检查对象";
}
function statusTone(report: QualityReport) {
  if (!report.total_count && report.status==="passed") return "info";
  return report.status === "failed" ? "error" : report.status === "warning" ? "warning" : "success";
}
function tagTone(report: QualityReport) {
  const tone = statusTone(report);
  return tone === "error" ? "danger" : tone;
}
function summaryTitle(report: QualityReport) {
  if (!report.total_count) return "本次所选资产没有可检查的对象";
  return `已检查 ${report.total_count} 个对象 · 阻断 ${report.failed_count} · 警告 ${report.warning_count} · 通过 ${report.passed_count}`;
}

const conclusion=computed(()=>{
  const r=current.value!;
  const s=r.sections.issue_summary;
  if (s?.error) return s.error+" 条阻断问题需核对";
  if (s?.warning) return s.warning+" 条警告需核对";
  if (!s && r.status!=="passed") return statusLabel(r.status);
  if (!r.total_count) return "没有可判定的检查结果";
  if (!s) return "历史报告已记录通过";
  if (s.info) return "未发现阻断或警告，另有 "+s.info+" 条提示";
  return "本次规则检查未发现问题";
});
const nextAdvice=computed(()=>{
  const r=current.value!;
  if (!r.total_count && r.issues.length) return "所选资产为空，仍有项目关联问题。请查看明细。";
  if (!r.total_count) return "先核对项目和资产类型。空报告不能证明业务已通过。";
  if (sourceRequirement.value) return "先看这条需求的关联问题，再核对原件。";
  if (!r.issues.length && r.status!=="passed") return "本报告缺少可查看的问题明细，请按原范围复查。";
  if (!r.issues.length) return "到需求覆盖报告核对执行证据。规则检查不会运行用例。";
  if (r.sections.issue_summary?.error) return "从阻断问题开始，修正原件后按原范围复查。";
  return "先核对问题明细，再按原范围复查。";
});

function scoreLabel(section?: QualitySection) {
  if (!section) return "未检查";
  if (!section.total) return "无对象";
  return section.score == null ? "未评分" : section.score + " 分";
}
const sectionCards = computed(() => {
  if (!current.value) return [];
  return Object.entries(SECTION_NAMES).map(([key, label]) => {
    const section = current.value?.sections[key as "requirement" | "test_point" | "test_case"];
    return {
      key,
      label,
      scoreLabel: scoreLabel(section),
      total: section?.total ?? 0,
      passed: section?.passed ?? 0,
      warning: section?.warning ?? 0,
      failed: section?.failed ?? 0,
    };
  });
});

const scoreSummary=computed(()=>sectionCards.value.filter(card=>card.total)
  .map(card=>card.label+" "+card.scoreLabel).join(" · "));
const linkStats = computed(() => current.value?.link_stats || {});
const missedCodes = new Set(["REQ_NO_TESTPOINT", "REQ_RULE_NOT_COVERED", "REQ_DIMENSION_MISSING", "TP_NO_CASE"]);
const shownMissed=ref(20);
watch(current,()=>{ shownMissed.value=20; });
const missedIssues = computed(() => (current.value?.issues || []).flatMap((row,i)=>
  missedCodes.has(row.code) ? [{row,n:i+1}] : []));

function origin(n:number) {
  const report = current.value;
  if (!report) return {};
  return qualityOrigin(report, projectId.value ?? 0, historyPage.value,n);
}

// A late history request must never replace a newer selection, even on A → B → A.
let listVersion = 0;
let selectionVersion = 0;
let checkVersion = 0;

function clearSelection() {
  current.value = null;
  expanded.value = false;
  opening.value = false;
  reportError.value = "";
  initial.value = 0;
  restore.value = false;
  return ++selectionVersion;
}

function remember(report:QualityReport|null) {
  if (route.path!=="/quality" || projectId.value===null) return;
  const query:Record<string,string> = {project_id:String(projectId.value)};
  if (historyScope.value) query.history_scope=historyScope.value;
  if (historyId.value) query.history_id=String(historyId.value);
  if (sourceRef.value) query.coverage_ref=sourceRef.value;
  if (report) {
    query.report_id=String(report.id);
    query.report_project=String(report.project_id ?? 0);
    if (historyPage.value>1) query.history_page=String(historyPage.value);
  }
  void router.replace({query});
}

async function runCheck(source?:QualityReport) {
  if (checking.value || opening.value || loading.value || projectId.value===null || (source && source.id!==current.value?.id)) return;
  const project = source ? source.project_id : projectId.value || null;
  const requestedScope = source?.scope ?? scope.value;
  if (project && !projects.value.some(p=>p.id===project)) {
    ElMessage.warning("原项目已不可用，无法按原范围复查");
    return;
  }
  const job = ++checkVersion;
  const version = ++selectionVersion;
  reportError.value = "";
  opening.value = false;
  checking.value = true;
  try {
    const result = await runQualityCheck({ project_id: project, scope: requestedScope, trigger: "manual", recheck_of:source?.id });
    if (job !== checkVersion) return;
    if (result.project_id !== project || result.scope !== requestedScope || qualityDetailProblem(result)
      || (source && (result.id<=source.id || result.sections?.recheck?.source_id!==source.id))) {
      if (version===selectionVersion) reportError.value="未核对到同范围的新报告，请先查看历史记录。";
      await loadReports(1,false);
      return;
    }
    if (version === selectionVersion) {
      restore.value=false;
      initial.value=0;
      current.value=result;
      expanded.value=false;
      contextNote.value="";
      applyFilters("");
      historyPage.value=1;
      remember(result);
      scrollToReport();
    }
    ElMessage.success(source?"已生成独立复查报告":"质量检查完成");
    await loadReports(1, false);
  } catch {
    if (version === selectionVersion) reportError.value = "未确认检查结果，请先刷新历史记录，避免重复提交";
  } finally {
    if (job === checkVersion) checking.value = false;
  }
}

function scrollToReport() {
  nextTick(()=>document.getElementById("main-content")?.scrollTo({top:0}));
  window.scrollTo({top:0});
}
type Expected = {id:number;project_id:number|null;scope?:string};
function showSource(id:number, finding:number) {
  const expected=current.value;
  if (!expected || expected.sections.recheck?.source_id!==id || id>=expected.id) return;
  void openReport({id,project_id:expected.project_id,scope:expected.scope},finding,true);
}
async function openReport(row:Expected, focus=0, resume=false) {
  if (projectId.value===null || (projectId.value && row.project_id!==projectId.value)) return;
  const version = clearSelection();
  if (!resume) contextNote.value="";
  opening.value = true;
  try {
    const report = await getQualityReport(row.id);
    if (version !== selectionVersion) return;
    if (report.id!==row.id || report.project_id!==row.project_id || (row.scope && report.scope!==row.scope)
        || qualityDetailProblem(report)) {
      reportError.value = "报告与所选记录或问题汇总不符，请刷新";
      return;
    }
    initial.value=focus;
    restore.value=resume;
    current.value=report;
    remember(report);
    if (!focus && !resume) scrollToReport();
  } catch {
    if (version === selectionVersion) reportError.value = "报告加载失败，请刷新或重新选择历史记录";
  } finally {
    if (version === selectionVersion) opening.value = false;
  }
}
function refresh() {
  const report=current.value;
  if (report) {
    void loadReports(historyPage.value,false);
    void openReport(report,0,true);
  } else loadInitial();
}

function number(value:unknown, fallback=0) {
  return typeof value==="string" && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : fallback;
}
// 恢复上次明确打开的报告，绝不从链接中执行检查、复查或其他动作。
const bookmark="quality-history:1";
onBeforeRouteLeave(()=>{
  const report=current.value;
  if (!report || projectId.value===null) return;
  try {
    sessionStorage.setItem(bookmark,JSON.stringify({
      created:Date.now(),project_id:String(projectId.value),report_id:String(report.id),
      report_project:String(report.project_id ?? 0),history_page:String(historyPage.value),
      history_scope:historyScope.value,history_id:historyId.value ? String(historyId.value) : undefined,
      coverage_ref:sourceRef.value || undefined,
    }));
  } catch { ElMessage.info("当前标签页无法保留历史报告位置。"); }
});
function loadInitial() {
  const query={...route.query};
  const returning=query.resume==="1" && query.report_id===undefined && query.coverage_ref===undefined;
  try {
    const last=JSON.parse(sessionStorage.getItem(bookmark) || "null");
    if (last && last.project_id===query.project_id && last.project_id===String(projectId.value) &&
        Number.isSafeInteger(last.created) && last.created<=Date.now() && Date.now()-last.created<7200000 &&
        (returning || (query.finding && last.report_id===query.report_id && last.report_project===query.report_project))) {
      if (returning) {
        query.report_id=last.report_id;
        query.report_project=last.report_project;
        query.history_page=last.history_page;
        contextNote.value="已回到本标签页上次查看的报告。";
      }
      query.history_scope=last.history_scope;
      query.history_id=last.history_id;
      query.coverage_ref=last.coverage_ref;
    }
  } catch { /* 明确指定的报告仍可直接查阅。 */ }
  if (query.coverage_ref!==undefined) {
    let saved=null;
    try { saved=readTrail(sessionStorage,query.coverage_ref); } catch { /* 下方给出重新选择提示。 */ }
    if (saved && saved.owner===projectId.value && String(saved.owner)===query.project_id) {
      sourceRequirement.value=saved.requirement;
      sourceRef.value=String(query.coverage_ref);
    } else {
      reportError.value="来源需求或项目已失效，请在历史记录中重新选择。";
      void loadReports(1,false);
      return;
    }
  }
  if (query.report_id===undefined && sourceRef.value) applyFilters("all");
  else if (historyScopes.includes(String(query.history_scope)) || query.history_id) {
    applyFilters(typeof query.history_scope==="string" && historyScopes.includes(query.history_scope) ?
      query.history_scope : "",number(query.history_id) || undefined);
  }
  if (query.report_id===undefined) { void loadReports(); return; }
  const id=number(query.report_id);
  const pid=query.report_project==="0" ? 0 : number(query.report_project,projectId.value ?? -1);
  const page=Math.min(number(query.history_page,1),1000000);
  historyPage.value=page;
  void loadReports(page,false);
  if (!id || pid<0 || (query.report_project!==undefined && String(pid)!==query.report_project)
      || (projectId.value && projectId.value!==pid) || String(projectId.value)!==query.project_id) {
    reportError.value="报告编号或所属项目与当前范围不符，请从历史记录选择";
    return;
  }
  void openReport({id,project_id:pid || null},number(query.finding),true);
}

async function loadReports(page = 1, selectLatest = true) {
  if (projectId.value === null) return;
  const version = ++listVersion;
  const selection = selectLatest ? clearSelection() : selectionVersion;
  loading.value = true;
  listError.value = "";
  try {
    const result = await listQualityReports({ project_id: projectId.value || undefined, page, size: historySize,
      scope:historyScope.value || undefined,check_id:historyId.value });
    if (version !== listVersion) return;
    if (!Array.isArray(result.items) || !Number.isSafeInteger(result.total) || result.total<0 ||
        result.page!==page || result.size!==historySize ||
        result.items.length!==Math.max(0,Math.min(historySize,result.total-(page-1)*historySize)) ||
        result.items.some((row,i) => !Number.isSafeInteger(row.id) || row.id<=0 ||
        (i>0 && row.id>=result.items[i-1].id) || !historyScopes.includes(row.scope) ||
        (projectId.value && row.project_id!==projectId.value) ||
        (historyId.value && row.id!==historyId.value) || (historyScope.value && row.scope!==historyScope.value))) {
      throw new Error("报告范围不符");
    }
    reports.value = result.items;
    total.value = result.total;
    historyPage.value = result.page;
    if (!selectLatest && current.value && selection===selectionVersion) remember(current.value);
    if (selectLatest && selection === selectionVersion) {
      if (reports.value.length) await openReport(reports.value[0]);
      else remember(null);
    }
  } catch {
    if (version !== listVersion) return;
    reports.value = [];
    total.value = 0;
    listError.value = "历史报告加载失败，请刷新";
    if (selection === selectionVersion && !current.value) {
      reportError.value = listError.value;
      if (selectLatest) remember(null);
    }
  } finally {
    if (version === listVersion) loading.value = false;
  }
}

watch(projectId, (selected,before) => {
  ++checkVersion;
  ++listVersion;
  clearSelection();
  reports.value = [];
  checking.value = loading.value = false;
  total.value = 0;
  historyPage.value = 1;
  listError.value = "";
  sourceRequirement.value=undefined;
  sourceRef.value=contextNote.value="";
  scope.value="all";
  applyFilters("");
  if (selected===null) return;
  if (before===null && (route.query.project_id===undefined || route.query.project_id===String(selected))) loadInitial();
  else void loadReports();
}, { flush: "sync" });
onUnmounted(()=>{ ++listVersion; ++selectionVersion; ++checkVersion; });
</script>

<style scoped>
.new-check { font-size:13px; color:var(--app-text-secondary); margin-left:6px; }
.scope-picker { width:148px; }
.quality-overview { margin-bottom:14px; padding:16px 18px; background:white; border:1px solid var(--app-border); border-radius:var(--radius-md); }
.verdict,.next-action,.history-tools { display:flex; align-items:center; flex-wrap:wrap; gap:6px 14px; }
.verdict { margin-top:10px; font-size:13px; color:var(--app-text-secondary); }
.verdict h2 { font-size:20px; color:var(--app-text-primary); margin:0; }
.verdict.error h2 { color:var(--app-danger-text,#ad3036); }
.verdict.warning h2 { color:var(--app-warning-text); }
.next-action { margin:12px 0; padding:8px 12px; border:1px solid var(--app-info-border); background:var(--app-info-surface);
  border-radius:8px; font-size:13px; }
.next-action strong,.selected-report { color:var(--app-brand); }
.next-action .el-button { margin-left:auto; height:auto; font-size:13px; white-space:normal; }
.notice,.source-note { margin:0 0 10px; font-size:13px; }
.notice { color:var(--app-warning-text); }
.details { border-top:1px solid var(--app-border-light); }
.details summary { padding-top:10px; color:var(--app-brand); font-size:13px; cursor:pointer; font-weight:550; }
.details summary span { margin-left:12px; color:var(--app-text-secondary); font-weight:400; }
.details[open] summary { margin-bottom:12px; }
.history-tools { gap:8px; scroll-margin-top:42px; }
.history-tools .el-input { width:154px; }
.history-tools .el-button { margin:0; }
.history-head { display:flex; align-items:center; flex-wrap:wrap; gap:4px 12px; margin-right:auto; }
.quality-overview { scroll-margin-top:14px; }
.history-tools:focus-visible { outline:2px solid var(--app-brand); outline-offset:4px; }
.quality-overview + .el-alert, .el-alert { margin-bottom:10px; }
.page { overflow-wrap: anywhere; line-height: 1.55; }
.report-title { display: flex; gap: 6px 12px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; }
.report-actions { display:flex; gap:8px; flex-wrap:wrap; margin-left:auto; }
.report-actions .el-button { margin:0; }
.score-grid { padding-inline:6px; }
.report-row { row-gap: 12px; margin-bottom: 12px; }
.score { font-size: 24px; font-weight: 600; }
.counts { display: flex; flex-wrap: wrap; gap: 0 10px; }
.missed { max-height: 216px; overflow: auto; }
article { display: grid; gap: 4px; padding-block: 10px; font-size: 14px; }
article + article { border-top: 1px solid var(--el-border-color-lighter); }
.history article button { margin-left: auto; }
.el-pagination { margin-top: 8px; justify-content: flex-end; max-width: 100%; flex-wrap: wrap; }
@media (max-width: 900px) {
  .page { padding: 12px; }
  .quality-overview { padding:12px; }
  .new-check { margin:0; }
  .scope-picker { width:130px; }
  .verdict h2 { font-size:18px; }
  .details summary span { margin:0 0 0 6px; font-size:12px; }
  .report-title { gap:4px 10px; }
  .verdict { gap:4px; }
  .next-action { margin:8px 0; padding:6px 10px; gap:4px 10px; }
  .next-action span { flex:1 1 175px; }
  .next-action .el-button { min-height:28px; }
  .details summary { padding-top:8px; }
  .history-head { flex-basis:100%; justify-content:space-between; }
  .history-tools .el-input,.history-tools .scope-picker { width:130px; }
  .history-tools .el-button { min-height:32px; }
  .next-action .el-button { margin:0; }
  .report-actions { flex-basis:100%; }
  .report-actions .el-button { flex:1; min-height:34px; font-size:13px; }
  .page :deep(.el-card) { --el-card-padding: 12px; }
  .page :deep(.el-descriptions__table) { table-layout: fixed; }
  .page :deep(.el-descriptions__cell) { overflow-wrap: anywhere; }
  .score { font-size: 18px; }
}
@media (max-width:540px) {
  .history-tools .el-input,.history-tools .scope-picker { width:calc(50% - 4px); }
  .history-tools .el-button:not(.is-link) { min-width:calc(50% - 4px); }
}
</style>
