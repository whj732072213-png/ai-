<template>
  <div v-if="invalidSource" class="page">
    <el-alert title="项目或来源编号不完整或超出范围，已暂停加载文档。" type="warning" show-icon :closable="false">
      <a :href="router.resolve({path:route.path, query:{project_id:'0'}}).href">清除无效来源，查看全部项目</a>
    </el-alert>
  </div>
  <div v-else class="page asset-review-page documents-page">
    <DesignFlow stage="documents" :scope="designScope" :advice="documentAdvice" :disabled="uploading || !!matchedHistory || !listReady || !scopedIds(route.query.design_points) || (!!focusId && !sourceDocument)"
      :context="sourceDocument?.name || projects.find(item => item.id===projectId)?.name">
      <template v-if="matchedHistory" #note>
        <div class="asset-blocked" role="status">
          {{ matchedHistory.message }}
          <el-button type="primary" link @click="viewMatch">查看第 {{ matchedHistory.version }} 版原文</el-button>
        </div>
      </template>
      <el-button v-if="sourceDocument?.project_id && !sourceDocument.api_design" type="primary"
        @click="goRequirements(sourceDocument)">{{ matchedHistory ? '核对当前第 '+sourceDocument.version+' 版' : sourceDocument.requirement_count ? '继续核对需求' : '去需求分析' }}</el-button>
      <el-button v-else-if="sourceDocument?.api_design?.points" type="primary"
        @click="apiList(sourceDocument,'points')">查看接口测试点</el-button>
    </DesignFlow>
    <div class="toolbar asset-filters document-filters">
      <!-- 方案 60 §10：全部项目视图（显式 ?project_id=0/all）；无 query 仍默认第一个项目 -->
      <el-select class="scope-select" v-model="projectId" :disabled="uploading || addingProject" aria-label="文档所属项目" placeholder="选择项目" style="width: 240px">
        <el-option label="全部项目" :value="0" />
        <el-option label="未归属" :value="PROJECT_UNASSIGNED" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-button v-if="!addingProject && listReady && !focusId" link type="primary"
        :disabled="uploading" @click="offerProject">新建项目</el-button>
      <div v-if="addingProject" class="add-owner" role="group" aria-label="新建文档所属项目">
        <el-input ref="nameBox" :disabled="creating" v-model="newName" maxlength="120"
          placeholder="新项目名称" aria-label="新项目名称" @keydown.enter.prevent="createOwner" @keydown.esc.stop="closeProject" />
        <el-button :disabled="!newName.trim()" type="primary" :loading="creating" @click="createOwner()">创建并选用</el-button>
        <el-button :disabled="creating" @click="closeProject">取消新建</el-button>
        <span v-if="createIssue" role="alert" class="asset-blocked">{{createIssue}}</span>
      </div>
      <el-select v-model="docTypeHint" style="width: 200px">
        <el-option label="自动识别" value="auto" />
        <el-option label="接口文档(Markdown/Word)" value="api" />
      </el-select>
      <!-- ?upload=1：聚焦/高亮上传入口（浏览器限制下不保证自动弹原生文件框）；全部项目视图上传禁用 -->
      <span
        ref="uploadAnchor"
        class="upload-anchor"
        :class="{ 'upload-highlight': uploadFocus }"
      >
        <el-upload
          :show-file-list="false"
          :http-request="handleUpload"
          accept=".md,.markdown,.txt,.pdf,.docx,.doc,.xlsx,.xlsm,.png,.jpg,.jpeg,.webp,.yaml,.yml,.json,.sql,.html,.htm,.zip"
        >
          <el-button :type="sourceDocument ? 'default':'primary'" :loading="uploading" :disabled="!canUpload || addingProject" :title="uploadTitle">上传文档</el-button>
        </el-upload>
      </span>
      <span v-if="isAllProjects" class="muted" style="font-size: 12px">当前为「全部项目」视图：上传文档前请先选择具体项目</span>
      <span v-else-if="projectId === PROJECT_UNASSIGNED" class="muted" style="font-size: 12px">当前为「未归属」视图：上传文档前请先选择具体项目</span>
      <span v-else-if="uploadFocus && canUpload" class="muted" style="font-size: 12px">文档将保存到「{{projectNameOf(projectId,projects)}}」，上传前可切换或新建项目。</span>
      <span v-else-if="uploadFocus && projectId === null" class="muted" style="font-size: 12px">
        可在这里新建项目，再上传文档。
      </span>
      <el-button @click="loadDocuments">刷新</el-button>
      <details class="formats"><summary>支持的格式</summary>
        Markdown、TXT、PDF、Word、Excel、图片（需视觉模型）、OpenAPI、SQL、HTML 和 ZIP 原型包。
        接口说明写在 Markdown 或 Word 中时，可选择「接口文档」。
      </details>
    </div>

    <div v-if="!loadError && !loading && documents.length" class="document-caption">
      <span>{{ documents.length }} 份文档 · 点文件名查看版本</span>
      <span>普通文档先分析需求，接口文档先生成测试点。</span>
    </div>
    <el-alert v-if="loadError" :title="loadError" :closable="false" type="warning" show-icon>
      <el-button plain @click="retryLoad">重试</el-button>
    </el-alert>
    <el-table v-else class="asset-table" :data="documents" row-key="id" v-loading="loading" size="small">
      <el-table-column v-if="!narrow" label="文档名称" min-width="214">
        <template #default="{row}">
          <button type="button" class="asset-name" :data-doc="row.id" @click="openVersions(row)">{{row.name}}</button>
          <div class="asset-identity">编号 {{row.id}} · v{{row.version}} · {{formatSize(row.size_bytes)}}
            <span v-if="isAllProjects">{{row.project_name || projectNameOf(row.project_id,projects)}}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-if="!narrow" label="类型" width="130">
        <template #default="{row}">{{docTypeLabel(row.doc_type)}}</template>
      </el-table-column>
      <el-table-column v-if="!compact" label="上传时间" width="165">
        <template #default="{row}">{{formatDateTime(row.created_at)}}</template>
      </el-table-column>
      <el-table-column :key="narrow?'mobile':'actions'" :label="narrow?'文档与下一步':'测试设计'" :width="narrow?undefined:compact?336:402">
        <template #default="{row}">
          <div v-if="narrow" class="asset-summary">
            <button type="button" class="asset-name" :data-doc="row.id" @click="openVersions(row)">{{row.name}}</button>
            <div class="asset-identity">编号 {{row.id}} · v{{row.version}} · {{docTypeLabel(row.doc_type)}} · {{formatSize(row.size_bytes)}}</div>
            <span v-if="isAllProjects" class="muted">{{row.project_name || projectNameOf(row.project_id,projects)}}</span>
          </div>
          <div class="document-design" :class="{featured:focusId===String(row.id)}">
            <div v-if="row.api_design" class="doc-progress">
              <span>{{row.api_design.specs}} 个接口</span>
              <el-button v-if="row.api_design.points" type="primary" link @click="apiList(row,'points')">测试点 {{row.api_design.points}}</el-button>
              <span v-else>还没有测试点</span>
              <el-button v-if="row.api_design.cases" type="primary" link @click="apiList(row,'cases')">用例 {{row.api_design.cases}}</el-button>
              <span v-else-if="row.api_design.available">待生成用例</span>
              <span v-else-if="row.api_design.points">先核对测试点状态</span>
            </div>
            <span v-else class="doc-progress">{{row.requirement_count ? row.requirement_count+' 条需求' : '还没有需求'}}</span>
            <div class="asset-actions">
              <template v-if="row.api_design">
                <el-button v-if="row.api_design.specs && !row.api_design.available" type="primary" link
                  :loading="genJobsByDoc.has(row.id)" @click="planGeneration(row,'points')">生成测试点</el-button>
                <el-button v-else-if="row.api_design.available && !row.api_design.cases" type="primary" link
                  :loading="genJobsByDoc.has(row.id)" @click="planGeneration(row,'cases')">生成用例</el-button>
                <el-button v-else-if="!row.api_design.specs" type="primary" link @click="openVersions(row)">检查解析</el-button>
              </template>
              <el-button v-else-if="row.project_id" type="primary" link @click="goRequirements(row)">
                {{row.requirement_count?'查看需求':'去分析'}}
              </el-button>
              <el-button v-else type="primary" link @click="openVersions(row)">查看版本</el-button>
              <DesignActions :label="row.name" allow-delete @remove="remove(row)">
                <el-dropdown-item @click="openVersions(row)">版本历史</el-dropdown-item>
                <el-dropdown-item v-if="row.api_design?.available" :disabled="genJobsByDoc.has(row.id)"
                  @click="planGeneration(row,'points')">重新生成测试点</el-dropdown-item>
                <el-dropdown-item v-if="row.api_design?.available && row.api_design.cases" :disabled="genJobsByDoc.has(row.id)"
                  @click="planGeneration(row,'cases')">生成接口用例</el-dropdown-item>
                <el-dropdown-item v-if="row.api_design && row.requirement_count && row.project_id" @click="goRequirements(row)">查看需求</el-dropdown-item>
                <el-dropdown-item v-if="row.requirement_count" :disabled="!!ambJob" @click="ambiguityReview(row)">一致性分析</el-dropdown-item>
                <el-dropdown-item v-if="reparsable(row)" :disabled="reparseDocId!==null" @click="reparse(row)">重新解析</el-dropdown-item>
              </DesignActions>
            </div>
          </div>
          <div v-if="ambJob && ambJob.docId === row.id" style="margin-top: 4px">
            <el-progress :percentage="ambJob.progress" :stroke-width="6" />
            <div class="muted">
              <!-- A1：进度条文案统一「一致性分析」 -->
              一致性分析{{ ambJob.stageLabel ? " · " + ambJob.stageLabel : "" }}{{ ambJob.detail ? " · " + ambJob.detail : "" }} ·
              已用时 {{ formatMs(ambJob.elapsedMs) }} · 预计剩余 {{ formatMs(ambJob.etaMs) }}
              <el-button link type="warning" size="small" @click="cancelAmbJob">取消</el-button>
            </div>
          </div>
          <div v-if="lastDraft?.id===row.id" class="draft-result" role="status">
            {{ lastDraft?.text }}
            <div v-if="lastDraft?.warning" class="asset-blocked">{{ lastDraft?.warning }}</div>
          </div>
          <!-- A2：按文档展示其生成任务进度（同文档测试点/用例互斥，最多一个任务） -->
          <div v-if="genJobsByDoc.get(row.id)" style="margin-top: 4px">
            <el-progress :percentage="genJobsByDoc.get(row.id)?.progress ?? 0" :stroke-width="6" />
            <div class="muted">
              <!-- P2-1：规划阶段（0 完成）显示真实阶段与处理对象，不再显示 0/0 空窗 -->
              <template v-if="genJobsByDoc.get(row.id)?.stage === 'planning'">
                {{ genJobsByDoc.get(row.id)?.kind === "points" ? "测试点生成" : "用例生成" }} · {{
                  genJobsByDoc.get(row.id)?.stageLabel || "规划中"
                }}{{ (genJobsByDoc.get(row.id)?.done ?? 0) === 0 ? "（等待模型响应）" : `（已完成 ${genJobsByDoc.get(row.id)?.done ?? 0}/${genJobsByDoc.get(row.id)?.total ?? 0} 个接口）` }} · 已用时
                {{ formatMs(genJobsByDoc.get(row.id)?.elapsedMs ?? null) }}
              </template>
              <template v-else>
                {{ genJobsByDoc.get(row.id)?.stageLabel || (genJobsByDoc.get(row.id)?.kind === "points" ? "测试点生成" : "用例生成") }}：{{
                  genJobsByDoc.get(row.id)?.done ?? 0
                }}/{{ genJobsByDoc.get(row.id)?.total ?? 0 }} · 已用时
                {{ formatMs(genJobsByDoc.get(row.id)?.elapsedMs ?? null) }} · 预计剩余
                {{ formatMs(genJobsByDoc.get(row.id)?.etaMs ?? null) }}
              </template>
              <el-button link type="warning" size="small" @click="cancelGenJob(genJobsByDoc.get(row.id))">取消</el-button>
            </div>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <span v-if="loading">正在加载文档…</span>
        <el-empty v-else :description="emptyDescription" :image-size="70">
          <el-button v-if="projects.length === 0" size="small" type="primary" @click="router.push('/projects')">去创建项目</el-button>
        </el-empty>
      </template>
    </el-table>

    <el-dialog v-model="generateVisible" :title="generationKind==='points'?'生成接口测试点':'生成接口用例'"
      width="min(92vw,500px)" class="document-generate" :close-on-click-modal="false" :show-close="!submitting"
      :close-on-press-escape="!submitting">
      <div v-if="generationDoc" class="gen-params">
        <strong>{{generationDoc.name}} · v{{generationDoc.version}}</strong>
        <span>仅处理这份文档。保留已审核、已锁定和手工修改的内容。生成后可以逐条检查，不会发起接口请求。</span>
        <label>接口前缀<el-input v-model="prefix" placeholder="例如 /orders，留空包含全部路径" clearable /></label>
        <label>请求方法<el-select v-model="method" placeholder="全部方法" clearable>
          <el-option v-for="m in ['GET','POST','PUT','DELETE','PATCH','HEAD','OPTIONS']" :key="m" :label="m" :value="m" />
        </el-select></label>
        <label>本次处理上限<el-input-number v-model="limit" :min="0" :max="5000" :precision="0" controls-position="right" /></label>
        <span class="muted">先按接口数量限制{{generationKind==='cases'?'，再按可用测试点数量限制':''}}。填 0 表示不限制。</span>
        <el-checkbox v-if="canCombine" v-model="includeCases">同时起草本次新增测试点的接口用例</el-checkbox>
        <span class="muted" v-if="canCombine && includeCases">只起草，不会自动通过或执行。要先核对测试点，可取消勾选。</span>
        <el-checkbox v-if="generationKind==='points'" v-model="fuzz">增加接口边界样本（草稿会更多）</el-checkbox>
        <span class="muted" v-if="generationKind==='points' && !canCombine">
          不勾选时保留同版已有的边界样本和模型补充点。契约变更后，旧点及用例可能失效或需要核对冲突。
        </span>
        <el-checkbox v-model="useModel">使用已配置的模型补充设计</el-checkbox>
        <span class="muted">{{ useModel?'将发送接口说明给已配置的模型。不可用时会保留规则结果。':'仅使用本机规则，不发送接口资料给模型。' }}</span>
      </div>
      <template #footer>
        <el-button :disabled="submitting" @click="generateVisible=false">取消</el-button>
        <el-button type="primary" :loading="submitting" :disabled="limit==null" @click="startGeneration">开始生成</el-button>
      </template>
    </el-dialog>
    <el-drawer v-model="drawerVisible" :title="`版本历史 · ${currentDoc?.name || ''}`" size="min(100vw, max(720px, 55vw))" class="review-drawer doc-versions">
      <el-alert v-if="versionError" :title="versionError" :closable="false" type="warning">
        <el-button @click="retryVersion" link type="primary">重试读取</el-button>
      </el-alert>
      <el-table :data="versions" size="small" v-loading="versionsLoading">
        <el-table-column label="版本" width="110">
          <template #default="{ row }">
            v{{ row.version }}
            <el-tag v-if="currentDoc && Number(row.version) === currentDoc.version" size="small" type="success" style="margin-left: 4px">当前</el-tag>
          </template>
        </el-table-column>
        <el-table-column v-if="!narrow" prop="content_hash" label="内容指纹" min-width="220" show-overflow-tooltip />
        <el-table-column label="时间" min-width="100">
          <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button link type="primary" @click="selectVersion(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-skeleton v-if="versionReading" :rows="3" animated aria-label="正在读取版本" />
      <div v-if="selected" style="margin-top: 16px">
        <h3>正在查看第 {{ selectedVersion }} 版</h3>
        <h4>诊断报告</h4>
        <pre class="json">{{ JSON.stringify(selected.diagnosis || {}, null, 2) }}</pre>
        <h4>解析结果</h4>
        <pre class="json">{{ JSON.stringify(selected.parsed, null, 2) }}</pre>
        <h4>原文</h4>
        <pre class="json">{{ selected.raw }}</pre>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { confirmDesignDeletion } from "@/utils/reviewBatch";
