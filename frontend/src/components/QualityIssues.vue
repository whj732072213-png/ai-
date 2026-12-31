<template>
  <el-card shadow="never" class="issue-card">
    <template #header>
      <div ref="header" class="line issue-head" role="group" tabindex="-1" aria-label="问题明细">
        <strong>问题明细</strong>
        <span v-if="!narrow" class="muted">点击标题查看原件</span>
        <span v-if="summary" class="muted report-count">整份报告 {{ summary.total }} 条 · 阻断 {{ summary.error }} · 警告 {{ summary.warning }} · 提示 {{ summary.info }}</span>
        <span v-if="state.page>1" class="muted page-number" aria-live="polite">第 {{ state.page }} 页</span>
        <div class="go line">
          <ReviewChecklist v-if="rows.length" details :prepare="prepareChecklist" />
          <el-button v-if="next" size="small" type="primary" plain @click="select(next.number)">
            {{ active ? "下一个待处理" : "开始处理" }}
          </el-button>
        </div>
      </div>
    </template>
    <p v-if="report.truncated || summary?.truncated" class="warning">
      仅保留 {{ report.issues.length }} 条明细，筛选和标记只查这些记录。其余问题未列出。
    </p>
    <p v-if="requirement && linked" class="link-note">
      需求 {{ requirement }} · 已保存明细中关联 {{ associated }} 条问题。{{ !associated ? "未匹配不代表这条需求已检查通过。" : "上方统计仍为整份报告。" }}
      <el-button size="small" link type="primary" @click="reset">查看全部问题</el-button>
    </p>
    <el-button v-else-if="requirement" type="primary" size="small" link @click="focusRequirement">
      只看需求 {{ requirement }} 的问题</el-button>
    <div class="line filters">
      <el-select v-if="showFilters" v-model="state.level" aria-label="问题等级" placeholder="等级" clearable size="small">
        <el-option label="阻断" value="error" /><el-option label="警告" value="warning" /><el-option label="提示" value="info" />
      </el-select>
      <el-select v-if="showFilters" v-model="state.type" aria-label="问题对象" placeholder="对象类型" clearable size="small">
        <el-option label="需求" value="requirement" /><el-option label="测试点" value="test_point" /><el-option label="测试用例" value="test_case" />
      </el-select>
      <el-input ref="search" v-model="state.keyword" aria-label="搜索质量问题"
        :placeholder="narrow?'查标题、编号或规则码':'标题、完整编号、规则码或关键词'"
        maxlength="200" clearable size="small" @keydown.enter="openMatch" />
      <el-button v-if="narrow" size="small" :aria-expanded="showFilters" @click="expanded=!expanded">
        {{ showFilters ? "收起筛选" : "筛选问题" }}
      </el-button>
      <template v-if="showFilters">
        <el-button size="small" link @click="reset">重置筛选</el-button>
        <span class="muted">匹配 {{ rows.length }} 条</span>
      </template>
    </div>
    <div v-if="!showFilters && filterLabels.length" class="line active-filters">
      <span>{{ filterLabels.join(" · ") }} · 匹配 {{ rows.length }} 条</span>
      <el-button size="small" link type="primary" @click="reset">重置筛选</el-button>
    </div>
    <div v-if="showFilters" class="line stages">
      <el-button v-for="option in stages" :key="option.key" :aria-pressed="state.stage===option.key" size="small"
        :type="state.stage===option.key?'primary':'default'" @click="state.stage=option.key">{{ option.label }} {{ option.count }}</el-button>
    </div>
    <p class="muted" v-if="!broken && (showFilters || active || hasMarks)">
      <span v-if="!next && !active && hasMarks && !state.stage">筛选内已无待处理项，可查看暂缓原因或按原范围复查。</span>
      标记仅保存在本机，复查后再确认问题是否消失。
    </p>
    <el-alert v-if="storageError" type="warning" :closable="false" :title="storageError" />
    <section v-if="active" ref="panel" class="active" aria-label="当前问题" tabindex="-1">
      <div class="line">
        <b aria-live="polite">当前第 {{ index+1 }} / {{ rows.length }} 条</b>
        <el-tag size="small" :type="tone(active.issue.level)">{{ level(active.issue.level) }}</el-tag>
        <small>原报告第 {{ active.number }} 条 · {{ active.issue.code }}</small>
        <div class="go line">
          <el-button :disabled="!index" size="small" @click="select(rows[index-1].number)">上一条</el-button>
          <el-button :disabled="index>=rows.length-1" size="small" @click="select(rows[index+1].number)">下一条</el-button>
          <el-button link @click="state.focus=0">收起</el-button>
        </div>
      </div>
      <QualityReference :issue="active.issue" :project-id="report.project_id" :origin="origin(active.number)" />
      <p>{{ qualityMessage(active.issue.message) }}</p>
      <p v-if="active.mark" class="status">{{ markLabel(active.mark) }} {{ active.mark.reason }}</p>
      <details v-if="related.length">
        <summary>同一对象另有 {{ related.length }} 条问题</summary>
        <div v-for="other in related" :key="other.number">
          <el-button link type="primary" @click="select(other.number)">{{ level(other.issue.level) }} · 问题 {{ other.number }}</el-button>
          {{ qualityMessage(other.issue.message) }}
        </div>
      </details>
      <div class="line">
        <el-button type="primary" size="small" @click="locate(active)">打开原件</el-button>
        <router-link v-if="coverageLink" :to="coverageLink" class="coverage-link">查看需求覆盖</router-link>
        <el-button v-if="active.mark?.state!=='checked'" :disabled="broken" size="small" @click="write({state:'checked',reason:''})">
          标为已处理待复查</el-button>
        <el-button size="small" :disabled="broken" @click="beginHold">{{ active.mark?.state==="held"?"更改暂缓原因":"暂缓" }}</el-button>
        <el-button v-if="active.mark" size="small" link :disabled="broken" @click="write()">恢复待处理</el-button>
      </div>
    </section>
    <el-empty v-if="!rows.length" :description="report.issues.length ? '没有匹配的问题，请调整筛选' : '没有可显示的问题记录'" :image-size="50" />
    <div v-else-if="narrow">
      <article v-for="row in paged" :key="row.number" :class="{chosen:row.number===active?.number}">
        <div class="line">
          <el-tag size="small" :type="tone(row.issue.level)">{{ level(row.issue.level) }}</el-tag>
          <span class="muted">{{ row.issue.code }}</span>
          <small>{{ markLabel(row.mark) }}</small>
        </div>
        <QualityReference :issue="row.issue" :project-id="report.project_id" :origin="origin(row.number)" @select="state.focus=row.number" />
        <div>{{ qualityMessage(row.issue.message) }}</div>
        <div class="line">
          <el-button size="small" type="primary" plain @click="select(row.number)">处理</el-button>
          <el-button link type="primary" @click="locate(row)">定位</el-button>
        </div>
      </article>
    </div>
    <el-table v-else :data="paged" row-key="number" size="small" :row-class-name="rowStyle">
      <el-table-column label="等级" width="66">
        <template #default="{row}"><el-tag size="small" :type="tone(row.issue.level)">{{ level(row.issue.level) }}</el-tag></template>
      </el-table-column>
      <el-table-column label="对象与来源" min-width="208">
        <template #default="{row}">
          <QualityReference :issue="row.issue" :project-id="report.project_id" :origin="origin(row.number)" @select="state.focus=row.number" />
        </template>
      </el-table-column>
      <el-table-column label="问题与规则码" min-width="206">
        <template #default="{row}">
          {{ qualityMessage(row.issue.message) }}
          <div class="muted">{{ row.issue.code }} · 问题 {{ row.number }}</div>
        </template>
      </el-table-column>
      <el-table-column label="处理状态" width="114">
        <template #default="{row}">{{ markLabel(row.mark) }}<div class="muted">{{ row.mark?.reason }}</div></template>
      </el-table-column>
      <el-table-column label="操作" width="110">
        <template #default="{row}">
          <el-button link type="primary" @click="select(row.number)">处理</el-button>
          <el-button link type="primary" @click="locate(row)">定位</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="rows.length>20" :current-page="state.page" :page-size="state.size"
      @current-change="changePage" :total="rows.length" aria-label="问题明细分页"
      :layout="narrow ? 'prev, pager, next, slot' : 'total, slot, prev, pager, next'" :pager-count="5" size="small">
      <PageSizeChoice label="问题明细每页条数" :value="state.size" small @change="changeSize" />
    </el-pagination>
    <el-dialog v-model="holding" title="暂缓处理" width="min(460px,94vw)" append-to-body :close-on-click-modal="false">
      <p>简要写下等待确认的内容。仅在本机保存，请勿填写账号凭据或敏感数据。</p>
      <el-input v-model="reason" aria-label="暂缓原因" placeholder="例如 等待确认退款时限" type="textarea" maxlength="180"
        :rows="3" show-word-limit />
      <template #footer>
        <el-button @click="holding=false">取消</el-button>
        <el-button type="primary" :disabled="!reason.trim()" @click="write({state:'held',reason:reason.trim()})">保存暂缓</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import PageSizeChoice from "@/components/PageSizeChoice.vue";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type { QualityReport } from "@/api/quality";
