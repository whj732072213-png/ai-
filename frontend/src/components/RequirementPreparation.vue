<template>
  <div class="prep-entry">
    <div class="prep-description"><strong>需求评审</strong><span>粘贴需求，自动拆规则、写测试步骤和预期。</span></div>
    <div class="line">
      <el-button type="primary" plain @click="open()">粘贴需求，生成准备单</el-button>
      <el-button link type="primary" @click="open(true)">已存准备单</el-button>
      <FixturePanel ref="fixtures" :scope="projectId||0" :projects="projects" :draft="visible?draft:undefined"/>
    </div>
  </div>
  <el-drawer v-model="visible" :title="drawerTitle" append-to-body destroy-on-close
    size="min(800px,100vw)" class="review-drawer prep-drawer" :before-close="beforeClose" :close-on-click-modal="false"
    @opened="sourceInput?.focus()">
    <template #header="{titleId,titleClass}">
      <div class="drawer-title">
        <span :id="titleId" :class="titleClass" role="heading" aria-level="2">{{drawerTitle}}</span>
        <span class="copy-status" role="status">{{copyNotice}}</span>
      </div>
    </template>
    <PreparationImpact v-if="draft?.id && focus!==null" ref="impact" :draft="draft" :focus="focus"
      @back="returnToDraft" @saved="adopt"/>
    <div v-show="focus===null" class="prep" ref="top">
      <div v-if="file && !draft?.id" class="file-source">
        <strong>{{ projectName }} · {{ file.document_name }} · 第 {{ file.document_origin?.version }} 版</strong>
        <p v-if="file.word_tables">已按原顺序读入正文和 {{file.word_tables}} 张权限表。行号按下方提取的正文计算，核对表格时请对照角色和操作。</p>
        <p v-else>按文档正文在本机起草。保存后仍需复核，请对照原件检查图表和例外。</p>
        <details v-if="file.permission_changes?.length && file.document_origin && !newerVersion" class="permission-edits"
          :open="file.permission_changes.length<=4">
          <summary>比第 {{file.document_origin.version-1}} 版变更了 {{file.permission_changes.length}} 项权限</summary>
          <div v-for="row in file.permission_changes" :key="row.role+'/'+row.operation">
            {{row.role}} · {{row.operation}}　{{row.before}} → <b>{{row.after}}</b>
          </div>
        </details>
        <details><summary>查看文档正文</summary><p>{{ file.text }}</p></details>
      </div>
      <div v-else-if="draft && (draft.id || draft.source)" class="line">
        <strong>{{projectName}}</strong> · {{modes[draft.mode]}}
        <span v-if="draft.id">{{reviewLabel(draft.review_status)}} · 需求编号 {{draft.id}} · 准备单第 {{draft.revision}} 版</span>
      </div>
      <div v-else class="line">
        <strong>项目</strong>
        <el-select ref="projectInput" v-model="project" :disabled="busy" aria-label="准备单项目" filterable style="width:min(100%,310px)" @change="changeProject">
          <el-option :label="!history && mode==='new'?'暂不选项目，先起草':'请选择项目'" :value="0" />
          <el-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" />
        </el-select>
        <el-button v-if="mode==='new' && !history && !addingProject" type="primary" link :disabled="busy"
          @click="showProjectForm">新建项目</el-button>
      </div>
      <div v-if="addingProject && mode==='new' && !history && !draft?.id" class="line new-project">
        <el-input ref="projectNameInput" v-model="newProjectName" aria-label="新项目名称" placeholder="新项目名称"
          :disabled="busy" maxlength="120" style="max-width:310px" @keydown.enter.prevent="createHere" @keydown.esc.stop="cancelProject" />
        <el-button type="primary" :loading="busy" :disabled="!newProjectName.trim()" @click="createHere()">创建并选用</el-button>
        <el-button :disabled="busy" @click="cancelProject">取消新建</el-button>
      </div>
      <div v-if="newerVersion" class="problem" role="alert">
        文档版本或正文已变化，当前草稿不能保存。可先复制旧稿，读取新版后再核对。
      </div>
      <div v-if="error" class="problem" role="alert">{{error}}
        <el-button v-if="draft?.id" link type="primary" @click="load(draft.id)">重新打开</el-button>
      </div>
      <PreparationPicker v-if="history" :project="project" saved :busy="busy" @select="entry=>load(entry.id)" />
      <template v-else-if="!draft">
        <template v-if="!file">
        <div class="modes">
          <button v-for="(label,key) in modes" :key="key" :aria-pressed="mode===key" type="button" :disabled="busy" @click="changeMode(key)">{{label}}</button>
        </div>
        <template v-if="mode!=='new'">
          <p>{{mode==='supplement'?'只粘贴新增内容，不会删除未提到的旧规则。':'粘贴新全文，只和所选需求正文比较。旧版与审核记录会保留。'}}</p>
          <strong>关联原需求</strong>
          <div class="selection" v-if="selected">
            <strong>{{selected.title}}</strong><div>编号 {{selected.id}} · {{selected.document_name}}</div>
            <el-button link type="primary" :disabled="busy" @click="selected=undefined">重新选择</el-button>
          </div>
          <PreparationPicker v-else :project="project" :busy="busy" :saved="false" @select="select" />
        </template>
        <p>粘贴前请移除凭据和个人信息，保留角色、条件和例外。</p>
        <el-input ref="sourceInput" v-model="text" aria-label="需求原文" type="textarea" :disabled="busy" :autosize="{minRows:4,maxRows:5}"
          :placeholder="mode==='new'?'例如，库存预留失败时不得扣款，必须提示库存不足，订单超时后不得自动关闭，必须由客服手动确认。':mode==='supplement'?'粘贴本次补充的文字':'粘贴改版后的完整内容'" />
        <div class="line input-tools">
          <span :class="{problem:charCount>6000}">{{charCount}} / 6000 字</span>
          <el-button v-if="mode==='new' && !text" type="primary" link :disabled="busy" @click="fillSample">填入示例</el-button>
          <el-button v-else-if="mode==='new' && sampleInserted && text===sample" type="primary" link :disabled="busy" @click="clearSample">清空示例</el-button>
        </div>
        <el-checkbox v-model="assist" :disabled="busy">让已配置的模型补充追问</el-checkbox>
        <p v-if="assist">点击生成后，原文会发给已配置的模型，失败时保留规则初稿。</p>
        <p v-else-if="!canAuto">点击生成后才会将原文发送到平台服务，预览不保存。</p>
        <p v-else-if="mode==='new'">停下输入后自动在本机预览，不保存。可继续修改原文。</p>
        <p v-else>默认仅在本机生成。预览不保存，不会发送到飞书。</p>
        </template>
        <section v-if="automatic?.modules?.length" class="module-plan" aria-label="按模块拆分">
          <el-checkbox v-model="split" :disabled="busy">按模块分开保存为 {{automatic.modules.length}} 条待复核需求</el-checkbox>
          <div v-for="unit in automatic.modules" :key="unit.line">
            <b>{{unit.title}}</b> · {{unit.rules}} 条规则 · {{unit.planned}} 项明确检查
          </div>
        </section>
        <div class="line preview-controls" :class="{ready:quickGroups}">
          <el-button :type="automatic && project && quickGroups ? 'default':'primary'" :loading="busy"
            :disabled="!text.trim() || charCount>6000 || (mode!=='new' && !selected)" @click="generate">{{quickGroups?"编辑准备单":"生成测试准备单"}}</el-button>
          <el-button v-if="quickGroups" :disabled="busy" @click="copyCases()">复制用例草稿</el-button>
          <el-button v-if="quickGroups && !project" :disabled="busy" @click="pickProject">先选项目再保存</el-button>
          <el-button v-if="newerVersion" type="primary" :loading="busy" @click="readNewer">读取第 {{newerVersion}} 版</el-button>
          <el-button v-else-if="quickGroups && project" type="primary" :disabled="busy" @click="startNow">保存并开始设计</el-button>
        </div>
        <div class="automatic" aria-live="polite">
          <p v-if="quick.status==='loading'">正在拆分需求，准备测试步骤…</p>
          <p v-else-if="quick.status==='error'">暂时没能自动拆分。原文已保留，可点「生成测试准备单」重试。</p>
          <template v-else-if="automatic">
            <details v-if="quickQuestions.length" class="questions" aria-label="待确认问题"
              :open="!quickGroups && (quickQuestions.length<=3 || trialCount>0)">
              <summary>
                <b>待确认问题 · {{quickQuestions.length}} 项</b>
                <span v-if="trialCount">含 {{trialCount}} 处核对步骤</span>
                <span v-else-if="quickQuestions.length">{{quickQuestions[0].text}}</span>
              </summary>
              <div class="question-tools">
                <el-button v-if="trialCount" type="primary" :disabled="busy" @click="copySteps">复制核对步骤</el-button>
                <span v-else>单独发给需求方核对，答复前保留为问题。</span>
                <el-button type="primary" plain :disabled="busy" @click="copyPending">复制待确认问题</el-button>
              </div>
              <ol>
                <li v-for="(item,i) in quickQuestions" :key="i">
                  <small><template v-if="item.line">第 {{item.lines?.join("、") || item.line}} 行 · </template>{{item.title}}</small>
                  <div>{{item.text}}</div>
                  <details v-if="item.steps.length" :open="item.trial && !quickGroups && i===0">
                    <summary>{{item.trial?"核对步骤 · 不作为通过依据":"查看核对步骤"}}</summary>
                    <div v-for="(step,index) in item.steps" :key="index" class="observe-step">
                      <b>{{item.trial && !index?"准备":(item.trial?index:index+1)+"."}}</b> {{step}}
                    </div>
                  </details>
                </li>
              </ol>
            </details>
            <CaseDraftSummary v-if="quickGroups" from-input :draft="automatic" @locate="inspectNow" @copy-scope="copyCases" />
            <p v-else class="clarify"><b>请先核对</b>　{{quickQuestions.length?"补齐原文后会自动重新拆分。当前内容暂不能作为通过依据。":quickQuestion}}</p>
          </template>
        </div>
      </template>
      <template v-else>
        <p v-if="draft.modules && !draft.id" class="module-plan">正在整份编辑，保存为一条需求。要按模块分开保存，请返回预览。</p>
        <p role="status">{{draft.id ? (dirty?"有修改未保存":draft.duplicate?"已打开已有版本，未重复保存":"已保存") : "未保存"}} · 评审草稿 · 尚未执行</p>
        <div class="line reuse" v-if="draft.id">
          <el-button v-if="draft.can_reuse && !draft.tracked_questions" type="primary" :disabled="busy || dirty" @click="openReview">
            {{draft.review_status==="approved"?"查看原文与测试点":"核对原文与规则"}}
          </el-button>
          <el-button v-else-if="draft.can_reuse && unanswered && !draft.read_only" type="primary" :disabled="busy"
            @click="locateAnswer(unanswered, true)">继续答复 · 第 {{unanswered}} 题</el-button>
          <el-button v-if="draft.can_reuse && draft.case_count" type="primary" :disabled="busy" :plain="!!unanswered || !draft.tracked_questions"
            @click="router.push({path:'/testcases',query:{project_id:draft.project_id,requirement_id:draft.id}})">
            查看用例（{{draft.case_count}}）
          </el-button>
          <el-button v-if="!draft.stale" link type="primary" @click="startChange">补充或改版</el-button>
        </div>
        <div v-if="draft.user_story" class="story-intent"><strong>用户故事 · 助手整理</strong>{{draft.user_story}}</div>
        <p v-if="draft.notice">{{draft.notice}}</p>
        <RelatedRequirementChecks v-if="project===draft.project_id" :project="project" :items="draft.related_checks"/>
        <div v-if="draft.read_only" :class="draft.can_reuse?'readonly':'problem'">{{draft.read_only}}</div>
        <div v-if="duplicate" class="problem">同一份材料已有准备单，未覆盖原稿。请先复制当前改写再打开已有版本。
          <el-button link type="primary" @click="load(duplicate)">打开已有版本</el-button>
        </div>
        <div v-if="draft.source" class="diff">
          <strong>本版 · {{draft.title || "标题待补充"}}</strong>
          <div>原需求 · {{draft.source.title}}</div>
          <div>编号 {{draft.source.id}} · {{draft.source.document_name}}</div>
          <details><summary>查看所选需求正文</summary>{{draft.source.text}}</details>
          <p>{{draft.changes.impact}}</p>
          <el-button v-if="!draft.id || draft.can_reuse" type="primary" plain
            :disabled="busy || !!duplicate" @click="assess(0)">{{dirty?'保存并核对用例':'查看版本影响'}}</el-button>
          <VersionExamples v-if="draft.changes.comparisons?.length"
            :pairs="draft.changes.comparisons" :supplement="draft.mode==='supplement'"/>
          <template v-for="(label,key) in changeLabels" :key="key">
            <div v-if="draft.changes[key].length" :class="key"><b>{{label}}</b>
              <div v-for="(s,i) in draft.changes[key]" :key="i"><template v-if="marks[key][i]?.change">{{marks[key][i].before}}<mark>{{marks[key][i].change}}</mark>{{marks[key][i].after}}</template><template v-else>{{s}}</template></div>
            </div>
          </template>
        </div>
        <div class="line" v-if="draft.id && (draft.source?.mode || draft.related?.length)">
          <el-button v-if="draft.source?.mode" type="primary" link @click="load(draft.source.id)">回看原准备单</el-button>
          <el-button v-for="child in draft.related" :key="child.id" class="child" type="primary" link @click="load(child.id)">{{child.title}} · 编号 {{child.id}}</el-button>
        </div>
        <div class="line" v-if="draft.read_only">
          <el-button type="primary" link @click="copy('问题')">复制问题</el-button>
          <el-button type="primary" link @click="copy('自测')">复制自测</el-button>
        </div>
        <div v-if="draft.tracked_questions" class="question-note">
          <span>已填 {{answeredCount}} / {{answers.length}}。记录答复不会自动关闭待办。仅原问题文字一致且唯一时，答复才会显示在需求详情中。</span>
          <el-button v-if="!projectId || projectId===draft.project_id" link type="primary"
            :disabled="busy || dirty" @click="goQuestions">核对答复与待办</el-button>
        </div>
        <section v-if="savedGroups" :key="draft.id" class="original-cases" aria-label="按原文重新生成的用例">
          <div class="line">
            <el-button type="primary" link :disabled="busy" @click="copyOriginal()">
              复制原文用例（{{savedGroups.sampled?"摘选 ":""}}{{savedGroups.count}} 项）
            </el-button>
            <span>按原文重新生成，不含手动改写或答复</span>
          </div>
          <details>
            <summary>查看原文用例与步骤</summary>
            <CaseDraftSummary from-input :draft="draft" @copy-scope="copyOriginal"/>
          </details>
        </section>
        <nav class="contents" aria-label="准备单快速定位">
          <button v-if="!draft.id && hasActions" type="button" @click="jump('actions')">建议</button>
          <button type="button" @click="jump('rules')">规则</button>
          <button type="button" @click="jump('questions')">问题 {{draft.sheet.questions.length}}</button>
          <button type="button" @click="jump('scenarios')">场景 {{draft.sheet.scenarios.length}}</button>
          <button type="button" @click="jump('data')">数据</button>
          <button type="button" @click="jump('checks')">自测</button>
          <button v-if="draft.id && draft.can_reuse" type="button" @click="jump('tools')" title="准备隔离数据、复用核验单、分析回归范围">工具</button>
        </nav>
        <fieldset :disabled="busy || !!draft.read_only">
          <PreparationEditor ref="editor" :can-revise="!file" :draft="draft" :dirty="dirty" :missing="missing" :can-assess="!!project && !draft.read_only && !duplicate"
            @copy="copy" :copy-item="copyText" @impact="assess" @revise="back" @plan="fixtures?.begin(draft,true)" />
        </fieldset>
        <section class="tools" v-if="draft.id && draft.can_reuse" data-section="tools" tabindex="-1">
          <h3>测试工具</h3>
          <p>按需准备数据、复用核验单或检查回归范围。</p>
          <div class="line">
            <el-button type="primary" plain :disabled="busy || dirty" @click="fixtures?.begin(draft)">{{fixtures?.label}}</el-button>
            <el-button type="primary" plain :disabled="busy" @click="transfer(false)">复用到人工核验单</el-button>
            <el-button :disabled="busy" @click="transfer(true)">{{draft.source?"查原需求关联用例":draft.case_count?"分析回归范围":"查关联用例"}}</el-button>
          </div>
        </section>
      </template>
    </div>
    <template #footer v-if="draft && focus===null">
      <div v-if="missing.length" class="missing" role="alert">
        待补 {{missing.length}} 处
        <button type="button" @click="locateMissing">定位到{{missing[0]}}</button>
      </div>
      <div class="line foot" :class="{saved:draft.id && !draft.read_only}">
        <el-button v-if="!draft.id && !newerVersion" :disabled="busy" @click="back()">{{file || draft.modules?"返回预览":"修改原文"}}</el-button>
        <el-button @click="download('全文')">下载文本</el-button>
        <el-button @click="copy('全文')">复制全文</el-button>
        <el-button v-if="newerVersion" type="primary" :loading="busy" @click="readNewer">读取第 {{newerVersion}} 版</el-button>
        <el-button v-else-if="!project" type="primary" @click="pickProject">先选项目再保存</el-button>
        <template v-else-if="!draft.read_only">
          <el-button :type="draft.id || draft.source ? 'primary':'default'" :loading="busy" :disabled="!dirty || !!duplicate"
            @click="persist">{{draft.id?'保存修改':'保存准备单'}}</el-button>
          <el-button v-if="!draft.id && !draft.source" type="primary" :loading="busy" :disabled="!!duplicate"
            title="保存后先核对需求。每次通过，只起草缺少的下一步。" @click="saveAndStart">保存并开始设计</el-button>
        </template>
      </div>
    </template>
    <el-dialog v-model="manual" append-to-body width="min(580px,96vw)" title="请手动复制" @opened="fallback?.select()">
      <p>浏览器限制了剪贴板。可复制下方选中文字或下载文本。</p>
      <textarea ref="fallback" readonly :value="fallbackText" aria-label="手动复制内容" rows="10" style="box-sizing:border-box;width:100%"></textarea>
      <el-button @click="saveText(fallbackText,'测试准备单.txt')">下载所选内容</el-button>
    </el-dialog>
  </el-drawer>
  <ChangeReview v-if="draft?.id && visible" embedded :project="activeProject" :requirements="links" ref="review" />
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import { exampleRequirement as sample } from "@/utils/dashboardStart";
import { useRouter, onBeforeRouteLeave } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { createProject, type Project } from "@/api/projects";
import type { Requirement } from "@/api/requirements";
import { documentDraft, preview, saveModules, type SavedModules, type Material, modes, read, save, type Entry, type Mode, type Draft } from "@/api/preparation";
import http from "@/api/http";
import { localPreview, previewQueue, type DraftState } from "@/utils/instantDraft";
import { gapQuestion } from "@/utils/preparationActions";
import CaseDraftSummary from "./CaseDraftSummary.vue";
import { reviewNote, caseDraftGroups, copyableCases, draftQuestions, copyQuestions, copyTrials, missingDraftFields, materialLength, matchesSavedDraft, handoff, highlight, changeLabels, type Part } from "@/utils/reviewNote";
import { reviewLabel } from "@/utils/labels";
import { ensureSafeText, saveText } from "@/utils/worksheet";
import { uniqueOffset, validPreview } from "@/utils/preparationActions";
import FixturePanel from "./FixturePanel.vue";
import RelatedRequirementChecks from "./RelatedRequirementChecks.vue";
import VersionExamples from "./VersionExamples.vue";
import PreparationImpact from "./PreparationImpact.vue";
import PreparationEditor from "./PreparationEditor.vue";
import ChangeReview from "./ChangeReview.vue";
import PreparationPicker from "./PreparationPicker.vue";
const router=useRouter();
const fixtures=ref<InstanceType<typeof FixturePanel>>();
const focus=ref<number|null>(null);
const impact=ref<InstanceType<typeof PreparationImpact>>();
const props=defineProps<{projectId:number|null;projects:Project[]}>();
const emit=defineEmits<{created:[project:Project];modules:[batch:SavedModules];saved:[];questions:[id:number];review:[id:number]}>();
const visible=ref(false), busy=ref(false), assist=ref(false), manual=ref(false), history=ref(false);
const project=ref(0), text=ref(""), error=ref(""), fallbackText=ref("");
const sourceInput=ref<{focus:()=>void;textarea?:HTMLTextAreaElement}>();
const sampleInserted=ref(false);
watch(text,value=>{if(value!==sample)sampleInserted.value=false;});
async function fillSample(){
  if(text.value || busy.value || mode.value!=="new")return;
  text.value=sample;
  sampleInserted.value=true;
  await nextTick();
  sourceInput.value?.focus();
}
async function clearSample(){
  if(!sampleInserted.value || text.value!==sample || busy.value)return;
  text.value="";
  await nextTick();
  sourceInput.value?.focus();
}
const charCount=computed(()=>materialLength(text.value));
const mode=ref<Mode>("new"), selected=ref<Entry>(), draft=ref<Draft>();
const editor=ref<InstanceType<typeof PreparationEditor>>();
const quick=shallowRef<DraftState>({status:"idle"});
const file=shallowRef<Draft>();
const drawerTitle=computed(()=>focus.value!==null
  ? (focus.value?"答复影响":draft.value?.mode==="supplement"?"补充影响":"改版影响")
  : history.value?"已存准备单":"需求测试准备单");
