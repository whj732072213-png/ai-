<template>
  <section class="fixture-detail">
    <div class="header">
      <h3>{{batch.title}}</h3><span class="badge" :class="batch.status">{{batch.verified?batchStates[batch.status]:"清单异常"}}</span>
    </div>
    <p v-if="batch.source_title">{{batch.source_title}}</p>
    <p class="meta">需求 {{batch.preparation_id}} · 批次 {{batch.id}} · 第 {{batch.revision}} 次记录 ·
      <b>剩余 {{batch.count}} 条</b></p>
    <p v-if="batch.warning" class="notice" role="alert">{{batch.warning}}</p>
    <p v-else-if="batch.status==='cleaned'" class="cleared" role="status">已回查本批活动样本为零。下载过的副本需自行管理。</p>
    <p v-else-if="batch.reused">已找回上一次的样本，保留原状态。</p>
    <p v-if="batch.exclusive && batch.status!=='cleaned'" class="notice">
      本机脚本独占中。脚本退出会自动清理。仅在意外终止后回收。
      <el-button v-if="batch.verified" link type="danger" :disabled="busy" @click="emit('abandoned')">处理遗留批次</el-button>
    </p>
    <div v-if="actions.length" class="actions">
      <el-button type="primary" v-if="actions.includes('exercise')" :disabled="busy" @click="run('exercise')">
        {{batch.status==="changed"?"重放同一事件":batch.action_label}}
      </el-button>
      <el-button v-if="actions.includes('restore')" :type="batch.status==='interrupted'?'primary':'default'"
        :disabled="busy" @click="run('restore')">恢复初态</el-button>
      <el-button v-if="actions.includes('exercise_clean')" :disabled="busy" @click="run('exercise_clean')">
        {{batch.status==="ready"?"模拟并清理":"复位复测并清理"}}
      </el-button>
      <el-button plain type="danger" :disabled="busy" @click="run('cleanup')">仅清理本批</el-button>
    </div>
    <div v-if="batch.delta.length" class="diff" aria-label="与初态的区别">
      <b>相对初态 · {{changedRows}} 条变化，{{batch.count-changedRows}} 条未变</b>
      <div v-for="item in batch.delta" :key="item.id+item.field">{{item.id}}　{{batch.fields[item.field]}}
        {{item.before||item.before===0?item.before:"空"}} → <strong>{{item.after}}</strong></div>
    </div>
    <div v-if="batch.rows.length" class="samples">
      <article v-for="row in batch.rows" :key="row.id" :class="{changed:changed.has(row.id)}">
        <strong>{{row.role}}</strong> <small>{{row.id}}</small>
        <dl>
          <div v-for="(value,field) in row.fields" :key="field">
            <dt>{{batch.fields[field]||field}}</dt><dd>{{value===""?"无":value}}</dd>
          </div>
        </dl>
      </article>
    </div>
    <div class="actions" v-if="batch.can_use && !batch.exclusive">
      <el-button v-if="batch.status!=='interrupted'" :disabled="busy" @click="emit('download')">下载样本 JSON</el-button>
      <el-button v-if="actions.includes('interrupt')" link type="primary" :disabled="busy" @click="run('interrupt')">模拟中断</el-button>
    </div>
    <p v-if="actions.includes('interrupt')" class="meta">模拟中断会保留中间状态，方便演练恢复。关闭窗口后可在「数据记录」找回。</p>
    <details :open="batch.status==='cleaned' || batch.status==='interrupted'" class="trail">
      <summary>准备、复测与清理记录（{{batch.revision}}）</summary>
      <small v-if="batch.revision>batch.events.length">显示最近 30 次和首次中断。</small>
      <div v-for="event in [...batch.events].reverse()" :key="event.revision" class="event">
        <div><strong>{{event.label}}</strong> · 剩余 {{event.remaining}} 条　<small>{{formatDateTime(event.time)}}</small></div>
        <span>{{event.note}}</span>
      </div>
    </details>
  </section>
</template>
<script setup lang="ts">
import {computed} from "vue";
import type {Detail, FixtureAction} from "@/api/fixtures";
import {available,batchStates} from "@/utils/fixture";
import {formatDateTime} from "@/utils/datetime";

const props=defineProps<{batch:Detail;busy:boolean}>();
const emit=defineEmits<{run:[action:FixtureAction];download:[];abandoned:[]}>();
const actions=computed(()=>available(props.batch));
const changed=computed(()=>new Set(props.batch.delta.map(item=>item.id)));
const changedRows=computed(()=>changed.value.size);
function run(action:FixtureAction){if(actions.value.includes(action))emit("run",action);}
</script>
<style scoped>
.header,.actions{display:flex;align-items:center;flex-wrap:wrap;gap:9px}
.header {justify-content:space-between}
h3{font-size:18px;margin:0}
.meta b{white-space:nowrap}
p{margin:6px 0;line-height:1.6}
.meta,small,dt,.event span {font-size:13px;color:var(--app-text-secondary)}
.badge {padding:4px 9px;border-radius:5px;font-weight:600;background:var(--app-fill)}
.badge.ready,.cleared,.badge.cleaned {color:var(--app-success-text)}
.badge.interrupted,.notice {color:var(--app-warning-text)}
.actions{margin:14px 0}
.actions .el-button{margin:0}
.samples {display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr))}
article,.diff {border:1px solid var(--app-border);padding:12px;border-radius:10px;min-width:0}
article>small{float:right}
.diff,.changed{border-color:var(--el-color-primary-light-5)}
.diff {line-height:1.7;margin:14px 0;background:var(--el-color-primary-light-9);font-size:13px}
dl{display:grid;gap:5px;margin:10px 0 0}
dl div {display:flex;gap:12px;justify-content:space-between}
dd{margin:0;text-align:right;font-variant-numeric:tabular-nums}
.trail {margin:18px 0}
summary {cursor:pointer;color:var(--app-brand);font-weight:500}
.event {border-bottom:1px solid var(--app-border);padding:10px 0;line-height:1.7}
@media(max-width:530px){
  .actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
  .actions .el-button{padding-inline:3px;font-size:13px}
}
</style>
