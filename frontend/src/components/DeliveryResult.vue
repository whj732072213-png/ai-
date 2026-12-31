<template>
  <section class="conclusion" aria-label="本次核对结果">
    <div class="between">
      <h3 :class="report.state" role="status">{{stateName[report.state]}}</h3>
      <span>核对于 {{displayTime(report.verified_at)}}</span>
    </div>
    <div class="totals">
      <button type="button" v-for="item in tabs" :key="item.key" :aria-pressed="filter===item.key"
        @click="choose(item.key)">{{item.label}}<strong>{{item.count}}</strong></button>
    </div>
    <p>一项业务行为的所有来源都通过才计入通过。结论仅用于复核，不能自动放行。</p>
    <details v-if="risks.length" :open="risks.length<6">
      <summary>风险和待办 · {{risks.length}} 条</summary>
      <ul><li v-for="(risk,i) in risks" :key="i">{{risk}}</li></ul>
    </details>
    <div class="actions">
      <el-button :disabled="busy" type="primary" @click="$emit('save','html')">下载可打印报告</el-button>
      <el-button :disabled="busy" @click="$emit('save','text')">复制报告</el-button>
      <el-button :disabled="busy" @click="$emit('save','todo')">复制补测清单</el-button>
    </div>
    <p>导出时重新核对完整范围，不受下方筛选限制。报告只包含摘要与编号。</p>
    <div class="between"><strong>逐项证据（{{rows.length}}）</strong>
      <el-input v-if="report.total>5" v-model="search" clearable aria-label="筛选报告证据" placeholder="行为名称、来源或编号" @input="page=1" />
    </div>
    <article v-for="(b,i) in shown" :key="i">
      <div class="title"><b :class="b.status">{{statusName[b.status]}}</b><strong>{{b.label}}</strong></div>
      <div v-for="m in b.members" :key="m.key" class="item">
        <div>{{sourceText(m)}}<span v-if="b.label!==m.label"> · {{m.label}}</span></div>
        <div><b :class="m.status">{{statusName[m.status]}}</b>　{{m.reason}}</div>
        <small v-if="referenceText(m)">{{referenceText(m)}}</small>
        <div class="actions">
          <router-link v-if="deliveryLink(plan,m)" :to="deliveryLink(plan,m)!">查看本次结果</router-link>
          <router-link v-if="(m.first_failure||m.interrupted_run) && (m.first_failure||m.interrupted_run)!==(m.execution_id||m.run_id) && deliveryLink(plan,m,true)"
            :to="deliveryLink(plan,m,true)!">查看首次失败或异常</router-link>
          <el-button v-if="m.kind==='manual'" link type="primary" :disabled="busy" @click="$emit('sheet')">查看核验单记录</el-button>
        </div>
      </div>
    </article>
    <p v-if="!rows.length">当前条件下没有行为，可切回全部或清空搜索。</p>
    <el-pagination v-if="rows.length>10" small :pager-count="5" :total="rows.length" :page-size="10"
      v-model:current-page="page" layout="prev,pager,next" />
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type {DeliveryPlan,DeliveryReport,Status} from "@/api/delivery";
import { deliveryLink,displayTime,sourceText,referenceText,statusName,stateName } from "@/utils/delivery";
const props=defineProps<{plan:DeliveryPlan;report:DeliveryReport;busy:boolean}>();
defineEmits<{save:[mode:"html"|"text"|"todo"];sheet:[]}>();
const page=ref(1),search=ref(""),filter=ref("");
const tabs=computed(()=>[{key:"",label:"全部",count:props.report.total},...Object.entries(statusName).map(([key,label])=>
  ({key,label,count:props.report.counts[key as Status]}))]);
const risks=computed(()=>[...props.report.blocks.map(v=>"阻断 · "+v),...props.report.gaps.map(v=>"待补证 · "+v),
  ...props.report.reviews.map(v=>"待复核 · "+v)]);
const rows=computed(()=>props.report.behaviors.filter(b=>(!filter.value || filter.value===b.status) &&
  [b.label,...b.members.map(m=>m.label+" "+sourceText(m)+" "+referenceText(m))].join(" ").toLowerCase().includes(search.value.trim().toLowerCase())));
const shown=computed(()=>rows.value.slice((page.value-1)*10,page.value*10));
watch(rows,()=>{if((page.value-1)*10>=rows.value.length)page.value=1;});
function choose(key:string){filter.value=key;page.value=1;}
</script>
<style scoped>
.conclusion{display:grid;gap:12px;min-width:0}
.between,.actions,.title{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px}
.between{justify-content:space-between}
.between .el-input{max-width:260px}
h3,p{margin:0}
h3{font-size:19px}
span,p,small{font-size:13px;color:var(--app-text-secondary)}
.totals{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}
.totals button{border-radius:8px;border:1px solid var(--el-border-color);background:var(--el-fill-color-blank);color:var(--app-text-primary);padding:8px 2px;cursor:pointer;font:inherit}
.totals button[aria-pressed=true]{background:var(--el-color-primary-light-9);color:var(--el-color-primary);border-color:var(--el-color-primary)}
.totals strong{display:block;font-size:19px;font-variant-numeric:tabular-nums}
.actions .el-button{margin:0}
.actions a{font-size:13px;color:var(--el-color-primary)}
article{border:1px solid var(--el-border-color);border-radius:8px;padding:12px}
.title{margin-bottom:6px;font-size:15px}
.item{padding-top:8px;border-top:1px solid var(--el-border-color-lighter);margin-top:8px}
summary{cursor:pointer;font-weight:600}
details{background:var(--el-fill-color-light);border-radius:8px;padding:10px 14px}
ul{margin:4px 0;padding-left:18px;max-height:190px;overflow:auto}
.failed,.blocked{color:var(--el-color-danger-dark-2)}
.review,.missing,.needs_review,.insufficient{color:var(--el-color-warning-dark-2)}
.passed,.covered{color:var(--el-color-success-dark-2)}
@media(max-width:520px){.totals{font-size:12px;gap:4px}.actions{gap:7px}.actions .el-button{padding:8px}}
</style>
