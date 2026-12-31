<template>
  <section class="design-guide" aria-label="本条需求的设计进度" aria-live="polite" :aria-busy="loading">
    <div v-if="error" class="line">
      <span>{{ error }}</span>
      <el-button type="primary" link :loading="loading" @click="refresh()">重试</el-button>
      <el-button v-if="canClear" link @click="clearFocus">仅查看当前记录</el-button>
    </div>
    <div v-else-if="progress" :data-step="progress.step">
      <div class="line steps">
        <span>需求 {{ requirementId }} · {{ reviewLabel(progress.review_status) }}</span>
        <span>{{ count("测试点",progress.points) }}</span>
        <span>{{ count("功能用例",progress.cases) }}</span>
      </div>
      <DesignCoverage v-if="progress.source_coverage" :coverage="progress.source_coverage"
        :project-id="projectId" :requirement-id="requirementId" />
      <PointGroupReview v-if="chain && pointId && following && !busy && !loading && !advancing" :key="pointId"
        :progress="progress" :project="projectId" :requirement="requirementId" :point="pointId"
        :destination="otherCases" @reload="refresh(); $emit('reload')" />
      <details v-if="pointRows.length" :key="pointId" class="point-preview">
        <summary>这个测试点覆盖什么 · {{pointRows.length-openRows}} 项明确检查<template v-if="openRows">，{{openRows}} 项待确认探索</template></summary>
        <ol>
          <li v-for="row in pointRows" :key="row.title">
            <b>{{row.title}}</b>
            <div v-if="row.outcome">{{row.outcome}}</div>
            <div v-if="row.question" class="pending">待确认 · {{row.question}}</div>
          </li>
        </ol>
      </details>
      <div class="line">
        <span class="advice"><b>下一步</b>{{ progress.pause || progress.reason }}</span>
        <span v-if="advancing">正在核对并准备下一步…</span>
        <router-link v-else-if="link" :to="link.to" class="jump">{{ link.label }}</router-link>
        <el-button v-else-if="offersLocal" type="primary" size="small" :loading="loading || busy" @click="advance()">
          {{ stage==="requirement" ? "起草并核对测试点" : progress.group_sizes ? "仅起草当前测试点的用例" : "起草并核对用例" }}
        </el-button>
        <el-button v-else-if="progress.step==='make_cases'" type="primary" size="small"
          :loading="busy" @click="$emit('makeCases')">从这条生成用例</el-button>
        <template v-else-if="progress.step==='ready' && project && progress.item">
          <el-button type="primary" size="small" :loading="loading" @click="transfer(!batch)">
            {{ batch ? "仅带本条到人工核验单" : progress.cases.approved>1 ? "汇总已审用例，带入人工核验单" : "带入人工核验单" }}
          </el-button>
          <el-button v-if="batch && progress.cases.approved>1" link type="primary" :disabled="loading"
            @click="transfer(true)">汇总整条需求的已审用例</el-button>
          <el-button v-else-if="!batch && (progress.cases.approved>1 || bundleError)" link type="primary" :disabled="loading"
            @click="transfer(false)">仅带入本条</el-button>
          <router-link v-if="progress.cases.total>1" :to="otherCases" class="others">查看本需求其他用例</router-link>
        </template>
        <template v-else-if="batch && progress.step==='review_case'">
          <span>通过后按当前列表续审，优先同一需求。</span>
          <router-link :to="otherCases" class="others">改看本需求全部用例</router-link>
        </template>
        <el-checkbox v-else-if="progress.step.startsWith('review_')" v-model="following" size="small"
          title="勾选后按这条需求跟进。已有内容不会被覆盖。">{{ followLabel }}</el-checkbox>
      </div>
      <section v-if="collection && progress.step==='ready'" class="collection" aria-label="按批带入人工核验单">
        <div class="line">
          <strong>可引用 {{ collection.total }} 项 · 分 {{ collection.pages }} 单</strong>
          <span v-if="collection.excluded">另有 {{ collection.excluded }} 项待审或来源需核对。</span>
          <span>按用例编号从小到大排列。逐批核对后保存，每单最多 50 项。</span>
        </div>
        <div class="line">
          <label>选择批次
            <select v-model.number="selected" :disabled="loading">
              <option v-for="n in collection.pages" :key="n" :value="n">
                第 {{ n }} 批 · 第 {{ (n-1)*50+1 }}–{{ Math.min(n*50,collection.total) }} 项{{ created[n] ? " · 已建单" : "" }}
              </option>
            </select>
          </label>
          <el-button type="primary" size="small" :loading="loading" :disabled="!!created[selected]"
            @click="transfer(true,selected)">带入第 {{ selected }} 批</el-button>
          <span v-if="created[selected]">本次已建核验单 {{ created[selected] }}，可从核验单清单查看。</span>
        </div>
        <small>已建单提示仅保留在当前详情，离开后请先核对清单，避免重复建单。实测结果需另行记录。</small>
      </section>
      <span v-if="changed" role="alert">来源已更新，请重新核对后再带入。</span>
      <span v-if="bundleError" role="alert">{{ bundleError }}</span>
    </div>
    <span v-else>正在核对来源和设计进度…</span>
  </section>
  <ChangeReview v-if="project && progress?.item" ref="review" embedded :project="project"
    @collected="rememberSheet" @removed="forgetSheet"
    :coverage="progress.source_coverage"
    :requirements="[{id:requirementId,project_id:projectId,title:progress.requirement_title}]" />
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type { Project } from "@/api/projects";
import { designProgress, draftNext, type DesignProgress, type DesignStep, type CollectionRef,
  type CollectionPage } from "@/api/worksheets";