import "@/styles/asset-review.css";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import DesignActions from "@/components/DesignActions.vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import DesignFlow from "@/components/DesignFlow.vue";
import { designPath, invalidDesignQuery, retainedCaseType, scopedIds } from "@/utils/designFlow";
import { analysisConfigured, localDocument } from "@/utils/documentDraft";
import { openConfirmedUpload } from "@/utils/uploadAnalysis";
import { useRoute, useRouter } from "vue-router";

import {
  deleteDocument,
  documentStats,
  generateApiCases,
  generateApiPoints,
  getDocument,
  getDocumentVersion,
  listAllDocuments,
  listDocumentVersions,
  listProjectDocuments,
  reparseDocument,
  consistencyReviewDocument,
  uploadDocument,
  type DocumentItem,
} from "@/api/documents";
import { createProject, listProjects, type Project } from "@/api/projects";
import { cancelJob, getJob, listJobs, retryJob, type Job } from "@/api/jobs";
import { formatDateTime } from "@/utils/datetime";
import { docTypeLabel } from "@/utils/labels";
import { patchQuery, projectNameOf, queryEquals, PROJECT_UNASSIGNED } from "@/utils/projectScope";

const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const docTypeHint = ref("auto");
const DEFAULT_GEN_LIMIT = 50;
const narrow = useNarrowLayout(980);
const compact = useNarrowLayout(1220);
const focusId = computed(()=>{
  const raw=route.query.design_doc ?? route.query.design_api;
  return typeof raw==="string" ? raw : "";
});
const sourceDocument = computed(()=>documents.value.find(d=>String(d.id)===focusId.value));
function matchMessage(version:number, current:number) {
  return "本次上传匹配第 "+version+" 版，当前生效的是第 "+current+" 版。未回滚，也未开始分析。";
}
const matchedHistory = computed(()=>{
  const row = sourceDocument.value;
  const raw = route.query.matched_version;
  const version = typeof raw==="string" ? Number(raw) : 0;
  if (row && Number.isSafeInteger(version) && version>0 && version<row.version) {
    return { row, version, message:matchMessage(version, row.version) };
  }
});
async function viewMatch() {
  const match = matchedHistory.value;
  if (!match) return;
  await openVersions(match.row);
  if (drawerVisible.value && match === matchedHistory.value && currentDoc.value?.id===match.row.id && !versionError.value) {
    await selectVersion({version:match.version});
  }
}
const designScope = computed(()=>{
  const row=sourceDocument.value;
  return {
    project:row?.project_id ?? projectId.value,
    document:row?.api_design ? undefined : row?.id,
    apiDocument:row?.api_design ? row.id : undefined,
    requirements:!row?.api_design ? scopedIds(route.query.design_req) || [] : [],
    points:scopedIds(route.query.design_points) || [],
    caseType:retainedCaseType(route.query.design_type),
  };
});
const documentAdvice = computed(()=>{
  if (uploading.value) return "正在上传和解析，请保留当前项目";
  if (matchedHistory.value) return "这份文件是历史版本，请先核对原文";
  if (loadError.value) return "读取失败，刷新后再继续";
  if (!listReady.value) return "正在读取项目";
  if (!canUpload.value) return "选择一个具体项目后上传，或从已有文档继续";
  if (focusId.value && !sourceDocument.value && !loading.value) return "当前项目未找到来源文档，请重新选择";
  if (sourceDocument.value?.api_design) return "从文档行选择接口范围，起草或复核测试点";
  if (sourceDocument.value) return "已定位到来源文档，可继续处理这份文档";
  return documents.value.length ? "上传新文档，或在下方选择一份已有文档继续" : "上传一份需求文档，确认后开始分析";
});
const loadError=ref("");
const listReady=ref(false);
const invalidSource = computed(()=> {
  const parsed = parseProjectQuery(route.query);
  return invalidDesignQuery(route.query) || parsed.invalid || (listReady.value && !!parsed.value &&
    parsed.value>0 && !projects.value.some(row=>row.id===parsed.value));
});
const generateVisible=ref(false);
const generationKind=ref<"points"|"cases">("points");
const generationDoc=ref<DocumentItem>();
const submitting=ref(false);
const prefix=ref("");
const method=ref("");
const limit=ref(DEFAULT_GEN_LIMIT);
const useModel=ref(false);
const canCombine=computed(()=>generationKind.value==="points" && !!generationDoc.value?.project_id
  && generationDoc.value?.api_design?.points===0 && !!generationDoc.value?.api_design?.specs);
