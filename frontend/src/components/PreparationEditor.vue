<template>
  <div class="editor" ref="editor">
    <section v-if="comparison" class="comparison" :aria-label="comparison.field+'的输入与判定对照'">
      <div class="heading"><strong>{{comparison.field}} · 判定对照</strong><small>设计建议，未执行</small></div>
      <button v-for="(r,i) in comparison.rows" :key="i" type="button" @click="locateScenario(i+1)">
        <b>{{r.value}}</b><span>{{r.outcome}}</span><span aria-hidden="true">›</span>
      </button>
    </section>
    <CaseDraftSummary v-else :draft="draft" @locate="locateScenario($event,true)" />
    <label>需求标题
      <el-input v-model="draft.title" v-bind="field('需求标题')" maxlength="160" type="textarea" autosize />
    </label>
    <details><summary>{{draft.document_origin?"查看起草依据":"查看粘贴原文"}}</summary><div class="raw">{{draft.text}}</div></details>
    <PreparationActions v-if="!draft.id && draft.action_preview" :preview="draft.action_preview" :draft="draft"
      @ask="askGap" @locate="locateScenario" @write-gap="writeGap" :copy-item="copyItem" />
    <PreparationSourceReview :draft="draft" :can-revise="canRevise" @revise="emit('revise',$event)" @answer="focusField('答复 '+$event)" />
    <div v-for="note in notes" :key="note.revision" class="adopted" :class="{outdated:!note.current}">
      <strong>{{note.current?'已采纳的评审内容':'上次采纳的依据已变化，请重查场景和用例'}} · 第 {{note.revision}} 版</strong>
      <div v-if="note.current">{{note.rule}}</div>
      <div v-if="note.items.some(item=>item.drifted)">有场景已改写或移除，处理记录仅供回看。</div>
      <details v-if="note.items.length || !note.current">
        <summary>查看处理记录（{{note.items.length}}）</summary>
        <p v-if="note.question">{{note.question}}　{{note.answer}}</p>
        <div v-for="item in note.items" :key="item.key">
          <b>{{item.drifted?"历史选择 · ":""}}{{decisionNames[item.action]}}</b>　{{item.label}}
          <span v-if="item.written_version"> · 用例 {{item.case_id}} 已写入第 {{item.written_version}} 版</span>
          <span v-else-if="item.case_id"> · 来源用例 {{item.case_id}} 第 {{item.version}} 版</span>
          <p>{{item.reason}}</p>
          <p v-if="item.action==='edit'">原预期　{{item.before}}<br>新预期　{{item.expected}}</p>
        </div>
      </details>
    </div>
    <div class="heading">
      <h3 data-section="questions" tabindex="-1">待澄清问题与答复</h3>
      <el-button v-if="!draft.read_only && sheet.questions.length" link type="primary" @click="emit('copy','问题')">复制问题</el-button>
    </div>
    <div v-for="(q,i) in sheet.questions" :key="i" class="pair" :data-question="i+1" tabindex="-1">
      <div class="number">{{i+1}}</div>
      <div class="fields">
        <el-input v-model="q.question" v-bind="field('问题 '+(i+1))" type="textarea" autosize maxlength="1000" placeholder="要问什么？" />
        <el-input class="answer-input" v-model="q.answer" :aria-label="'答复 '+(i+1)" type="textarea" autosize maxlength="1000" placeholder="待答复 · 可记下确认人、日期及出处" />
        <div v-if="q.answer.trim() && canAssess" class="assess">
          <el-button type="primary" link @click="emit('impact',i+1)">
            {{dirty?'保存并查看影响':'查看答复影响'}}
          </el-button>
        </div>
      </div>
      <el-button v-if="!draft.read_only" link :aria-label="'移除问题 '+(i+1)" @click="sheet.questions.splice(i,1)">移除</el-button>
    </div>
    <el-button v-if="!draft.read_only && sheet.questions.length<30" link type="primary" @click="sheet.questions.push({question:'',answer:''})">＋ 添加问题</el-button>
    <h3 data-section="scenarios" tabindex="-1">核心测试场景</h3>
    <p>以下是设计建议，核对条件、观察方式和预期后再用于测试。</p>
    <div v-for="(item,i) in sheet.scenarios" :key="i" class="pair" :data-scenario="i+1" tabindex="-1">
      <div class="number">{{i+1}}</div>
      <div class="fields">
        <el-input class="scenario-label" v-model="item.label" v-bind="field('场景 '+(i+1))" maxlength="160" type="textarea" autosize placeholder="条件与动作" />
        <ScenarioObservation :draft="draft" :item="item" :number="i+1" :invalid="missing.includes('观察方式 '+(i+1))"/>
      </div>
      <el-button v-if="!draft.read_only" link :aria-label="'移除场景 '+(i+1)" :disabled="sheet.scenarios.length===1" @click="sheet.scenarios.splice(i,1)">移除</el-button>
    </div>
    <el-button v-if="!draft.read_only" link type="primary" :disabled="sheet.scenarios.length>=maxScenarios" @click="addScenario()">＋ 添加场景</el-button>
    <div class="heading"><h3 data-section="data" tabindex="-1">测试数据</h3>
      <el-button v-if="draft.id && draft.can_reuse && !draft.read_only" link type="primary" :disabled="dirty" @click="emit('plan')">按模板准备数据</el-button>
    </div>
    <label>数据准备<el-input v-model="sheet.preparation" v-bind="field('数据准备')" type="textarea" autosize maxlength="1000" /></label>
    <label>清理与回查<el-input v-model="sheet.cleanup" v-bind="field('清理与回查')" type="textarea" autosize maxlength="1000" /></label>
    <div class="heading"><h3 data-section="checks" tabindex="-1">开发自测清单</h3><el-button v-if="!draft.read_only" link type="primary" @click="emit('copy','自测')">复制自测</el-button></div>
    <p v-for="note in notes.filter(n=>n.current && n.check)" :key="note.revision" class="adopted">
      评审补充　{{note.check}}
    </p>
    <el-input v-model="sheet.checks" v-bind="field('开发自测清单')" type="textarea" autosize maxlength="4000" placeholder="每行一项" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { decisionNames, type Draft } from "@/api/preparation";