import { validCollection } from "@/utils/worksheet";
import { assetIds } from "@/composables/useReviewDetail";
import { reviewLabel } from "@/utils/labels";
import { sourceNotice } from "@/utils/reviewQuestions";
import { designPath, followScope, isDesignBatch, nextLocalReview, type DesignScope } from "@/utils/designFlow";
import ChangeReview from "./ChangeReview.vue";
import DesignCoverage from "./DesignCoverage.vue";
import PointGroupReview from "./PointGroupReview.vue";

type Stage = "requirement" | "point" | "case";
const props = defineProps<{
  stage: Stage; projectId:number; projects: Project[]; requirementId:number;
  scope:DesignScope; documentId?:number; pointId?:number; pointQuote?:string; caseId?:number; guided?:boolean; busy?:boolean;
}>();
defineEmits<{makeCases:[];reload:[]}>();
const route = useRoute();
const router = useRouter();
const project = computed(() => props.projects.find(p=>p.id===props.projectId && p.status==="active"));
const guided = computed(() => route.query.design_for === String(props.requirementId));
const batch = computed(()=>isDesignBatch(props.scope));
const wantsFollow = ref(!!props.guided || guided.value);
// When a batch is open, a case decision must use the same list, never the whole requirement's next case.
const following = computed({
  get:()=>wantsFollow.value && !(batch.value && props.stage==="case"),
  set:(value:boolean)=>{wantsFollow.value=value;},
});
const progress = ref<DesignProgress>();
const loading = ref(false);
const advancing = ref(false);
const bundleError = ref("");
const collection = ref<Pick<CollectionPage,"total"|"pages"|"snapshot"|"excluded">>();
const selected = ref(1);
const created = ref<Record<number,number>>({});
function resetCollection() {
  collection.value=undefined;
  selected.value=1;
  created.value={};
}
function rememberSheet(ref:CollectionRef,id:number) {
  if (collection.value?.snapshot!==ref.snapshot || ref.requirement_id!==props.requirementId) return;
  created.value[ref.number]=id;
  selected.value=Array.from({length:collection.value.pages},(_,i)=>i+1).find(n=>!created.value[n]) || ref.number;
}
function forgetSheet(id:number) {
  for (const [n,saved] of Object.entries(created.value)) if (saved===id) delete created.value[Number(n)];
}
const error = ref("");
const changed = ref(false);
const canClear = computed(() => (guided.value || (props.stage==="requirement" && props.scope.points?.length)) &&
  (route.query.design_point !== undefined || route.query.design_case !== undefined));
