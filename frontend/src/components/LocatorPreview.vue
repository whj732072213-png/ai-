<template>
  <section class="locator-preview" aria-label="定位器修改预览">
    <p v-if="loading" role="status">正在核对原始失败、环境和场景版本…</p>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="checked && !error">
      <div class="line">
        <b>定位器预览 · 第 {{checked.step_index+1}} 步</b>
        <router-link :to="{path:'/e2e/runs',query:{...origin,id:checked.ref.run_id,project_id:checked.ref.project_id,
          scenario_id:checked.scenario_id,step_result:checked.ref.result_id}}">返回执行 #{{checked.ref.run_id}}</router-link>
      </div>
      <template v-if="!saved">
        <p>原目标　{{locatorText(checked.old)}}</p>
        <p>候选　{{locatorText(checked.target)}} · 隔离环境 #{{checked.environment_id}} 唯一可见</p>
        <p v-if="!applied">请确认两者指向同一业务控件。带入仅修改当前表单。保存后场景会升版并回到草稿，需重新审核才能执行。</p>
        <p v-if="applied" role="status">已带入第 {{checked.step_index+1}} 步，尚未保存。请核对原断言和清理步骤。</p>
        <div class="line">
          <el-button v-if="!applied" type="primary" :disabled="busy || loading || dirty" @click="verify(true)">带入未保存的编辑</el-button>
          <el-button v-else :disabled="busy || !canUndo" @click="$emit('undo')">撤销带入</el-button>
          <el-button link type="primary" :disabled="busy" @click="$emit('locate',checked.step_index)">定位到此步骤</el-button>
        </div>
        <p v-if="dirty && !applied">有其他未保存内容，不能覆盖。请先核对当前修改。</p>
        <p v-if="applied && !canUndo">带入后又有编辑，不能一键撤销，避免覆盖其他修改。</p>
      </template>
      <p v-else-if="saved==='target'" role="status">已保存为 v{{scene.current_version}} 草稿。请重新校验、探测和审核，再从套件执行前检查复测。</p>
      <p v-else role="status">已保存当前表单。原建议与保存结果不一致，请核对场景版本和实际目标。</p>
    </template>
  </section>
</template>
<script setup lang="ts">
import { computed,onUnmounted,ref,watch } from "vue";
import { useRoute } from "vue-router";
import { reviewOrigin } from "@/utils/reviewOrigin";
import type { E2EScenario } from "@/api/e2e";
import {verifyRepair,type Repair} from "@/api/failureTriage";
import {readPreview,patchedSteps,previewMatches,locatorText} from "@/utils/failureTriage";
const props=defineProps<{token:unknown;scene:E2EScenario;scope:number;dirty:boolean;busy:boolean;applied:boolean;canUndo:boolean;saved:"target"|"other"|null}>();
const emit=defineEmits<{accept:[value:Repair];undo:[];locate:[index:number]}>();
const route=useRoute();
const origin=computed(()=>reviewOrigin(route.query,props.scope));
const loading=ref(false),checked=ref<Repair>(),error=ref("");
let turn=0;
async function verify(apply=false) {
  const request=++turn;
  error.value="";loading.value=true;
  const scene=props.scene,scope=props.scope;
  try{
    const p=readPreview(sessionStorage,props.token,scope,scene.id);
    if(!p || scope!==scene.project_id || !patchedSteps(scene,p))throw Error();
    const verified=await verifyRepair(p);
    if(request!==turn)return;
    if(props.scene!==scene || !previewMatches(p,verified) || !patchedSteps(scene,verified))throw Error();
    checked.value=p;
    if(apply && !props.dirty && !props.busy && !props.applied)emit("accept",p);
  }catch{
    if(request===turn){
      checked.value=undefined;
      error.value="定位建议已过期、来源不符或核对未完成。没有修改步骤，请回到原始失败重新检查。";
    }
  }finally{if(request===turn)loading.value=false;}
}
watch(()=>[props.token,props.scene.id,props.scene.current_version,props.scope],()=>{
  if(!props.saved){checked.value=undefined;void verify();}
},{immediate:true});
onUnmounted(()=>{++turn;});
</script>
<style scoped>
.locator-preview{display:grid;gap:7px;overflow-wrap:anywhere;border-radius:8px;padding:12px 14px;background:var(--el-color-primary-light-9);margin-bottom:12px;font-size:14px;line-height:1.55}
.line{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px}
a{color:var(--el-color-primary)}
p{margin:0}
.line .el-button{margin:0}
</style>
