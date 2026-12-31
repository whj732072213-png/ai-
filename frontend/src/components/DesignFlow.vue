<template>
  <section class="design-flow" aria-label="测试设计进度">
    <div class="flow-track">
      <nav aria-label="测试设计步骤">
        <template v-for="([key, name], index) in stages" :key="key">
          <i v-if="index" aria-hidden="true"></i>
          <span v-if="key===stage" class="stage current" aria-current="step">
            <b>{{ index+1 }}</b>{{ name }}
          </span>
          <router-link v-else-if="targets[key] && !disabled" :to="targets[key]!" class="stage">
            <b>{{ index+1 }}</b>{{ name }}
          </router-link>
          <span v-else class="stage unavailable" :title="scope.apiDocument && key==='requirements' ? '接口文档无需拆分需求' : undefined">
            <b>{{ index+1 }}</b>{{ name }}
          </span>
        </template>
      </nav>
      <div v-if="trail" class="trail" :title="trail">{{ trail }}</div>
    </div>
    <div class="flow-task">
      <div class="flow-message">
        <div class="flow-next" aria-live="polite"><strong>下一步</strong><span>{{ advice }}</span></div>
        <div class="flow-stats" v-if="!loading && queue && total">
          <span>{{ total > count ? '本页' : '当前范围' }}</span>
          <span>可复核 <b>{{ queue.ready.length }}</b></span>
          <span>已通过 <b>{{ queue.approved.length }}</b></span>
          <button v-if="queue.paused.length" class="paused" type="button" :aria-expanded="showPaused"
            @click="showPaused=!showPaused">需处理 {{ queue.paused.length }} {{ showPaused?'收起':'展开' }}</button>
          <span v-if="total > count">共 {{ total }} 条</span>
        </div>
        <details v-if="result" class="result" :class="{attention:!!result.notice}">
          <summary>{{ result.summary }}{{ result.notice ? ' · '+result.notice : '' }}</summary>
          <div>{{ result.detail || "仅为设计草稿，尚未执行。请核对每条记录。" }}</div>
        </details>
        <slot name="note" />
      </div>
      <div v-if="$slots.default" class="flow-cta"><slot /></div>
    </div>
    <div v-if="showPaused && queue?.paused.length && !loading" class="flow-paused">
      <p>以下记录不会自动打开。核对来源、处理冲突或恢复后，再由你复核。</p>
      <button v-for="row in queue.paused" :key="row.id" type="button" @click="emit('inspect', row.id)">
        <span>{{ row.title || row.name }} · 编号 {{ row.id }}</span>
        <span>{{ row.stale ? '已失效' : row.approval_blocker || '需核对冲突' }} ›</span>
      </button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useDesignNavigation } from "@/composables/useDesignNavigation";
import type { DesignResult } from "@/utils/designResult";
import { designPath, stages, type DesignScope, type Stage } from "@/utils/designFlow";

type Paused = { id:number; title?:string; name?:string; stale?:boolean; approval_blocker?:string };
const props=withDefaults(defineProps<{
  stage:Stage;
  result?:DesignResult;
  projectLabel?:string;
  scope:DesignScope;
  context?:string;
  advice:string;
  disabled?:boolean;
  loading?:boolean;
  queue?:{ ready:unknown[]; approved:unknown[]; paused:Paused[] };
  total?:number;
  count?:number;
}>(),{total:0,count:0});
const emit=defineEmits<{inspect:[id:number]}>();
const showPaused=ref(false);
useDesignNavigation(props);
watch(()=>props.queue,()=>{ showPaused.value=false; });
const targets=computed(()=>Object.fromEntries(stages.map(([key])=>[key,designPath(key,props.scope)])));
const trail=computed(()=>{
  const {document,apiDocument,requirements,points}=props.scope;
  return [
    props.projectLabel && props.context!==props.projectLabel ? props.projectLabel : "",
    apiDocument ? "接口文档 "+apiDocument : document ? "文档 "+document : "",
    requirements?.length===1 ? "需求 "+requirements[0] : requirements?.length ? requirements.length+" 条需求" : "",
    (props.stage==="requirements" || props.stage==="documents") && points?.length ? "保留 "+points.length+" 个测试点" : "",
    props.context,
  ].filter(Boolean).join(" / ");
});
</script>

