<template>
  <el-button size="small" @click="open">预览待办</el-button>
  <el-dialog v-model="visible" title="待办清单" width="min(670px,94vw)" append-to-body destroy-on-close>
    <div v-if="preview" class="checklist">
      <strong>当前筛选 · 跨页列入 {{ preview.count }} 条</strong>
      <p>按当前已读取的明细生成，不写入平台，也不触发执行。清单不附搜索词、暂缓原因或请求内容。</p>
      <el-checkbox v-model="named" :disabled="changed || !preview.count" @change="refresh">包含业务标题{{ details ? "和问题说明" : "" }}</el-checkbox>
      <span v-if="named" class="caution">转发前请核对勾选的内容是否含敏感信息。</span>
      <textarea ref="area" aria-label="待办清单内容" readonly :value="preview.text" />
      <div v-if="changed" role="alert" class="caution">
        明细或标记已变化，请更新预览后再复制或下载。
        <el-button type="primary" link @click="refresh">更新预览</el-button>
      </div>
      <p v-else-if="!preview.count">当前筛选没有可列出的待办，请检查筛选条件。</p>
      <p v-else-if="manual" role="status">浏览器没有允许复制，已选中清单，可手动复制或下载。</p>
    </div>
    <template #footer>
      <div class="actions">
        <el-button size="small" @click="visible=false">关闭</el-button>
        <el-button size="small" :disabled="blocked" @click="download">下载文本</el-button>
        <el-button size="small" type="primary" :disabled="blocked" @click="copy">复制清单</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import type { Checklist } from "@/utils/reviewChecklist";

const props=defineProps<{prepare:(named:boolean)=>Checklist; details?:boolean}>();
const area=ref<HTMLTextAreaElement>();
const visible=ref(false), named=ref(false), manual=ref(false);
const preview=ref<Checklist>();
const live=computed(()=>visible.value ? props.prepare(named.value) : undefined);
const changed=computed(()=>preview.value?.text!==live.value?.text);
const blocked=computed(()=>!visible.value || !preview.value?.count || changed.value);
function refresh() {
  manual.value=false;
  preview.value=live.value;
}
function open() {
  named.value=false;
  visible.value=true;
  refresh();
}
async function copy() {
  if (blocked.value || !preview.value) return;
  const selected=preview.value;
  try {
    await navigator.clipboard.writeText(selected.text);
    if (visible.value && selected===preview.value) ElMessage.success("已复制 "+selected.count+" 条待办");
  } catch {
    if (!visible.value || selected!==preview.value || blocked.value) return;
    manual.value=true;
    area.value?.focus();
    area.value?.select();
  }
}
function download() {
  if (blocked.value || !preview.value) return;
  const url=URL.createObjectURL(new Blob([preview.value.text],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a");
  a.href=url;
  a.download=preview.value.filename;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}
</script>

<style scoped>
.checklist { font-size:14px; line-height:1.6; }
.checklist p { margin:6px 0; color:var(--app-text-secondary); }
.checklist textarea {
  display:block; margin:6px 0; box-sizing:border-box; width:100%; resize:vertical; min-height:min(36vh,315px);
  background:var(--app-bg); padding:12px; border:1px solid var(--app-border); border-radius:8px; color:var(--app-text-primary); font:inherit;
}
.caution { color:var(--app-warning-text); }
.actions { display:flex; gap:6px; justify-content:flex-end; flex-wrap:wrap; }
.actions .el-button { margin:0; min-height:32px; }
</style>