const review = ref<InstanceType<typeof ChangeReview>>();
function count(label:string, counts:DesignProgress["cases"]) {
  return label + (counts.total ? ` ${counts.approved}/${counts.total} 已通过` : " 未生成");
}
const stageFor: Record<DesignStep,Stage> = {
  fix_requirement:"requirement", clarify:"requirement", review_requirement:"requirement", make_points:"requirement",
  fix_point:"point", review_point:"point", make_cases:"point",
  fix_case:"case", review_case:"case", ready:"case",
};
const needsClarification = computed(()=>progress.value?.step==="clarify");
const sourceWarning = computed(()=>sourceNotice(progress.value?.source_coverage));
const offersLocal = computed(()=> !!(following.value && progress.value?.local_drafts && !progress.value.pause &&
  ((props.stage==="point" && progress.value.step==="make_cases") ||
   (props.stage==="requirement" && progress.value.step==="make_points"))));
const pointRows=computed(()=>{
  const state=progress.value;
  if(props.stage!=="point" || !props.pointQuote || !state?.local_drafts || state.target_id!==props.pointId ||
     !["review_point","make_cases"].includes(state.step))return [];
  const quote=props.pointQuote;
  return state.source_coverage?.checks?.rows.filter(row=>!!row.basis && quote.includes(row.basis)) || [];
});
const openRows=computed(()=>pointRows.value.filter(row=>row.exploratory).length);
const chain=computed(()=>guided.value && props.stage==="point" && !testCase.value && !batch.value &&
  route.query.design_point===undefined && route.query.design_case===undefined &&
  props.scope.requirements?.length===1 && props.scope.requirements[0]===props.requirementId);
const followLabel = computed(()=>{
  if(chain.value && progress.value?.local_drafts && progress.value.points.total>1) {
    const pending=progress.value.points.total-progress.value.points.approved;
    return pending>1 ? "通过后起草本点用例，继续核对其余测试点" : "通过后起草本点用例，查看整条需求的用例";
  }
  if (props.stage==="case") return "通过后只跟进这条需求";
  if (!progress.value?.local_drafts || (props.stage==="requirement" && progress.value.points.total) ||
      (props.stage==="point" && progress.value.cases.total && testCase.value))
    return props.stage==="point" ? "通过后跟进这个点的用例" : "通过后查看本需求下一步";
  return props.stage==="requirement" ? "通过后在本机起草测试点" : "通过后在本机补齐用例草稿";
});
const confirmNote = computed(()=> following.value && !error.value && !link.value && progress.value?.step.startsWith("review_")
  ? followLabel.value+"，已有内容会保留。" : "");
function context(stage:"requirements"|"testpoints"|"testcases", whole=false) {
  const target=designPath(stage,followScope(props.scope,props,whole))!;
  return {...target.query,design_for:String(props.requirementId),
    coverage_ref:typeof route.query.coverage_ref==="string" ? route.query.coverage_ref : undefined};
}
const otherCases = computed(()=>({path:"/testcases",query:context("testcases",true)}));
const point = computed(() => props.pointId ?? (canClear.value ? assetIds(route.query.design_point)?.[0] : undefined));
const testCase = computed(() => props.caseId ?? (canClear.value ? assetIds(route.query.design_case)?.[0] : undefined));
function destination(state?: DesignProgress, includeSame=false) {
  if (!state) return;
  const stage = stageFor[state.step];
  if (stage === props.stage && !includeSame) return;
  if (chain.value && state.step==="review_case" && state.local_drafts && state.points.total>1 &&
      state.points.approved===state.points.total && !props.scope.points?.length && state.cases.total>1)
    return {label:"核对本需求的 "+state.cases.total+" 条用例",to:otherCases.value};
  const id = String(state.target_id);
  if (stage!=="requirement" && props.scope.points?.length && !point.value) {
    // Whole-requirement progress can suggest a sibling outside the current batch.
    const cases=stage==="case";
    return {label:cases?"查看本批用例":"查看本批测试点",to:designPath(cases?"testcases":"testpoints",props.scope)!};
  }
  if (stage === "requirement") return {label:"核对需求 "+id,
    to:{path:"/requirements",query:{...context("requirements"),requirement_id:id,design_point:point.value,design_case:testCase.value}}};
  if (stage === "point") return {label:"核对测试点 "+id,
    to:{path:"/testpoints",query:{...context("testpoints"),testpoint_id:id,
      ...(state.target_id === point.value && testCase.value ? {design_case:testCase.value} : {})}}};
  return {label:(state.step==="ready"?"查看已审用例 ":"核对用例 ")+id,
    to:{path:"/testcases",query:{...context("testcases"),case_id:id}}};
}
const link = computed(()=>destination(progress.value));