import QualityReference from "./QualityReference.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import ReviewChecklist from "@/components/ReviewChecklist.vue";
import { qualityChecklist } from "@/utils/reviewChecklist";
import { qualityIssueLocation, qualityIssueType, qualityMessage } from "@/utils/qualityNavigation";
import { issueRequirement } from "@/utils/qualityFlow";
import { type Finding, type Mark, type Marks, qualityOrigin, reviewKey, reviewState,
  reviewRows, readMarks, nextOpen } from "@/utils/qualityReview";

const props = defineProps<{report:QualityReport; project:number; history:number; initial:number; restore:boolean; requirement?:number}>();
const router = useRouter();
const narrow = useNarrowLayout(900);
const expanded = ref(false);
const showFilters = computed(()=>!narrow.value || expanded.value);
const state = reactive(reviewState());
const panel = ref<HTMLElement>();
const header = ref<HTMLElement>();
const search = ref<{input?:HTMLInputElement}>();
const marks = ref<Marks>({});
const storageError = ref(""), broken = ref(false);
const holding = ref(false), reason = ref("");
const summary = computed(()=>props.report.sections.issue_summary);
const key = reviewKey(props.report);
const origin = (n:number)=>qualityOrigin(props.report,props.project,props.history,n);
const rows = computed(()=>reviewRows(props.report,state,marks.value));
const index = computed(()=>rows.value.findIndex(r=>r.number===state.focus));
const active = computed(()=>rows.value[index.value]);
const next = computed(()=>broken.value ? undefined : nextOpen(rows.value,state.focus,(state.page-1)*state.size));
const hasMarks = computed(()=>Object.keys(marks.value).length>0);
const linked = computed(()=>state.keyword==="需求编号 "+props.requirement);
const associated = computed(()=>reviewRows(props.report,reviewState({keyword:"需求编号 "+props.requirement}),{}).length);
function focusRequirement() {
  reset();
  state.keyword="需求编号 "+props.requirement;
}
const coverageLink=computed(()=>{
  if (!active.value) return;
  const target=issueRequirement(active.value.issue,props.report.project_id);
  if (!target) return;
  return {path:"/reports",query:{project_id:String(target.project),focus_requirement:String(target.id),...origin(active.value.number)}};
});
const related = computed(()=>{
  const a = active.value?.issue;
  if (!a) return [];
  return props.report.issues.map((issue,i)=>({issue,number:i+1})).filter(r=>r.number!==state.focus &&
    r.issue.object_id===a.object_id && r.issue.object_type===a.object_type &&
    r.issue.object_project_id===a.object_project_id);
});
const paged = computed(()=>rows.value.slice((state.page-1)*state.size,state.page*state.size));
const stages = computed(()=>{
  const matches=state.stage ? reviewRows(props.report,{...state,stage:""},marks.value) : rows.value;
  const all={key:"",label:"全部",count:matches.length};
  if (broken.value) return [all];
  const held=matches.filter(row=>row.mark?.state==="held").length;
  const checked=matches.filter(row=>row.mark?.state==="checked").length;
  return [all,{key:"open",label:"待处理",count:matches.length-held-checked},
    {key:"checked",label:"待复查",count:checked},{key:"held",label:"暂缓",count:held}];
});
const tone = (value:string)=>value==="error"?"danger":value==="warning"?"warning":"info";
const level = (value:string)=>({error:"阻断",warning:"警告",info:"提示"}[value]||value);
const filterLabels=computed(()=>[
    state.level ? level(state.level) : "",
    state.type ? qualityIssueType(state.type) : "",
    state.stage ? stages.value.find(o=>o.key===state.stage)?.label || "" : "",
    state.keyword.trim() ? (linked.value && props.requirement ? "需求 "+props.requirement : "已按关键词筛选") : "",
].filter(Boolean));
function prepareChecklist(named:boolean) {
  return qualityChecklist({report:props.report,rows:rows.value,filters:filterLabels.value,broken:broken.value},named);
}
const markLabel = (mark?:Mark)=>broken.value?"标记未核实":!mark?"待处理":mark.state==="held"?"已暂缓":"已处理待复查";
const rowStyle = ({row}:{row:Finding})=>row.number===state.focus?"chosen":"";
let restoring = false;
watch(()=>[state.level,state.type,state.keyword,state.stage],()=>{
  if (!restoring) { state.focus=0; state.page=1; }
},{flush:"sync"});
watch(state,()=>{
  try { sessionStorage.setItem(key,JSON.stringify(state)); }
  catch { storageError.value="当前标签页无法记住筛选条件。"; }
},{deep:true,flush:"sync"});
function focusSearch() {
  const input=search.value?.input;
  input?.focus({preventScroll:true});
  input?.select();
  input?.scrollIntoView({block:"center"});
}
function openMatch(event:KeyboardEvent) {
  if (event.isComposing) return;
  const item=rows.value[(state.page-1)*state.size];
  if (item) select(item.number);
  else ElMessage.info("没有匹配问题，请调整筛选条件");
}
function reset() { Object.assign(state,reviewState({size:state.size})); }
function startIssuePage() {
  nextTick(()=>{
    if (focusCurrent()) return;
    header.value?.focus({preventScroll:true});
    header.value?.scrollIntoView({block:"start"});
  });
}
function changePage(page:number) {
  if (page===state.page) return;
  state.page=page;
  state.focus=0;
  startIssuePage();
}
function changeSize(size:number) {
  const position=index.value>=0 ? index.value : (state.page-1)*state.size;
  state.size=size;
  state.page=Math.floor(position/size)+1;
  startIssuePage();
}
function clamp() {
  state.page=Math.max(1,Math.min(state.page,Math.ceil(rows.value.length/state.size)));
  if (index.value<0) state.focus=0;
}
function focusCurrent() {
  if (!active.value || !panel.value) return false;
  panel.value.focus({preventScroll:true});
  panel.value.scrollIntoView({block:"center"});
  return true;
}
function select(n:number) {
  if (!props.report.issues[n-1]) { ElMessage.warning("原问题编号已不可用，请按报告明细核对"); return; }
  if (!rows.value.some(r=>r.number===n)) {
    reset();
    ElMessage.info("该项在当前筛选以外，已显示全部问题");
  }
  state.focus=n;
  state.page=Math.floor(index.value/state.size)+1;
  nextTick(focusCurrent);
}
function locate(row:Finding) {
  const dest = qualityIssueLocation(row.issue,props.report.project_id);
  if (!dest) { ElMessage.warning("无法定位，请核对报告项目和对象编号"); return; }
  state.focus=row.number;
  router.push({path:dest.path,query:{...dest.query,...origin(row.number)}});
}
function beginHold() {
  reason.value=active.value?.mark?.reason || "";
  holding.value=true;
}
function saved() { return readMarks(localStorage.getItem(key),props.report.issues.length); }
function loadMarks() {
  try { marks.value=saved(); broken.value=false; }
  catch {
    broken.value=true;
    state.stage="";
    storageError.value="暂时无法读取本机标记，以下状态未核实。请检查浏览器存储后刷新。";
  }
}
function write(mark?:Mark) {
  if (!active.value || broken.value || (mark?.state==="held" && !mark.reason)) return;
  const n=active.value.number;
  const following=next.value;
  try {
    const latest=saved();
    if (JSON.stringify(latest[n])!==JSON.stringify(marks.value[n])) {
      marks.value=latest;
      clamp();
      holding.value=false;
      ElMessage.warning("此条标记在其他页面已更改，请重新核对");
      return;
    }
    if (mark) latest[n]=mark;
    else delete latest[n];
    localStorage.setItem(key,JSON.stringify(latest));
    marks.value=latest;
    holding.value=false;
    storageError.value="";
    if (mark && following && state.stage!=="held" && state.stage!=="checked") select(following.number);
    else clamp();
    ElMessage.success((mark ? markLabel(mark) : "已恢复待处理")+" · 仅本机记录");
  } catch { storageError.value="本机标记保存失败，原标记未改动。请检查存储空间或浏览器设置。"; }
}
function syncMarks(e:StorageEvent) {
  if ((e.key===key || e.key===null) && !holding.value) { loadMarks(); clamp(); }
}
onMounted(()=>{
  loadMarks();
  window.addEventListener("storage",syncMarks);
  restoring=true;
  if (props.restore) {
    try { Object.assign(state,reviewState(JSON.parse(sessionStorage.getItem(key) || "null"))); }
    catch { storageError.value="未能恢复原筛选，请按报告编号核对。"; }
  }
  if (props.requirement && (!props.restore || !state.keyword && !props.initial && !state.focus)) focusRequirement();
  restoring=false;
  if (props.initial) select(props.initial);
  else if (state.focus && index.value>=0) select(state.focus);
  else clamp();
});
onUnmounted(()=>window.removeEventListener("storage",syncMarks));
defineExpose({select,focusSearch,focusCurrent});
</script>