const newerVersion=ref(0);
const split=ref(true);
const automatic=computed(()=>file.value || quick.value.draft);
const quickGroups=computed(()=>automatic.value && caseDraftGroups(automatic.value,true));
const savedGroups=computed(()=>draft.value?.id && draft.value.project_id===project.value &&
  !duplicate.value && caseDraftGroups(draft.value,true));
function copyOriginal(scope?:{line:number|null;query:string}){
  if(!savedGroups.value || !draft.value || busy.value)return;
  const value=copyableCases(draft.value,true,scope);
  if(value)void copySection(value,"原文用例");
}
const quickQuestions=computed(()=>automatic.value?draftQuestions(automatic.value):[]);
const trialCount=computed(()=>quickQuestions.value.filter(q=>q.trial).length);
const quickQuestion=computed(()=>{
  const d=automatic.value;
  if(!d)return "";
  const gap=d.action_preview?.gaps[0];
  if(gap){
    const q=gapQuestion(d,gap.quote,gap.line);
    if(q)return q.text.slice(("原文第 "+gap.line+" 行「"+gap.quote+"」。").length);
  }
  return d.sheet.questions[0]?.question || "尚无可直接判定的规则，请核对原文条件。";
});
function material():Material {
  return {text:text.value.trim(),mode:mode.value,project_id:project.value||null,source_id:selected.value?.id||null};
}
async function loadDraft(payload:Material,useModel:boolean,signal?:AbortSignal){
  const result=await preview(payload,useModel,signal);
  if(result.text!==payload.text || result.project_id!==payload.project_id || result.mode!==payload.mode ||
     (result.source?.id||null)!==payload.source_id || !result.sheet?.scenarios?.length || result.id)throw Error();
  return result;
}
const queue=previewQueue((input,signal)=>loadDraft(input,false,signal),state=>quick.value=state);
const canAuto=localPreview(window.location.href,http.defaults.baseURL || "/api",document.baseURI);
watch([visible,history,project,mode,assist,draft,text],()=>{
  queue.clear();
  if(canAuto && !file.value)queueInput(text.value);
},{flush:"sync"});
onUnmounted(queue.clear);
function queueInput(value:string){
  if(!visible.value || history.value || busy.value || draft.value || assist.value || mode.value!=="new")return;
  const length=materialLength(value);
  if(length<6 || length>6000)return;
  try{ensureSafeText(value);}catch{return;}
  queue.schedule({...material(),text:value.trim()});
}
function copySteps(){
  const d=automatic.value;
  if(!d || d.text!==(file.value ? text.value : text.value.trim()) || busy.value)return;
  const note=copyTrials(d);
  if(note)void copySection(note,"核对步骤");
}
function copyPending(){
  const d=automatic.value;
  if(!d || d.text!==(file.value ? text.value : text.value.trim()) || busy.value)return;
  const note=copyQuestions(d);
  if(note)void copySection(note,"待确认问题");
}
function copyCases(scope?:{line:number|null;query:string}){
  const d=automatic.value;
  if(!d || d.text!==(file.value ? text.value : text.value.trim()) || busy.value)return;
  const value=copyableCases(d,true,scope);
  if(!value)return;
  void copySection(value,"用例草稿");
}
async function inspectNow(number:number){
  const d=automatic.value;
  if(!d || d.text!==(file.value ? text.value : text.value.trim()) || busy.value)return;
  accept(file.value ? structuredClone(d) : d);
  await nextTick();
  if(visible.value)editor.value?.locateScenario(number,true);
}
async function startNow(){
  if(newerVersion.value)return;
  const d=automatic.value;
  if(!d || !project.value || d.project_id!==project.value || d.text!==(file.value ? text.value : text.value.trim()) || busy.value)return;
  if(split.value && d.modules?.length){
    await run(async()=>{
      const batch=await saveModules(d);
      if(!visible.value || project.value!==batch.project_id)return;
      visible.value=false;
      emit("modules",batch);
    },"未能确认分开保存的结果。原文仍在，可重新提交同一份原文或从已存准备单核对。");
    return;
  }
  accept(file.value ? structuredClone(d) : d);
  await saveAndStart();
}
const answers=computed(()=>draft.value?.sheet.questions || []);
const answeredCount=computed(()=>answers.value.filter(q=>q.answer.trim()).length);
const unanswered=computed(()=>answers.value.findIndex(q=>!q.answer.trim())+1);
const original=ref(""), duplicate=ref(0);
const top=ref<HTMLElement>(), fallback=ref<HTMLTextAreaElement>();
const marks=computed(()=>{
  const d=draft.value?.changes;
  return d?{kept:[],added:d.added.map(s=>highlight(s,d.removed)),removed:d.removed.map(s=>highlight(s,d.added))}:null;
});
const activeProject=computed(()=>props.projects.find(p=>p.id===project.value));
const projectName=computed(()=>activeProject.value?.name || "未选项目");
const review=ref<InstanceType<typeof ChangeReview>>();
const links=computed(()=>{
  const d=draft.value;
  if(!d?.id)return [];
  const current={id:d.id,title:d.title,project_id:d.project_id};
  return d.source?[d.source,current]:[current];
});
async function transfer(impact:boolean){
  const d=draft.value;
  if(!d?.id || !d.can_reuse || !activeProject.value)return;
  await run(async()=>{
    const latest=await read(project.value,d.id);
    if(latest.id!==d.id || latest.project_id!==project.value || latest.edit_token!==d.edit_token || !latest.can_reuse){
      error.value="准备单或关联来源已变化，请复制改写后重新打开核对。";
      return;
    }
    if(impact)review.value?.open(links.value[0],undefined,{preparation_id:d.id,edit_token:d.edit_token!,target:links.value[0].id,auto:!!d.case_count && !d.source});
    else review.value?.open(undefined,handoff(d,latest));
  },"未能确认准备单版本，请稍后重试。");
}
const scroll=()=>nextTick(()=>top.value?.closest(".el-drawer__body")?.scrollTo(0,0));
const projectInput=ref<{focus:()=>void}>();
const projectNameInput=ref<{focus:()=>void}>();
const addingProject=ref(false), newProjectName=ref("");
function cancelProject(){
  if(busy.value)return;
  addingProject.value=false;
  newProjectName.value="";
}
async function showProjectForm(){
  addingProject.value=true;
  await nextTick();
  projectNameInput.value?.focus();
}
async function createHere(event?:KeyboardEvent){
  const name=newProjectName.value.trim();
  if(event?.isComposing || busy.value || !name || !addingProject.value || !visible.value ||
     history.value || draft.value?.id || mode.value!=="new")return;
  let created:Project|undefined;
  await run(async()=>{
    const result=await createProject({name});
    if(!Number.isSafeInteger(result.id) || result.id<=0 || result.status!=="active" || result.name!==name)throw Error();
    created=result;
  },"没能核实新项目，请先在列表里查找。原文和改动都已保留。");
  if(!created || !visible.value)return;
  emit("created",created);
  project.value=created.id;
  changeProject();
}
async function pickProject(){
  await scroll();
  if(addingProject.value)projectNameInput.value?.focus();
  else projectInput.value?.focus();
}
const attempted=ref(false);
const missing=computed(()=>attempted.value && draft.value ? missingDraftFields(draft.value) : []);
watch(draft,()=>{attempted.value=false;});
async function locateMissing(){
  await nextTick();
  const field=top.value?.querySelector<HTMLTextAreaElement>('textarea[aria-invalid="true"]');
  if(!field)return;
  field.scrollIntoView({block:"center"});
  field.focus({preventScroll:true});
}
const hasActions=computed(()=>{
  const view=draft.value?.action_preview;
  return validPreview(view) && (view.rows.length || view.gaps.length);
});
function jump(section:string){
  const node=top.value?.querySelector<HTMLElement>('[data-section="'+section+'"]');
  if(!node)return;
  if (node instanceof HTMLDetailsElement) node.open=true;
  (node.querySelector<HTMLElement>(":scope > summary") ?? node).focus({preventScroll:true});
  node.scrollIntoView({block:"start"});
}
function locateAnswer(number:number, edit=false){
  const pair=top.value?.querySelector<HTMLElement>(`[data-question="${number}"]`);
  if(!pair)return jump("questions");
  pair.scrollIntoView({block:"center"});
  const target=edit ? pair.querySelector<HTMLTextAreaElement>(".answer-input textarea") : pair;
  target?.focus({preventScroll:true});
}
const signature=(d:Draft)=>JSON.stringify([d.title,d.sheet]);
const dirty=computed(()=>draft.value ? !draft.value.id || original.value!==signature(draft.value) : !file.value && !!text.value.trim());
function openReview(){
  const d=draft.value;
  if(!d?.id || busy.value || dirty.value || !d.can_reuse)return;
  visible.value=false;
  if(props.projectId && props.projectId!==d.project_id){
    router.push({path:"/requirements",query:{project_id:String(d.project_id),requirement_id:d.id,design_for:d.id}});
  }else emit("review",d.id);
}
async function saveAndStart(){
  if(busy.value || !project.value || !visible.value)return;
  await persist();
  const d=draft.value;
  if(!visible.value || !d?.id || dirty.value || duplicate.value || error.value || !d.can_reuse)return;
  visible.value=false;
  await router.push({path:"/requirements",query:{project_id:d.project_id,document_id:d.document_origin?.document_id,requirement_id:d.id,design_for:d.id,review_status:"all"}});
}
function goQuestions(){
  if(!draft.value?.id || busy.value || dirty.value)return;
  visible.value=false;
  emit("questions",draft.value.id);
}
function open(saved=false){
  newerVersion.value=0;
  file.value=undefined;
  split.value=true;
  cancelProject();
  focus.value=null;
  project.value=props.projectId || 0;
  text.value=error.value="";
  assist.value=false;
  history.value=saved;
  mode.value="new";
  selected.value=undefined;
  draft.value=undefined;
  duplicate.value=0;
  visible.value=true;
}
function changeProject(){
  cancelProject();
  selected.value=undefined;
  duplicate.value=0;
  error.value="";
}
function changeMode(key:Mode){
  cancelProject();
  if(key==="new")selected.value=undefined;
  error.value="";
  mode.value=key;
}
function select(row:Entry){
  if(row.project_id===project.value){selected.value=row;error.value="";}
}
function extend(row:Pick<Requirement,"project_id"|"id"|"title"|"document_name">){
  open();
  project.value=row.project_id;
  mode.value="supplement";
  select({id:row.id,project_id:row.project_id,title:row.title,document_name:row.document_name||"原需求"});
}
async function startChange(){
  if(!await discard())return;
  const d=draft.value;
  extend({id:d.id,project_id:d.project_id,title:d.title,document_name:d.document_name});
  scroll();
}
async function reopen(row:Requirement|Entry, showQuestions=false){
  open(true);
  project.value=row.project_id;
  await load(row.id);
  await nextTick();
  if (showQuestions && visible.value && draft.value?.id === row.id) jump("questions");
}
function startDraft(withSample=false){
  if (visible.value || busy.value) return;
  open();
  if(withSample) void fillSample();
}
function showDocument(result:Draft){
  if(visible.value || busy.value || !result.document_origin || result.id || !result.text ||
    !result.project_id || props.projectId!==result.project_id || result.mode!=="new" || result.source_id)return false;
  open();
  file.value=result;
  text.value=result.text;
  return true;
}
defineExpose({reopen,extend,startDraft,showDocument});
function accept(result:Draft){
  draft.value=result;
  original.value=signature(result);
  text.value=result.text;
  error.value="";
  mode.value=result.mode;
  history.value=false;
  duplicate.value=0;
}
async function readNewer(){
  const prior=file.value, doc=prior?.document_origin, projectId=project.value, version=newerVersion.value;
  if(busy.value || !prior || !doc || !projectId || !version || draft.value?.id)return;
  const current=()=>visible.value && file.value===prior && projectId===project.value && projectId===props.projectId;
  await run(async()=>{
    if(draft.value && original.value!==signature(draft.value)){
      const proceed=await ElMessageBox.confirm(
        "旧稿的修改和答复不会带到新版。可以保留旧稿，先复制或下载。","切换到第 "+version+" 版？",
        {confirmButtonText:"按新版重新起草",cancelButtonText:"保留旧稿"}
      ).then(()=>true,()=>false);
      if(!proceed)return;
    }
    if(!current())return;
    const fresh=await documentDraft(projectId,{document_id:doc.document_id,version});
    if(!current())return;
    if(fresh.id || fresh.project_id!==projectId || fresh.document_origin?.document_id!==doc.document_id ||
       fresh.document_origin.version!==version || fresh.mode!=="new" || fresh.source_id || !fresh.text ||
       !fresh.sheet?.scenarios?.length)throw Error();
    // 校验全部通过后才替换。保留用户显式确认的保存步骤，不自动批准或续写上一版。
    file.value=fresh;
    draft.value=undefined;
    newerVersion.value=0;
    split.value=true;
    original.value="";
    duplicate.value=0;
    attempted.value=false;
    text.value=fresh.text;
  },"没能读取新版，旧稿仍在。请检查连接后重试。");
}
async function run(action:()=>Promise<void>,fallbackMessage:string){
  if(busy.value)return;
  busy.value=true;
  error.value="";
  try{await action();}
  catch(e:any){
    const version=Number(e?.response?.headers?.["x-document-version"]);
    if(e?.response?.status===409 && file.value?.document_origin && !draft.value?.id &&
        Number.isSafeInteger(version) && version>Math.max(file.value.document_origin.version,newerVersion.value)){
      newerVersion.value=version;
      return;
    }
    const message=e?.response?.data?.detail;
    error.value=typeof message==="string"?message:fallbackMessage;
  }finally{busy.value=false;scroll();}
}
async function load(id:number){
  if(!await discard())return;
  await run(async()=>{
    const result=await read(project.value,id);
    if(result.project_id!==project.value || result.id!==id || !result.edit_token || !result.sheet?.scenarios?.length)throw Error();
    accept(result);
  },"未能核对准备单，请稍后重试。");
}
async function generate(){
  if(file.value){accept(structuredClone(file.value));return;}
  await run(async()=>{
    const payload=material();
    const pending=!assist.value && queue.take(payload);
    const result=await (pending || loadDraft(payload,assist.value));
    if(!visible.value || text.value.trim()!==payload.text || mode.value!==payload.mode ||
        (project.value||null)!==payload.project_id || (selected.value?.id||null)!==payload.source_id)return;
    accept(result);
  },"未能生成，原文已保留。请检查本机服务后重试。");
}
async function assess(index:number){
  if(busy.value)return;
  if(dirty.value)await persist();
  if(!draft.value?.id || dirty.value || error.value || duplicate.value)return;
  focus.value=index;
  scroll();
}
function returnToDraft(){
  const question=focus.value;
  focus.value=null;
  if(question)nextTick(()=>locateAnswer(question));
  else scroll();
}
function adopt(result:Draft){
  accept(result);
  focus.value=null;
  emit("saved");
  scroll();
  ElMessage.success("已保存所选内容，准备单第 "+result.revision+" 版待复核");
}
async function persist(){
  const d=draft.value;
  if(!project.value || busy.value || newerVersion.value || !dirty.value || d.read_only || duplicate.value)return;
  attempted.value=true;
  if(missing.value.length){error.value="";await locateMissing();return;}
  await run(async()=>{
    let result:Draft;
    try{
      result=await save(d,project.value);
    }catch(e:any){
      if(!d.id || (e?.response && e.response.status!==409))throw e;
      const latest=await read(project.value,d.id).catch(()=>null);
      if(!latest || !matchesSavedDraft(d,latest))throw e;
      result=latest;
      ElMessage.success("已从服务端核对本次修改，无需重复保存。");
    }
    if(result.project_id!==project.value || !result.id || (d.id && d.id!==result.id) ||
       result.mode!==d.mode || result.document_origin?.document_id!==d.document_origin?.document_id ||
       result.document_origin?.version!==d.document_origin?.version || result.source_id!==d.source_id || result.text!==d.text || !result.edit_token)throw Error();
    if(result.duplicate && signature(result)!==signature(d)){
      duplicate.value=result.id;
      return;
    }
    accept(result);

    emit("saved");
  },"未能确认保存结果，改写已保留。请检查本机服务，重试或在已存准备单中核对。");
}
function safeNote(value:string){
  if(newerVersion.value && file.value?.document_origin){
    value="文档第 "+file.value.document_origin.version+" 版已过期，仅供对照，请核对第 "+newerVersion.value+" 版。\n\n"+value;
  }
  try{ensureSafeText(value);return value;}
  catch(e){ElMessage.warning((e as Error).message);}
}
function download(part:Part){
  const value=safeNote(reviewNote(draft.value,projectName.value,part));
  if(value)saveText(value,"测试准备单-"+part+".txt");
}
async function copy(part:Part){
  await copySection(reviewNote(draft.value,projectName.value,part),part);
}
// 复制反馈只属于当前内容。快速换段、切换文档或关闭后，迟到的结果不能盖住下一份准备单。
const copyNotice=ref("");
let copyId=0,noticeTimer:number|undefined;
function clearCopyNotice(){
  copyId++;
  window.clearTimeout(noticeTimer);
  copyNotice.value="";
}
watch([visible,history,project,mode,assist,draft,text,file,focus,newerVersion],clearCopyNotice,{flush:"sync"});
onUnmounted(clearCopyNotice);
async function copySection(note:string,part:string){
  clearCopyNotice();
  const id=copyId;
  const active=()=>visible.value && id===copyId;
  if(!await copyText(note,active) || !active())return;
  copyNotice.value="已复制"+part;
  noticeTimer=window.setTimeout(clearCopyNotice,2000);
}
async function copyText(note:string,active=()=>true){
  const value=safeNote(note);
  if(!value)return false;
  try{await navigator.clipboard.writeText(value);return true;}
  catch{
    if(!active())return false;
    fallbackText.value=value;manual.value=true;
    await nextTick();fallback.value?.select();
    return false;
  }
}
async function discard(){
  if(busy.value)return false;
  if(impact.value && !await impact.value.discard())return false;
  if(!visible.value || !dirty.value)return true;
  return ElMessageBox.confirm("尚未保存，继续会丢失当前草稿。","放弃本次起草？",
    {confirmButtonText:"放弃草稿",cancelButtonText:"继续编辑"}).then(()=>true,()=>false);
}
async function back(quote=""){
  const current=draft.value;
  if(busy.value || !current || current.id)return;
  const at=uniqueOffset(text.value,quote);
  if(quote && (at<0 || text.value!==current.text))return;
  if(original.value!==signature(current) && !await discard())return;
  if(busy.value || draft.value!==current)return;
  draft.value=undefined;error.value="";duplicate.value=0;
  await scroll();
  const area=sourceInput.value?.textarea;
  if(at<0 || !area || area.value!==current.text)return;
  area.focus({preventScroll:true});
  area.setSelectionRange(at,at+quote.length);
  if(area.scrollHeight>area.clientHeight) scrollToSelection(area);
  area.scrollIntoView({block:"center"});
}
// 选区 API 不保证滚动。以输入框实际宽度排版，中文软换行不能按原文行数估计。
function scrollToSelection(area:HTMLTextAreaElement){
  const probe=document.createElement("div"), style=getComputedStyle(area);
  Object.assign(probe.style,{
    position:"fixed",left:"0",top:"0",visibility:"hidden",pointerEvents:"none",
    width:area.clientWidth+"px",boxSizing:"border-box",padding:style.padding,
    font:style.font,lineHeight:style.lineHeight,letterSpacing:style.letterSpacing,tabSize:style.tabSize,
    whiteSpace:"pre-wrap",overflowWrap:"break-word",wordBreak:style.wordBreak,
  });
  const content=document.createTextNode(area.value);
  probe.append(content);
  document.body.append(probe);
  try{
    const range=document.createRange();
    range.setStart(content,area.selectionStart);
    range.setEnd(content,area.selectionEnd);
    const rect=range.getBoundingClientRect();
    area.scrollTop=rect.top-probe.getBoundingClientRect().top-Math.max(0,(area.clientHeight-rect.height)/2);
  }finally{probe.remove();}
}
async function beforeClose(done:()=>void){if(await discard())done();}
onBeforeRouteLeave(discard);
function warn(e:BeforeUnloadEvent){if(visible.value && (dirty.value || impact.value?.dirty)){e.preventDefault();e.returnValue=true;}}
onMounted(()=>window.addEventListener("beforeunload",warn));
onUnmounted(()=>window.removeEventListener("beforeunload",warn));
</script>