let request = 0;
onUnmounted(()=>{ ++request; });
async function refresh(collect=false, draft=false, number?:number, snapshot?:string) {
  const seq = ++request;
  error.value = "";
  bundleError.value = "";
  changed.value = false;
  loading.value = true;
  try {
    if (canClear.value && (!assetIds(route.query.design_point) || !assetIds(route.query.design_case) ||
        (point.value && props.scope.points?.length && !props.scope.points.includes(point.value)))) {
      error.value = "来源编号无效，请核对链接。";
      return;
    }
    const data = draft ? await draftNext(props.projectId,props.requirementId,props.pointId)
      : await designProgress(props.projectId,props.requirementId,point.value,testCase.value,collect,number,snapshot);
    if (seq !== request) return;
    if (data?.project_id!==props.projectId || data.requirement_id!==props.requirementId ||
        !Number.isSafeInteger(data.target_id) || data.target_id<=0 || !Object.prototype.hasOwnProperty.call(stageFor,data.step) ||
        !data.points || !data.cases) throw new Error("invalid design progress");
    progress.value = data;
    return data;
  } catch (err) {
    if (seq!==request) return;
    const response=(err as {response?:{status?:number;data?:{detail?:string}}}).response;
    const status=response?.status;
    if (collect && status===409) {
      resetCollection();
      bundleError.value=response?.data?.detail || "请在核验单中逐条挑选。";
      return;
    }
    progress.value = undefined;
    error.value = status===404 ? "找不到这条设计关联，请核对项目和来源编号。" :
      "暂时没读到设计进度，仍可查看当前详情。";
    if (draft) ElMessage.warning("未能确认下一步的起草结果。请核对进度后再继续，已通过的内容会保留。");
  } finally {
    if (seq===request) loading.value=false;
  }
}
function clearFocus() {
  // Keep the open record and filters. The route watcher rechecks the current record once.
  const query={...route.query};
  delete query.design_case;
  delete query.design_point;
  void router.replace({query});
}
watch([() => props.projectId,() => props.requirementId,() => props.pointId,() => props.caseId,() => props.scope.points?.join(","),
    () => route.query.design_for,() => route.query.design_point,() => route.query.design_case], () => {
  resetCollection();
  progress.value=undefined;
  void refresh();
}, {immediate:true});
// Only an explicit action (approval or resume) can write. Merely opening a URL never does.
async function advance() {
  if (advancing.value || !following.value || error.value || loading.value) return false;
  const local=progress.value?.local_drafts && !pointMismatch() && !testCase.value && props.stage!=="case";
  advancing.value=true;
  try {
    let latest=await refresh(false,!!local);
    if (!latest) return false;
    if (latest.pause) {
      ElMessage.warning(latest.pause);
      return false;
    }
    if (local && chain.value) {
      const next=nextLocalReview(props.scope,props,latest);
      if(next?.point){
        const move=destination({...latest,step:"review_point",target_id:next.point},true);
        if(move)return !await router.push(move.to);
      }
      if(next?.cases)return !await router.push(otherCases.value);
    }
    if (props.stage==="case" && latest.step==="ready" && latest.target_id===props.caseId) {
      const seq=request;
      const next=await designProgress(props.projectId,props.requirementId);
      if (seq!==request || next.requirement_id!==props.requirementId || next.project_id!==props.projectId ||
          !["review_point","make_cases","review_case"].includes(next.step)) return false;
      latest=next;
    }
    if (!["review_point","review_case","make_cases","ready"].includes(latest.step)) return false;
    const move=destination(latest,props.stage==="case" && latest.step==="review_case" && latest.target_id!==props.caseId);
    if (!move) return false;
    return !await router.push(move.to);
  } catch {
    ElMessage.warning("暂时不能打开下一步，请从当前详情继续。");
    return false;
  } finally { advancing.value=false; }
}
function pointMismatch() {
  return props.stage==="requirement" && point.value!==undefined;
}
async function transfer(collect:boolean, page?:number) {
  const old = progress.value?.item?.origin;
  if (!old || loading.value) return;
  const snapshot = page ? collection.value?.snapshot : undefined;
  if (page && (!snapshot || created.value[page])) return;
  const latest = await refresh(collect,false,collect ? page || 1 : undefined,snapshot);
  if (!latest) return;
  if (latest.step!=="ready" || !latest.item || latest.target_id!==props.caseId ||
      latest.item.origin.token!==old.token) {
    resetCollection();
    changed.value=true;
    return;
  }
  const group=collect ? latest.bundle : undefined;
  if (collect && !validCollection(group,latest.cases,old,page || 1,snapshot)) {
    resetCollection();
    bundleError.value="未能核对整组来源，请重新打开当前用例。";
    return;
  }
  if (group && group.pages>1 && !page) {
    const {pages,total,snapshot,excluded}=group;
    if (snapshot!==collection.value?.snapshot) resetCollection();
    collection.value={pages,total,snapshot,excluded};
    return;
  }
  if (group?.pages===1) resetCollection();
  if (group?.excluded && !page) ElMessage.info("已带入 "+group.items.length+" 项，其余 "+group.excluded+" 项待审或来源需核对。");
  const suffix=page && group ? ` · 第 ${page}/${group.pages} 批 · ${group.start}–${group.end} 项` : "";
  await nextTick();
  if (progress.value?.target_id!==latest.target_id || progress.value?.item?.origin.token!==old.token) return;
  review.value?.open(undefined,{
    title:latest.requirement_title.slice(0,120)+suffix, owner:"", environment:"", build:"",
    ...(page && snapshot ? {collection:{number:page,snapshot,requirement_id:props.requirementId}} : {}),
    preparation:group?.preparation || "", cleanup:group?.cleanup || "",
    items:(group?.items || [latest.item]).map(item=>({...item,origin:{...item.origin}})),
  });
}
defineExpose({following,refresh,advance,advancing,confirmNote,offersLocal,needsClarification,sourceWarning});
</script>

