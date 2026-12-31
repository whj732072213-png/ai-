<template>
  <section v-if="summary" class="drafts" aria-label="用例草稿">
    <div class="heading">
      <strong>用例草稿 · {{summary.sampled?"摘选 ":""}}{{summary.count}} 项</strong>
      <span>未执行</span>
    </div>
    <template v-if="fromInput && (chapters.length>1 || summary.count>8)">
      <div class="find">
        <select v-if="chapters.length>1" v-model="chapter" aria-label="按原文章节筛选用例">
          <option :value="null">全部 {{chapters.length}} 个章节</option>
          <option v-for="c in chapters" :key="c.line" :value="c.line">{{c.title}} · {{c.count}} 项</option>
        </select>
        <input v-model="query" type="search" aria-label="查找用例" placeholder="搜索用例、操作或预期" />
      </div>
      <div v-if="filtering" class="scope">
        <span role="status">{{filteredCount ? "当前 "+filteredCount+" 项":"未找到匹配的用例"}}</span>
        <button v-if="filteredCount" type="button" @click="emit('copyScope',{line:chapter,query})">只复制这 {{filteredCount}} 项</button>
        <button type="button" @click="reset">清除筛选</button>
      </div>
    </template>
    <template v-for="group in visibleGroups" :key="group.basis">
      <div v-if="expanded || group.limit" class="rule">
        <div class="basis"><b>第 {{group.line}} 行</b>{{group.basis}}</div>
        <button v-for="row in (expanded ? group.rows : group.rows.slice(0,group.limit))"
          :key="row.title" type="button" :aria-expanded="row.detail ? open===row.title : undefined"
          @click="row.detail ? toggle(row.title) : emit('locate',row.number)">
          <span class="task">{{caption(row.title,group.basis)}}</span>
          <span class="jump">{{open===row.title?"收起步骤":"看步骤 ›"}}</span>
          <span class="steps" v-if="row.detail && open===row.title">
            <span><b>准备</b>{{row.detail.setup}}</span>
            <span v-for="([name,value],i) in row.detail.inputs" :key="i"><b>{{name}}</b>{{value}}</span>
            <span v-for="(step,i) in row.detail.steps" :key="'step'+i">{{i+1}}. {{step}}</span>
          </span>
          <span class="outcome"><b>预期</b>{{row.outcome}}</span>
          <span v-if="row.question" class="question"><b>待确认</b>{{row.question}}</span>
        </button>
      </div>
    </template>
    <button v-if="summary.more && !filtering" type="button" class="more" :aria-expanded="expanded"
      @click="expanded=!expanded">{{expanded ? "收起" : "展开另外 "+summary.more+" 项"}}</button>
    <div v-if="summary.exploratory || summary.unmapped || summary.pending" class="remaining">
      <span v-if="summary.exploratory">待确认探索 {{summary.exploratory}} 项</span>
      <span v-if="summary.unmapped">未拆解 {{summary.unmapped}} 处</span>
      <span v-if="summary.pending">原文待核对 {{summary.pending}} 处</span>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Draft } from "@/api/preparation";
import { caseDraftGroups, draftChapters, filterDraft, reviewScenario } from "@/utils/reviewNote";

const props=defineProps<{draft:Draft;fromInput?:boolean}>();
const emit=defineEmits<{locate:[number:number];copyScope:[scope:{line:number|null;query:string}]}>();
const summary=computed(()=>caseDraftGroups(props.draft,props.fromInput));
const expanded=ref(false),open=ref("");
const chapter=ref<number|null>(null),query=ref("");
const chapters=computed(()=>draftChapters(props.draft,summary.value?.groups||[]));
const filtering=computed(()=>chapter.value!==null || !!query.value.trim());
const visibleGroups=computed(()=>{
  const groups=summary.value?.groups||[];
  const selected=filtering.value?filterDraft(props.draft,groups,chapter.value,query.value):groups;
  if(!props.fromInput || !summary.value || (summary.value.count<=8 && chapters.value.length<=1))return selected;
  // 查长文时直接在原位核对步骤。跳转到编辑页会丢失所选章节和搜索词。
  return selected.map(group=>({...group,rows:group.rows.map(row=>({...row,
    detail:row.detail??reviewScenario(props.draft,props.draft.sheet.scenarios[row.number-1]),
  }))}));
});
const filteredCount=computed(()=>visibleGroups.value.reduce((sum,g)=>sum+g.rows.length,0));
function reset(){
  open.value="";
  query.value="";
  chapter.value=null;
  expanded.value=false;
}
watch([query,chapter],()=>{open.value="";});
// 同组原文已在标题上方显示，只去掉逐字相同的尾注。复制及定位仍使用完整标题。
function caption(title:string,basis:string){
  const suffix=" · "+basis;
  return title.endsWith(suffix) ? title.slice(0,-suffix.length).trim() || title : title;
}
function toggle(title:string){open.value=open.value===title?"":title;}
watch(()=>props.draft,reset);
</script>

<style scoped>
.drafts {border:1px solid var(--app-border);border-radius:8px;margin-bottom:14px;
  overflow:hidden;overflow-wrap:anywhere;font-size:14px;line-height:1.5}
.heading,.remaining {display:flex;align-items:center;flex-wrap:wrap;gap:3px 12px;
  background:var(--app-fill);padding:8px 12px;font-size:13px;color:var(--app-text-secondary)}
.heading {justify-content:space-between}
.heading strong {font-size:15px;color:var(--app-text-primary)}
.find,.scope {display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px;padding:10px 12px 0}
.find input,.find select {box-sizing:border-box;font:inherit;flex:1 1 205px;max-width:100%;min-width:0;
  background:var(--app-card-bg);color:var(--app-text-primary);border:1px solid var(--app-border);border-radius:6px;min-height:38px;padding:5px 8px}
.find :focus-visible {outline:2px solid var(--app-brand)}
.scope {font-size:13px;padding:0 12px 6px}
.scope button {display:inline-flex;width:auto;min-height:38px;padding:8px 2px;color:var(--app-brand);border-top:none}
.scope span {color:var(--app-text-secondary)}
.rule {padding:0 12px}
.rule+.rule,.more {border-top:1px solid var(--app-border)}
.basis {padding-top:9px;color:var(--app-text-secondary);font-size:13px;white-space:pre-wrap}
b {margin-right:8px;font-weight:550;font-size:13px}
button {display:grid;grid-template-columns:minmax(0,1fr) auto;gap:3px 8px;align-items:baseline;
  width:100%;min-height:44px;padding:8px 0;border:0;background:none;cursor:pointer;
  text-align:left;font:inherit;overflow-wrap:anywhere;color:var(--app-text-primary)}
button+button {border-top:1px dashed var(--app-border)}
button:focus-visible {outline:2px solid var(--app-brand);outline-offset:-2px}
button:hover {background:var(--el-color-primary-light-9)}
.task {font-weight:600}
.jump,.more,.outcome b {color:var(--app-brand);font-size:13px}
.steps {grid-column:1/-1;display:grid;gap:4px;white-space:pre-wrap;min-width:0}
.outcome,.question {grid-column:1/-1;white-space:pre-wrap}
.question {color:var(--app-text-secondary);font-size:13px}
.more {display:block;text-align:center;font-weight:550}
</style>
