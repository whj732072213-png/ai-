<template>
  <div v-if="group || resume" class="group-entry">
    <el-button v-if="group" size="small" type="primary" plain :loading="checking" :disabled="writing" @click="open">
      一起核对 {{ group.ids.length }} 个测试点
    </el-button>
    <el-button v-else-if="resume" size="small" type="primary" :loading="writing" @click="continueDraft">
      为 {{ resume.ids.length }} 个已审测试点起草用例
    </el-button>
    <span>{{group?"也可关闭后逐个审核":"本条需求尚未起草用例"}}，用例需另审</span>
    <el-dialog v-if="group" v-model="visible" class="point-review-dialog" title="集中核对测试点" width="min(94vw,760px)" top="5vh"
      append-to-body destroy-on-close :close-on-click-modal="false" :show-close="!writing"
      :close-on-press-escape="!writing" @closed="token=''">
      <div class="group-summary">
        <strong>{{progress.requirement_title}}</strong>
        <div>仅本条需求 · {{group.ids.length}} 个测试点 · {{group.planned}} 项明确检查</div>
        <button v-if="group.attached" type="button" class="find-question" @click="locateQuestion">
          <template v-if="!questionIndex || group.attached===1">查看 {{group.attached}} 条附带追问</template>
          <template v-else-if="questionIndex<group.attached">查看下一条追问（{{questionIndex+1}}/{{group.attached}}）</template>
          <template v-else>回到第 1 条追问（共 {{group.attached}} 条）</template>
        </button>
        <div v-if="group.explore || group.pending" class="open-question">
          <template v-if="group.explore">{{group.explore}} 项探索没有确定预期，需另行确认。</template>
          <template v-if="group.pending">{{group.pending}} 条待确认原文仍保留，不纳入审核。</template>
        </div>
      </div>
      <div ref="list" class="group-body" tabindex="0" aria-label="核对原文和每项检查">
        <section v-for="(item,index) in group.items" :key="item.id">
          <strong v-if="item.title.replace(/^核对规则[：:]\s*/,'')===item.quote">
            测试点 {{index+1}} · {{item.checks.length}} 项检查<template v-if="item.checks[0]?.line"> · 原文第 {{item.checks[0].line}} 行</template>
          </strong>
          <strong v-else>{{index+1}}. {{item.title}}</strong>
          <blockquote>{{item.quote}}</blockquote>
          <div v-if="item.sharedQuestion" class="open-question attached" tabindex="-1">
            这 {{item.checks.length}} 项都需确认 · {{item.sharedQuestion}}
          </div>
          <ol>
            <li v-for="(row,i) in item.checks" :key="i">
              <b>{{row.title}}</b>
              <div v-if="row.exploratory" class="open-question">待确认 · {{row.question}}</div>
              <div v-else>{{row.outcome}}</div>
              <div v-if="!item.sharedQuestion && row.outcome && row.question" class="open-question attached" tabindex="-1">
                另需确认 · {{row.question}}
              </div>
            </li>
          </ol>
        </section>
      </div>
      <template #footer>
        <div class="group-actions">
          <span>通过并锁定测试点。新用例全部待审。</span>
          <div>
            <el-button :disabled="writing" @click="visible=false">取消</el-button>
            <el-button type="primary" :loading="writing" :disabled="!token" @click="approve">
              通过 {{group.ids.length}} 个测试点并起草用例
            </el-button>
          </div>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useRoute, useRouter, type RouteLocationRaw } from "vue-router";
import { bulkReviewTestpoints } from "@/api/testpoints";
import { draftCases, type DesignProgress } from "@/api/worksheets";
import { exactGroup, reviewGroup } from "@/utils/designFlow";

