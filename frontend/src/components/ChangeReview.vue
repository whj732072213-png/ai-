<template>
  <el-button v-if="!embedded" :disabled="!project" :title="project ? '按变更选例或记录人工实测' : '请先选择具体项目'" @click="open()">
    变更回归
  </el-button>
  <el-drawer v-model="visible" title="变更回归" @closed="$emit('closed')" size="min(900px, 96vw)" append-to-body destroy-on-close
    :close-on-click-modal="false" :before-close="beforeClose" class="change-drawer">
    <template v-if="project && visible">
      <div class="context">{{ project.name }} · 项目编号 {{ project.id }}</div>
      <el-tabs v-model="tab">
        <el-tab-pane name="worksheet" label="人工核验单">
          <p v-if="initialDesign && sheet?.dirty" class="context">已带入评审设计，请逐项核对观察方式并写清预期。构建、环境、负责人和实测记录需另填。</p>
          <DesignCoverage v-if="initialDesign && sheet?.dirty && coverage" :coverage="coverage" transferred
            :project-id="project.id" :requirement-id="requirements.length===1 ? requirements[0]?.id : undefined" />
          <ManualWorksheet ref="sheet" :project-id="project.id" :initial-design="initialDesign" :initial-sheet="initialSheet"
            @collected="(ref,id)=>emit('collected',ref,id)" @removed="id=>emit('removed',id)" />
        </el-tab-pane>
        <el-tab-pane name="impact" label="变更选例" lazy>
          <RegressionImpact :preparation="preparation" :requirements="requirements" :initial-requirement="initialRequirement" :project-id="project.id" @prepare="prepare" />
        </el-tab-pane>
      </el-tabs>
    </template>
  </el-drawer>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type {PreparationLink} from "@/api/impact";
import type { CoverageRequirement } from "@/api/reports";
import type { Project } from "@/api/projects";
import type { Behavior, Design, SourceCoverage, CollectionRef } from "@/api/worksheets";
import DesignCoverage from "./DesignCoverage.vue";
import ManualWorksheet from "./ManualWorksheet.vue";
import RegressionImpact from "./RegressionImpact.vue";

type Link = Pick<CoverageRequirement,"project_id"|"id"|"title">;
const props=defineProps<{project?:Project;requirements:Link[];embedded?:boolean;coverage?:SourceCoverage|null}>();
const emit=defineEmits<{closed:[];collected:[collection:CollectionRef,id:number];removed:[id:number]}>();
const initialDesign=ref<Design>();
const initialSheet=ref<number>();
const visible=ref(false);
const tab=ref("worksheet");
const sheet=ref<InstanceType<typeof ManualWorksheet>>();

const preparation=ref<PreparationLink>();
const initialRequirement=ref<Link>();
function open(requirement?:Link, design?:Design,link?:PreparationLink, worksheetId?:number) {
  initialSheet.value=worksheetId;
  preparation.value=link;
  if (!props.project || (requirement && props.project.id!==requirement.project_id)) return;
  initialRequirement.value=requirement;
  initialDesign.value=design;
  tab.value=requirement?"impact":"worksheet";
  visible.value=true;
}
defineExpose({ open, openWorksheet:(id?:number)=>open(undefined,undefined,undefined,id) });
async function canLeave() {
  if (sheet.value?.saving) {
    ElMessage.info("正在保存核验单，请稍候");
    return false;
  }
  if (!sheet.value?.dirty) return true;
  return ElMessageBox.confirm("尚有未保存的核验内容，确定放弃这些修改？","核验单未保存",{
    confirmButtonText:"放弃修改",cancelButtonText:"继续填写",type:"warning",
  }).then(()=>true,()=>false);
}
async function prepare(items:Behavior[], title:string, hints:string[]) {
  if (!items?.length || items.length>50 || !await canLeave()) return;
  sheet.value?.startFrom(items,title,hints);
  tab.value="worksheet";
}
async function beforeClose(done:()=>void) { if (await canLeave()) done(); }
onBeforeRouteLeave(async()=>!visible.value || await canLeave());
onBeforeRouteUpdate(async(to,from)=>{
  if(!visible.value || !["project_id","requirement_id","case_id","testpoint_id"].some(k=>to.query[k]!==from.query[k])) return true;
  return canLeave();
});
</script>

<style scoped>
.context { color:var(--app-text-secondary); font-size:13px; overflow-wrap:anywhere; margin-bottom:6px; }
:global(.change-drawer .el-drawer__header) { margin-bottom:0; padding-bottom:0; }
:global(.change-drawer .el-drawer__body) { padding-top:8px; }
@media(max-width:540px) {
  :global(.change-drawer .el-drawer__body) { padding-inline:12px; }
}
</style>