<style scoped>
.drawer-title{flex:1;min-width:0;display:flex;align-items:center;justify-content:space-between;gap:4px;flex-wrap:wrap}
.copy-status{color:var(--el-color-success-dark-2);font-size:13px;line-height:1.4}
.module-plan{margin:6px 0 12px;padding:6px 12px 10px;line-height:1.7;font-size:13px;background:var(--app-fill);border-radius:8px;overflow-wrap:anywhere}
.module-plan :deep(.el-checkbox){white-space:normal;min-height:32px;height:auto}
.module-plan :deep(.el-checkbox__label){line-height:1.5}
.file-source {overflow-wrap:anywhere;line-height:1.6}
.file-source .permission-edits{margin:6px 0;padding:6px 10px;border-left:3px solid var(--app-brand);background:var(--el-fill-color-light)}
.file-source summary {cursor:pointer;color:var(--app-brand)}
.file-source details p {max-height:32vh;overflow:auto;white-space:pre-wrap}
.preview-controls :deep(.el-button) {margin:0}
@media (max-width:520px){
  .preview-controls.ready {gap:6px}
  .preview-controls.ready :deep(.el-button) {flex:1 0 auto;padding:6px;min-height:38px;font-size:13px}
}
.original-cases {font-size:13px;margin:10px 0;color:var(--app-text-secondary)}
.original-cases .line {margin:0}
.original-cases summary {cursor:pointer;color:var(--app-brand);padding:6px 0}
.automatic:not(:empty) {margin-top:12px}
.questions {padding:0 12px;margin:0 0 10px;background:var(--el-color-warning-light-9);border-radius:8px;
  font-size:14px;line-height:1.6;overflow-wrap:anywhere}