import { gapQuestion, gapTarget, maxScenarios, type CopyItem, type PreviewEntry } from "@/utils/preparationActions";
import { compareScenarios, liveNotes, type Part } from "@/utils/reviewNote";
import CaseDraftSummary from "./CaseDraftSummary.vue";
import PreparationActions from "./PreparationActions.vue";
import PreparationSourceReview from "./PreparationSourceReview.vue";
import ScenarioObservation from "./ScenarioObservation.vue";
const props=defineProps<{draft:Draft;dirty:boolean;canAssess:boolean;missing:string[];copyItem:CopyItem;canRevise:boolean}>();
const field=(name:string)=>({"aria-label":name,"aria-required":true,"aria-invalid":props.missing.includes(name)});
const emit=defineEmits<{plan:[];copy:[part:Part];impact:[focus:number];revise:[quote:string]}>();
const notes=computed(()=>liveNotes(props.draft));
const sheet=computed(()=>props.draft.sheet);
const editor=ref<HTMLElement>();
const comparison=computed(()=>compareScenarios(props.draft));
async function focusField(name:string) {
  await nextTick();
  const field=editor.value?.querySelector<HTMLElement>('textarea[aria-label="'+name+'"]');
  field?.scrollIntoView({block:"center"});
  field?.focus({preventScroll:true});
}
function addScenario(label="") {
  const items=sheet.value.scenarios;
  if (props.draft.read_only || items.length>=maxScenarios) return;
  items.push({label,expected:""});
  focusField((label ? "观察方式 " : "场景 ")+items.length);
}
function writeGap(row:PreviewEntry) {
  const target=gapTarget(props.draft,row);
  if (!target || "reason" in target) return;
  if ("label" in target) addScenario(target.label);
  else focusField("观察方式 "+(target.index+1));
}
async function askGap(quote:string,line:number) {
  const entry=gapQuestion(props.draft,quote,line);
  if (!entry) return;
  const number=entry.index>=0 ? entry.index+1 : sheet.value.questions.push({question:entry.text,answer:""});
  await nextTick();
  const pair=editor.value?.querySelector<HTMLElement>('[data-question="'+number+'"]');
  pair?.scrollIntoView({block:"center"});
  pair?.querySelector("textarea")?.focus({preventScroll:true});
}
function locateScenario(number:number,openSteps=false) {
  const pair=editor.value?.querySelector<HTMLElement>('[data-scenario="'+number+'"]');
  const steps=pair?.querySelector<HTMLDetailsElement>(".observation details");
  if (openSteps && steps) steps.open=true;
  pair?.scrollIntoView({block:"start"});
  pair?.focus({preventScroll:true});
}
defineExpose({locateScenario});
</script>

