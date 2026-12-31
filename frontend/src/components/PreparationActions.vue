<template>
  <details v-if="summary && allEntries.length" class="action-preview" data-section="actions">
    <summary>检查建议<span>{{summary}}</span></summary>
    <p class="hint">仅按原文推演，尚未创建或执行用例。{{preview.pending ? "另有 "+preview.pending+" 处原文待核对，请查看「规则」。" : ""}}</p>
    <p class="open" v-if="preview.truncated">上方为全部统计。检查与探索仅展示 {{preview.rows.length}} 项抽样，搜索和筛选仅限当前明细。</p>
    <div v-if="allEntries.length>=4" class="filters">
      <input type="search" v-model="term" aria-label="搜索检查建议" placeholder="搜索原文、行号、输入或判定" maxlength="160" />
      <div class="groups" role="group" aria-label="筛选检查建议">
        <button type="button" v-for="(label,key) in previewGroups" :key="key"
          :aria-pressed="scope===key" @click="scope=key">{{label}} {{matches[key].length}}</button>
      </div>
      <div class="tools" v-if="scope!=='all' || term">
        <span role="status">{{entries.length ? '已找到 '+entries.length+' 项' : '没有匹配的建议'}}</span>
        <button type="button" class="reset" @click="reset">重置筛选</button>
      </div>
    </div>
    <button type="button" class="gap-link" v-if="current && nextGap>=0" @click="position=nextGap">
      {{current.group==='gap'?'下一处未拆解':'查看未拆解原文'}} · 第 {{entries[nextGap].line}} 行
    </button>
    <div class="tools" v-if="current">
      <select aria-label="选择检查建议" v-model="position">
        <option v-for="(row,i) in entries" :key="i" :value="i">
          {{i+1}}. 第 {{row.line}} 行 · {{row.group==="gap" ? row.basis : row.title}}
        </option>
      </select>
      <div class="pager" v-if="entries.length>1">
        <button type="button" :disabled="!position" @click="position--">上一项</button>
        <span>{{position+1}} / {{entries.length}}</span>
        <button type="button" :disabled="position===entries.length-1" @click="position++">下一项</button>
      </div>
    </div>
    <section v-if="current" aria-live="polite" aria-atomic="true" aria-label="当前检查建议">
      <h4><span :class="{open:current.group!=='planned'}">{{labels[current.group]}}</span>{{current.title}}</h4>
      <p class="source"><b>原文第 {{current.line}} 行</b>　{{current.basis}}</p>
      <details v-if="context" ref="nearby" class="context">
        <summary>查看前后文</summary>
        <p>{{context.before}}<mark>{{current.basis}}</mark>{{context.after}}</p>
      </details>
      <template v-if="current.group==='gap'">
        <div v-if="current.guide" class="guide">
          <p><b>补写参考</b>　{{current.guide.sample}}</p>
          <ol><li v-for="(step,i) in current.guide.steps" :key="i">{{step}}</li></ol>
          <p class="open"><b>请确认</b>　{{current.guide.question}}</p>
          <p class="source">请在场景中补上判定依据。这里的参考步骤不计入明确检查。</p>
        </div>
        <p v-else>这段原文尚未拆成可核对的检查。请在下方场景中补充输入、操作和判定依据。</p>
        <button v-if="question" type="button" @click="emit('ask',current.basis,current.line)">
          {{question.index<0?"加入待澄清问题":"查看问题 "+(question.index+1)}}
        </button>
        <p v-else class="hint">请核对原文、长度和剩余问题数量，必要时手动补充。</p>
      </template>
      <template v-else>
        <p><b>准备</b>　{{current.setup}}</p>
        <dl aria-label="演练输入">
          <div v-for="([name,value],i) in describeInput(current.data)" :key="i">
            <dt>{{name}}</dt><dd>{{value}}</dd>
          </div>
        </dl>
        <ol><li v-for="(step,i) in current.steps" :key="i">{{step}}</li></ol>
        <p v-if="current.outcome" class="outcome"><b>本项判定</b>　{{current.outcome}}</p>
        <p v-if="current.question" class="open"><b>待确认</b>　{{current.question}}</p>
      </template>
    </section>
    <div v-if="current" class="tools">
      <span v-if="manual && 'reason' in manual" class="open">{{manual.reason}}</span>
      <button v-else-if="manual" type="button" @click="emit('writeGap',current)">
        {{ 'index' in manual ? '补写场景 '+(manual.index+1) : '用原句新建场景' }}
      </button>
      <button type="button" v-if="scenario" @click="emit('locate',scenario)">定位到场景 {{scenario}}</button>
      <span class="item-copy">
        <button type="button" @click="copyCurrent">复制本项</button>
        <span role="status">{{copied ? "已复制" : ""}}</span>
      </span>
    </div>
  </details>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { ActionPreview, Draft } from "@/api/preparation";
import { gapQuestion, gapTarget, previewContext, previewEntries, previewGroups, previewMatches, previewSummary, type CopyItem, type PreviewEntry } from "@/utils/preparationActions";
import { actionNote, describeInput, reviewScenario } from "@/utils/reviewNote";

