<template>
  <article class="option" :class="{chosen:choice}">
    <div class="line">
      <span class="badge" :class="row.action">{{row.action==='review'?'待核对':'建议'+decisionNames[row.action]}}</span>
      <b>{{row.label}}</b>
    </div>
    <small v-if="row.case_id">
      功能用例 {{row.case_id}} · 第 {{row.version}} 版 · {{reviewLabel(row.status)}}
      <span v-if="row.protected"> · 原用例受保护</span>
    </small>
    <small v-else-if="row.position">准备单场景 {{row.position}}</small>
    <small v-else-if="row.kind==='rule'">旧版原句，尚无对应设计</small>
    <small v-if="row.adopted" class="accepted">已采纳 · {{decisionNames[row.adopted]}}</small>
    <p v-if="row.expected"><span>{{row.kind==='new'?'本版草稿':'原预期'}}　</span>{{row.expected}}</p>
    <p class="muted">{{row.reason}}</p>
    <p v-if="row.target_expected && !row.adopted" class="muted">选择修改将更新本版场景 {{row.target_position}}，该场景当前预期为「{{row.target_expected}}」。</p>
    <template v-if="!readonly && (!row.adopted || canFollowUp)">
      <div class="line actions">
        <button v-for="action in allowed" :key="action" type="button"
          :aria-pressed="choice?.action===action" @click="choose(action)">
          {{choice?.action===action?'✓ ':''}}{{decisionNames[action]}}
        </button>
        <small v-if="choice">再点一次取消</small>
      </div>
      <div v-if="choice && ['edit','add'].includes(choice.action)" class="proposal">
        <label v-if="!choice.write_case">场景标题
          <el-input v-model="choice.label" type="textarea" autosize maxlength="160" aria-label="场景标题" />
        </label>
        <label>采纳后的预期
          <el-input v-model="choice.expected" type="textarea" autosize maxlength="1000" aria-label="采纳后的预期" />
        </label>
        <el-checkbox v-if="row.can_edit_case" v-model="choice.write_case" @change="useCaseName">
          同时更新用例 {{row.case_id}} 的预期，生成第 {{row.version+1}} 版待复核
        </el-checkbox>
        <small v-else>仅写入当前准备单，原用例不变。</small>
      </div>
      <label v-else-if="choice?.action==='retire'" class="proposal">
        停用原因 · 仅本版不采用，历史用例不变
        <el-input v-model="choice.reason" maxlength="300" type="textarea" autosize aria-label="停用原因" />
      </label>
      <p v-else-if="!choice && row.proposed && row.proposed!==row.expected" class="suggested"><span>建议预期　</span>{{row.proposed}}</p>
    </template>
  </article>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { decisionNames, type Decision, type ImpactRow, type Selection } from "@/api/preparation";
import { selectImpact } from "@/utils/impactChoice";
import { reviewLabel } from "@/utils/labels";

const props=defineProps<{row:ImpactRow;readonly:boolean}>();
const choice=defineModel<Selection>();
const canFollowUp=computed(()=>props.row.can_edit_case && !!props.row.target_position && !!props.row.adopted);
const allowed=computed<Decision[]>(()=>canFollowUp.value?["edit"]:props.row.kind==="new"?["add"]:["keep","edit","retire"]);
function choose(action:Decision) {
  choice.value=choice.value?.action===action?undefined:selectImpact(props.row,action);
  if(choice.value && canFollowUp.value)choice.value.expected=props.row.target_expected;
}
function useCaseName() {
  if(choice.value?.write_case)choice.value.label=props.row.label;
}
</script>

<style scoped>
.option {padding:14px;border:1px solid var(--app-border);border-radius:10px;margin:12px 0;overflow-wrap:anywhere}
.accepted {color:var(--app-success-text);font-weight:600}
.chosen {border-color:var(--app-brand)}
.line {display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.line b {flex:1;min-width:124px}
.badge {background:var(--app-fill);border-radius:5px;font-size:12px;padding:2px 6px}
.edit,.retire {color:var(--app-warning-text);background:var(--el-color-warning-light-9)}
.add,.keep {color:var(--app-success-text);background:var(--el-color-success-light-9)}
p {white-space:pre-wrap;margin:8px 0}
p span,.muted,small {color:var(--app-text-secondary);font-size:13px}
.actions {margin:10px 0 0}
button {font:inherit;color:var(--app-brand);border:1px solid var(--app-border);border-radius:6px;padding:5px 13px;background:var(--app-card-bg);cursor:pointer}
button[aria-pressed=true],button:hover {background:var(--el-color-primary-light-9);border-color:var(--app-brand)}
.proposal,.proposal label:not(.el-checkbox) {display:grid;gap:6px;margin-top:8px;min-width:0;grid-template-columns:minmax(0,1fr)}
.proposal label:not(.el-checkbox) {margin:0}
.suggested {background:var(--app-fill);padding:8px 10px;margin-bottom:0;border-radius:6px}
:deep(.el-checkbox) {white-space:normal;height:auto;margin:4px 0}
:deep(.el-checkbox__label) {line-height:1.55}
</style>