<style scoped>
.design-guide { margin:0 0 14px; padding:12px 14px; border:1px solid #c9ddf8; background:#f5f9ff;
  border-radius:10px; color:var(--app-text-primary); font-size:13px; line-height:1.65; overflow-wrap:anywhere; }
.line { display:flex; gap:6px 14px; flex-wrap:wrap; align-items:center; min-width:0; }
.point-preview {margin:6px 0}
.point-preview summary {cursor:pointer;color:var(--app-brand);font-weight:550;min-height:32px;line-height:1.6}
.point-preview ol {padding-left:22px;margin:0 0 8px;max-height:38vh;overflow:auto}
.point-preview li {margin:3px 0 8px}
.point-preview .pending {color:var(--app-warning-text)}
.collection { margin-top:10px; border-top:1px solid #c9ddf8; padding-top:8px; }
.collection .line { margin-bottom:6px; }
.collection select { max-width:100%; margin:4px; padding:5px; border:1px solid #99b6da;
  background:white; border-radius:5px; color:inherit; font-size:inherit; }
.collection small { font-size:12px; color:var(--app-text-secondary); }
.steps { color:var(--app-text-secondary); font-size:12px; margin-bottom:5px; font-variant-numeric:tabular-nums; }
.steps span+span::before { content:"›"; margin-right:12px; color:var(--app-text-hint); }
.advice { flex:1 1 330px; }
.advice b { margin-right:9px; color:#164b8f; }
.jump, .others { color:#1655a5; font-weight:600; text-decoration:underline; text-underline-offset:3px; }
.jump { display:inline-flex; align-items:center; padding-block:4px; }
.line :deep(.el-checkbox__label) { color:#1c477d; }
@media (max-width:580px) {
  .design-guide { padding:10px; }
  .steps { gap:2px 10px; }
  .steps span+span::before { display:none; }
  .line :deep(.el-checkbox), .jump, .line :deep(.el-button) { min-height:36px; }
}
</style>