<style scoped>
.editor {padding-bottom:16px}
.editor :deep(textarea[aria-invalid=true]) {box-shadow:inset 0 0 0 1px var(--app-danger-text);scroll-margin-top:62px}
.editor :deep(textarea[aria-invalid=true]:focus) {box-shadow:inset 0 0 0 2px var(--app-danger-text)}
.comparison {border:1px solid var(--app-border);border-radius:8px;margin-bottom:14px;overflow:hidden;overflow-wrap:anywhere}
.comparison .heading {background:var(--app-fill);padding:9px 12px;flex-wrap:wrap;gap:2px 8px}
.comparison small {font-size:12px;color:var(--app-text-secondary)}
.comparison button {display:grid;align-items:baseline;grid-template-columns:minmax(5.5em,22%) 1fr auto;gap:8px;
  padding:10px 12px;width:100%;min-height:44px;font:inherit;line-height:1.5;text-align:left;cursor:pointer;
  background:none;color:var(--app-text-primary);border:0;border-top:1px solid var(--app-border)}
.comparison button :is(b,span:last-child) {color:var(--app-brand);font-variant-numeric:tabular-nums}
.comparison button:is(:hover,:focus-visible) {background:var(--el-color-primary-light-9)}
.comparison button:focus-visible {outline:2px solid var(--app-brand);outline-offset:-2px}
[data-scenario] {scroll-margin-top:58px}
[data-scenario]:focus {outline:2px solid var(--app-brand);outline-offset:3px;border-radius:5px}
.adopted {scroll-margin-top:58px}
.adopted {background:var(--el-color-success-light-9);border-radius:6px;padding:10px 14px;margin-block:8px;color:var(--app-text-primary);white-space:pre-wrap}
.outdated {background:var(--el-color-warning-light-9)}
.assess {justify-self:start}
[data-section] {scroll-margin-top:58px}
.scenario-label :deep(.el-textarea__inner) {font-weight:600;background:var(--app-fill)}
.pair:focus-within .number {text-decoration:underline}
.heading,.pair {display:flex;align-items:baseline;justify-content:space-between;gap:8px}
.pair {margin:10px 0;align-items:flex-start}
.pair .el-button,.number {margin-top:6px}
.fields {flex:1;min-width:0;display:grid;gap:5px}
.number {color:var(--app-brand);font-weight:600;min-width:16px}
label {display:grid;gap:5px;margin-bottom:10px;font-weight:500}
.raw {white-space:pre-wrap}
p,summary {color:var(--app-text-secondary);font-size:13px;margin:4px 0}
summary {cursor:pointer}
h3 {margin:20px 0 6px;font-size:16px}
:deep(.el-textarea__inner) {color:var(--app-text-primary);line-height:1.65;padding:6px 10px}
/* Element Plus 的 autosize 只随内容更新，面板变窄时仍要显示完整句子。 */
@supports (field-sizing:content) {
  :deep(.el-textarea__inner) {field-sizing:content;height:auto!important;min-height:34px!important;resize:none}
}
</style>