<style scoped>
.issue-card { margin-bottom:12px; }
.issue-head { scroll-margin-top:16px; }
.page-number { white-space:nowrap; }
.link-note { color:#1e4b99; line-height:1.6; }
.coverage-link { color:var(--app-brand); font-size:13px; text-underline-offset:3px; }
.issue-card :deep(.el-card__header) { padding-block:12px; }
.issue-card :deep(.el-card__body) { padding-top:14px; }
p,small { margin:0 0 10px; font-size:13px; }
small { margin:0; color:var(--app-text-secondary); }
.line { display:flex; align-items:center; gap:6px 10px; flex-wrap:wrap; }
.line .el-button+.el-button { margin-left:0; }
.go { margin-left:auto; }
.filters,.stages { margin-bottom:10px; }
.filters .el-select { width:120px; }
.filters .el-input { width:280px; max-width:100%; }
.active { padding:14px; margin-bottom:12px; border:1px solid var(--el-color-primary-light-5); background:var(--el-color-primary-light-9);
  border-radius:8px; font-size:14px; }
.active .finding,details { margin:10px 0; }
details summary { color:var(--el-color-primary); cursor:pointer; }
.active p { font-size:14px; }
article.chosen,:deep(.chosen > td.el-table__cell) { background:var(--el-color-primary-light-9); }
article { display:grid; gap:6px; padding:12px 0; font-size:14px; }
article+article { border-top:1px solid var(--el-border-color-lighter); }
.status,.warning { color:var(--app-warning-text); overflow-wrap:anywhere; }
.el-pagination { margin-top:8px; justify-content:flex-end; max-width:100%; flex-wrap:wrap; }
.active-filters { margin-bottom:6px; color:var(--app-brand); font-size:13px; }
@media(max-width:900px) {
  .line { gap:6px; }
  .filters .el-input { flex:1 1 135px; width:auto; order:-2; }
  .filters .el-button:not(.is-link) { order:-1; }
  .filters .el-select { flex:1 0 40%; }
  .filters :deep(.el-input__wrapper),.filters :deep(.el-select__wrapper),.line .el-button { min-height:32px; }
  .issue-head .report-count { order:1; width:100%; }
  .issue-card :deep(.el-card__header) { padding:10px 12px; }
  .issue-card :deep(.el-card__body) { padding:10px 12px 14px; }
  .filters { margin-bottom:2px; }
  .active .go { margin-left:0; }
}
</style>
