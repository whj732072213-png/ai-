<template>
  <div class="picker">
    <el-input v-model="query" clearable :maxlength="160" aria-label="查找需求" placeholder="搜索需求标题、来源或编号" />
    <p v-if="!project">请先选择具体项目。</p>
    <p v-else-if="loading" role="status">正在查找…</p>
    <p v-else-if="failed">未能核对项目内容。<el-button link type="primary" @click="load(1)">重试</el-button></p>
    <template v-else>
      <p v-if="!rows.length">{{query?'没有匹配项，试试其他标题或编号。':saved?'这个项目还没有保存过准备单。':'没有可关联的需求，请先新增。'}}</p>
      <div v-else class="rows">
        <button v-for="r in rows" :key="r.id" type="button" :disabled="busy" @click="emit('select',r)">
          <strong>{{r.title}}</strong>
          <span>{{r.mode ? modes[r.mode]+' · ' : ''}}编号 {{r.id}} · {{r.document_name}} {{r.stale?' · 已失效':''}}</span>
        </button>
      </div>
      <div v-if="total" class="pages">
        共 {{total}} 条 · 第 {{page}} 页
        <el-button size="small" :disabled="page<=1" @click="load(page-1)">上一页</el-button>
        <el-button size="small" :disabled="page*10>=total" @click="load(page+1)">下一页</el-button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import {ref, watch, onUnmounted} from "vue";
import {search,modes,type Entry} from "@/api/preparation";
const props=defineProps<{project:number;saved:boolean;busy:boolean}>();
const emit=defineEmits<{select:[entry:Entry]}>();
const query=ref(""),rows=ref<Entry[]>([]),total=ref(0),page=ref(1),failed=ref(false),loading=ref(false);
let seq=0;
async function load(n:number){
  const id=++seq;
  loading.value=true;
  failed.value=false;
  rows.value=[];
  if(!props.project)return;
  try{
    const result=await search(props.project,query.value,n,props.saved);
    if(seq!==id)return;
    if(result.page!==n || result.size!==10 || result.items.length!==Math.min(10,Math.max(0,result.total-(n-1)*10))
      || result.items.some(r=>r.project_id!==props.project || !Number.isSafeInteger(r.id)))throw Error();
    rows.value=result.items;
    total.value=result.total;
    page.value=n;
  }catch{if(seq===id)failed.value=true;}
  finally{if(seq===id)loading.value=false;}
}
watch([query,()=>props.project,()=>props.saved],()=>load(1),{immediate:true,flush:"sync"});
onUnmounted(()=>seq++);
</script>

<style scoped>
.picker {margin:10px 0;font-size:13px;color:var(--app-text-secondary)}
.rows {max-height:260px;overflow:auto;border:1px solid var(--app-border);border-radius:6px;margin:8px 0}
.rows button {width:100%;display:grid;gap:3px;padding:10px 12px;background:var(--app-card-bg);border:none;border-bottom:1px solid var(--app-border);font:inherit;text-align:left;color:inherit;cursor:pointer;overflow-wrap:anywhere}
.rows button:hover,.rows button:focus-visible {background:var(--app-hover-bg)}
.rows strong {color:var(--app-text-primary);font-size:14px}
.pages {display:flex;align-items:center;justify-content:flex-end;gap:6px;flex-wrap:wrap}
.pages .el-button {margin:0}
</style>