<style scoped>
.design-flow {
  border:1px solid #d6e2f4; background:#fff; border-radius:12px; margin-bottom:14px;
  text-align:left; color:var(--app-text-primary); font-size:14px; line-height:1.5;
}
.flow-track,.flow-task,.flow-stats,.flow-cta,nav,.stage,.flow-next { display:flex; align-items:center; }
.flow-track,.flow-task { justify-content:space-between; gap:12px 24px; padding:12px 18px; }
.flow-track { border-bottom:1px solid #e5ecf6; }
nav { gap:10px; }
.stage { gap:7px; flex-shrink:0; text-decoration:none; font-weight:500; color:#48586e; padding:3px 0; }
.stage b { width:23px; line-height:23px; font-size:13px; text-align:center; background:#edf1f7; border-radius:50%; }
a.stage:hover,.current { color:var(--el-color-primary); }
a.stage:hover { text-decoration:underline; text-underline-offset:4px; }
.current { font-weight:650; }
.current b { color:white; background:var(--el-color-primary); }
.unavailable { color:#707c8c; }
nav i { width:clamp(16px,3.1vw,48px); height:1px; background:#d5dfed; }
.trail { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; font-size:13px; color:#52637b; }
.flow-task { border-radius:0 0 12px 12px; background:#f6f9ff; flex-wrap:wrap; }
.result { color:#52637b; font-size:13px; margin-top:5px; }
.result summary { cursor:pointer; }
.result.attention { color:#955016; }
.result div { line-height:1.6; padding-block:6px; }
.flow-message { min-width:0; flex:1 1 260px; overflow-wrap:anywhere; }
.flow-next { align-items:baseline; gap:10px; }
.flow-next strong { flex-shrink:0; color:#1d55b8; font-size:13px; }
.flow-next span { font-weight:550; text-wrap:balance; }
.flow-stats,.flow-cta { flex-wrap:wrap; gap:6px 14px; }
.flow-cta:empty { display:none; }
.flow-cta :deep(.el-button) { margin:0; }
.flow-stats { font-size:13px; color:#53647a; margin-top:4px; gap:3px 14px; }
.flow-stats b { font-variant-numeric:tabular-nums; color:#263a52; }
.paused, .flow-paused button { font:inherit; background:none; cursor:pointer; border:0; padding:0; color:#99500c; }
.paused:hover,.flow-paused button:hover { text-decoration:underline; }
.flow-paused { font-size:13px; padding:12px 18px; max-height:240px; overflow:auto; }
.flow-paused p { margin:0 0 10px; color:var(--app-text-secondary); }
.flow-paused button { width:100%; display:flex; justify-content:space-between; flex-wrap:wrap; text-align:left; gap:4px 12px; padding:8px 0; border-top:1px solid #edf1f7; overflow-wrap:anywhere; }
.flow-paused button span:first-child { color:#223758; }
@media (max-width:1100px) {
  .flow-track { flex-wrap:wrap; gap:5px; }
  .trail { max-width:100%; }
}
@media (max-width:760px) {
  .design-flow { font-size:13px; margin-bottom:10px; }
  .flow-track,.flow-task { padding:9px 12px; gap:6px; }
  nav { width:100%; gap:4px; }
  nav i { flex:1; min-width:4px; }
  .stage { gap:4px; min-height:32px; }
  .stage b { width:19px; line-height:19px; font-size:12px; }
  .flow-stats,.flow-cta { gap:4px 10px; }
  .flow-stats,.trail { font-size:12px; }
  .trail { white-space:normal; overflow-wrap:anywhere; }
  .flow-message,.flow-cta { flex-basis:100%; }
  .flow-cta :deep(.el-button:not(.is-link)) { flex:1 0 auto; }
}
@media (max-width:360px) {
  nav { gap:3px; }
  .stage { gap:2px; }
  .stage b { width:16px; line-height:16px; }
  .flow-task,.flow-track { padding-inline:8px; }
}
</style>
