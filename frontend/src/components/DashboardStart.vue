<template>
  <section class="start" aria-label="开始测试设计">
    <div class="opening">
      <div class="intro">
        <div class="kicker"><EditPen aria-hidden="true" /> 测试设计</div>
        <h2>从一条需求开始</h2>
        <p>粘贴几句话，先看输入、操作步骤和预期结果。没有写清的条件会列为待确认问题。</p>
        <div class="primary-actions">
          <button type="button" class="start-primary" @click="emit('open',draftPath)">
            <EditPen aria-hidden="true"/>粘贴需求
          </button>
          <button v-if="upload" type="button" class="upload" @click="emit('open',upload.route)">
            <Upload aria-hidden="true"/>{{ upload.label }}
          </button>
        </div>
        <p class="privacy">默认仅在本机起草，保存时再选项目。</p>
      </div>

      <aside class="sample" aria-label="测试准备单示例">
        <div class="sample-title">
          <strong>示例 · 审批金额</strong>
          <button type="button" class="link" @click="emit('open',examplePath)">试用示例<ArrowRight aria-hidden="true"/></button>
        </div>
        <p>{{exampleRequirement}}</p>
        <table>
          <thead><tr><th scope="col">报销金额</th><th scope="col">预期结果</th></tr></thead>
          <tbody>
            <tr><td>499.99 元</td><td>无需经理审批</td></tr>
            <tr class="edge"><td>500.00 元 <small>等值</small></td><td>无需经理审批</td></tr>
            <tr><td>500.01 元</td><td>需经理审批</td></tr>
          </tbody>
        </table>
      </aside>
    </div>

    <div class="launch">
      <div class="launch-head">
        <strong>常用入口</strong>
        <button class="link" type="button" @click="emit('overview')">查看完整工作台<ArrowRight aria-hidden="true"/></button>
      </div>
      <div class="launch-list">
        <button v-for="item in shortcuts" :key="item.key" type="button" class="quick" :aria-label="item.title"
          @click="emit('open',item.route)">
          <component :is="item.icon" aria-hidden="true" />{{item.label}}
        </button>
      </div>
      <p v-if="needsKey" class="ai-alert">
        <span>尚未配置 AI 模型。「AI 需求分析」仍可在本机起草准备单。</span>
        <button type="button" class="link" aria-label="去「AI 配置」填写 API Key" @click="emit('open','/ai-config')">去配置</button>
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { ArrowRight, EditPen, Upload } from "@element-plus/icons-vue";
import { draftPath, examplePath, exampleRequirement, type LaunchItem } from "@/utils/dashboardStart";

const props=defineProps<{links:LaunchItem[];needsKey:boolean}>();
const emit=defineEmits<{open:[path:string];overview:[]}>();
const upload=computed(()=>props.links.find(item=>item.key==="upload"));
const shortcuts=computed(()=>props.links.filter(item=>item.key!=="upload"));
</script>

<style scoped>
.start {display:grid;gap:16px;margin:12px 0 18px;font-size:14px;line-height:1.65;color:var(--app-text-primary)}
.opening,.launch {border:1px solid var(--app-border);border-radius:14px;background:var(--app-card-bg)}
.opening {display:grid;grid-template-columns:1.1fr 1fr;gap:clamp(22px,4vw,74px);align-items:center;padding:clamp(26px,3.6vw,60px)}
.intro {max-width:480px}
.kicker,.primary-actions,.sample-title,.launch-head,.ai-alert,.start button {display:flex;align-items:center}
.kicker {color:var(--app-brand);font-weight:600;gap:7px}
h2 {margin:11px 0 10px;font-size:clamp(24px,2.6vw,34px);line-height:1.32}
p {margin:0;color:var(--app-text-secondary)}
.intro>p:not(.privacy) {font-size:16px;line-height:1.8}
.primary-actions {gap:12px;margin-top:24px;flex-wrap:wrap}
.start button {font:inherit;line-height:1.5;cursor:pointer;justify-content:center;gap:7px;
  border:1px solid var(--app-border);border-radius:8px;padding:9px 17px;background:var(--app-card-bg);
  color:var(--app-text-primary);font-weight:550;min-height:44px}
.start button:hover {color:var(--app-brand);border-color:var(--app-brand)}
.start button:focus-visible {outline:2px solid var(--app-brand);outline-offset:3px}
.start svg,.start :deep(svg) {width:18px;height:18px;flex:none}
.start .start-primary {background:var(--app-brand);color:var(--app-on-primary,#fff);border-color:var(--app-brand)}
.start .start-primary:hover {background:var(--el-color-primary-dark-2);color:white}
.start .link {padding:0;border:0;background:none;color:var(--app-brand);min-height:36px;gap:3px;font-size:13px}
.start .link:hover {text-decoration:underline}
.link svg {width:13px;height:13px}
.privacy,.ai-alert {font-size:13px}
.privacy {margin-top:10px}
.sample {padding:16px 20px 20px;background:var(--app-fill);border-radius:11px}
.sample-title,.launch-head {justify-content:space-between;gap:5px;flex-wrap:wrap}
.sample-title strong,.launch-head strong {font-size:16px}
.sample p {margin:6px 0 14px}
table {background:var(--app-card-bg);border-spacing:0;width:100%;border-radius:8px;border:1px solid var(--app-border);font-variant-numeric:tabular-nums}
td,th {padding:7px 14px;text-align:left;line-height:1.55}
th {color:var(--app-text-secondary);font-weight:500;font-size:13px}
td {border-top:1px solid var(--app-border)}
.edge {background:var(--el-color-primary-light-9);color:var(--app-brand);font-weight:600}
.edge small {font-weight:500;margin-left:3px}
.launch {padding:16px 24px}
.launch-list {display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:9px 0}
.start .quick {min-height:50px}
.start .quick :deep(svg) {color:var(--app-brand)}
.ai-alert {gap:2px 10px;flex-wrap:wrap;margin:10px 0 0}
@media(max-width:1050px) {
  .opening {grid-template-columns:1fr 1fr;gap:20px;padding:22px}
  .start button:not(.link) {padding-inline:10px}
  .sample {padding:10px 14px 14px}
}
@media(max-width:900px) {
  .opening {grid-template-columns:1fr}
  .intro {max-width:none}
  .launch-list {grid-template-columns:1fr 1fr}
  .launch {padding:12px 16px}
}
@media(max-width:540px) {
  .start {margin:7px 0 10px;gap:10px}
  .opening {padding:15px;gap:14px}
  .kicker,.privacy,.ai-alert {font-size:12px}
  h2 {margin:5px 0}
  .intro>p:not(.privacy) {font-size:14px;line-height:1.6}
  .primary-actions {margin-top:13px;gap:8px}
  .primary-actions button {flex:1}
  .privacy {margin-top:7px}
  .sample {padding:6px 10px 11px}
  .sample p {margin:1px 0 8px;font-size:13px}
  td,th {padding:6px 8px;font-size:13px}
  .sample-title strong,.launch-head strong {font-size:14px}
  .launch-list {gap:7px}
  .start .quick {font-size:13px;min-height:42px;white-space:normal}
  .start .link {min-height:40px}
}
</style>
