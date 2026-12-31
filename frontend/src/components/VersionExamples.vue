<template>
  <section class="compare" aria-label="同一输入的新旧对照">
    <strong>同一输入，新旧条件对照</strong>
    <p>对照条件本身，{{supplement?"补充是否优先仍待确认。":""}}实际执行结果需另行核验。</p>
    <details v-for="(pair,i) in pairs" :key="i" :open="i===0">
      <summary>{{pair.old}} → {{pair.new}}</summary>
      <table>
        <thead><tr><th>对照输入</th><th>旧条件</th><th>新条件</th></tr></thead>
        <tbody>
          <tr v-for="sample in pair.samples" :key="sample.input" :class="{flip:sample.changed}">
            <th scope="row">{{sample.input}}</th>
            <td>{{sample.old}}</td><td>{{sample.new}}<b v-if="sample.changed"> · 变化</b></td>
          </tr>
        </tbody>
      </table>
    </details>
  </section>
</template>
<script setup lang="ts">
import type { Comparison } from "@/api/preparation";
defineProps<{pairs:Comparison[];supplement:boolean}>();
</script>
<style scoped>
.compare {background:var(--app-card-bg);border-radius:8px;padding:12px;margin:12px 0}
p {font-size:13px;line-height:1.6;color:var(--app-text-secondary);margin:4px 0}
summary {font-weight:500;color:var(--app-brand);margin:5px 0;cursor:pointer}
table {width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;line-height:1.5}
th,td {padding:6px;border-bottom:1px solid var(--app-border);overflow-wrap:anywhere;text-align:left}
.flip {background:var(--el-color-warning-light-9);font-weight:600}
.flip b {color:var(--app-warning-text);white-space:nowrap}
@media(max-width:440px){.compare{padding:8px}th,td{padding:5px 3px}th:first-child{width:26%}}
</style>
