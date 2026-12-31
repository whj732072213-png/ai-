<template>
  <section ref="container" aria-label="编排接口步骤" class="sequence-editor">
    <div class="tools">
      <strong>接口步骤 · {{ rows.length }}</strong>
      <span v-if="frozen" class="muted">已冻结清单，不能增删步骤</span>
      <span v-else-if="rows.length>=200" class="muted">已到 200 步上限</span>
      <el-button v-if="undoable" size="small" plain :disabled="disabled" @click="emit('undo')">撤销上一步</el-button>
      <el-button v-if="resettable" size="small" :disabled="disabled" @click="emit('reset')">恢复初始顺序</el-button>
      <span class="feedback" role="status">{{ message }}</span>
    </div>
    <el-table :data="rows" size="small" :max-height="narrow ? 460 : 360" class="sequence-steps" :show-header="false">
      <el-table-column min-width="180">
        <template #default="{ row }">
          <div class="step" tabindex="-1" role="group" :aria-label="'第 '+(row.index+1)+' 步，接口用例 #'+row.id"
            :data-sequence-index="row.index+1" :data-sequence-id="row.id">
            <div class="description">
              <span class="position">第 {{ row.index+1 }} 步</span>
              <b>{{ row.name }}</b> <span class="muted">#{{ row.id }}</span>
              <span v-if="row.writes" class="isolation">需隔离</span>
              <div v-for="name in row.dependencies" :key="name" class="dependency">{{ name }}</div>
              <div v-if="row.exports.length" class="muted">提取 {{ row.exports.join("、") }}</div>
            </div>
            <div v-if="moving===row.index" class="actions" @keydown.esc.stop.prevent="cancelMove">
              <label>移至第 <el-input v-model="target" size="small" inputmode="numeric" maxlength="3"
                aria-label="目标步号" :placeholder="'1–'+rows.length" @keydown.enter="!$event.isComposing && confirmMove()" /> 步</label>
              <el-button size="small" type="primary" :disabled="disabled" @click="confirmMove">确认移动</el-button>
              <el-button link @click="cancelMove">取消</el-button>
              <span class="problem" v-if="moveError" role="alert">{{ moveError }}</span>
            </div>
            <div v-else class="actions controls">
              <el-button size="small" :disabled="disabled || !row.index" @click="move(row.index,row.index-1)">上移</el-button>
              <el-button size="small" :disabled="disabled || row.index===rows.length-1" @click="move(row.index,row.index+1)">下移</el-button>
              <el-button size="small" :disabled="disabled || rows.length<2" @click="startMove(row.index)">移至</el-button>
              <el-button v-if="!frozen" size="small" :disabled="disabled || rows.length>=200"
                @click="emit('change',{kind:'repeat',index:row.index})">重复</el-button>
              <el-button v-if="!frozen" link :disabled="disabled || rows.length<2" @click="emit('change',{kind:'remove',index:row.index})">移除</el-button>
              <el-button type="primary" link :disabled="disabled" @click="emit('open',row.id)">编辑</el-button>
            </div>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from "vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import type { SequenceEdit, variableFlow } from "@/utils/apiCombinations";

const props=defineProps<{
  rows:ReturnType<typeof variableFlow>; disabled:boolean; frozen:boolean; resettable:boolean; undoable:boolean;
}>();
const emit=defineEmits<{ change:[edit:SequenceEdit]; undo:[]; reset:[]; open:[id:number] }>();
const narrow=useNarrowLayout();
const container=ref<HTMLElement>();
const moving=ref<number|null>(null);
const target=ref(""), moveError=ref(""), message=ref("");
function step(index:number) {
  return container.value?.querySelector<HTMLElement>('[data-sequence-index="'+(index+1)+'"]');
}
async function focusStep(index:number, note="") {
  moving.value=null;
  message.value=note;
  await nextTick();
  const node=step(index);
  node?.focus({preventScroll:true});
  node?.scrollIntoView({block:"nearest",inline:"nearest"});
}
function cancelMove() {
  if (moving.value!==null) void focusStep(moving.value);
}
async function startMove(index:number) {
  moving.value=index;
  target.value=String(index+1);
  moveError.value=message.value="";
  await nextTick();
  const input=step(index)?.querySelector("input");
  input?.focus();
  input?.select();
}
function move(index:number,to:number) {
  moving.value=null;
  emit("change",{kind:"move",index,to});
}
function confirmMove() {
  if (props.disabled || moving.value===null) return;
  const n=Number(target.value);
  if (!/^[1-9]\d*$/.test(target.value) || n>props.rows.length) {
    moveError.value="请输入 1 至 "+props.rows.length+" 的整数";
    step(moving.value)?.querySelector("input")?.select();
    return;
  }
  if (n===moving.value+1) return cancelMove();
  move(moving.value,n-1);
}
watch(()=>props.rows.map(row=>row.id).join(","),()=>{moving.value=null;message.value="";},{flush:"sync"});
// 撤销移除时，用例名和依赖可能晚于焦点返回。只对仍在操作的那一步修正滚动位置。
watch(()=>props.rows,()=>{
  const node=document.activeElement;
  if (node instanceof HTMLElement && node.hasAttribute("data-sequence-index") && container.value?.contains(node))
    node.scrollIntoView({block:"nearest",inline:"nearest"});
},{flush:"post"});
watch(()=>props.disabled, value=>{if (value) moving.value=null;});
defineExpose({focusStep});
</script>

<style scoped>
.tools,.actions{display:flex;align-items:center;flex-wrap:wrap;gap:6px 9px}
.tools{margin:10px 0}
.tools .el-button,.actions .el-button{margin-left:0}
.feedback{color:var(--app-text-secondary);font-size:13px}
.sequence-editor{min-width:0;scroll-margin-block-start:78px}
.sequence-steps{border-block:1px solid var(--app-border)}
.sequence-steps :deep(.cell){padding-inline:3px;overflow:visible}
.step{scroll-margin-block:76px 8px;display:flex;align-items:center;gap:8px 16px;flex-wrap:wrap;padding:7px 8px;border-radius:6px;line-height:1.55}
.step:focus{outline:2px solid var(--el-color-primary);outline-offset:-2px;background:var(--el-color-primary-light-9)}
.description{flex:1 1 245px;min-width:0;word-break:break-word;overflow-wrap:anywhere}
.position{color:var(--el-color-primary-dark-2);margin-right:10px;font-weight:600;white-space:nowrap}
.dependency{color:var(--app-text-secondary);font-size:13px}
.isolation{margin-left:8px;color:var(--app-warning-text)}
.actions{gap:6px 8px;max-width:100%}
.actions label{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.actions .el-input{width:76px}
.problem{color:var(--app-danger-text);flex:1 0 100%}
@media(max-width:720px){
  .step{padding:9px;font-size:14px}
  .description,.actions{flex:1 1 100%}
  .actions .el-button{font-size:13px;min-height:32px;padding:5px 8px}
  .actions .el-button.is-link{padding:4px}
  .tools{gap:6px}
  .feedback:not(:empty){flex:1 1 100%}
  .controls{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:5px}
  .controls .el-button{padding-inline:2px;min-height:36px}
}
@media(max-width:360px){
  .controls{grid-template-columns:repeat(3,minmax(0,1fr))}
}
</style>
