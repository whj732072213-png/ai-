<template>
  <div class="api-editor" ref="editor">
    <el-alert title="接口用例：先配置请求和断言；连续请求的变量在同一次顺序执行中共享。保存不会自动审核或发请求。" type="info" :closable="false" />
    <el-tabs v-model="tab">
      <el-tab-pane label="请求" name="request">
        <el-form label-width="90px">
          <el-form-item label="请求方法"><el-select v-model="method"><el-option v-for="m in ['GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS']" :key="m" :value="m" :label="m" /></el-select></el-form-item>
          <el-form-item label="接口路径"><el-input v-model="path" placeholder="例如 /projects/{project}/tasks，Base URL 来自执行环境" /></el-form-item>
          <p class="muted expect-help">路径和查询参数按输入识别类型。保留文本时可加双引号，如 <code>"123"</code>。请求头始终按文本发送。</p>
          <template v-for="group in groups" :key="group.key">
            <h4>{{ group.label }}</h4>
            <div v-for="(row,i) in group.rows" :key="i" class="pair-row parameter-row">
              <el-input v-model="row.name" :aria-label="group.label+'第 '+(i+1)+' 行名称'" placeholder="参数名" />
              <el-input v-model="row.value" :aria-label="group.label+'第 '+(i+1)+' 行值'" placeholder="值，可引用 {{project_id}}">
                <template v-if="group.key!=='headers'" #suffix><span class="value-type">{{ fieldType(row.value) }}</span></template>
              </el-input>
              <el-button :aria-label="'移除'+group.label+'第 '+(i+1)+' 行'" @click="group.rows.splice(i,1)">移除</el-button>
            </div>
            <el-button size="small" @click="group.rows.push({name:'',value:''})">添加{{ group.label }}</el-button>
          </template>
          <div class="body-type">
            <h4>请求体</h4>
            <el-radio-group aria-label="请求体格式" size="small" v-model="bodyMode">
              <el-radio-button value="json">JSON</el-radio-button>
              <el-radio-button value="text">原始文本</el-radio-button>
            </el-radio-group>
          </div>
          <el-input v-model="body" class="request-body" :aria-label="bodyMode==='json'?'请求体 JSON':'请求体原始文本'" type="textarea" :rows="8"
            :aria-invalid="!!bodyCheck?.error" :aria-describedby="bodyCheck?.error ? 'body-error-'+caseId : undefined"
            :placeholder="bodyMode==='json'?'输入 JSON，无请求体时留空':'原样发送，例如 XML 或文本'" />
          <div v-if="bodyCheck?.error" class="missing expect-help">
            <span role="status" :id="'body-error-'+caseId">{{ bodyCheck.error }}</span>
            <el-button link type="primary" size="small" @click="locateBodyIssue">定位问题</el-button>
          </div>
          <p v-else-if="bodyMode==='json'" class="muted expect-help">发送 JSON 字符串时保留双引号，如 <code>"false"</code>。整值引用 <code v-pre>"{{project_id}}"</code> 保留变量类型。留空或写 <code>null</code> 不发送请求体。</p>
          <p v-else class="muted expect-help">保留原始文本，不额外添加引号。接口要求特定格式时请设置 Content-Type 请求头。</p>
        </el-form>
      </el-tab-pane>
      <el-tab-pane :label="`断言（${assertions.length}）`" name="assertions">
        <p v-if="!assertions.length" class="missing" role="status">当前用例没有断言，请按原预期添加并核对。</p>
        <p class="muted">至少保留一条明确断言。复杂 Schema 默认折叠；重新读取规范只修改本地草稿，保存后才生效。</p>
        <div class="toolbar"><el-button size="small" @click="addAssertion">添加断言</el-button><el-button size="small" :loading="refreshing" @click="refreshSchema">从当前接口文档重建响应 Schema</el-button><el-button size="small" @click="downloadAssertions">下载完整断言 JSON</el-button></div>
        <el-alert v-if="schemaMessage" :title="schemaMessage" type="info" :closable="false" />
        <section v-for="(row,i) in assertions" :key="row.key" class="assertion-row">
          <span v-if="assertionErrors[i]" class="missing" role="status">第 {{i+1}} 条断言{{ assertionErrors[i] }}。</span>
          <span v-else class="muted">第 {{i+1}} 条断言</span>
          <div class="pair-row">
            <el-select v-model="row.type" :aria-label="'第 '+(i+1)+' 条断言类型'">
              <el-option v-for="option in assertionTypes" :key="option.value" :label="option.label" :value="option.value"/>
              <el-option v-if="row.type==='schema'" label="响应结构" value="schema" disabled />
            </el-select>
            <el-input v-if="row.type==='jsonpath'" v-model="row.path" :aria-label="'第 '+(i+1)+' 条断言路径'" placeholder="字段路径，如 $.items[0].id" />
            <el-button :aria-label="'移除第 '+(i+1)+' 条断言'" @click="assertions.splice(i,1)">移除</el-button>
          </div>
          <template v-if="['json_schema','schema'].includes(row.type)"><details><summary>响应结构 · {{ row.bytes.toLocaleString() }} 字符</summary><pre>{{ row.preview }}</pre><p v-if="row.large" class="muted">结构较大，完整内容保留。可下载检查，或从当前规范重建紧凑引用结构。</p><el-input v-else v-model="row.text" :aria-label="'第 '+(i+1)+' 条断言响应结构'" type="textarea" :rows="6" /></details></template>
          <template v-else>
            <el-input v-model="row.text" :aria-label="'第 '+(i+1)+' 条断言期望值'" :placeholder="expectHelp[row.type] || '填写期望值'" />
            <p v-if="row.type==='jsonpath'" class="muted expect-help">字符串要加双引号。数字 <code>1</code> 与字符串 <code>"1"</code> 不相等，空值填 <code>null</code>。</p>
          </template>
        </section>
      </el-tab-pane>
      <el-tab-pane label="变量与响应提取" name="variables">
        <p>请求前赋值。随机变量每次执行重新生成；后续步骤用双花括号引用，例如 <code v-pre>{{project_id}}</code>。</p>
        <section v-for="(row,i) in variables" :key="i" class="variable-row">
          <div class="pair-row">
            <el-input v-model="row.name" :aria-label="'第 '+(i+1)+' 个赋值变量名称'" placeholder="变量名" />
            <el-select v-model="row.type" :aria-label="'第 '+(i+1)+' 个赋值变量类型'"><el-option v-for="k in variableKinds" :key="k.value" :value="k.value" :label="k.label" /></el-select>
            <el-button :aria-label="'移除第 '+(i+1)+' 个赋值变量'" @click="variables.splice(i,1)">移除</el-button>
          </div>
          <el-input v-if="row.type==='value'" v-model="row.valueText" :aria-label="'第 '+(i+1)+' 个变量固定值'" placeholder='固定值，文本如 "123"'>
            <template #suffix><span class="value-type">{{ fieldType(row.valueText) }}</span></template>
          </el-input>
          <div v-if="row.type==='random_string'" class="number-settings">
            <label>字符串长度
              <el-input-number v-model="row.length" :min="1" :max="128" :aria-label="'第 '+(i+1)+' 个变量随机字符串长度'" />
            </label>
          </div>
          <div v-if="row.type==='random_int'" class="number-settings">
            <label>最小值
              <el-input-number v-model="row.min" :min="-2147483648" :max="2147483647" :aria-label="'第 '+(i+1)+' 个变量最小值'" />
            </label>
            <label>最大值
              <el-input-number v-model="row.max" :min="-2147483648" :max="2147483647" :aria-label="'第 '+(i+1)+' 个变量最大值'" />
            </label>
          </div>
          <el-checkbox v-model="row.sensitive" :aria-label="'第 '+(i+1)+' 个变量为敏感值'">敏感值（证据脱敏）</el-checkbox>
        </section><el-button size="small" @click="variables.push({name:'',type:'uuid',valueText:'',length:12,min:1,max:1000000,sensitive:false})">添加赋值变量</el-button>
        <h4>响应提取</h4><p class="muted">仅断言通过后发布变量。必需变量提取失败会阻断后续步骤，敏感值默认脱敏。</p>
        <section v-for="(row,i) in extracts" :key="i" class="variable-row">
          <div class="pair-row">
            <el-input v-model="row.name" :aria-label="'第 '+(i+1)+' 个提取变量名称'" placeholder="保存为变量名" />
            <el-select v-model="row.source" :aria-label="'第 '+(i+1)+' 个提取来源'">
              <el-option label="响应 JSON" value="json" /><el-option label="响应头" value="header" />
            </el-select>
            <el-button :aria-label="'移除第 '+(i+1)+' 个响应提取'" @click="extracts.splice(i,1)">移除</el-button>
          </div>
          <el-input v-model="row.path" :aria-label="'第 '+(i+1)+' 个提取路径'"
            :placeholder="row.source==='header'?'响应头名称，例如 X-Order-ID':'字段路径，例如 $.items[0].id'" />
          <el-checkbox v-model="row.required" :aria-label="'第 '+(i+1)+' 个变量必须提取成功'">必须提取成功</el-checkbox>
          <el-checkbox v-model="row.sensitive" :aria-label="'第 '+(i+1)+' 个提取结果为敏感值'">敏感值</el-checkbox>
        </section>
        <el-button size="small" @click="extracts.push({name:'',source:'json',path:'$.id',required:true,sensitive:true})">添加响应提取</el-button>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>
