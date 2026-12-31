<template>
  <section v-if="row && !editing" :key="item.label" class="observation" role="group" :aria-label="'场景 '+number+' 的核对内容'">
    <div class="source">
      <span v-if="preview">原文第 {{ preview.line }} 行</span>
      <span v-else>{{ draft.read_only ? "已存内容" : "草稿内容" }} · 未执行</span>
      <button v-if="!draft.read_only" ref="editButton" type="button" :aria-label="'编辑观察方式 '+number" @click="edit">编辑观察方式</button>
    </div>
    <p v-if="row.outcome" class="decision"><b>本项判定</b>{{ row.outcome }}</p>
    <p v-if="row.question" class="question"><b>待确认</b>{{ row.question }}</p>
    <dl>
      <div v-for="([key,value],i) in row.inputs" :key="i"><dt>{{ key }}</dt><dd>{{ value }}</dd></div>
    </dl>
    <details>
      <summary>{{ preview ? "准备与核对步骤" : "核对步骤" }} · {{ row.steps.length }} 步</summary>
      <p v-if="preview">{{ preview.setup }}</p>
      <ol><li v-for="(step,i) in row.steps" :key="i">{{ step }}</li></ol>
      <details v-if="!preview">
        <summary>查看原始文字</summary>
        <p>{{ item.expected }}</p>
      </details>
    </details>
  </section>
  <div v-else class="manual">
    <div v-if="row && editing" class="source">
      <span>原始内容 · 改写后按编辑文字交付</span>
      <button type="button" :aria-label="'返回核对视图 '+number" @click="back">返回核对视图</button>
    </div>
    <el-input ref="box" v-model="item.expected" :aria-label="'观察方式 '+number" maxlength="1000"
      type="textarea" autosize aria-required="true" :aria-invalid="invalid" placeholder="观察方式与待核对的预期" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { Draft } from "@/api/preparation";
import { reviewScenario, savedObservation } from "@/utils/reviewNote";

const props=defineProps<{draft:Draft;item:Draft["sheet"]["scenarios"][number];number:number;invalid:boolean}>();
const preview=computed(()=>reviewScenario(props.draft,props.item));
const row=computed(()=>preview.value ?? savedObservation(props.draft,props.item));
const box=ref<{focus:()=>void}>();
const editing=ref(false);
const editButton=ref<HTMLButtonElement>();
watch(()=>props.item,()=>{editing.value=false;});
async function edit() {
  editing.value=true;
  await nextTick();
  box.value?.focus();
}
async function back() {
  editing.value=false;
  await nextTick();
  editButton.value?.focus();
}
</script>

<style scoped>
.observation,.manual {min-width:0;font-size:14px;line-height:1.55;overflow-wrap:anywhere}
.observation {border:1px solid var(--app-border);border-radius:7px;padding:6px 12px}
.source {display:flex;align-items:center;justify-content:space-between;gap:3px 8px;flex-wrap:wrap;color:var(--app-text-secondary);font-size:13px}
button,summary {color:var(--app-brand);font-size:13px;font-weight:550;cursor:pointer}
button {font-family:inherit;border:0;background:none;padding:5px 0}
button:hover,summary:hover {text-decoration:underline}
button:focus-visible,summary:focus-visible {outline:2px solid var(--app-brand);outline-offset:2px}
p {margin:4px 0;white-space:pre-wrap}
.decision,.question {font-weight:500}
.decision b,.question b {display:inline-block;margin-right:8px;font-size:13px;color:var(--app-brand)}
.question b {color:#865000}
dl {margin:7px 0 3px;padding:6px 9px;background:var(--app-fill);border-radius:5px;font-size:13px}
dl div {display:grid;grid-template-columns:minmax(4em,18%) minmax(0,1fr);gap:0 10px}
dl div + div {margin-top:3px}
dt {color:var(--app-text-secondary)}
dd {margin:0;white-space:pre-wrap;font-variant-numeric:tabular-nums}
summary {padding:6px 0}
ol {margin:6px 0;padding-left:22px}
li+li {margin-top:5px}
@media(max-width:540px) {
  .observation {padding:5px 9px}
  .source {gap:0 5px}
  summary,button {min-height:36px}
  summary {padding:9px 0}
  dl {padding:6px 7px}
  dl div {gap:0 6px;grid-template-columns:5.5em minmax(0,1fr)}
}
</style>