const includeCases=ref(false);
const lastDraft=ref<{id:number; text:string; warning?:string}>();
const fuzz=ref(false);

async function goRequirements(row:DocumentItem) {
  if (!row.project_id) return;
  const match = matchedHistory.value;
  if (match?.row.id === row.id) {
    const origin = route.fullPath;
    try {
      await ElMessageBox.confirm(match.message+" 继续后将查看当前第 "+row.version+" 版的需求。",
        "确认使用当前版本", {type:"warning",confirmButtonText:"继续使用第 "+row.version+" 版",cancelButtonText:"取消"});
      const live = await getDocument(row.id);
      if (!active || origin !== route.fullPath || projectId.value!==row.project_id) return;
      if (live.document_id!==row.id || live.project_id!==row.project_id || live.version!==row.version) {
        ElMessage.warning("生效版本或项目已变化，请再次核对原文。");
        await loadDocuments();
        return;
      }
    } catch { return; }
  }
  if (sourceDocument.value?.id===row.id && (designScope.value.points.length || designScope.value.caseType)) {
    void router.push(designPath("requirements",designScope.value)!);
    return;
  }
  const retained=sourceDocument.value?.id===row.id && designScope.value.requirements.length;
  router.push({path:"/requirements",query:{project_id:String(row.project_id),document_id:String(row.id),review_status:"all",
    ...(retained ? {design_req:designScope.value.requirements.join(",")} : {})}});
}
function apiList(row:DocumentItem, kind:"points"|"cases") {
  if (sourceDocument.value?.id===row.id && designScope.value.points.length) {
    void router.push(designPath(kind==="points" ? "testpoints" : "testcases",designScope.value)!);
    return;
  }
  const query={project_id:String(row.project_id ?? 0),api_document_id:String(row.id)};
  router.push(kind==="points" ? {path:"/testpoints",query:{...query,review_status:"all"}}
    : {path:"/testcases",query:{...query,case_type:"api",status:"all"}});
}
async function focusSource() {
  if (!focusId.value || !documents.value.some(d=>String(d.id)===focusId.value)) return;
  await nextTick();
  const name=document.querySelector<HTMLElement>('[data-doc="'+focusId.value+'"]');
  name?.focus({preventScroll:true});
  name?.scrollIntoView({block:"nearest"});
}
const documents = ref<DocumentItem[]>([]);
const loading = ref(false);
const uploading = ref(false);
const drawerVisible = ref(false);
const versions = ref<Record<string, unknown>[]>([]);
const versionsLoading = ref(false);
const reparseDocId = ref<number | null>(null);
const selected = ref<Record<string, unknown> | null>(null);
const currentDoc = ref<DocumentItem | null>(null);