.questions summary {cursor:pointer;color:var(--app-warning-text);padding:9px 0}
.questions summary b {margin-right:8px}
.questions>summary span {font-size:13px;color:var(--app-text-primary)}
.questions[open]>summary span {display:none}
.questions .question-tools {display:flex;align-items:center;justify-content:space-between;gap:6px 12px;flex-wrap:wrap;
  font-size:13px;color:var(--app-text-secondary)}
.questions ol {padding:0 0 10px 22px;margin:6px 0 0}
.questions li {padding:6px 0}
.questions .observe-step{margin-top:4px}
.questions .question-tools .el-button+.el-button{margin:0}
.questions li+li {border-top:1px solid var(--app-border)}
.questions small {font-size:13px;color:var(--app-text-secondary)}
.questions li summary {color:var(--app-brand);font-size:13px;padding:4px 0}
.clarify {background:var(--app-fill);padding:12px;white-space:pre-wrap;overflow-wrap:anywhere;border-radius:8px}

.contents {position:sticky;top:-20px;z-index:3;display:flex;align-items:center;background:var(--app-card-bg);border-block:1px solid var(--app-border);margin:14px 0 0;padding:4px 0}
.contents button {font:inherit;font-weight:500;border:0;border-radius:6px;color:var(--app-brand);background:none;padding:6px 12px;cursor:pointer}
.contents button:hover,.contents button:focus-visible {background:var(--el-color-primary-light-9)}
@media(max-width:768px){.contents{top:-16px}}
@media(max-width:540px){.contents button {padding:7px 2px;flex:auto;font-size:13px}}
.question-note { display:flex; flex-wrap:wrap; align-items:center; gap:5px; color:var(--app-text-secondary); font-size:13px; margin:12px 0; }
.prep-entry,.line {display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.input-tools {justify-content:space-between;min-height:36px}
.input-tools .el-button {min-height:36px}
.prep-entry {justify-content:space-between;border:1px solid var(--app-border);background:var(--app-card-bg);border-radius:var(--radius-lg);padding:12px 16px;margin-bottom:14px}
.prep-entry .el-button,.prep .line .el-button {margin:0}
.prep fieldset {border:none;margin:14px 0 0;padding:0;min-inline-size:0}
.modes {display:flex;gap:4px;margin:18px 0 12px;background:var(--app-fill);border:1px solid var(--app-border);border-radius:9px;padding:4px}
.modes button {flex:1;border:none;border-radius:6px;background:transparent;color:var(--app-text-secondary);padding:9px 0;cursor:pointer;font:inherit}
.modes button[aria-pressed=true]{background:var(--el-color-primary-light-9);color:var(--app-brand);font-weight:600}
.selection,.diff {background:var(--app-fill);border-radius:8px;padding:12px;margin:10px 0}
.selection div,.diff div {font-size:13px;color:var(--app-text-secondary)}
.diff mark {color:var(--app-text-primary);background:var(--el-color-warning-light-7);font-weight:700}
.diff .added b {color:var(--app-success-text)}
.diff .removed b {color:var(--app-warning-text)}
.diff .added,.diff .removed,.diff .kept {margin:8px 0}
.diff details {white-space:pre-wrap;cursor:pointer}
.line .child {white-space:normal;text-align:left;height:auto;max-width:100%}
.reuse {margin:12px 0}
.tools {border-top:1px solid var(--app-border);margin-top:22px;padding-bottom:16px;scroll-margin-top:52px}
.readonly {background:var(--app-fill);color:var(--app-text-secondary);padding:8px 12px;margin:8px 0}
.prep-entry strong {font-size:15px;margin-right:14px}
.prep-entry > div:first-child span,p,.prep .line > span {font-size:13px;color:var(--app-text-secondary);line-height:1.65}
.prep h3 {font-size:16px;margin:20px 0 6px}
.prep p {margin:8px 0 14px}
.problem,.prep .line .problem {color:var(--app-danger-text);margin-top:10px}
.foot {justify-content:flex-end}
.missing {display:flex;align-items:center;justify-content:flex-end;gap:8px;font-size:14px;color:var(--app-danger-text);margin-bottom:6px}
.missing button {font:inherit;color:var(--app-brand);background:none;border:0;cursor:pointer;text-decoration:underline;
  text-underline-offset:3px;min-height:34px}
.foot .el-button {margin:0}
:global(.prep-drawer .el-drawer__footer){padding:12px 18px;border-top:1px solid var(--app-border)}
@media(max-width:540px){
  .prep-entry > .line { gap:6px 10px; }
  .prep-entry > .prep-description { display:none; }
  .prep-entry { padding:9px 12px; margin-bottom:10px; }
  .prep-entry > .line :deep(.el-button) { margin:0; padding-inline:2px; font-size:13px; }
  .prep-entry > .line :deep(.el-button--primary:not(.is-link)) { padding-inline:9px; }
  .prep-entry > div:first-child span {display:block;margin-top:4px}
  .foot {display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
  .foot .el-button:nth-child(5):last-child {grid-column:1/-1;min-height:40px}
  .foot.saved {grid-template-columns:repeat(3,minmax(0,1fr))}
  .reuse .el-button {padding-inline:8px}
  .foot .el-button {padding-inline:5px}
  :global(.prep-drawer .el-drawer__footer){padding:10px}
}
</style>
