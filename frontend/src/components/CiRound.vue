<template>
  <div class="ci-round" :class="round.status">
    <div><b>{{label}} · 第 {{round.attempt}} 次 · {{statuses[round.status]}}</b></div>
    <div>申报通过 {{round.passed}} / {{total}} 项</div>
    <template v-for="(name,key) in statusGroups" :key="key">
      <div v-if="round[key].length" class="issues">
        <span>{{name}} {{round[key].length}} 项</span>
        <el-button link type="primary" v-for="id in round[key].slice(0,6)" :key="id"
          :aria-label="label+'定位接口 '+id" @click="emit('locate',id)">{{names.get(id)}} · 用例 {{id}}</el-button>
        <details v-if="round[key].length>6">
          <summary>查看全部编号</summary>
          {{round[key].join("、")}}
        </details>
      </div>
    </template>
  </div>
</template>
<script setup lang="ts">
import type {Round} from "@/api/ci";
import {statusGroups,statuses} from "@/utils/ciHandoff";
defineProps<{round:Round;total:number;label:string;names:Map<number,string>}>();
const emit=defineEmits<{locate:[number]}>();
</script>
<style scoped>
.ci-round {padding:10px 12px;border:1px solid var(--app-border);border-radius:6px;font-size:13px;line-height:1.7}
.ci-round.failed b,.ci-round.incomplete b {color:var(--app-danger-text)}
.issues {display:flex;align-items:center;gap:4px 9px;flex-wrap:wrap}
.issues .el-button {margin:0;max-width:100%;white-space:normal;text-align:left;line-height:1.5;height:auto}
summary {cursor:pointer}
</style>
