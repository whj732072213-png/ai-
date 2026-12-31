<template>
  <section class="quotes" data-section="rules" tabindex="-1" aria-label="原文分类">
    <header v-if="review">
      <strong>{{review.title}}</strong>
      <button v-if="review.canFilter" type="button" :aria-pressed="onlyHeld" @click="onlyHeld=!onlyHeld">
        只看待核对
      </button>
      <p>{{draft.action_preview?.eligible ? "待核对原句暂不起草测试点。" : "当前场景仅供评审。"}}修改原文后请重新生成。</p>
    </header>
    <aside v-if="searchable">
      <input type="search" v-model="term" aria-label="搜索分类原文" placeholder="搜索原句、行号或待核原因" maxlength="160" />
      <span role="status">{{matches.length ? (term || onlyHeld ? "匹配 " : "共 ")+matches.length+" 段" : "没有匹配的原句"}}</span>
      <select v-if="matches.length>size" v-model="page" aria-label="原文显示范围">
        <option v-for="i in Math.ceil(matches.length/size)" :key="i" :value="i-1">
          {{(i-1)*size+1}}–{{Math.min(i*size,matches.length)}} 段
        </option>
      </select>
      <button v-if="term || onlyHeld" type="button" @click="reset">还原全部</button>
    </aside>
    <template v-if="!draft.analysis.rules.length && !review && !term">
      <strong>{{sections.rules}}</strong>
      <div>目标规则待确认，请先核对以下问题。</div>
    </template>
    <template v-for="(row,i) in shown" :key="row.key+':'+row.index">
      <strong v-if="!i || shown[i-1].key!==row.key">{{sections[row.key]}}</strong>
      <div class="quote" :class="{hold:row.note}">
        <small v-if="searchable && row.line && !row.note">第 {{row.line}} 行　</small>{{row.quote}}
        <template v-if="row.note">
          <p><b>待核对</b>　{{row.note.hint}}</p>
          <button v-if="row.question" type="button" @click="emit('answer',row.question)">
            {{draft.sheet.questions[row.question-1].answer.trim() ? "查看答复" : "去答复"}} · 问题 {{row.question}}
          </button>
          <button v-if="row.line && !draft.read_only && canRevise" type="button" @click="emit('revise',row.quote)">
            定位修改 · 第 {{row.line}} 行
          </button>
        </template>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Draft } from "@/api/preparation";
import { linkSourceQuestions, matchSources, pendingReview, sourceRows } from "@/utils/preparationActions";
import { sections } from "@/utils/reviewNote";

const props=defineProps<{draft:Draft;canRevise:boolean}>();
const emit=defineEmits<{revise:[quote:string];answer:[question:number]}>();
const review=computed(()=>pendingReview(props.draft));
const size=50;
const onlyHeld=ref(false), term=ref(""), page=ref(0);
const rows=computed(()=>sourceRows(props.draft,sections,review.value?.notes));
const searchable=computed(()=>!props.draft.read_only && rows.value.length>=12);
const initialQuestions=ref<string[]>([]);
watch(()=>props.draft,draft=>{
  initialQuestions.value=draft.sheet.questions.map(q=>q.question);
},{immediate:true});
const linked=computed(()=>linkSourceQuestions(rows.value,props.draft,initialQuestions.value));
const matches=computed(()=>matchSources(linked.value,term.value,onlyHeld.value && review.value?.canFilter));
const shown=computed(()=>!searchable.value ? matches.value : matches.value.slice(page.value*size,(page.value+1)*size));
function reset(){onlyHeld.value=false;term.value="";page.value=0;}
watch(rows,reset);
watch(()=>matches.value.length,n=>{page.value=Math.max(0,Math.min(page.value,Math.ceil(n/size)-1));});
watch([term,onlyHeld],()=>{page.value=0;});
</script>

<style scoped>
.quotes {background:var(--app-fill);padding:6px 14px 12px;border-left:3px solid var(--app-brand);margin-top:12px;
  scroll-margin-top:58px;overflow-wrap:anywhere}
.quotes strong {display:block;margin:6px 0 2px}
.quotes div + div {margin-top:5px}
aside {display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:9px 0;font-size:13px}
input,select {min-width:0;max-width:100%;padding:5px 8px;font:inherit;min-height:34px;box-sizing:border-box;
  color:var(--app-text-primary);border:1px solid var(--app-border);border-radius:6px;background:var(--app-card-bg)}
input {flex:1 1 240px}
small,aside span {color:var(--app-text-secondary)}
header {display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:4px;
  border-bottom:1px solid var(--app-border);padding:6px 0 9px;margin-bottom:9px}
p {font-size:13px;line-height:1.6;margin:4px 0;color:var(--app-text-secondary)}
header p {width:100%;margin:0}
.hold {background:var(--app-card-bg);border-radius:6px;padding:8px 10px}
.hold b {color:var(--app-warning-text)}
.hold button {margin:2px 6px 2px 0}
button {min-height:34px;padding:4px 8px;font:inherit;font-size:13px;cursor:pointer;color:var(--app-brand);
  background:var(--app-card-bg);border:1px solid var(--app-border);border-radius:6px}
button[aria-pressed=true] {border-color:currentColor;background:var(--el-color-primary-light-9);font-weight:600}
:is(input,select,button):focus-visible {outline:2px solid var(--app-brand);outline-offset:2px}
@media(max-width:540px) {button,input,select {min-height:40px}}
</style>