// 方案 60 §10：全部项目视图（projectId=0）与上传入口状态
const isAllProjects = computed(() => projectId.value === 0);
const canUpload = computed(() => projectId.value !== null && projectId.value > 0);
const uploadTitle = computed(() => {
  if (projectId.value === 0) return "「全部项目」视图不支持上传：请先选择具体项目";
  if (projectId.value === PROJECT_UNASSIGNED) return "「未归属」视图不支持上传：请先选择具体项目";
  if (projectId.value === null) return "请先新建或选择项目";
  return "上传文档";
});
const emptyDescription = computed(() => {
  if (projectId.value === PROJECT_UNASSIGNED) return "暂无未归属文档";
  if (projects.value.length === 0) return "还没有项目：请先到「项目管理」创建项目";
  if (isAllProjects.value) return "全部项目下暂无文档：请先选择具体项目后上传 PRD 或接口文档";
  return "暂无文档，先上传 PRD 或接口文档";
});

const hydrated = ref(false);
const uploadFocus = ref(false);
const uploadAnchor = ref<HTMLElement | null>(null);

/** 只 patch 本页管理的 query 参数，保留 URL 上其他参数（?upload=1 等深链不丢参）。 */
function applyQueryPatch(patch: Record<string, string | null>) {
  const next = patchQuery(route.query as Record<string, unknown>, patch);
  if (queryEquals(route.query, next)) return;
  router.replace({ query: next });
}

interface ParsedProjectQuery {
  explicit: boolean;
  value: number | null;
  invalid: boolean;
  rawAll: boolean;
  legacy: boolean;
}

/** 解析项目 query：显式 project_id=0（或 all）→ 全部项目；旧键 projectId 兼容；无 query → 默认第一项目。 */
function parseProjectQuery(query: Record<string, unknown>): ParsedProjectQuery {
  const hasProjectId = query.project_id !== undefined;
  const raw = hasProjectId ? query.project_id : query.projectId;
  const legacy = !hasProjectId && query.projectId !== undefined;
  if (raw === undefined || raw === null || raw === "") {
    return { explicit: false, value: null, invalid: false, rawAll: false, legacy: false };
  }
  const text = Array.isArray(raw) ? String(raw[0] ?? "") : String(raw);
  if (text === "all") return { explicit: true, value: 0, invalid: false, rawAll: true, legacy };
  const num = Number(text);
  if (Number.isInteger(num) && num === 0) return { explicit: true, value: 0, invalid: false, rawAll: false, legacy };
  if (num === PROJECT_UNASSIGNED) return { explicit: true, value: num, invalid: false, rawAll: false, legacy };
  if (Number.isInteger(num) && num > 0) return { explicit: true, value: num, invalid: false, rawAll: false, legacy };
  return { explicit: true, value: null, invalid: true, rawAll: false, legacy };
}

/** 解析结果 + 项目列表 → 生效的 projectId：0=全部、正整数=具体项目、null=无项目；无效/已删除回退第一个项目。 */
function resolveProjectId(parsed: ParsedProjectQuery, list: Project[]): number | null {
  if (parsed.explicit) {
    if (parsed.value === 0) return 0;
    if (parsed.value === PROJECT_UNASSIGNED) return PROJECT_UNASSIGNED;
    if (parsed.value !== null && list.some((item) => item.id === parsed.value)) return parsed.value;
  }
  return list[0]?.id ?? null;
}

/** projectId 变化 → URL project_id（保留其他 query；清理旧别名 projectId）。 */
function syncProjectQuery(value: number | null) {
  if (!hydrated.value) return;
  applyQueryPatch({
    project_id: value === null ? null : String(value),
    projectId: null,
    ...(parseProjectQuery(route.query).value!==value ? {design_doc:null,design_req:null,design_api:null,design_points:null,design_type:null,matched_version:null} : {}),
  });
}

/** ?upload=1：聚焦/高亮上传入口（浏览器限制下不保证自动弹原生文件框，需先有具体项目）。 */
async function focusUploadEntry() {
  await nextTick();
  const host = uploadAnchor.value;
  if (!host) return;
  host.scrollIntoView({ block: "nearest", behavior: "smooth" });
  const button = host.querySelector("button") as HTMLButtonElement | null;
  if (button && !button.disabled) {
    button.focus({ preventScroll: true });
  }
}

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  // 只有未给项目时默认第一个项目。无效链接由 invalidSource 阻止读取。
  projectId.value = resolveProjectId(
    parseProjectQuery(route.query as Record<string, unknown>),
    projects.value,
  );
}

const addingProject=ref(false),creating=ref(false),newName=ref(""),createIssue=ref("");
const nameBox=ref<{focus:()=>void}>();
async function offerProject(){
  if(uploading.value || focusId.value || creating.value || !listReady.value)return;
  addingProject.value=true;
  await nextTick();
  nameBox.value?.focus();
}
function closeProject(){
  if(creating.value)return;
  addingProject.value=false;
  newName.value=createIssue.value="";
}
watch(()=>route.fullPath,()=>{
  if(creating.value)addingProject.value=false;
  else closeProject();
});
async function createOwner(event?:KeyboardEvent){
  const name=newName.value.trim(),origin=route.fullPath;
  if(!name || event?.isComposing || uploading.value || !addingProject.value || creating.value || !listReady.value)return;
  creating.value=true;
  createIssue.value="";
  try {
    const owner=await createProject({name});
    if(!Number.isSafeInteger(owner.id) || owner.id<=0 || owner.name!==name || owner.status!=="active")throw Error();
    if(!active)return;
    if(!projects.value.some(row=>row.id===owner.id))projects.value=[owner,...projects.value];
    if(origin!==route.fullPath || !addingProject.value)return;
    addingProject.value=false;
    newName.value="";
    projectId.value=owner.id;
  } catch {
    if(active && origin===route.fullPath)createIssue.value="未确认创建结果。名称已保留，请先核对项目列表。";
  } finally {
    creating.value=false;
    if(!addingProject.value)closeProject();
  }
}
let loadRequest=0;
async function loadDocuments() {
  const ticket=++loadRequest;
  const project=projectId.value;
  loadError.value="";
  if (project===null || invalidSource.value) {
    documents.value=[];
    loading.value=false;
    return;
  }
  loading.value=true;
  try {
    const rows=project===0 || project===PROJECT_UNASSIGNED
      ? await listAllDocuments(project===PROJECT_UNASSIGNED ? PROJECT_UNASSIGNED : undefined)
      : await listProjectDocuments(project);
    if (ticket!==loadRequest || project!==projectId.value) return;
    documents.value=rows;
    await focusSource();
  } catch {
    if (ticket!==loadRequest) return;
    loadError.value="文档列表加载失败，请重试。";
    documents.value=[];
  } finally {
    if (ticket===loadRequest) loading.value=false;
  }
}

async function retryLoad() {
  if (!listReady.value) await initialize();
  else await loadDocuments();
}

async function handleUpload(options: any) {
  const owner=projectId.value;
  const original=route.fullPath;
  if (!canUpload.value || uploading.value || addingProject.value) {
    // 全部项目视图不能上传：必须先在项目下拉选择具体项目
    ElMessage.warning("请先选择具体项目再上传文档");
    options.onError?.(new Error("请先选择具体项目"));
    return;
  }
  const form = new FormData();
  form.append("file", options.file);
  form.append("project_id", String(projectId.value));
  if (docTypeHint.value === "api") {
    form.append("doc_type_hint", "api");
  }
  uploading.value = true;
  let result: Record<string, any>;
  try {
    result = (await uploadDocument(form)) as Record<string, any>;
  } catch (error) {
    uploading.value = false;
    options.onError?.(error as Error);
    return;
  }
  if (!active || owner!==projectId.value || route.fullPath!==original) {
    options.onSuccess?.(result);
    if (active) ElMessage.info("上传已完成，文件保存在原项目。");
    uploading.value=false;
    return;
  }
  await loadDocuments();
  uploading.value = false;
  if (!active || projectId.value!==owner) { options.onSuccess?.(result); return; }
  // 上传完成：清除 ?upload=1 高亮，避免残留
  if (uploadFocus.value || route.query.upload !== undefined) {
    uploadFocus.value = false;
    applyQueryPatch({ upload: null });
  }
  options.onSuccess?.(result);
  try {
    if (owner===projectId.value && !loadError.value) await guideAfterUpload(result);
  } catch {
    /* 引导失败不影响已完成的上传 */
  }
}

