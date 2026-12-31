<template>
  <section class="checks" aria-label="逐项核对检查依据">
    <p v-if="checks.planned">
      明确检查按当前输入、步骤和判定逐项匹配。{{ checks.uncovered ? "还有 "+checks.uncovered+" 项缺少匹配的已审用例。" : "已审用例已匹配列出的明确检查。" }}
    </p>
    <p v-if="checks.exploratory">
      {{ checks.exploratory }} 项探索中有 {{ checks.exploratory_reviewed }} 项已匹配用例。预期仍待确认，单列展示。
    </p>
    <p v-if="checks.unmapped">未拆解的原文需要补充输入、操作和判定。</p>
    <p v-if="checks.unmatched_cases">未匹配的已审用例可能经过人工改写、来自其他版本或仅有通用步骤。请比对数据和操作。</p>
    <div class="filters" role="group" aria-label="按检查进度查看">
      <button v-for="kind in filters" :key="kind.value" type="button" :aria-pressed="kind.value===filter"
              @click="filter=kind.value">{{ kind.text }} {{ kind.total }}</button>
    </div>
    <ol ref="list" v-if="visible.length" :start="offset+1">
      <li v-for="(item,i) in visible" :key="offset+i">
        <div class="row">
          <span class="tag" :class="{done:item.group==='matched'}">{{ groupNames[item.group] }}</span>
          <strong>{{ item.title }}</strong>
        </div>
        <p v-if="item.basis" class="basis"><b>原文{{ item.line ? '第 '+item.line+' 行' : '' }}</b>　{{ item.basis }}</p>
        <p v-if="item.outcome"><b>本项判定</b>　{{ item.outcome }}</p>
        <p class="open" v-if="item.question"><b>待确认</b>　{{ item.question }}</p>
        <div class="row">
          <router-link v-if="source" :to="source" target="_blank" rel="noopener" title="在新标签页核对需求原文">查看来源需求 ↗</router-link>
          <router-link v-if="item.case_id && item.link" :to="item.link" target="_blank" rel="noopener"
            title="在新标签页核对已审用例">查看用例 {{ item.case_id }} ↗</router-link>
          <span v-else-if="item.case_id">已审用例 {{ item.case_id }}</span>
        </div>
      </li>
    </ol>
    <div v-if="filtered.length>size" class="row pager">
      <button type="button" :disabled="offset===0" @click="flip(-1)">上一页</button>
      <span>第 {{ offset+1 }}–{{ offset+visible.length }} 项，共 {{ filtered.length }} 项</span>
      <button type="button" :disabled="offset+size>=filtered.length" @click="flip(1)">下一页</button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { DesignChecks } from "@/api/worksheets";
import { checkRows, evidenceLink, groupNames, type CheckGroup } from "@/utils/designChecks";

const props = defineProps<{checks:DesignChecks; project?:number; requirement?:number}>();
const size=4;
const offset=ref(0);
const filter=ref<CheckGroup|"all">("all");
const rows=computed(()=>checkRows(props.checks));
const source=computed(()=>evidenceLink(props.project,props.requirement));
const filters=computed(()=>{
  const kinds=(Object.keys(groupNames) as CheckGroup[]).map(value=>({
    value, text:groupNames[value], total:rows.value.filter(item=>item.group===value).length,
  })).filter(group=>group.total);
  return kinds.length>1 ? [{value:"all" as const,text:"全部",total:rows.value.length},...kinds] : [];
});
const filtered=computed(()=>rows.value.filter(item=>filter.value==="all" || item.group===filter.value));
const visible=computed(()=>filtered.value.slice(offset.value,offset.value+size).map(row=>({
  ...row,link:evidenceLink(props.project,props.requirement,row.case_id),
})));
watch([()=>props.checks,()=>props.requirement],()=>{filter.value="all";offset.value=0;});
watch(filter,()=>{offset.value=0;});
const list=ref<HTMLOListElement>();
async function flip(n:number) {
  offset.value+=n*size;
  await nextTick();
  list.value?.scrollIntoView({block:"start"});
}
</script>

<style scoped>
.checks { margin-block:9px; color:var(--app-text-primary); }
p { margin:4px 0; }
.row,.filters { display:flex; flex-wrap:wrap; gap:5px 10px; align-items:baseline; }
.filters { gap:5px; margin:10px 0 4px; }
button { border:1px solid #b9cde5; border-radius:6px; padding:4px 8px; line-height:1.5; color:#1b4c89;
  background:#fff; font-size:12px; font-weight:500; cursor:pointer; }
button[aria-pressed="true"] { background:#1c549b; color:white; border-color:#1c549b; }
button:disabled { background:transparent; border-color:transparent; color:#61728c; cursor:default; }
ol { padding:0; list-style:none; margin:6px 0; }
li { padding:9px 0; border-bottom:1px solid #d5e1ef; }
li:last-child { border:0; }
.tag { font-size:12px; color:#884505; font-weight:600; }
.tag.done { color:#185593; }
.basis { color:#475a73; white-space:pre-wrap; }
.open { color:#884505; }
a { color:#164d90; text-decoration:underline; text-underline-offset:3px; }
.pager { justify-content:center; font-variant-numeric:tabular-nums; }
@media (max-width:580px) {
  button, a { min-height:36px; display:inline-flex; align-items:center; }
}
</style>