const props=defineProps<{preview:ActionPreview;draft:Draft;copyItem:CopyItem}>();
const emit=defineEmits<{ask:[quote:string,line:number];locate:[number:number];writeGap:[row:PreviewEntry]}>();
const position=ref(0), term=ref(""), scope=ref<keyof typeof previewGroups>("all");
const labels={gap:"未拆解",planned:"明确检查",explore:"待确认探索"};
const allEntries=computed(()=>previewEntries(props.preview));
const matches=computed(()=>previewMatches(allEntries.value,term.value));
const entries=computed(()=>matches.value[scope.value]);
const summary=computed(()=>previewSummary(props.preview));
const current=computed(()=>entries.value[position.value]);
const manual=computed(()=>current.value && gapTarget(props.draft,current.value));
const nearby=ref<HTMLDetailsElement>();
const context=computed(()=>current.value && previewContext(props.draft.text,current.value));
const copied=ref(false);
let copyRequest=0, copyTimer:number|undefined;
function resetCopy(){
  copyRequest++;
  window.clearTimeout(copyTimer);
  copied.value=false;
}
async function copyCurrent(){
  const row=current.value;
  if(!row)return;
  resetCopy();
  const request=copyRequest;
  const active=()=>request===copyRequest && current.value===row;
  if(await props.copyItem(actionNote(row),active) && active()){
    copied.value=true;
    copyTimer=window.setTimeout(resetCopy,1800);
  }
}
onBeforeUnmount(resetCopy);
watch(current,()=>{ resetCopy(); if (nearby.value) nearby.value.open=false; });
const scenario=computed(()=>{
  const row=current.value;
  if (!row || row.group==="gap") return 0;
  const items=props.draft.sheet.scenarios, index=items.findIndex(item=>item.label===row.title);
  return index>=0 && reviewScenario(props.draft,items[index]) ? index+1 : 0;
});
function reset() {term.value="";scope.value="all";position.value=0;}
watch([scope,term],()=>{position.value=0;});
watch(()=>props.preview,reset);
const question=computed(()=>current.value?.group==="gap"
  ? gapQuestion(props.draft,current.value.basis,current.value.line) : undefined);
const nextGap=computed(()=>{
  const rows=entries.value;
  for (let i=1;i<rows.length;i++) {
    const n=(position.value+i)%rows.length;
    if (rows[n].group==="gap") return n;
  }
  return -1;
});
</script>

<style scoped>
.action-preview {scroll-margin-top:58px;margin-top:10px;border:1px solid var(--app-border);border-radius:8px;overflow-wrap:anywhere;
  font-size:14px;line-height:1.65;color:var(--app-text-primary);padding:0 13px}
summary {cursor:pointer;padding:9px 0;font-weight:600;color:var(--app-brand)}
summary span {font-weight:400;font-size:13px;margin-left:12px;color:var(--app-text-secondary)}
.hint {color:var(--app-text-secondary);font-size:13px}
.tools,.pager {display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:13px;margin-block:6px}
select,button,input {min-height:34px;font:inherit;border:1px solid var(--app-border);border-radius:6px;
  background:var(--app-card-bg);padding:4px 8px;color:var(--app-text-primary);cursor:pointer}
.filters {margin:10px 0}
input {box-sizing:border-box;width:100%;cursor:text}
.groups {display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;font-size:13px}
.groups button {color:var(--app-text-secondary);font-variant-numeric:tabular-nums}
.groups button[aria-pressed=true] {background:var(--el-color-primary-light-9);color:var(--app-brand);border-color:currentColor;font-weight:600}
.reset {border:0;background:none}
:is(input,button,select):focus-visible {outline:2px solid var(--app-brand);outline-offset:2px}
select {flex:1 1 240px;min-width:0;max-width:100%;text-overflow:ellipsis}
button {color:var(--app-brand)}
button:disabled {color:var(--app-text-secondary);cursor:default;background:var(--app-fill)}
.gap-link {border:0;padding-left:0;text-align:left;font-size:13px}
.pager {gap:8px}
.pager span {font-variant-numeric:tabular-nums}
.item-copy {display:inline-flex;align-items:center;gap:6px}
.item-copy span {min-width:3em;color:var(--app-text-secondary)}
section {margin-bottom:12px;white-space:pre-wrap}
h4,p {margin:5px 0}
h4 span {margin-right:10px;font-size:13px;color:var(--app-brand)}
.source {color:var(--app-text-secondary)}
.context {font-size:13px}
.context summary {width:fit-content;min-height:34px;box-sizing:border-box;padding:6px 0;font-weight:500}
.context summary:focus-visible {outline:2px solid var(--app-brand);outline-offset:2px}
.context p {padding:8px 10px;background:var(--app-fill);border-radius:6px;margin-top:0}
.context mark {background:var(--el-color-primary-light-9);color:var(--app-text-primary);font-weight:600;
  text-decoration:underline var(--app-brand);text-underline-offset:3px}
.open {color:#915400}
dl {display:flex;flex-wrap:wrap;gap:4px 18px;background:var(--app-fill);padding:8px 10px;border-radius:6px;font-size:13px}
dl,ol {margin:8px 0}
dl div {display:flex;flex-wrap:wrap;gap:0 8px;align-items:baseline;min-width:0}
dt {color:var(--app-text-secondary)}
dd {margin:0;white-space:pre-wrap;font-variant-numeric:tabular-nums}
ol {padding-left:22px}
.guide ol {margin-block:6px}
.guide li+li {margin-top:4px}
.guide .source {font-size:13px}
.outcome {border-left:3px solid var(--app-brand);padding-left:10px}
@media(max-width:540px) {
  summary span {display:block;margin:3px 0 0}
  .pager {justify-content:space-between;width:100%}
  .groups {display:grid;grid-template-columns:1fr 1fr}
  select,button,input {min-height:40px}
  input {font-size:16px}
  .action-preview {padding:0 10px;line-height:1.55}
  .pager,.tools {margin-block:3px}
}
</style>