async function guideAfterUpload(result: Record<string, any>) {
  const docType = result?.doc_type;
  const row=documents.value.find(d=>d.id===result.document_id && d.project_id===projectId.value);
  if (!row || !row.project_id) {
    ElMessage.info("文档已上传，刷新原项目后继续。");
    return;
  }
  const matched = result.cache_hit ? result.matched_version : result.version;
  if (result.cache_hit || row.version!==result.version) {
    const historical = Number.isSafeInteger(matched) && matched>0 && matched<row.version;
    applyQueryPatch({design_doc:row.api_design ? null : String(row.id), design_req:null,
      design_api:row.api_design ? String(row.id) : null, design_points:null, design_type:null,
      matched_version:historical ? String(matched) : null});
    if (historical) ElMessage.warning(matchMessage(matched,row.version));
    else if (matched===row.version) ElMessage.info("已找到相同内容，沿用当前第 "+row.version+" 版。");
    else ElMessage.warning("无法核实匹配版本，请打开版本历史核对原文。");
    return;
  }
  const specs = Number(result?.specs || 0);
  if (docType === "openapi" || docType === "api_markdown") {
    if (specs > 0) {
      planGeneration(row,"points");
    } else {
      ElMessage.success("上传成功（未解析出接口）");
    }
    return;
  }
  if (!docType || !result?.document_id) {
    ElMessage.success("上传成功");
    return;
  }
  const project=row.project_id;
  const configured=await analysisConfigured();
  if (!active || projectId.value!==project || !documents.value.some(d=>d.id===row.id && d.version===row.version))return;
  const local=localDocument(row.doc_type) && !configured;
  const prompt=local
    ? "可直接用正文在本机拆分需求、起草用例。只预览，不保存需求，也不会把原文发给模型。"
    : "分析会使用已配置的模型，生成的需求需要逐条复核。";
  if(!local && !configured){
    ElMessage.info("文档已保存。此格式需配置模型才能分析，也可以在需求页粘贴脱敏文字起草。");
    return;
  }
  try {
    await ElMessageBox.confirm("已保存「"+row.name+"」第 "+row.version+" 版。"+prompt, "上传成功", {
      type:"success", confirmButtonText:local?"在本机起草":"分析这份文档", cancelButtonText:"稍后",
    });
    if (active && projectId.value===project && documents.value.some(d=>d.id===row.id && d.version===row.version)) {
      await openConfirmedUpload(router,{project,document:row.id,version:row.version,local});
    }
  } catch {
    if (active && projectId.value===project) applyQueryPatch({design_doc:String(row.id),design_req:null,design_api:null,design_points:null,design_type:null,matched_version:null});
  }
}

const versionError = ref("");
const selectedVersion = ref<number>();
const versionReading = ref(false);
let versionTicket=0;
watch(drawerVisible,visible=>{ if (!visible) versionTicket++; });
async function openVersions(row: DocumentItem) {
  const ticket=++versionTicket;
  currentDoc.value = row;
  selected.value = null;
  selectedVersion.value=undefined;
  versions.value = [];
  versionError.value="";
  drawerVisible.value = true;
  versionsLoading.value = true;
  versionReading.value=false;
  try {
    const list=await listDocumentVersions(row.id);
    if (ticket===versionTicket) versions.value = list;
  } catch {
    if (ticket===versionTicket) versionError.value="没有读到版本列表，请稍后重试。";
  } finally {
    if (ticket===versionTicket) versionsLoading.value = false;
  }
}

async function selectVersion(row: Record<string, unknown>) {
  if (!currentDoc.value) return;
  const ticket=++versionTicket;
  selected.value = null;
  versionError.value="";
  selectedVersion.value = Number(row.version);
  versionReading.value=true;
  try {
    const data=await getDocumentVersion(currentDoc.value.id,selectedVersion.value);
    if (ticket===versionTicket) selected.value = data;
  } catch {
    if (ticket===versionTicket) versionError.value="没有读到第 "+selectedVersion.value+" 版，请重试。";
  } finally {
    if (ticket===versionTicket) versionReading.value=false;
  }
}

function retryVersion() {
  if (!currentDoc.value) return;
  if (selectedVersion.value) void selectVersion({version:selectedVersion.value});
  else void openVersions(currentDoc.value);
}

function reparsable(row: DocumentItem): boolean {
  // 仅文本类文档支持重新解析；OpenAPI/接口 Markdown 解析结果依赖源文件，二进制文档只存解析文本。
  // HTML 存解码后的原始源码、HTML 原型包存页面源码清单（docs/plans/31），重新解析生成新版本。
  return ["text", "markdown", "db_schema", "html", "html_zip"].includes(row.doc_type);
}