<script setup lang="ts">
import { fieldType, inspectJsonBody, requestChange, requestDraft } from '@/utils/apiRequestEditor';
import { computed, ref, reactive, toRefs, markRaw, onMounted, nextTick } from 'vue';
import { useRoute } from 'vue-router';
import { assertionIssue, assertionValue } from '@/utils/apiAssertions';
import { ElMessage } from 'element-plus';
import http from '@/api/http';
const props=defineProps<{caseId:number;request?:Record<string,any>|null;assertions?:any[]}>();
const editor=ref<HTMLElement>();
const assertionTypes=[
  {value:"status_code",label:"响应状态码"},
  {value:"status_not_in",label:"排除状态码"},
  {value:"jsonpath",label:"响应字段值"},
  {value:"contains",label:"响应包含文本"},
  {value:"json_schema",label:"响应结构（JSON Schema）"},
];
const expectHelp:Record<string,string>={
  status_code:"期望值，如 200 或 [200,201]",
  status_not_in:"排除这些状态码，如 [400,500]",
  jsonpath:'期望值，如 "confirmed"、1 或 "{{order_id}}"',
  contains:"响应中应该包含的文字",
};
const original=props.request || {};
const initial=requestDraft(original);
const draft=reactive(requestDraft(original));
const {method,path,groups,body,bodyMode,variables,extracts}=toRefs(draft);
const route=useRoute();
const tab=ref(route.query.assertions_for===String(props.caseId) && route.query.case_id===String(props.caseId) ? 'assertions' : 'request');
const bodyCheck=computed(()=>bodyMode.value==="json" && (bodyMode.value!==initial.bodyMode || body.value!==initial.body)
  ? inspectJsonBody(body.value) : null);
