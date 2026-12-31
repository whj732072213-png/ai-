<template>
  <el-button plain type="primary" :disabled="disabled" @click="open">挑选历史设计</el-button>
  <el-dialog v-model="visible" append-to-body title="挑选历史设计" width="min(720px,96vw)" top="4vh"
    :close-on-click-modal="false" destroy-on-close class="design-dialog">
    <div class="picker">
      <div class="bar">
        <button type="button" v-for="(name,k) in designKinds" :key="k" :aria-pressed="kind===k" @click="switchKind(k)">{{name}}</button>
      </div>
      <div class="bar">
        <el-input aria-label="查找历史设计" placeholder="输入标题或编号" maxlength="160" clearable v-model="q" @keydown.enter.prevent="load(1)" @clear="load(1)" />
        <el-button @click="load(1)" :loading="loading">查找</el-button>
      </div>
      <small>仅本项目。{{kind==="case"?"需求、测试点和功能用例均需审核通过，依据和预期须有效。可从用例详情回到来源测试点。":"只取行为与预期。" }}请核对本版适用条件。</small>
      <div class="choices" ref="list">
        <div role="alert" v-if="error">{{error}} <el-button link type="primary" @click="load(1)">重试</el-button></div>
        <template v-if="results">
          <article v-for="g in results.groups" :key="g.id">
            <strong>{{g.title}}</strong>
            <small>{{designKinds[kind]}}编号 {{g.id}} · 第 {{g.revision}} 版 · {{g.description}}</small>
            <label v-for="item in g.items" :key="item.origin.position" :class="{on:selected(item)}">
              <input type="checkbox" :aria-label="'引用 '+kind+' '+g.id+' 第 '+item.origin.position+' 项'"
                :checked="selected(item)" :disabled="!!blocked(item)" @change="toggle(item)" />
              <span>{{item.label}}<small v-if="item.expected">预期　{{item.expected}}</small><small class="warning" v-if="blocked(item)">{{blocked(item)}}</small></span>
            </label>
          </article>
          <div v-if="!results.groups.length">本页没有可引用的{{designKinds[kind]}}。可切换来源或调整关键词。</div>
          <small v-if="results.hidden">本页有 {{results.hidden}} 份设计因依据失效、缺少预期或内容需复核而隐藏。</small>
          <div class="bar" v-if="results.page>1 || results.more">
            <el-button :disabled="results.page===1" @click="load(results.page-1)">上一页</el-button>
            第 {{results.page}} 页
            <el-button :disabled="!results.more" @click="load(results.page+1)">下一页</el-button>
          </div>
        </template>
        <span v-if="loading" role="status">正在读取…</span>
      </div>
      <details v-if="chosen.length">
        <summary>已选 {{chosen.length}} 项，切换来源或翻页会保留</summary>
        <div v-for="(item,i) in chosen" :key="referenceKey(item.origin)">{{item.label}} · {{sourceText(item.origin)}}
          <el-button link type="primary" @click="chosen.splice(i,1)">取消引用</el-button></div>
      </details>
      <div role="alert" v-if="merged.error">{{merged.error}}</div>
    </div>
    <template #footer>
      <el-button @click="visible=false">取消</el-button>
      <el-button type="primary" :disabled="!chosen.length || !merged.items || disabled" @click="append">追加 {{chosen.length}} 项</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed,ref,watch } from "vue";
import {searchDesigns,type Behavior,type DesignKind,type DesignResults,type Selection} from "@/api/worksheets";
import {designKinds,mergeDesigns,referenceKey,sourceText} from "@/utils/worksheet";

const props=defineProps<{projectId:number;items:Behavior[];disabled:boolean}>();
const emit=defineEmits<{append:[Behavior[]]}>();
const kind=ref<DesignKind>("preparation");
const visible=ref(false),loading=ref(false),error=ref(""),q=ref("");
const results=ref<DesignResults>();
const chosen=ref<Selection[]>([]);
const list=ref<HTMLDivElement>();
const merged=computed(()=>mergeDesigns(props.items,chosen.value));
const selected=(item:Selection)=>chosen.value.some(i=>referenceKey(i.origin)===referenceKey(item.origin));
const blocked=(item:Selection)=>item.blocked || (selected(item)?"":mergeDesigns(merged.value.items||props.items,[item]).error);
function toggle(item:Selection){
  if(selected(item))chosen.value=chosen.value.filter(i=>referenceKey(i.origin)!==referenceKey(item.origin));
  else if(!blocked(item))chosen.value.push(item);
}
let seq=0;
function switchKind(value:DesignKind){
  kind.value=value;q.value="";load(1);
}
function open(){
  chosen.value=[];visible.value=true;switchKind("preparation");
}
function append(){
  if(merged.value.items && chosen.value.length && !props.disabled){
    emit("append",merged.value.items);visible.value=false;
  }
}
watch(()=>props.projectId,()=>{visible.value=false;chosen.value=[];++seq;});
watch(q,()=>{results.value=undefined;loading.value=false;error.value="";++seq;},{flush:"sync"});
async function load(page:number){
  const rev=++seq;
  results.value=undefined;loading.value=true;error.value="";
  try{
    const data=await searchDesigns(props.projectId,kind.value,q.value.trim(),page);
    if(seq!==rev)return;
    if(data.project_id!==props.projectId || data.kind!==kind.value || data.page!==page ||
      !data.groups.every(g=>g.items.every((i,n)=>i.origin.kind===kind.value && i.origin.id===g.id &&
      i.origin.position===n+1 && i.origin.revision===g.revision && /^[a-f0-9]{64}$/.test(i.origin.token||""))))throw Error();
    results.value=data;
    list.value?.scrollTo(0,0);
  }catch{
    if(seq===rev)error.value="未能查到可信来源，已选内容仍保留。";
  }finally{if(seq===rev)loading.value=false;}
}
</script>

<style scoped>
.picker,.choices,article,details {display:grid;gap:10px;min-width:0;overflow-wrap:anywhere;line-height:1.55}
.bar {display:flex;gap:8px;align-items:center}
.bar .el-input {flex:1;min-width:0}
.bar button:not(.el-button){font:inherit;border:1px solid var(--app-border);border-radius:6px;padding:6px 9px;background:var(--app-card-bg);color:inherit;cursor:pointer}
.bar button[aria-pressed=true],label.on {border-color:var(--app-brand);background:var(--app-info-surface);color:var(--app-brand)}
.choices {max-height:42dvh;overflow:auto;align-content:start}
article {padding-top:10px;border-top:1px solid var(--app-border);gap:4px}
label {display:flex;align-items:flex-start;background:var(--app-fill);padding:10px;cursor:pointer;border:1px solid transparent;border-radius:6px;gap:6px}
input {width:16px;height:16px;flex-shrink:0}
small {display:block;white-space:pre-wrap;color:var(--app-text-secondary);font-size:13px}
details {max-height:12dvh;overflow:auto}
summary {cursor:pointer;color:var(--app-brand)}
.warning,[role=alert] {color:var(--app-warning-text)}
:global(.design-dialog){max-height:92dvh;overflow:auto}
</style>