const props=defineProps<{progress:DesignProgress;project:number;requirement:number;point:number;destination:RouteLocationRaw}>();
const emit=defineEmits<{reload:[]}>();
const route=useRoute(),router=useRouter();
const group=computed(()=>reviewGroup(props.progress,props.project,props.requirement,props.point));
const list=ref<HTMLElement>();
const questionIndex=ref(0);
function locateQuestion(){
  const notes=list.value?.querySelectorAll<HTMLElement>(".attached");
  if(!notes?.length)return;
  const index=questionIndex.value%notes.length;
  questionIndex.value=index+1;
  const target=notes[index];
  target.focus({preventScroll:true});
  target.scrollIntoView({block:"center"});
}
const resume=computed(()=>{
  const s=props.progress, sizes=s.group_sizes;
  if(!sizes || !s.local_drafts || s.pause || s.project_id!==props.project || s.requirement_id!==props.requirement ||
     s.target_id!==props.point || s.step!=="make_cases" || s.review_status!=="approved" || s.cases.total ||
     s.points.approved!==s.points.total || !sizes[props.point])return;
  const ids=Object.keys(sizes).map(Number);
  if(ids.length!==s.points.total || ids.length<2 || ids.length>50 || ids.some(id=>!Number.isSafeInteger(id) ||
     id<=0 || !Number.isSafeInteger(sizes[id]) || sizes[id]<=0))return;
  return {ids,total:ids.reduce((sum,id)=>sum+sizes[id],0)};
});
const visible=ref(false), checking=ref(false), writing=ref(false),token=ref("");
let request=0;
function reset(){
  request++;
  visible.value=false;
  token.value="";
  checking.value=writing.value=false;
}
watch([()=>route.fullPath,()=>props.progress,()=>props.project,()=>props.requirement,()=>props.point],reset,{flush:"sync"});
onBeforeUnmount(reset);
function invalid(message:string) {
  reset();
  ElMessage.warning(message);
  emit("reload");
}
function review(ids:number[]){return {ids,action:"approve",reviewer:"ui"};}
async function open(){
  questionIndex.value=0;
  const g=group.value;
  if(!g || visible.value || checking.value || writing.value)return;
  const current=++request;
  checking.value=true;
  try {
    const expected_revisions=Object.fromEntries(g.items.map(item=>[item.id,item.review_revision]));
    const dry=await bulkReviewTestpoints({...review(g.ids),expected_revisions,dry_run:true});
    if(current!==request)return;
    if(!exactGroup(dry,g.ids,true))return invalid("可审范围已变化，请刷新核对。");
    token.value=dry.preview_token!;
    visible.value=true;
  } catch {
    if(current===request)invalid("预览未完成，未提交审核。请刷新核对。");
  } finally {
    if(current===request)checking.value=false;
  }
}
async function approve(){
  const g=group.value;
  if(!g || !visible.value || !token.value || writing.value)return;
  const current=++request;
  writing.value=true;
  try {
    const result=await bulkReviewTestpoints({...review(g.ids),preview_token:token.value});
    if(current!==request)return;
    if(!exactGroup(result,g.ids,false))return invalid("无法核实整组审核结果，未起草用例。请刷新核对。");
  } catch {
    if(current===request)invalid("未确认整组通过，请核对最新状态。不会自动重新提交。");
    return;
  }
  await generate(current,g.ids,g.planned+g.explore);
}
async function continueDraft(){
  const r=resume.value;
  if(!r || writing.value)return;
  writing.value=true;
  await generate(++request,r.ids,r.total);
}
async function generate(current:number,ids:number[],total:number) {
  try {
    const result=await draftCases(props.project,props.requirement,ids);
    if(current!==request)return;
    if(result.project_id!==props.project || result.requirement_id!==props.requirement || result.step!=="review_case" ||
       result.points.total!==ids.length || result.points.approved!==ids.length || result.cases.total!==total ||
       result.cases.approved!==0) return invalid("请核对最新的测试点和用例数量。");
    visible.value=false;
    if(await router.push(props.destination)){
      if(current===request)invalid("已起草用例，请在本条需求下查看。");
    }
  } catch {
    if(current===request)invalid("测试点已通过，尚未确认用例起草结果。请核对最新状态后继续。");
  } finally {
    if(current===request)writing.value=false;
  }
}
</script>

<style scoped>
.group-entry,.group-actions{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;font-size:13px;color:var(--el-text-color-regular)}
.group-actions{justify-content:space-between}
.group-actions>div{display:flex;flex-wrap:wrap;gap:6px}
.group-actions .el-button+.el-button{margin:0}
.group-summary,.group-body{overflow-wrap:anywhere;line-height:1.55}
.group-summary strong{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.find-question{border:0;padding:4px 0;min-height:32px;background:none;color:var(--app-brand);font:inherit;cursor:pointer}
.attached{margin-top:3px;scroll-margin:8px}
.attached:focus{outline:2px solid var(--app-brand);outline-offset:2px}
:global(.el-dialog.point-review-dialog){max-height:90vh;max-height:90dvh;display:flex;flex-direction:column}
:global(.point-review-dialog .el-dialog__body){min-height:0;display:flex;flex-direction:column;overflow:auto}
.group-body{max-height:min(49vh,520px);overflow:auto;overscroll-behavior:contain;margin-top:10px;border-block:1px solid var(--el-border-color)}
section{padding:12px 4px}
section+section{border-top:1px solid var(--el-border-color)}
blockquote{background:var(--el-fill-color-light);border-left:3px solid var(--el-color-primary-light-5);white-space:pre-wrap;margin:6px 0;padding:6px 10px}
ol{margin:0;padding-left:24px}
li+li{margin-top:6px}
.open-question{color:var(--app-warning-text,#91520a)}
@media(max-height:650px){.group-body{max-height:35vh}}
</style>