async function reparse(row: DocumentItem) {
  // A11：维持「重新解析」文案，确认弹窗已说明生成新版本并保留旧版本（见下方文案）
  try {
    await ElMessageBox.confirm(
      `将重新解析文档「${row.name}」并生成新版本（旧版本与旧分析结果保留）。确认继续？`,
      "重新解析确认",
      { type: "warning", confirmButtonText: "重新解析", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  reparseDocId.value = row.id;
  try {
    const result: any = await reparseDocument(row.id);
    ElMessage.success(result.message || `重新解析完成（新版本 v${result.version ?? ""}）`);
    await loadDocuments();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    reparseDocId.value = null;
  }
}

interface AmbJobState {
  docId: number;
  jobId: number;
  progress: number;
  chunkDone: number;
  chunkTotal: number;
  stageLabel: string;
  detail: string;
  elapsedMs: number | null;
  etaMs: number | null;
}

const ambJob = ref<AmbJobState | null>(null);
let ambPollTimer: number | null = null;

function stopAmbPolling() {
  if (ambPollTimer !== null) {
    clearInterval(ambPollTimer);
    ambPollTimer = null;
  }
}

/** v1.2 T1-4：重试歧义评审终态任务 */
async function restartAmbJob(oldJobId: number, docId: number) {
  try {
    const retried = await retryJob(oldJobId);
    ambJob.value = {
      docId,
      jobId: retried.job_id,
      progress: 0,
      chunkDone: 0,
      chunkTotal: 0,
      stageLabel: "启动中",
      detail: "",
      elapsedMs: null,
      etaMs: null,
    };
    await pollAmbJob();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

/** v1.2 T1-4：请求取消歧义评审任务（协作式，块边界生效） */
async function cancelAmbJob() {
  if (!ambJob.value) return;
  const jobId = ambJob.value.jobId;
  try {
    await cancelJob(jobId);
  } catch {
    return;
  }
  stopAmbPolling();
  ambJob.value = null;
  ElMessage.info("已请求取消一致性分析任务，将在当前块结束后生效"); // A1：文案统一「一致性分析」
}

/** docs/17 阶段四：歧义评审改为后台任务 + 轮询（长文档 7 块 × 约 50s，同步必超时） */
async function showAmbiguitySummary(result: Record<string, any>) {
  // v1.2 阶段 2：一致性分析口径；兼容旧歧义评审响应（无 coverage 时用旧字段）
  const coverage = result.coverage;
  if (coverage) {
    const summary = [
      `发现 ${result.findings_total || 0} 个问题（确定性 ${result.deterministic || 0} + LLM 确认 ${result.llm_issues || 0} + 低置信待复核 ${
        result.uncertain || 0
      }），新增澄清 ${result.inserted || 0} 条`,
      `覆盖：${coverage.total_requirements} 条需求 → 有事实 ${coverage.with_facts} → 进入候选 ${coverage.requirements_in_candidates}（无候选 ${coverage.requirements_no_candidate}）→ 精审 ${coverage.judged}/${coverage.candidates_total}（待精审 ${coverage.pending}）`,
      `候选来源：规则 ${coverage.candidate_types?.fact_conflict || 0} / 术语 ${coverage.candidate_types?.term_conflict || 0} / 语义 ${
        coverage.candidate_types?.semantic || 0
      }`,
    ].join("\n");
    if (result.degraded) {
      await ElMessageBox.alert(`${summary}\n\n${result.degraded_message || ""}`, "一致性分析完成（降级）", {
        confirmButtonText: "知道了",
      });
    } else {
      ElMessageBox.alert(summary, "一致性分析完成", { confirmButtonText: "知道了" });
    }
    return;
  }
  const totalRequirements = Number(result.total_requirements || 0);
  const reviewedCount = Number(result.reviewed_count || 0);
  const llmCount = (result.total || 0) - (result.deterministic || 0);
  const summary = `发现 ${result.total || 0} 个问题（确定性 ${result.deterministic || 0} + LLM ${llmCount}），新增澄清 ${
    result.inserted || 0
  } 条（LLM 已评审 ${reviewedCount}/${totalRequirements} 条需求）`;
  if (result.degraded) {
    await ElMessageBox.alert(`${summary}\n\n${result.degraded_message || ""}`, "一致性分析完成（降级）", { // A1
      confirmButtonText: "知道了",
    });
  } else {
    ElMessage.success(summary);
  }
}

async function pollAmbJob() {
  if (!ambJob.value) return;
  const jobId = ambJob.value.jobId;
  stopAmbPolling();
  let failures = 0;
  ambPollTimer = window.setInterval(async () => {
    if (!ambJob.value || ambJob.value.jobId !== jobId) return;
    try {
      const job = await getJob(jobId);
      failures = 0;
      const result: Record<string, any> = job.result || {};
      ambJob.value.progress = job.progress ?? 0;
      ambJob.value.chunkDone = Number(result.chunk_done ?? result.done ?? 0);
      ambJob.value.chunkTotal = Number(result.chunk_total ?? result.total ?? 0);
      ambJob.value.stageLabel = result.stage_label || "";
      ambJob.value.detail = result.stage === "judging"
        ? `精审候选 ${result.done ?? 0}/${result.total ?? 0}`
        : result.stage === "extracting_facts"
          ? `事实抽取 ${result.processed ?? 0}/${result.total ?? 0} 条需求`
          : "";
      ambJob.value.elapsedMs = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      ambJob.value.etaMs = typeof result.eta_ms === "number" ? result.eta_ms : null;
      if (job.status === "running" && job.is_stalled) {
        stopAmbPolling();
        const oldJobId = ambJob.value.jobId;
        const docId = ambJob.value.docId;
        ambJob.value = null;
        try {
          await ElMessageBox.confirm(
            "一致性分析任务已中断（后台进程可能已重启或平台被关闭）。是否重试？", // A1
            "任务已中断",
            { type: "warning", confirmButtonText: "重试", cancelButtonText: "关闭" },
          );
        } catch {
          return;
        }
        await restartAmbJob(oldJobId, docId);
        return;
      }
      if (job.status === "succeeded" || job.status === "failed") {
        stopAmbPolling();
        const oldJobId = ambJob.value.jobId;
        const docId = ambJob.value.docId;
        ambJob.value = null;
        if (job.status === "failed") {
          try {
            await ElMessageBox.confirm(`一致性分析失败：${job.error || "未知错误"}。是否重试？`, "任务失败", { // A1
              type: "warning",
              confirmButtonText: "重试",
              cancelButtonText: "关闭",
            });
          } catch {
            return;
          }
          await restartAmbJob(oldJobId, docId);
          return;
        }
        await showAmbiguitySummary(result);
      }
    } catch {
      failures += 1;
      if (failures >= 3) {
        stopAmbPolling();
        ambJob.value = null;
        ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
      }
    }
  }, 1500);
}

async function ambiguityReview(row: DocumentItem) {
  if (ambJob.value) {
    ElMessage.warning("已有一致性分析任务进行中，请等待完成"); // A1
    return;
  }
  try {
    const started = await consistencyReviewDocument(row.id);
    if (!started?.job_id) {
      ElMessage.error("未获取到评审任务编号");
      return;
    }
    ambJob.value = {
      docId: row.id,
      jobId: started.job_id,
      progress: 0,
      chunkDone: 0,
      chunkTotal: 0,
      stageLabel: "启动中",
      detail: "",
      elapsedMs: null,
      etaMs: null,
    };
    if (started.reused) ElMessage.info("该文档已有评审任务在运行，已接续展示进度");
    await pollAmbJob();
  } catch {
    /* 已由全局 axios 拦截器提示 */
  }
}

// A2：生成任务多任务映射（taskId → 状态）：同文档测试点/用例互斥、跨文档并行、页面重进重新挂接
interface GenJobState {
  taskId: number; // AiJob 任务 ID（映射键）
  docId: number;
  kind: "points" | "cases";
  progress: number;
  done: number;
  total: number;
  elapsedMs: number | null;
  etaMs: number | null;
  status: string;
  stage: string; // P2-1：后端汇报的当前阶段（planning/generating），规划期不再显示 0/0 空窗
  stageLabel: string;
}

const genJobs = ref<Map<number, GenJobState>>(new Map());
let genPollTimer: number | null = null;
let genPollBusy = false; // 轮询轮次互斥：避免请求/弹窗期间重叠
const genPollFailures = new Map<number, number>(); // taskId → 连续失败次数
/** A2：docId → 该文档当前唯一的生成任务（同文档互斥保证最多一个） */
const genJobsByDoc = computed(() => {
  const byDoc = new Map<number, GenJobState>();
  for (const job of genJobs.value.values()) {
    if (!byDoc.has(job.docId)) byDoc.set(job.docId, job);
  }
  return byDoc;
});

function formatMs(ms: number | null): string {
  if (ms === null || ms === undefined || ms <= 0) return "估算中";
  const totalSeconds = Math.round(ms / 1000);
  if (totalSeconds < 60) return `${totalSeconds} 秒`;
  return `${Math.floor(totalSeconds / 60)} 分 ${totalSeconds % 60} 秒`;
}

function formatSize(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return "-";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(1)} MB`;
}

function stopGenPolling() {
  if (genPollTimer !== null) {
    clearInterval(genPollTimer);
    genPollTimer = null;
  }
}

/** v1.2 T1-4：重试终态任务（同参数新任务，retry_count+1 幂等）；A2：新任务按新 ID 入映射 */
async function restartGenJob(oldJobId: number, kind: "points" | "cases", docId: number) {
  try {
    const retried = await retryJob(oldJobId);
    genJobs.value.set(retried.job_id, {
      taskId: retried.job_id,
      docId,
      kind,
      progress: 0,
      done: 0,
      total: 0,
      elapsedMs: null,
      etaMs: null,
      status: "running",
      stage: "",
      stageLabel: "",
    });
    startGenPolling();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

/** v1.2 T1-4：请求取消生成任务（协作式）；A2：按任务 ID 从映射移除 */
async function cancelGenJob(task: GenJobState | null | undefined) {
  if (!task) return;
  const taskId = task.taskId;
  try {
    await cancelJob(taskId);
  } catch {
    return;
  }
  await removeGenTask(taskId);
  ElMessage.info("已请求取消生成任务，将在当前步骤结束后生效");
}

/** A2：任务结束（非 running）后从映射移除，映射为空则停轮询 */
async function removeGenTask(taskId: number) {
  genPollFailures.delete(taskId);
  genJobs.value.delete(taskId);
  if (genJobs.value.size === 0) stopGenPolling();
}

/** A2：全局轮询入口：按任务 ID 各自 getJob 更新进度；无任务自动停发 */
function startGenPolling() {
  if (genPollTimer !== null || genJobs.value.size === 0) return;
  genPollTimer = window.setInterval(() => void pollGenJobs(), 2000);
}

async function pollGenJobs() {
  if (genPollBusy) return; // 上一轮仍在进行，跳过本轮避免请求/弹窗重叠
  const taskIds = Array.from(genJobs.value.keys());
  if (taskIds.length === 0) {
    stopGenPolling();
    return;
  }
  genPollBusy = true;
  try {
    for (const taskId of taskIds) {
      await pollOneGenTask(taskId);
    }
  } finally {
    genPollBusy = false;
  }
}

function buildGenJobState(
  taskId: number,
  docId: number,
  kind: "points" | "cases",
  status: string,
  result: Record<string, any>,
): GenJobState {
  return {
    taskId,
    docId,
    kind,
    progress: 0,
    done: Number(result.done ?? 0),
    total: Number(result.total ?? 0),
    elapsedMs: typeof result.elapsed_ms === "number" ? result.elapsed_ms : null,
    etaMs: typeof result.eta_ms === "number" ? result.eta_ms : null,
    status,
    stage: String(result.stage ?? ""),
    stageLabel: String(result.stage_label ?? ""),
  };
}

async function pollOneGenTask(taskId: number) {
  if (!genJobs.value.has(taskId)) return;
  let job: Job;
  try {
    job = await getJob(taskId);
  } catch {
    const failures = (genPollFailures.get(taskId) ?? 0) + 1;
    if (failures >= 3) {
      genPollFailures.delete(taskId);
      genJobs.value.delete(taskId);
      if (genJobs.value.size === 0) stopGenPolling();
      ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
    } else {
      genPollFailures.set(taskId, failures);
    }
    return;
  }
  genPollFailures.delete(taskId);
  const state = genJobs.value.get(taskId);
  if (!state) return; // 轮询期间任务已被取消/移除
  const result: Record<string, any> = job.result || {};
  state.progress = job.progress ?? 0;
  state.done = Number(result.done ?? 0);
  state.total = Number(result.total ?? 0);
  state.elapsedMs = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
  state.etaMs = typeof result.eta_ms === "number" ? result.eta_ms : null;
  state.status = job.status;
  state.stage = String(result.stage ?? state.stage);
  state.stageLabel = String(result.stage_label ?? state.stageLabel);

  if (job.status === "running" && job.is_stalled) {
    await removeGenTask(taskId);
    const { kind, docId } = state;
    try {
      await ElMessageBox.confirm(
        "生成任务已中断（后台进程可能已重启或平台被关闭）。是否重试？",
        "任务已中断",
        { type: "warning", confirmButtonText: "重试", cancelButtonText: "关闭" },
      );
    } catch {
      return;
    }
    await restartGenJob(taskId, kind, docId);
    return;
  }
  if (job.status==="cancelled") {
    await removeGenTask(taskId);
    ElMessage.info("生成已取消，已保存的草稿仍可查看。");
    await loadDocuments();
    return;
  }
  if (["succeeded", "partial_succeeded", "failed"].includes(job.status)) {
    await removeGenTask(taskId);
    const { kind, docId } = state;
    if (job.status === "failed") {
      try {
        await ElMessageBox.confirm(`生成失败：${job.error || "未知错误"}。是否重试？`, "任务失败", {
          type: "warning",
          confirmButtonText: "重试",
          cancelButtonText: "关闭",
        });
      } catch {
        await loadDocuments(); // A2：终态后刷新列表
        return;
      }
      await restartGenJob(taskId, kind, docId);
    } else {
      await showGenJobSummary(kind, docId, job.status === "partial_succeeded", result);
    }
    await loadDocuments(); // A2：任务结束（非 running）后从映射移除并刷新
  }
}

/** 生成任务成功/部分成功的汇总提示（沿用原 pollGenJob 的统计口径）
 *  P0-2：llm_status=partial 时明确展示失败接口数与路径，不再只显示普通成功；
 *  规则/fuzz 资产已保留，并给出重试入口（点击重新生成，重试不重复插入已有指纹点）。 */
async function showGenJobSummary(kind: "points" | "cases", docId: number, partial: boolean, result: Record<string, any>) {
  const stats = result;
  const combined = kind==="points" && (stats.cases || stats.cases_paused);
  const label = kind==="points" ? "测试点" : "用例";
  const summary = label+"生成"+(partial?"部分完成":"完成")+"，新增 "+(stats.to_insert || 0)+
    "，更新 "+(stats.to_update || 0)+"，跳过受保护 "+(stats.to_skip_protected || 0);
  const retained = stats.retained_optional ? "。保留原有边界或模型测试点 "+stats.retained_optional+" 个" : "";
  const effect = (type:string, stale=0, conflict=0) => stale || conflict
    ? type+"失效 "+stale+"，需核对冲突 "+conflict : "";
  const warnings = [
    effect(label, stats.to_stale, stats.to_conflict),
    effect("关联用例", stats.stale_cases, stats.conflict_cases),
    stats.cases_paused,
    stats.skipped_source && "来源变化，已跳过 "+stats.skipped_source+" 个测试点，请刷新后核对",
    !stats.cases_paused && partial && !stats.skipped_source && (stats.errors || []).length &&
      "未完成 "+stats.errors.length+" 条，请打开任务核对",
  ].filter(Boolean);
  if (["partial","unavailable","error"].includes(stats.llm_status)) {
    const failures: string[] = stats.llm_errors || [];
    const paths = failures.slice(0,3).map(message=>message.split(": ")[0]).filter(Boolean);
    warnings.push("模型补充未完成，规则结果已保留"+(paths.length ? "。影响 "+failures.length+
      " 个接口，"+paths.join("、")+(failures.length>3?" 等":"") : ""));
  }
  const text = combined ? "本次新增 "+(stats.to_insert || 0)+" 个测试点、"+(stats.cases?.to_insert || 0)+
    " 条接口用例。草稿未执行，需人工复核。" : summary+retained;
  lastDraft.value = {id:docId, text, warning:warnings.join("。")};
  if (combined) return;
  if (warnings.length || partial) ElMessage.warning([text,...warnings].join("。"));
  else ElMessage.success(text);
  if (kind==="points") {
    const brief: any = await documentStats(docId);
    ElMessage.info(
      `统计：测试点 ${brief.points_total || 0}（规则 ${brief.points_by_source?.rule || 0} / 边界 ${
        brief.points_by_source?.schemathesis || 0
      } / 模型 ${brief.points_by_source?.llm || 0}）`
    );
  }
}

function planGeneration(row:DocumentItem,kind:"points"|"cases") {
  if (genJobsByDoc.value.has(row.id) || submitting.value) return;
  generationDoc.value=row;
  generationKind.value=kind;
  prefix.value=method.value="";
  limit.value=DEFAULT_GEN_LIMIT;
  useModel.value=false;
  includeCases.value=canCombine.value && row.version===1;
  fuzz.value=false;
  generateVisible.value=true;
}

async function startGeneration() {
  const row=generationDoc.value;
  if (!row || submitting.value || limit.value==null || genJobsByDoc.value.has(row.id)) return;
  const kind=generationKind.value;
  if (!documents.value.some(d=>d.id===row.id && d.version===row.version && d.project_id===row.project_id)) {
    ElMessage.warning("文档或项目已变化，请回到列表重新选择。");
    generateVisible.value=false;
    return;
  }
  submitting.value=true;
  const params={prefix:prefix.value.trim() || undefined,method:method.value || undefined,
    expected_version:row.version,expected_project_id:row.project_id || undefined,
    limit:limit.value>0 ? limit.value : undefined,wait:false};
  try {
    const result = kind==="points" ? await generateApiPoints(row.id,fuzz.value,useModel.value,{
      ...params, include_cases:canCombine.value && includeCases.value,
    })
      : await generateApiCases(row.id,useModel.value,params);
    generateVisible.value=false;
    lastDraft.value=undefined;
    if (!active) return;
    if (result.job_id) {
      const jobId=Number(result.job_id);
      genJobs.value.set(jobId,buildGenJobState(jobId,row.id,kind,"running",{}));
      startGenPolling();
    } else {
      await showGenJobSummary(kind,row.id,false,(result.stats || result) as Record<string,any>);
      await loadDocuments();
    }
  } catch {
    // The HTTP interceptor explains the failure. Keep the user's parameters for a retry.
  } finally { submitting.value=false; }
}

async function remove(row: DocumentItem) {
  const deleted = await confirmDesignDeletion(
    token => deleteDocument(row.id, token),
    impact => `将删除文档「${row.name}」，影响需求 ${impact.requirements} 条、测试点 ${impact.testpoints} 条、用例 ${impact.testcases} 条`,
  );
  if (deleted) await loadDocuments();
}

/** A2：页面重新进入时挂接运行中的生成任务（point_gen/case_gen 且 params.document_id 存在），恢复独立轮询 */
async function reattachRunningGenJobs() {
  try {
    const jobs = await listJobs(100);
    for (const job of jobs) {
      if (job.type !== "point_gen" && job.type !== "case_gen") continue;
      if (job.status !== "running") continue;
      const docId = Number(job.params?.document_id);
      if (!docId) continue;
      if (genJobs.value.has(job.id)) continue;
      const state = buildGenJobState(
        job.id,
        docId,
        job.type === "point_gen" ? "points" : "cases",
        job.status,
        job.result || {},
      );
      state.progress = job.progress ?? 0;
      genJobs.value.set(job.id, state);
    }
    startGenPolling();
  } catch {
    /* 挂接失败不阻塞页面加载 */
  }
}

watch([projectId, invalidSource], ([value, invalid]) => {
  if (invalid) {
    ++loadRequest;
    documents.value=[];
    drawerVisible.value=false;
    return;
  }
  // 方案 60 §10：projectId 变化同步 URL project_id（保留 upload 等其他 query）
  syncProjectQuery(value);
  if (listReady.value) { documents.value=[]; void loadDocuments(); }
  if (uploadFocus.value) void focusUploadEntry();
});

// URL → 状态：同路由 query 变化（工作台/项目页深链、浏览器前进后退）时同步项目视图与 ?upload=1
watch(
  () => route.query,
  (q) => {
    if (invalidSource.value) return;
    const parsed = parseProjectQuery(q as Record<string, unknown>);
    const nextProject = resolveProjectId(parsed, projects.value);
    if (nextProject !== projectId.value) {
      projectId.value = nextProject;
    }
    const nextUploadFocus = q.upload === "1";
    if (nextUploadFocus !== uploadFocus.value) {
      uploadFocus.value = nextUploadFocus;
      if (nextUploadFocus) void focusUploadEntry();
    }
  },
);

onMounted(initialize);
watch(focusId,focusSource);
async function initialize() {
  try { await loadProjects(); }
  catch {
    loadError.value="项目加载失败，尚未读取文档。";
    return;
  }
  listReady.value=true;
  if (invalidSource.value) { hydrated.value=true; return; }
  await loadDocuments();
  // A2：重新进入页面时挂接运行中的生成任务（恢复进度轮询）
  await reattachRunningGenJobs();
  // hydration 完成后才允许 state→URL 回写，避免深链参数被默认值覆盖
  hydrated.value = true;
  // URL 归一仅处理旧别名和全部项目，保留无效来源以便明确清除。
  const parsed = parseProjectQuery(route.query as Record<string, unknown>);
  if (parsed.rawAll || parsed.legacy) {
    applyQueryPatch({
      project_id: projectId.value === null ? null : String(projectId.value),
      projectId: null,
    });
  }
  // 方案 60 §5.3：?upload=1 聚焦/高亮上传入口（浏览器限制下不保证自动弹原生文件框）
  uploadFocus.value = route.query.upload === "1";
  if (uploadFocus.value) await focusUploadEntry();
  await openDocumentFromQuery();
}

/** 方案 71：?document_id= 对象深链（工作台最近操作/全部记录）→ 打开文档版本抽屉；不存在则提示并清理参数。 */
async function openDocumentFromQuery() {
  const raw = route.query.document_id;
  if (raw === undefined) return;
  const id = Number(Array.isArray(raw) ? raw[0] : raw);
  if (Array.isArray(raw) || !/^\d+$/.test(String(raw)) || !Number.isSafeInteger(id) || id <= 0) {
    applyQueryPatch({ document_id: null });
    return;
  }
  if (loadError.value) return;
  let row = documents.value.find((item) => item.id === id);
  if (!row && isAllProjects.value) {
    try {
      const detail = await getDocument(id, { silent: true });
      row = { id, name: String((detail as any)?.name || `文档 #${id}`) } as DocumentItem;
    } catch {
      row = undefined;
    }
  }
  if (row) {
    try {
      await openVersions(row);
    } catch {
      ElMessage.warning(`文档 #${id} 版本历史加载失败，请稍后重试`);
    }
    return;
  }
  ElMessage.warning(`当前范围找不到文档编号 ${id}，请核对项目和版本。`);
  applyQueryPatch({ document_id: null });
}

watch(
  () => route.query.document_id,
  (value, oldValue) => {
    if (value === oldValue) return;
    if (value !== undefined) void openDocumentFromQuery();
  },
);
let active=true;
onUnmounted(() => {
  active=false;
  stopGenPolling();
  stopAmbPolling();
});
</script>

<style scoped>
.add-owner{display:flex;align-items:center;flex-wrap:wrap;gap:8px;grid-column:1/-1;min-width:0}
.add-owner .el-input{max-width:260px}
.add-owner .el-button+.el-button{margin-left:0}
.add-owner span{overflow-wrap:anywhere}
.document-filters>.muted{overflow-wrap:anywhere;min-width:0}
.document-caption,.doc-progress,.document-design { display:flex; gap:6px 12px; align-items:center; flex-wrap:wrap; }
.document-caption,.doc-progress { color:var(--app-text-secondary); font-size:13px; line-height:1.6; }
.document-caption { justify-content:space-between; margin-bottom:10px; }
.doc-progress .el-button { margin:0; font-size:13px; }
.document-design { justify-content:space-between; padding-block:6px; }
.document-design.featured { background:#eef5ff; border-radius:8px; padding:6px; }
.document-design .asset-actions { flex-shrink:0; }
.formats { font-size:13px; color:var(--app-text-secondary); line-height:1.6; }
.formats summary { cursor:pointer; }
.draft-result { margin-top:6px; line-height:1.6; font-size:13px; color:#285f49; }
.gen-params { display:grid; gap:12px; min-width:0; line-height:1.6; overflow-wrap:anywhere; }
.gen-params > label:not(.el-checkbox) { display:grid; gap:4px; }
.gen-params .el-checkbox { display:flex; align-items:flex-start; margin:0; height:auto; }
.gen-params :deep(.el-checkbox__input) { margin-top:4px; }
.gen-params :deep(.el-checkbox__label) { white-space:normal; line-height:1.55; }
.doc-versions .json { white-space:pre-wrap; overflow-wrap:anywhere; }
@media (max-width:900px) {
  .document-filters .formats { grid-column:1 / -1; }
  .document-caption { display:none; }
  .document-design { padding:0; }
}
/* ?upload=1：上传入口高亮（不依赖自动弹文件框，聚焦 + 描边提示用户点击） */
.upload-anchor {
  display: inline-flex;
  border-radius: 8px;
  transition: box-shadow 0.2s ease;
}
.upload-anchor.upload-highlight {
  box-shadow: 0 0 0 2px var(--app-brand, #2563eb), 0 0 0 5px rgba(37, 99, 235, 0.16);
}
</style>