async function locateBodyIssue() {
  tab.value="request";
  await nextTick();
  const input=editor.value?.querySelector<HTMLTextAreaElement>(".request-body textarea");
  if (!input || !bodyCheck.value?.error) return;
  const offset=bodyCheck.value.offset;
  input.focus({preventScroll:true});
  input.setSelectionRange(offset,offset);
  input.scrollIntoView({block:"center"});
}
let key=0;
function assertionRow(row:any) {
  if(!row || typeof row!=='object' || Array.isArray(row)) row={type:''};
  const raw=JSON.stringify(row.expect,null,2) ?? '';
  const large=['json_schema','schema'].includes(row.type) && raw.length>50000;
  return {...row,key:++key,original:markRaw(row),text:large?'':raw,bytes:raw.length,large,
    preview:raw.slice(0,800)+(raw.length>800?'\n…（仅预览，完整内容保留）':'')};
}
const assertions=ref((Array.isArray(props.assertions) ? props.assertions : []).map(assertionRow));
const variableKinds=[{value:'value',label:'固定值'},{value:'uuid',label:'UUID'},{value:'random_string',label:'随机字符串'},{value:'random_int',label:'随机整数'},{value:'timestamp',label:'时间戳（毫秒）'}];
const requestState=()=>JSON.stringify(draft);
const initialRequestState=requestState();
// Include invalid, partially typed JSON without parsing or copying a large schema.
const assertionState=()=>JSON.stringify(assertions.value.map(r=>[r.key,r.type,r.path,r.text]));
const initialAssertionState=assertionState();
const dirty=computed(()=>requestState()!==initialRequestState || assertionState()!==initialAssertionState);
const refreshing=ref(false);const schemaMessage=ref('');
const assertionErrors = computed(()=>assertions.value.map(row=>assertionIssue(row)));
onMounted(async()=>{
  if(tab.value!=="assertions")return;
  await nextTick();
  const target=editor.value?.querySelector(".missing") || editor.value;
  target?.scrollIntoView({block:"nearest"});
});
function getAssertions() {
  return assertions.value.map((row,i)=>assertionValue(row,i+1));
}
function validateBody() {
  if (!bodyCheck.value?.error) return true;
  void locateBodyIssue();
  return false;
}
function getPatch() {
  const request=requestChange(original,initial,draft);
  const next=getAssertions();
  if(!next.length) throw new Error('请至少添加一条明确断言');
  return {...(request?{request}:{}),...(JSON.stringify(next)!==JSON.stringify(props.assertions || [])?{assertions:next}:{})};
}
function addAssertion() {assertions.value.push(assertionRow({type:'status_code',expect:200}));}
function downloadAssertions() {
  try {
    const rows=assertionState()===initialAssertionState ? props.assertions || [] : getAssertions();
    const url=URL.createObjectURL(new Blob([JSON.stringify(rows,null,2)],{type:'application/json'}));
    const a=document.createElement('a');
    a.href=url;
    a.download=`case-${props.caseId}-assertions.json`;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  } catch(error) {
    ElMessage.error(error instanceof Error ? error.message : '请检查断言配置');
  }
}
async function refreshSchema() {refreshing.value=true;try {const result:any=await http.get(`/testcases/${props.caseId}/response-schema`);assertions.value=assertions.value.filter((r:any)=>!['json_schema','schema'].includes(r.type));assertions.value.push(assertionRow({type:'json_schema',expect:result.schema}));schemaMessage.value=`已读取文档 v${result.document_version} 的响应结构，请核对并保存。${result.issues.length?'原文存在解析提示，请先检查规范。':''}`;ElMessage.success('已更新本地断言草稿，尚未保存');}finally{refreshing.value=false;}}
defineExpose({getPatch,validateBody,dirty});
</script>
<style scoped>
.missing { color:var(--app-danger-text); font-size:13px; scroll-margin-block:12px; }
.expect-help {font-size:13px;line-height:1.6;margin:6px 0 0;}
.api-editor{margin:16px 0}.pair-row{display:flex;gap:8px;margin:8px 0}.pair-row>*{min-width:0}.pair-row>.el-button{flex:none}.assertion-row,.variable-row{border:1px solid var(--el-border-color);padding:12px;border-radius:6px;margin:12px 0}pre{max-height:160px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}.toolbar{display:flex;gap:8px;flex-wrap:wrap}summary{cursor:pointer;color:var(--el-color-primary)}
.value-type { font-size:12px; color:var(--app-text-secondary); white-space:nowrap; }
.body-type { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin-top:14px; }
.body-type h4 { margin:8px 0; }
.number-settings { display:flex; flex-wrap:wrap; gap:8px 12px; }
.number-settings label { display:flex; flex-wrap:wrap; align-items:center; gap:4px 8px; max-width:100%; }
.number-settings .el-input-number { max-width:100%; }
@media (max-width:600px) {
  .parameter-row,.variable-row .pair-row { flex-wrap:wrap; align-items:center; }
  .parameter-row>.el-input:first-child,.variable-row .pair-row>.el-input { flex:1 1 100%; }
  .parameter-row>.el-input:nth-child(2),.variable-row .pair-row>.el-select { flex:1 1 110px; }
  .variable-row :deep(.el-checkbox) { margin-right:10px; white-space:normal; height:auto; min-height:32px; }
  .assertion-row .pair-row{flex-wrap:wrap}
  .assertion-row .pair-row>.el-select { flex:1 1 155px; }
  .assertion-row .pair-row>.el-input { flex:1 1 100%; order:3; }
  .api-editor .toolbar>.el-button {margin-left:0;white-space:normal;min-height:32px;height:auto}
}
</style>
