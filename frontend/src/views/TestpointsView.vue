<template>
  <div class="page" v-if="projectLoadFailed">
    <el-alert title="尚未确认当前项目范围，请重新加载。" type="warning" show-icon :closable="false">
      <el-button type="primary" plain @click="initializePage">项目加载失败，重试</el-button>
    </el-alert>
  </div>
  <div v-else-if="projectListPending" class="page"><el-skeleton :rows="5" aria-label="正在加载项目" animated /></div>
  <div v-else-if="invalidSource" class="page">
    <el-alert title="项目或来源编号不完整或超出范围，未加载列表。" type="warning" show-icon :closable="false">
      <a :href="router.resolve({path:route.path, query:{project_id:String(projectId ?? 0)}}).href">{{ projectScopeInvalid ? "清除无效项目和筛选，查看全部项目" : "清除筛选，查看当前项目" }}</a>
    </el-alert>
  </div>
  <div v-else class="page asset-review-page">
    <EvaluationReturn v-if="!detailVisible" />
    <ReviewReturn v-if="!detailVisible" :pending="savingEdit || decisionPending" />
    <DesignFlow stage="testpoints" :project-label="projectLabel" :result="generationResult" :scope="designScope" :context="scopeTitle"
      :advice="pointAdvice" :loading="listBusy" :queue="queue" :total="total" :count="points.length" @inspect="readDetail">
      <template v-if="!listBusy && !selection.length && !caseJobRunning">
        <el-button v-if="upgrade" type="primary" @click="openConfirmedUpload(router,upgrade)">按第 {{upgrade.version}} 版在本机起草</el-button>
          <el-button v-else-if="queue.ready.length" type="primary" @click="openDetail(queue.ready[0])">复核测试点</el-button>
        <template v-else-if="checkingSource || pendingSource">
          <el-button v-if="checkingSource" type="primary" loading disabled>核对来源中</el-button>
          <el-button v-else-if="pendingSource" type="primary" @click="router.push(pendingSource.to)">{{ pendingSource.label }}</el-button>
          <el-button v-if="nextPage" link type="primary" @click="morePoints">继续下一页</el-button>
        </template>
        <el-button v-else-if="nextPage" type="primary" @click="morePoints">继续下一页</el-button>
        <el-button v-else-if="canDraft.length" type="primary" :loading="generatingCases"
          @click="generateCases(canDraft.map(row=>row.id),false,true)">生成功能用例（{{ canDraft.length }} 个点）</el-button>
        <el-button v-else-if="showCases" type="primary" @click="goToCases">查看已有用例</el-button>
        <el-button v-else-if="queue.paused.length" type="primary" plain @click="openDetail(queue.paused[0])">核对第一条</el-button>
        <el-button v-else-if="scopeTotal===0" type="primary" @click="goToSource">{{ fromDocument ? "去文档中心" : "去需求页" }}</el-button>
        <el-button v-else-if="scopeTotal" type="primary" plain @click="showAllPoints">看全部状态（{{ scopeTotal }} 个）</el-button>
        <el-button v-else-if="reviewStatus || sourceFilter || staleFilter!==null" type="primary" plain @click="showAllPoints">查看全部状态</el-button>
        <el-button v-else-if="fromDocument" type="primary" plain @click="goToSource">回文档生成</el-button>
        <el-button v-else-if="!points.length" type="primary" plain @click="goToSource">去需求页</el-button>
      </template>
    </DesignFlow>
    <ModuleNavigation v-if="!invalidSource && !detailVisible" :scope="designScope"
      :requirements="requirements" :disabled="listBusy || !!selection.length" />
    <el-alert v-if="batchNotice" class="review-conflict" :title="batchNotice" type="warning" show-icon :closable="false" />
    <div class="asset-source" v-if="finishedCaseLink">
      <router-link :to="{path:'/testcases',query:finishedCaseLink}">查看上一批测试点对应的用例</router-link>
    </div>
    <ApiDesignScope v-if="apiDocument" :id="apiDocument" :project-id="projectId" kind="测试点"
      @clear="applyQueryPatch({api_document_id:null})" />
    <div class="toolbar asset-filters" :class="{
      'scoped-filters': canFoldDesignScope(designScope, reviewStatus, loadError),
      'short-filters': !moreFilters && staleFilter===null && !sourceFilter
    }">
      <div class="asset-source primary-filter" v-if="designDocument || scopedPoints.length">
        <el-tag v-if="designDocument" closable @close="applyQueryPatch({design_doc:null})">仅文档 {{ designDocument }} 下的测试点</el-tag>
        <el-tag v-if="scopedPoints.length" closable @close="applyQueryPatch({design_points:null,design_type:null})">
          仅查看关联的 {{ scopedPoints.length }} 个测试点
        </el-tag>
      </div>
      <el-select class="scope-select primary-filter" v-model="projectId" filterable placeholder="选择项目" style="width: 248px" @change="onProjectScopeChange">
        <el-option label="全部项目" :value="0" />
        <el-option label="未归属" :value="-1" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <!-- docs/plans/51 §2.6：需求候选只能按单项目加载；全部项目下禁用，避免展示不完整选项 -->
      <el-select
        class="scope-select" :class="{'primary-filter': requirementIds.length}" v-model="requirementIds"
        placeholder="按需求筛选测试点（可搜索/多选）"
        multiple
        filterable
        collapse-tags
        collapse-tags-tooltip
        clearable
        :disabled="isAllProjects"
        style="width: 300px"
      >
        <el-option v-for="item in requirements" :key="item.id" :label="item.title + ' · 编号 ' + item.id" :value="item.id" />
      </el-select>
      <span v-if="isAllProjects" class="muted" style="font-size: 12px">按需求筛选请先选择具体项目</span>
      <!-- 深链带入的需求过滤在全部项目下仍生效：用可关闭标签展示，不藏在禁用下拉里 -->
      <el-tag
        v-for="id in isAllProjects ? requirementIds : []"
        :key="`req-${id}`"
        closable
        size="small"
        type="info"
        @close="removeRequirementFilter(id)"
      >
        仅需求编号 {{ id }}{{ requirementTitleOf(id) ? `（${requirementTitleOf(id)}）` : "" }}
      </el-tag>
      <DesignReviewFilter v-model="reviewStatus" :hide-shortcut="scopeTotal !== undefined" />
      <!-- docs/plans/55：来源筛选（需求模板/AI 补充/规则推导/接口模糊测试），支持 URL 深链 source= -->
      <el-select v-model="sourceFilter" placeholder="来源" clearable style="width: 140px">
        <el-option label="需求模板" value="requirement" />
        <el-option label="AI 补充" value="llm" />
        <el-option label="规则推导" value="rule" />
        <el-option label="接口模糊测试" value="schemathesis" />
      </el-select>
      <el-select v-model="staleFilter" placeholder="数据状态" clearable :value-on-clear="clearToNull" style="width: 120px">
        <el-option label="生效中" :value="false" />
        <el-option label="仅已失效" :value="true" />
      </el-select>
      <el-button class="primary-filter" @click="loadPoints">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
      <el-button class="scope-toggle" link title="切换项目或来源，调整状态和抽样条件" type="primary" :aria-expanded="moreFilters"
        @click="moreFilters=!moreFilters" v-if="staleFilter===null && !sourceFilter">
        {{ moreFilters ? '收起筛选' : '更多筛选与抽样' }}
      </el-button>
    </div>
    <div v-if="selection.length" class="toolbar asset-batch" aria-label="测试点批量操作">
      <span v-if="selection.some(item=>item.api_spec_id)" class="muted">接口测试点请回来源文档生成接口用例。</span>
      <el-button
        type="primary"
        :disabled="selection.length === 0"
        v-if="!selection.some(item=>item.api_spec_id)"
        :loading="generatingCases || caseJobRunning"
        title="从所选的需求测试点起草功能用例"
        @click="generateCases()"
      >
        批量生成功能用例
      </el-button>
      <el-button type="success" :disabled="selection.length === 0" @click="bulk('approve')">批量通过</el-button>
      <el-button type="warning" :disabled="selection.length === 0" @click="bulk('reject')">批量驳回</el-button>
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <span class="muted">已选 {{ selection.length }} 条</span>
    </div>

    <el-card v-if="caseJobId !== null && caseJobStatus === 'running'" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin-bottom: 8px">
        <span>用例生成进度</span>
        <el-tag size="small" type="info">后台生成中</el-tag>
      </div>
      <el-progress :percentage="caseJobProgress" />
      <div class="muted" style="margin-top: 6px">
        测试点 {{ caseJobDone }}/{{ caseJobTotal }} · 已用时 {{ formatDuration(caseJobElapsedMs) }} · 预计剩余
        {{ caseJobEtaMs == null ? "估算中…" : `约 ${formatDuration(caseJobEtaMs)}` }}
      </div>
    </el-card>

    <el-table class="asset-table"
      :data="points"
      v-loading="loading"
      size="small"
      :max-height="narrow ? undefined : 'calc(100vh - 330px)'"
      @selection-change="(rows: any[]) => (selection = rows)"
    >
      <!-- B2 批量复核跳过失效：失效（stale）行不可勾选，批量通过/驳回不再误操作 -->
      <el-table-column type="selection" width="40" :selectable="(row: TestPoint) => !row.stale" />
      <template v-if="!narrow">
      <!-- docs/plans/51 §2.4：全部项目视图必须能辨认每行归属；单项目视图隐藏 -->
      <el-table-column v-if="isAllProjects && !compactTable" label="项目" width="110" show-overflow-tooltip>
        <template #default="{ row }">{{ projectNameOf(row.project_id, projects) }}</template>
      </el-table-column>
      <el-table-column prop="title" label="测试点" min-width="215">
        <template #default="{ row }">
          <button type="button" class="asset-name" @click="openDetail(row)">{{ row.title }}</button>
          <div v-if="row.approval_blocker && !row.stale" class="asset-blocked" :title="row.approval_blocker">{{row.newer_document ? "文档第 "+row.newer_document.previous+" 版已被替换" : "需处理 · 核对依据"}}</div>
          <div class="asset-identity">编号 {{ row.id }}</div>
          <div v-if="compactTable" class="asset-meta">
            <span v-if="isAllProjects">{{ projectNameOf(row.project_id, projects) }}</span>
            <span v-if="row.module_name">{{ row.module_name }}</span>
            <span>{{ categoryLabel(row.category) }}</span>
            <span>{{ sourceLabel(row.source) }}</span>
            <span>{{ row.priority }}</span>
          </div>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="!compactTable" prop="module_name" label="模块" width="90" show-overflow-tooltip />
      <el-table-column v-if="!compactTable" label="类型" width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ categoryLabel(row.category) }}</template>
      </el-table-column>
      <el-table-column v-if="!compactTable" prop="priority" label="优先级" width="80" />
      <el-table-column label="复核与依据" width="120">
        <template #default="{ row }"><AssetReviewState :row="row" /></template>
      </el-table-column>
      <el-table-column v-if="!compactTable" label="来源" width="80">
        <template #default="{ row }">{{ sourceLabel(row.source) }}</template>
      </el-table-column>
      </template>
      <el-table-column :key="narrow ? 'summary' : 'actions'"
        :label="narrow ? `测试点 · 共 ${total} 条，勾选后可批量操作` : '操作'"
        :width="narrow ? undefined : 184">
        <template #default="{ row }">
          <div v-if="narrow" class="asset-summary">
            <button type="button" class="asset-name" @click="openDetail(row)">{{ row.title }}</button>
            <div v-if="row.approval_blocker && !row.stale" class="asset-blocked" :title="row.approval_blocker">{{row.newer_document ? "文档第 "+row.newer_document.previous+" 版已被替换" : "需处理 · 核对依据"}}</div>
          <div class="asset-identity">编号 {{ row.id }}</div>
            <div class="asset-meta">
              <el-tag v-if="row.stale" size="small" type="info">已失效</el-tag>
              <el-tag v-if="row.newer_document" type="info" size="small">旧版 · {{reviewLabel(row.review_status)}}</el-tag>
              <el-tag v-else size="small" :type="reviewTagType(row.review_status)">{{ reviewLabel(row.review_status) }}</el-tag>
              <el-tag v-if="!row.newer_document && credibilityLevel(row).label !== reviewLabel(row.review_status)" size="small"
                :type="credibilityLevel(row).type" :title="credibilityLevel(row).hint">{{ credibilityLevel(row).label }}</el-tag>
              <span>{{ row.priority }}</span>
              <span v-if="isAllProjects">{{ projectNameOf(row.project_id, projects) }}</span>
              <span v-if="row.module_name">{{ row.module_name }}</span>
              <span>{{ categoryLabel(row.category) }}</span>
              <span>{{ sourceLabel(row.source) }}</span>
              <span v-if="row.review_reason && !reviewDecided(row.review_status)">{{ reviewReasonLabel(row.review_reason) }}</span>
            </div>
          </div>
          <div class="asset-actions">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button v-if="!row.api_spec_id && !row.stale && row.review_status==='approved' && !row.case_count && !designDocument"
              link type="primary" :disabled="generatingCases || caseJobRunning" @click="generateCases([row.id])">生成用例</el-button>
            <DesignActions :label="row.title" allow-delete @remove="remove(row)">
              <el-dropdown-item v-if="!row.api_spec_id && !row.stale && ['approved','draft','generated'].includes(row.review_status)
                && (row.review_status!=='approved' || row.case_count || designDocument)"
                :disabled="generatingCases || caseJobRunning" @click="generateCases([row.id])">
                {{ row.case_count?'重新生成用例':row.review_status==='approved'?'从本条生成用例':'从草稿生成用例' }}
              </el-dropdown-item>
              <el-dropdown-item v-if="row.api_document_id" @click="goToApiDocument(row)">回到接口文档</el-dropdown-item>
              <el-dropdown-item v-if="row.api_spec_id" @click="gotoTestcases({project_id:row.project_id ?? 0,
                case_type:'api',test_point_id:row.id,status:'all',api_document_id:row.api_document_id || undefined})">查看接口用例</el-dropdown-item>
              <el-dropdown-item @click="openEdit(row)">编辑</el-dropdown-item>
              <el-dropdown-item v-if="row.stale" :disabled="!!restoringId" @click="restore(row)">恢复为有效</el-dropdown-item>
            </DesignActions>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <span v-if="loading">正在加载测试点…</span>
        <el-empty v-else-if="loadError" :description="`测试点加载失败：${loadError}`" :image-size="70">
          <el-button size="small" type="primary" @click="loadPoints">重试</el-button>
        </el-empty>
        <el-empty v-else :description="testpointEmptyText" :image-size="70">
          <el-button v-if="hasTestpointFilters" size="small" :link="scopeTotal !== undefined" @click="clearTestpointFilters">清空筛选，查看全部项目</el-button>
        </el-empty>
      </template>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      :page-sizes="[20, 50, 100]"
      layout="sizes, prev, pager, next, total"
      :pager-count="narrow ? 5 : 7" :size="narrow ? 'small' : 'default'"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="loadPoints"
      @size-change="onSizeChange"
    />

    <el-dialog v-model="editVisible" title="编辑测试点" width="min(560px, 94vw)" :before-close="editor.beforeClose">
      <el-form :model="editForm" :disabled="savingEdit" :label-position="narrow ? 'top' : 'right'" label-width="90px">
        <el-form-item label="标题"><el-input v-model="editForm.title" /></el-form-item>
        <el-form-item label="模块"><el-input v-model="editForm.module_name" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="editForm.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="预期行为">
          <el-input v-model="editForm.expected_behavior" :readonly="!!editForm.semantic_review" type="textarea" :rows="2" />
          <span v-if="editForm.semantic_review" class="muted">修改已核验预期请用详情里的「重新关联／修订预期」，保存前可预演影响。</span>
        </el-form-item>
        <el-form-item label="前置条件"><el-input v-model="editForm.preconditionsText" type="textarea" :rows="2" placeholder="每行一条" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="editForm.category" filterable allow-create default-first-option style="width: 180px">
            <el-option label="正向" value="positive" />
            <el-option label="负向" value="negative" />
            <el-option label="边界" value="boundary" />
            <el-option label="权限" value="permission" />
            <el-option label="状态流转" value="state" />
            <el-option label="幂等" value="idempotent" />
            <el-option label="业务" value="business" />
            <el-option label="鉴权" value="auth" />
            <el-option label="缺失" value="missing" />
            <el-option label="类型" value="type" />
            <el-option label="枚举" value="enum" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="editForm.priority" style="width: 120px">
            <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
          </el-select>
        </el-form-item>
        <el-form-item label="复核状态">
          <el-select v-model="editForm.review_status" style="width: 160px">
            <el-option label="草稿" value="draft" />
            <el-option label="待复核" value="needs_review" />
            <el-option label="已通过" value="approved" :disabled="approvalBlocked(editForm)" />
            <el-option label="已驳回" value="rejected" />
          </el-select>
        </el-form-item>
        <!-- B3 编辑补复核原因：仅「待复核」可编辑；其他状态已有原因只读展示、无原因隐藏 -->
        <el-form-item v-if="reviewReasonVisible" :label="reviewDecided(editForm.review_status) ? '原复核原因' : '复核原因'">
          <el-input
            v-if="reviewReasonEditable"
            v-model="reasonText"
            type="textarea"
            :rows="2"
            placeholder="例如：依据不足/规则未确认等，保存后展示在详情"
          />
          <span v-else class="muted">{{ reviewReasonLabel(editForm.review_reason, editForm.review_status) }}</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <DraftConflict v-if="editor.saveConflict.value" field="testpoint_id" :id="editForm.id" />
        <el-button @click="editor.beforeClose(()=>editVisible=false)">取消</el-button>
        <el-button type="primary" :loading="savingEdit" @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-drawer class="review-drawer" v-model="detailVisible" title="测试点详情" size="min(100vw, max(900px, 55vw))">
      <EvaluationReturn v-if="detailVisible" compact />
      <ReviewReturn :pending="savingEdit || decisionPending" />
      <el-alert v-if="detailError" type="error" :title="detailError" :closable="false" show-icon>
        <el-button @click="readDetail(detailId)">重试加载详情</el-button>
      </el-alert>
      <el-skeleton v-else-if="!detail" :rows="5" animated />
      <template v-if="detail">
        <el-alert v-if="reviewNotice" class="review-conflict" :title="reviewNotice" type="warning" show-icon :closable="false" />
        <section class="record-header">
          <div class="record-label">测试点编号 {{ detail.id }}</div>
          <div class="asset-meta" v-if="detail.requirement_id">来源需求
            <AssetOrigin kind="requirement" :id="detail.requirement_id" :title="detail.requirement_title"
              :project-id="detail.project_id" :scope="designScope" :point-id="detail.id" />
          </div>
          <h3>{{ detail.title }}</h3>
          <div class="asset-meta">
            <el-tag size="small" :type="reviewTagType(detail.review_status)">{{ reviewLabel(detail.review_status) }}</el-tag>
            <el-tag size="small" :type="reasoningTagType(detail.reasoning_type)">{{ reasoningLabel(detail.reasoning_type) }}</el-tag>
            <span>{{ detail.priority }}</span>
            <span>{{ categoryLabel(detail.category) }}</span>
            <span>v{{ detail.version ?? 1 }}</span>
          </div>
        </section>
        <div v-if="detail.api_spec_id" class="api-point-next">
          <span v-if="detail.api_document_id">来源接口文档编号 {{ detail.api_document_id }}，请在该文档中生成接口用例。</span>
          <span v-else>未找到可用的来源接口文档，请核对项目和资料。</span>
          <el-button v-if="detail.api_document_id" link type="primary" @click="goToApiDocument(detail)">返回来源文档</el-button>
          <el-button link type="primary" @click="gotoTestcases({project_id:detail.project_id ?? 0,
            case_type:'api',test_point_id:detail.id,status:'all',api_document_id:detail.api_document_id || undefined})">查看接口用例</el-button>
        </div>
        <DesignGuide v-if="detailVisible && detail.project_id && detail.requirement_id && !detail.api_spec_id"
          ref="designGuide" stage="point" :project-id="detail.project_id" :projects="projects"
          :requirement-id="detail.requirement_id" :point-id="detail.id" :point-quote="detail.expected_behavior" :scope="designScope"
          :document-id="detail.requirement_document_id" :busy="generatingCases || caseJobRunning"
          @make-cases="generateCases([detail.id],true)" @reload="refreshPointGroup" />
        <div class="toolbar" style="margin-bottom: 8px">
          <!-- F2 恢复入口：stale 测试点先恢复再复核（与「先恢复再复核」门禁一致） -->
          <el-tag v-if="detail.stale" size="small" type="info">已失效</el-tag>
          <el-button
            v-if="detail.stale"
            size="small"
            type="primary"
            plain
            :loading="restoringId === detail.id"
            title="清除「已失效」标记，恢复为有效；不自动恢复下游用例（上游失效需先恢复上游）"
            @click="restore(detail)"
          >
            恢复为有效
          </el-button>
          <el-button
            v-if="detail.review_status !== 'approved'"
            size="small"
            type="success"
            :disabled="decisionPending || Boolean(detail.stale) || approvalBlocked(detail)"
            :title="detail.stale ? '已失效测试点不能复核：请先恢复为有效' : approvalBlocked(detail) ? (detail.approval_blocker || '请先核验业务语义和原文依据') : '通过后锁定，重新生成不会覆盖'"
            @click="quickReview('approve')"
          >
            通过并锁定
          </el-button>
          <el-button
            v-if="detail.review_status !== 'rejected'"
            size="small"
            type="danger"
            plain
            :disabled="decisionPending || Boolean(detail.stale)"
            :title="detail.stale ? '已失效测试点不能复核：请先恢复为有效' : '驳回后不会被重新生成覆盖'"
            @click="quickReview('reject')"
          >
            驳回
          </el-button>
          <el-button v-if="detail.case_count" size="small" type="primary" plain
            @click="showRelatedCases(detail)">
            查看关联用例（{{detail.case_count}}）
          </el-button>
          <el-button size="small" @click="openEdit(detail)">编辑</el-button>
        </div>
        <dl class="point-fields">
          <template v-if="detail.description"><dt>描述</dt><dd>{{ detail.description }}</dd></template>
          <template v-if="detail.preconditions?.length"><dt>前置条件</dt><dd>{{ detail.preconditions.join("；") }}</dd></template>
          <dt>预期行为</dt><dd><strong>{{ detail.expected_behavior || "未填写" }}</strong></dd>
          <dt>来源</dt><dd>{{ (detail.sources || []).map(sourceLabel).join("、") || sourceLabel(detail.source) }}</dd>
          <template v-if="detail.module_name"><dt>模块</dt><dd>{{ detail.module_name }}</dd></template>
        </dl>
        <section class="semantic-panel">
        <h4>业务语义核验</h4>
        <div v-if="!detail.semantic_review && !detail.approval_blocker" class="muted">历史未核验，不代表语义一致。</div>
        <div v-else-if="!detail.semantic_review?.checks?.length && !detail.approval_blocker" class="muted">缺少可核验目标或原文依据，请重新核对。</div>
        <div v-for="(check,index) in detail.semantic_review?.checks || []" :key="index" class="semantic-check">
          <el-tag size="small" :type="check.eligible?'success':check.verdict==='conflict'?'danger':'warning'">
            {{ check.eligible?'一致':check.verdict==='conflict'?'冲突':check.findings?.some(f=>f.code==='UPSTREAM_REVIEW')?'待复核':'需澄清' }}
          </el-tag>
          <span v-if="check.rule_id" class="muted">规则编号 {{ check.rule_id }}</span>
          <template v-for="finding in check.findings" :key="finding.code">
            <div v-if="finding.reason !== detail.approval_blocker">{{ finding.reason }}</div>
          </template>
        </div>
        <p v-if="approvalBlocked(detail)" class="semantic-blocker">{{ detail.approval_blocker || "当前依据或预期未核验通过，暂不能批准。请核对原文或提出澄清。" }}</p>
        <div v-if="detail.requirement_id" class="semantic-actions">
          <el-button v-if="detail.requirement_title" size="small" @click="showOriginal(detail)">定位原文</el-button>
          <el-button size="small" :disabled="detail.locked || detail.stale || ['approved','rejected'].includes(detail.review_status)" @click="openSemanticRebind">重新关联／修订预期</el-button>
          <el-button size="small" :disabled="detail.stale" @click="askSemanticClarification">提出澄清</el-button>
        </div>
        </section>
        <h4>关联业务规则</h4>
        <el-empty v-if="(detail.rule_refs || []).length === 0" description="未关联具体业务规则" :image-size="60" />
        <el-table v-else :data="detail.rule_refs" size="small">
          <el-table-column prop="name" label="规则" min-width="140" />
          <el-table-column label="依据" width="100">
            <template #default="{ row }">{{ row.explicit ? "明确" : "推断" }}</template>
          </el-table-column>
        </el-table>

        <h4>来源证据</h4>
        <p v-if="!detail.evidence?.length" class="muted">暂无原文证据，推断内容需人工确认。</p>
        <el-timeline v-else>
          <el-timeline-item v-for="(item, index) in detail.evidence" :key="index">
            <div>{{ item.quote }}</div>
            <div class="muted">{{ item.section || "原文" }}<template v-if="item.page != null"> · 第{{ item.page }}页</template></div>
          </el-timeline-item>
        </el-timeline>
      </template>
    </el-drawer>

    <el-dialog v-model="semanticVisible" title="重新关联与语义核验" width="min(720px,94vw)">
      <el-alert title="先预演，显示受影响用例；已保护用例保留内容并提示冲突。" type="info" :closable="false" />
      <el-form label-position="top">
        <el-form-item label="当前需求规则">
          <el-select v-model="semanticForm.rule_id" @change="semanticForm.evidence_id=null; semanticPreview=null" style="width:100%">
            <el-option v-for="r in semanticRules" :key="r.id" :value="r.id" :label="r.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="原文证据">
          <el-select v-model="semanticForm.evidence_id" @change="semanticPreview=null" style="width:100%">
            <el-option v-for="e in semanticEvidence" :key="e.id" :value="e.id" :label="e.quote" />
          </el-select>
        </el-form-item>
        <el-alert v-if="!semanticRules.length" title="没有带有效证据的明确规则，请先核对需求与原文。" type="warning" :closable="false" />
        <div v-if="selectedQuote" class="semantic-quote">
          <strong>对照原文</strong>
          <p>{{ selectedQuote }}</p>
          <el-button link type="primary" :disabled="semanticBusy" @click="semanticForm.expected_behavior=selectedQuote; semanticPreview=null">将原句填入预期</el-button>
          <span class="muted">仍需预演，现状和推断需先澄清。</span>
        </div>
        <el-form-item label="修订后的可观察预期"><el-input v-model="semanticForm.expected_behavior" type="textarea" :rows="3" @input="semanticPreview=null" /></el-form-item>
        <el-form-item label="人工理由"><el-input v-model="semanticForm.reason" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template v-if="semanticPreview">
        <el-alert :title="semanticPreview.assessment.eligible?'核验一致':semanticPreview.assessment.verdict==='conflict'?'明确冲突':'尚需确认'" :type="semanticPreview.assessment.eligible?'success':'warning'" :closable="false" />
        <p v-for="finding in semanticPreview.assessment.findings" :key="finding.code">{{ finding.reason }}</p>
        <p>受影响用例 {{ semanticPreview.affected_cases.length }} 条，其中受保护 {{ semanticPreview.affected_cases.filter(c=>c.protected).length }} 条。</p>
      </template>
      <template #footer><el-button @click="semanticVisible=false">取消</el-button>
        <el-button :loading="semanticBusy" :disabled="!semanticForm.evidence_id || !semanticForm.expected_behavior.trim()" @click="previewSemantic">预演</el-button>
        <el-button type="primary" :loading="semanticBusy" :disabled="!semanticPreview || !semanticForm.reason.trim()" @click="saveSemantic">确认修改</el-button></template>
    </el-dialog>

    <SampleReviewDialog v-model="sampleVisible" target-type="testpoint" :project-id="projectId" @open="onSampleOpen" />
  </div>
</template>

<script setup lang="ts">
import ReviewReturn from "@/components/ReviewReturn.vue";
import EvaluationReturn from "@/components/EvaluationReturn.vue";
import DraftConflict from "@/components/DraftConflict.vue";
import { useReviewRecovery } from "@/composables/useReviewRecovery";
import { useDesignDraft } from "@/composables/useDesignDraft";
import ApiDesignScope from "@/components/ApiDesignScope.vue";
import { showDesignResult } from "@/utils/designResult";
import { takeDesignResult } from "@/utils/designResult";
import DesignReviewFilter from "@/components/DesignReviewFilter.vue";
import DesignFlow from "@/components/DesignFlow.vue";
import ModuleNavigation from "@/components/ModuleNavigation.vue";
import { openConfirmedUpload } from "@/utils/uploadAnalysis";
import { afterDecision, documentUpgrade, canFoldDesignScope, designPath, hasLaterReviews, inDesignScope, originPath, retainedCaseType, pageReviewSource, readReviewList, reviewQueue, reviewFirst, reviewSourceIds, soleApproved } from "@/utils/designFlow";
import { useDesignFilters } from "@/composables/useDesignFilters";
import DesignActions from "@/components/DesignActions.vue";
import DesignGuide from "@/components/DesignGuide.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import "@/styles/asset-review.css";
import AssetReviewState from "@/components/AssetReviewState.vue";
import { confirmDesignDeletion, reportBatch, reviewBatch, revisionOf } from "@/utils/reviewBatch";
import AssetOrigin from "@/components/AssetOrigin.vue";
import { assetIds, useReviewDetail } from "@/composables/useReviewDetail";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { getJob } from "@/api/jobs";
import { runQualityCheck } from "@/api/quality";
import type { Project } from "@/api/projects";
import { useProjectList } from "@/composables/useProjectList";
import { listRequirements, getRequirement } from "@/api/requirements";
import { useDesignRequirements } from "@/composables/useDesignRequirements";
import {
  bulkDeleteTestpoints,
  bulkReviewTestpoints,
  deleteTestpoint,
  generateFunctionalCases,
  getTestpoint,
  listTestpoints,
  manualReviewTestpoint,
  patchTestpoint,
  restoreTestpoint,
  semanticRebind,
  semanticClarification,
  type TestPoint,
  type TestPointDetail,
} from "@/api/testpoints";
import {
  categoryLabel,
  credibilityLevel,
  reasoningLabel,
  reasoningTagType,
  reviewLabel,
  reviewDecided, reviewReasonLabel, reviewReasonInput, changedReviewReason,
  reviewTagType,
  sourceLabel,
} from "@/utils/labels";
import {
  patchQuery,
  projectNameOf,
  queryEquals,
  resolveProjectScope,
} from "@/utils/projectScope";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";


const router = useRouter();
const route = useRoute();
const generationResult = ref(takeDesignResult(route.fullPath));

const designGuide = ref<InstanceType<typeof DesignGuide>>();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const projectScopeInvalid = ref(false);
const requirementIds = ref<number[]>([]);
const sourceIds = computed(() => route.query.requirement_ids === undefined
  ? assetIds(route.query.requirement_id)
  : route.query.requirement_id === undefined ? assetIds(route.query.requirement_ids, true) : null);
const moreFilters = ref(false);
const { apiDocument, designDocument, scopedPoints, badScope, sourceKey, sourceParams, clearSources, sourcePatch } = useDesignFilters();
const invalidSource = computed(() => projectScopeInvalid.value || badScope.value || sourceIds.value === null);

/** query 参数归一为字符串（数组取首项；缺省/非字符串 → 空串）。 */
function rawQueryString(raw: unknown): string {
  if (Array.isArray(raw)) return raw.length ? String(raw[0]) : "";
  return typeof raw === "string" ? raw : "";
}

/** 深链带需求过滤（requirement_id/requirement_ids）时默认展示全部，避免草稿被待复核筛选挡住。 */
function hasRequirementDeepLink(query: Record<string, unknown>): boolean {
  return typeof query.requirement_id === "string" || typeof query.requirement_ids === "string";
}

/**
 * 方案 60 §5.3：review_status=all ↔ 内部空串（空串不发 review_status 参数）；无范围时默认未审（含草稿）。
 * 显式 `?review_status=`（空串）视为「全部」，兼容旧深链。
 */
function reviewStatusFromQuery(raw: unknown, fallback: string): string {
  if (raw === undefined || raw === null) return fallback;
  const value = rawQueryString(raw);
  if (value === "all" || value === "") return "";
  return value;
}

/**
 * 方案 63 §5：stale 规范写法 `stale=1`（仅已失效）/ `stale=0`（生效中），缺省或非法 → null（全部）。
 * 兼容工作台 CTA 的布尔写法 `stale=true/false`，读入后统一归一并写回 1/0。
 * 注意本页 staleFilter 为 boolean | null（下拉选项值即 true/false）。
 */
function parseStaleQuery(raw: unknown): boolean | null {
  const value = rawQueryString(raw).toLowerCase();
  if (value === "1" || value === "true") return true;
  if (value === "0" || value === "false") return false;
  return null;
}

/** 下拉清空时显式回 null，避免 undefined 混入请求/URL 判断。 */
const clearToNull = () => null;

// 深链（requirement_id/requirement_ids）时展示全部，保留已审记录与草稿
const hasDeepLink = hasRequirementDeepLink(route.query as Record<string, unknown>);
const reviewStatus = ref(
  reviewStatusFromQuery(route.query.review_status, hasDeepLink ? "" : "unreviewed"),
);
const points = ref<TestPoint[]>([]);
const selection = ref<TestPoint[]>([]);
const page = ref(1);
const pageSize = ref(20);
// 方案 63 §5：初始化读取 URL 的 stale（深链 /testpoints?review_status=...&stale=0 精确筛选）
const staleFilter = ref<boolean | null>(parseStaleQuery(route.query.stale));

/** 归一 stale 过滤值：下拉清空可能产生 undefined，非布尔值一律按「全部」处理。 */
function staleValue(): boolean | null {
  const raw: unknown = staleFilter.value;
  return typeof raw === "boolean" ? raw : null;
}
// docs/plans/55：来源筛选（含 URL 深链 source=；白名单之外视为未设置）
const ALLOWED_SOURCES = ["requirement", "llm", "rule", "schemathesis"];
const sourceFilter = ref<string>(ALLOWED_SOURCES.includes(String(route.query.source || "")) ? String(route.query.source) : "");
// docs/plans/51 §2：默认「全部项目」。测试设计页要求主动清除无效范围。
const narrow = useNarrowLayout(900);
const compactTable = useNarrowLayout(1430);
const isAllProjects = computed(() => projectId.value === 0);
const projectLabel = computed(() => projectNameOf(projectId.value, projects.value));
const loadError = ref("");
// 项目范围是浏览范围，不当作「其他过滤」；状态/需求/失效才算过滤
const hasOtherTestpointFilters = computed(
  () => Boolean(scopedPoints.value.length || apiDocument.value || designDocument.value || requirementIds.value.length || reviewStatus.value || staleValue() !== null || sourceFilter.value),
);
const hasTestpointFilters = computed(
  () => hasOtherTestpointFilters.value || (projectId.value !== null && projectId.value !== 0),
);
const testpointEmptyText = computed(() => {
  const scope = projectLabel.value;
  if (scopeTotal.value===0) return "「"+scope+"」当前范围暂无测试点";
  if (scopeTotal.value) return "没有未审测试点，切换到全部状态可查看已有记录";
  if (hasOtherTestpointFilters.value) {
    return `当前范围没有符合筛选条件的测试点`;
  }
  return `「${scope}」下暂无测试点：请前往「AI 需求分析」页按需求生成测试点`;
});
function clearTestpointFilters() {
  clearSources();
  applyQueryPatch({ ...sourcePatch(), project_id:"0", requirement_ids:null, requirement_id:null, review_status:"all", source:null, stale:null });
  // 清空筛选取「全部项目」为范围，不回退第一个项目（docs/plans/51 §2.8）
  projectId.value = 0;
  requirementIds.value = [];
  reviewStatus.value = "";
  staleFilter.value = null;
  sourceFilter.value = "";
  page.value = 1;
  selection.value = [];
  void loadPoints();
}

/** 只 patch 本页管理的 query 参数，保留 URL 上其他参数（深链不丢参）。 */
function applyQueryPatch(patch: Record<string, string | null>) {
  const next = patchQuery(route.query as Record<string, unknown>, patch);
  // queryEquals 把「空串参数」与「缺省」视为等价；显式空值（如 ?stale=）仍须从地址栏移除
  const staleEmpty = patch.stale === null && route.query.stale === "";
  if (queryEquals(route.query, next) && !staleEmpty) return;
  router.replace({ query: next });
}

/** 用户手动切换项目范围：依赖项目的需求过滤不再适用，清空并重置分页/选择。 */
function onProjectScopeChange() {
  clearSources();
  requirementIds.value = [];
  selection.value = [];
  page.value = 1;
}

function requirementTitleOf(id: number): string {
  return requirements.value.find((item) => item.id === id)?.title || "";
}

function removeRequirementFilter(id: number) {
  requirementIds.value = requirementIds.value.filter((item) => item !== id);
}
const total = ref(0);
// 路由状态初始化完成标记：首屏 hydration 期间禁止把默认项目/空 requirement_ids 写回 URL，
// 否则深链（?project_id=3&requirement_ids=2842）会被默认值覆盖丢失参数（DEF-014）。
const hydrated = ref(false);

const { detail, detailVisible, detailError, detailId, readDetail } = useReviewDetail("测试点", getTestpoint, data => data.id, id => {
  if (Number(route.query.testpoint_id) === id) applyQueryPatch({ testpoint_id: null });
}, data => inDesignScope(data, designScope.value));
const sampleVisible = ref(false);

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}
function approvalBlocked(point: TestPointDetail) {
  const review = point.semantic_review;
  return !!point.approval_blocker || (!!review && (!review.checks?.length || review.checks.some(check => check.eligible !== true)));
}
const semanticVisible=ref(false);
const semanticBusy=ref(false);
const semanticRules=ref<{id:number;name:string;evidence:{id:number;quote:string}[]}[]>([]);
const semanticForm=ref({rule_id:null as number|null,evidence_id:null as number|null,expected_behavior:"",reason:""});
const semanticPoint=ref<{id:number;version:number}|null>(null);
const semanticEvidence=computed(()=>semanticRules.value.find(r=>r.id===semanticForm.value.rule_id)?.evidence || []);
const selectedQuote = computed(() => semanticEvidence.value.find(e => e.id === semanticForm.value.evidence_id)?.quote || "");
const semanticPreview=ref<Awaited<ReturnType<typeof semanticRebind>> | null>(null);
async function openSemanticRebind() {
  const point=detail.value;
  if (!point?.requirement_id) return;
  const req=await getRequirement(point.requirement_id);
  if (detail.value?.id!==point.id) return;
  semanticRules.value=req.rules.filter(r=>!r.stale && !["rejected","needs_review"].includes(r.review_status || "") && r.is_explicit && !r.needs_confirmation && r.evidence?.length);
  semanticPoint.value={id:point.id,version:point.version ?? 1};
  // 只回显已存在且仍然一致的关联；未关联时必须显式选择，不按下标猜测。
  const link=point.rule_refs?.length===1 ? point.rule_refs[0] : null;
  const rule=semanticRules.value.find(r=>r.id===link?.rule_id);
  const checks=point.semantic_review?.checks?.filter(c=>c.eligible && c.rule_id===rule?.id) || [];
  const evidence=checks.length===1 ? rule?.evidence.find(e=>
    e.id===checks[0].evidence_id && e.quote===point.expected_behavior &&
    point.evidence?.some(item=>item.quote===e.quote)
  ) : undefined;
  semanticForm.value={rule_id:rule?.id??null,evidence_id:evidence?.id??null,expected_behavior:point.expected_behavior||"",reason:""};
  semanticPreview.value=null;
  semanticVisible.value=true;
}
async function previewSemantic() {
  const target=semanticPoint.value;
  const form=semanticForm.value;
  if (!target || !form.rule_id || !form.evidence_id) return;
  semanticBusy.value=true;semanticPreview.value=null;
  try {
    const input = {...form, rule_id:form.rule_id, evidence_id:form.evidence_id, version:target.version, dry_run:true};
    const response = await semanticRebind(target.id,input);
    if (semanticVisible.value && semanticPoint.value === target && input.rule_id === form.rule_id
        && input.evidence_id === form.evidence_id && input.expected_behavior === form.expected_behavior) {
      semanticPreview.value = response;
    }
  } finally {semanticBusy.value=false;}
}
async function saveSemantic() {
  const target=semanticPoint.value, form=semanticForm.value, preview=semanticPreview.value;
  if (!target || !form.rule_id || !form.evidence_id || !preview) return;
  semanticBusy.value=true;
  try {
    await semanticRebind(target.id,{...form,rule_id:form.rule_id,evidence_id:form.evidence_id,version:target.version,dry_run:false,preview_token:preview.preview_token});
    semanticVisible.value=false;
    if (detailVisible.value && detail.value?.id === target.id) await readDetail(target.id);
    await loadPoints();
    ElMessage.success('已修改并记录复核依据');
  } catch { semanticPreview.value=null; } finally {semanticBusy.value=false;}
}
async function askSemanticClarification() {
  const point=detail.value;
  if (!point) return;
  try {
    const {value}=await ElMessageBox.prompt("请输入需要业务确认的问题","提出澄清",{inputValidator:v=>!!v?.trim()||"问题不能为空"});
    await semanticClarification(point.id,{version:point.version??1,question:value,reason:"测试点业务语义待确认"});
    ElMessage.success("已登记澄清，可在需求详情处理");
  } catch { /* cancellation or API feedback */ }
}

const loading = ref(false);
const generatingCases = ref(false);
const restoringId = ref<number | null>(null);

const editVisible = ref(false);
const editForm = ref<any>({
  id: 0,
  title: "",
  expected_behavior: "",
  category: "",
  priority: "P1",
  review_status: "draft",
  review_reason: "",
});
// B3 复核原因展示/编辑规则：仅「待复核」可编辑；其他状态有原因时只读展示，无原因时隐藏
const reasonText = ref("");
const reviewReasonEditable = computed(() => editForm.value.review_status === "needs_review");
const reviewReasonVisible = computed(() => reviewReasonEditable.value || Boolean(editForm.value.review_reason));

const caseJobId = ref<number | null>(null);
const caseJobStatus = ref("");
const caseJobRunning = computed(() => caseJobId.value !== null && caseJobStatus.value === "running");
const designScope = computed(() => ({
  project:projectId.value, document:designDocument.value,
  requirements:requirementIds.value, apiDocument:apiDocument.value,
  points:scopedPoints.value, caseType:retainedCaseType(route.query.design_type),
}));
const scopeTitle = computed(() => requirementIds.value.length===1 ? requirementTitleOf(requirementIds.value[0]) : projectLabel.value);
const queue = computed(() => reviewQueue(points.value));
const fromDocument = computed(()=>!!apiDocument.value || projectId.value===-1);
const listBusy = computed(() => !hydrated.value || loading.value || !!loadError.value);
const {options:requirements, sources:reviewSources, checking:checkingSource} = useDesignRequirements(
  projectId, designDocument, invalidSource, () => requirementIds.value, listRequirements,
  () => listBusy.value || invalidSource.value ? [] : reviewSourceIds(designScope.value,points.value));
const upgrade=computed(()=>!listBusy.value && !selection.value.length ? documentUpgrade(designScope.value,points.value) : undefined);
const pendingSource = computed(() => pageReviewSource(designScope.value, points.value, reviewSources.value));
const nextPage = computed(() => hasLaterReviews(points.value, page.value, pageSize.value, total.value));
const singlePoint = computed(()=>{
  const row = soleApproved(designScope.value,total.value,queue.value.approved);
  return row?.requirement_id && !row.api_spec_id ? row : undefined;
});
const canDraft = computed(() => {
  const id = requirementIds.value.length===1 ? requirementIds.value[0] : singlePoint.value?.requirement_id;
  if (!id || apiDocument.value) return [];
  return queue.value.approved.filter(point => point.requirement_id===id && !point.api_spec_id && point.case_count===0);
});
const showCases = computed(() => (singlePoint.value || requirementIds.value.length===1 || !!apiDocument.value) &&
  queue.value.approved.some(point=>point.case_count));
const pointAdvice = computed(() => {
  if (loadError.value) return "读取失败，刷新后再继续";
  if (caseJobRunning.value) return "正在起草用例，完成后再核对内容";
  if (listBusy.value) return "正在核对测试点";
  if (selection.value.length) return "已选 "+selection.value.length+" 个测试点，请在批量栏选择操作";
  if (upgrade.value) return "当前依据是文档第 "+upgrade.value.previous+" 版。旧版审核记录保留，不能再按这版起草用例。";
  if (queue.value.ready.length) return "核对测试点的依据和预期，通过后继续下一条";
  if (checkingSource.value) return "正在核对本页测试点的来源需求";
  if (pendingSource.value) return pendingSource.value.advice;
  if (nextPage.value) return "本页没有可直接复核的测试点，继续看下一页";
  if (canDraft.value.length) return "只为本页已通过且还没有用例的测试点起草";
  if (showCases.value) return "已有用例，继续核对步骤和预期";
  if (queue.value.paused.length) return "先核对依据或失效原因，再决定如何处理";
  if (scopeTotal.value) return "没有未审测试点，查看已处理的记录或继续起草用例";
  if (fromDocument.value && (!points.value.length && (!reviewStatus.value || scopeTotal.value===0)))
    return projectId.value===-1 ? "去文档中心核对未归属的接口文档" : "从接口文档确认生成范围";
  if (scopeTotal.value===0) return "先从需求起草测试点，接口文档可从文档中心开始";
  if (reviewStatus.value || sourceFilter.value || staleFilter.value!==null) return "当前筛选下没有可复核项，放宽状态和来源再看";
  if (apiDocument.value) return "从接口文档确认生成范围";
  if (points.value.length) return "勾选目标测试点批量处理，或选择一条需求继续";
  return "先从需求生成测试点";
});
function showAllPoints() {
  reviewStatus.value = "";
  sourceFilter.value = "";
  staleFilter.value = null;
}
async function morePoints() {
  page.value++;
  await loadPoints();
}
function goToCases() {
  const point=singlePoint.value;
  if (point?.requirement_id) {
    const source=requirements.value.find(row=>row.id===point.requirement_id);
    void router.push(designPath("testcases",{...designScope.value,document:designDocument.value ?? source?.document_id,
      requirements:[point.requirement_id],points:[point.id]})!);
  } else void router.push(designPath("testcases",designScope.value)!);
}
function goToSource() {
  void router.push(designPath(fromDocument.value ? "documents":"requirements",designScope.value)!);
}

const caseJobProgress = ref(0);
const caseJobDone = ref(0);
const caseJobTotal = ref(0);
const caseJobElapsedMs = ref<number | null>(null);
const caseJobEtaMs = ref<number | null>(null);
let casePollTimer: number | null = null;

function formatDuration(ms: number | null): string {
  if (ms == null || ms <= 0) return "0s";
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const minutes = Math.floor(totalSec / 60);
  const seconds = totalSec % 60;
  return `${minutes} 分 ${seconds} 秒`;
}

function stopCasePolling() {
  if (casePollTimer !== null) {
    clearInterval(casePollTimer);
    casePollTimer = null;
  }
}

function goToApiDocument(point:TestPoint) {
  if (!point.api_document_id) return;
  router.push({path:"/documents",query:{project_id:String(point.project_id ?? 0),design_doc:String(point.api_document_id)}});
}

function gotoTestcases(query: Record<string, string | number | undefined>) {
  router.push({ path: "/testcases", query });
}

function showOriginal(point:TestPoint) {
  if (!point.requirement_id) return;
  const link=originPath("requirement",point.requirement_id,point.project_id,designScope.value,null,point.id);
  if (link) void router.push(link);
}

function showRelatedCases(point:TestPoint) {
  const link=designPath("testcases",{
    project:point.project_id ?? -1, document:designDocument.value, apiDocument:apiDocument.value,
    requirements:designDocument.value && point.requirement_id ? [point.requirement_id] : [],
  })!;
  gotoTestcases({...link.query,test_point_id:point.id});
}

const { projectLoadFailed, projectListPending, readProjects } = useProjectList();
async function loadProjects() {
  const rows = await readProjects();
  if (!rows) return false;
  projects.value = rows;
  // 无项目参数时查看全部，有无效范围时先停止读取。
  const resolved = resolveProjectScope(route.query.project_id, projects.value, {allowUnassigned:true});
  projectId.value = resolved.value;
  projectScopeInvalid.value = resolved.invalid;
  return true;
}

// 列表请求序号：并发请求乱序返回时丢弃过期响应，避免旧结果覆盖新结果
const scopeTotal = ref<number>();
let pointsReqSeq = 0;

function onSizeChange() {
  page.value = 1;
  void loadPoints();
}

watch([sourceKey,projectId,() => requirementIds.value.join(",")],() => {
  if (hydrated.value) {
    generationResult.value=undefined;
    if (detail.value && !inDesignScope(detail.value, designScope.value)) detailVisible.value=false;
  }
});
watch(sourceKey, () => {
  if (!hydrated.value || invalidSource.value) return;
  page.value=1;
  selection.value=[];
  detailVisible.value=false;
  void loadPoints();
});

watch(invalidSource, () => {
  detailVisible.value = false;
  selection.value = [];
  if (hydrated.value) void loadPoints();
});

async function loadPoints() {
  const seq = ++pointsReqSeq;
  scopeTotal.value = undefined;
  if (invalidSource.value) {
    points.value = [];
    total.value = 0;
    loading.value = false;
    return;
  }
  loading.value = true;
  loadError.value = "";
  try {
    const result = await readReviewList(page.value, pageSize.value, {
      ...sourceParams.value,
      include_reviewability: true,
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      requirement_ids: requirementIds.value.length ? requirementIds.value.join(",") : undefined,
      review_status: reviewStatus.value || undefined,
      stale: staleValue() ?? undefined,
      source: sourceFilter.value || undefined,
    }, listTestpoints, () => seq === pointsReqSeq);
    if (!result || seq !== pointsReqSeq) return;
    if (page.value !== result.page) selection.value = [];
    page.value = result.page;
    points.value = designDocument.value || requirementIds.value.length===1
      ? reviewFirst(result.items) : result.items;
    total.value = result.total;
    scopeTotal.value = result.scopeTotal;
  } catch (error: any) {
    // 请求失败≠没有数据：空态改为可重试错误，不吞成「暂无测试点」
    if (seq === pointsReqSeq) {
      loadError.value = error?.message || "网络错误";
      points.value = [];
      selection.value = [];
      total.value = 0;
    }
  } finally {
    if (seq === pointsReqSeq) {
      loading.value = false;
    }
  }
}

function caseSummary(stats: Record<string, any>) {
  const written = (stats.inserted || 0) + (stats.updated || 0);
  const audit = stats.coverage_audit;
  const parts = [`新增 ${stats.inserted || 0}，更新 ${stats.updated || 0}`];
  if (stats.local_points) parts.push("本机按原文起草，待复核，尚未执行");
  if (stats.skipped_protected) parts.push(`跳过受保护 ${stats.skipped_protected}`);
  if (stats.skipped_by_status) parts.push(`跳过（状态不允许）${stats.skipped_by_status}`);
  if (stats.deferred) parts.push(`保留待复核旧稿 ${stats.deferred}`);
  if (stats.failed) parts.push(`失败 ${stats.failed}`);
  if (audit && !written) {
    parts.push("本次没有写入新结果，未重新评估原用例");
  } else {
    if (stats.rules_total) {
      parts.push(`${audit ? "本批关联规则" : "规则关联"} ${stats.rules_covered}/${stats.rules_total}`);
      if (audit) parts.push(`其中有草稿的规则 ${audit.draft_rules}`);
      if (audit?.semantic_verified_rules !== undefined) parts.push(`设计已核验 ${audit.semantic_verified_rules}，语义待核验 ${audit.semantic_unverified_rules}（非执行通过）`);
    }
    if (audit) {
      parts.push(`去重后 ${audit.distinct_checks} 组检查`);
      if (audit.review_cases) {
        const repeats = audit.duplicate_cases ? `（含重复 ${audit.duplicate_cases} 条）` : "";
        parts.push(`待复核 ${audit.review_cases} 条${repeats}`);
      }
    }
  }
  const gaps = (written || !audit) ? stats.uncovered_rules || [] : [];
  if (gaps.length) {
    const detail = gaps.slice(0, 3)
      .map((item: any) => `测试点编号 ${item.point_id} 未关联：${(item.rules || []).join("、")}`)
      .join("；");
    parts.push(`${detail}${gaps.length > 3 ? ` 等 ${gaps.length} 个测试点` : ""}`);
  }
  const warning = !!(audit?.review_cases || gaps.length || stats.failed);
  const type = warning ? "warning" : written ? "success" : "info";
  return { message: parts.join("；"), type, written } as const;
}

function showCaseStats(stats: Record<string, any>, partial = false) {
  const summary = caseSummary(stats);
  const errors = stats.errors || [];
  if (errors.length) {
    const byCode: Record<string, string> = {};
    for (const item of errors) {
      byCode[item.error_code] = item.message;
    }
    for (const [code, message] of Object.entries(byCode)) {
      if (code === "llm_unavailable") ElMessage.warning(`模型不可用：${message}`);
      else if (code === "llm_invalid_output") ElMessage.warning(`模型输出校验失败：${message}`);
      else if (code === "point_rejected") ElMessage.info(`${message}（测试点编号 ${errors.find((e: any) => e.error_code === code)?.point_id}）`);
      else ElMessage.info(message);
    }
  }
  if (partial) {
    ElMessage.warning(`用例生成（部分失败）：${summary.message}，请检查失败明细`);
  } else {
    ElMessage({ type: summary.type, message: `用例生成：${summary.message}` });
  }
}

async function startCasePolling(
  jobId: number,
  query: Record<string, string | number | undefined>,
  jobProject: number,
  fromPoint: number | undefined,
  origin: string,
  continueHere: boolean,
) {
  stopCasePolling();
  caseJobId.value = jobId;
  caseJobStatus.value = "running";
  caseJobProgress.value = 0;
  caseJobDone.value = 0;
  caseJobTotal.value = 0;
  caseJobElapsedMs.value = null;
  caseJobEtaMs.value = null;
  let consecutiveFailures = 0;
  let inFlight = false;
  casePollTimer = window.setInterval(async () => {
    if (inFlight) return;
    inFlight = true;
    try {
      const job = await getJob(jobId);
      if (caseJobId.value!==jobId || !pageActive) return;
      consecutiveFailures = 0;
      caseJobStatus.value = job.status;
      caseJobProgress.value = job.progress ?? 0;
      const result = job.result || {};
      caseJobDone.value = result.done ?? result.chunks_done ?? 0;
      caseJobTotal.value = result.total ?? result.chunks_total ?? 0;
      caseJobElapsedMs.value = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      caseJobEtaMs.value = typeof result.eta_ms === "number" ? result.eta_ms : null;
      if (job.status === "running" && job.is_stalled) {
        stopCasePolling();
        caseJobStatus.value = "failed";
        ElMessage.error("用例生成任务已中断（后台进程可能已重启或平台被关闭），请重新生成");
        return;
      }
      if (job.status !== "running") {
        stopCasePolling();
        const stats = result;
        if (!["succeeded","partial_succeeded"].includes(job.status)) {
          ElMessage.error(`用例生成失败：${job.error || "未知错误"}`);
          return;
        }
        // P0 质量校验自动触发：功能用例生成完成后执行一次用例校验（幂等：同 job 只留一条记录）
        runQualityCheck({
          // 归属取本次所选测试点的项目；未归属（0）不做全库口径推断
          project_id: jobProject || null,
          scope: "test_case",
          job_id: jobId,
          trigger: "auto",
        }).catch(() => {});
        if (route.fullPath!==origin) {
          ElMessage.info("原范围的用例任务已结束，当前页面保持不变。");
          finishedCaseLink.value=query;
          return;
        }
        if (fromPoint) {
          showCaseStats(stats,job.status==="partial_succeeded");
          if (detailVisible.value && detailId.value===fromPoint) await designGuide.value?.refresh();
          return;
        }
        if (job.status === "partial_succeeded") {
          showCaseStats(stats, true);
          try {
            await ElMessageBox.confirm(
              "功能用例已生成，但部分测试点失败，是否前往「测试用例管理」查看？",
              "生成完成（部分失败）",
              { type: "warning", confirmButtonText: "查看用例", cancelButtonText: "留在本页" },
            );
            gotoTestcases(query);
          } catch {
            /* 留在本页 */
          }
          return;
        }
        const summary = caseSummary(stats);
        if (continueHere && summary.written && !stats.errors?.length && route.fullPath===origin) {
          void showDesignResult(router,{path:"/testcases",query},{
            summary:"本次生成结果",
            detail:summary.message,
          });
          return;
        }
        void loadPoints();
        if (stats.errors?.length) showCaseStats(stats);
        try {
          await ElMessageBox.confirm(
            `${summary.message}。是否前往「测试用例管理」查看？`,
            summary.written ? "生成完成" : "本次未新增或更新用例",
            { type: summary.type, confirmButtonText: "查看用例", cancelButtonText: "留在本页" },
          );
          gotoTestcases(query);
        } catch {
          /* 留在本页 */
        }
      }
    } catch {
      // 连续失败达到阈值才停止轮询并提示，避免一次网络抖动就丢失生成结果
      consecutiveFailures += 1;
      if (consecutiveFailures >= 3) {
        stopCasePolling();
        caseJobStatus.value = "failed";
        ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
      }
    } finally {
      inFlight = false;
    }
  }, 2000);
}

/**
 * F2 恢复入口：stale 行/详情的「恢复」——清除失效标记（不自动恢复下游用例、不动复核状态）；
 * prompt 必填人工核实说明；上游失效由后端 409 拦截并走全局拦截器提示。
 */
async function restore(row: TestPoint) {
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt(
      `确认恢复测试点编号 ${row.id}「${row.title}」？\n恢复只清除「已失效」标记，不会自动恢复其下游用例；若失效由上游引起，请先恢复上游。`,
      "恢复测试点",
      {
        type: "warning",
        confirmButtonText: "确认恢复",
        cancelButtonText: "取消",
        inputPlaceholder: "请填写人工核实说明（必填）",
        inputValidator: (value: string) => (value && value.trim() ? true : "请填写说明"),
      },
    );
    reason = value;
  } catch {
    return;
  }
  if (restoringId.value !== null) return;
  restoringId.value = row.id;
  try {
    await restoreTestpoint(row.id, reason.trim());
    ElMessage.success("已恢复为有效");
    await loadPoints();
    if (detailVisible.value && detail.value?.id === row.id) {
      await readDetail(row.id);
    }
  } catch {
    /* 已由全局拦截器提示（含上游失效 409） */
  } finally {
    restoringId.value = null;
  }
}

/** docs/17 体验优化 D：详情快捷复核 + 连续复核流（审完自动跳本页下一条待复核） */
const decisionPending = ref(false);
async function quickReview(action: "approve" | "reject") {
  if (decisionPending.value) return;
  decisionPending.value=true;
  try { await decide(action); }
  finally { decisionPending.value=false; }
}
async function decide(action: "approve" | "reject") {
  if (!detail.value) return;
  // 「先恢复再复核」：stale 测试点不可直接复核（按钮已禁用，此处兜底）
  if (detail.value.stale) {
    ElMessage.warning("该测试点已失效，不能直接复核；请先恢复为有效");
    return;
  }
  const current = detail.value;
  const id = current.id;
  const expected_revision = revisionOf(current);
  if (!expected_revision) return;
  const follow = action==="approve" && designGuide.value?.following;
  const label = action === "approve" ? "通过" : "驳回";
  try {
    await ElMessageBox.confirm(
      `确认${label}该测试点？${action === "approve" ? "通过后将锁定，重新生成不会覆盖。"+(follow ? designGuide.value?.confirmNote || "" : "") : "驳回后不会被重新生成覆盖。"}`,
      `复核测试点编号 ${id}`,
      { type: action === "approve" ? "success" : "warning", confirmButtonText: `确认${label}`, cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  // 方案 71：单条复核走 manual-review，审计 action=approve/reject 且通过后锁定（此前走 PATCH 被记为 update，
  // 首页「最近处理/最近操作」会把“通过测试点”显示成“编辑测试点”）。
  try {
    await manualReviewTestpoint(id, { action, expected_revision, reason: action, reviewer: "ui" });
  } catch (error) {
    await recoverReview(error, current);
    return;
  }
  ElMessage({type:"success",duration:1200,grouping:true,message:`测试点已${label}`});
  if (follow && detailVisible.value && detailId.value===id && await designGuide.value?.advance()) return;
  await loadPoints();
  if (!detailVisible.value || detailId.value!==id) return;
  if (follow) {
    await readDetail(id);
    return;
  }
  const next = afterDecision(queue.value.ready,current);
  if (next) {
    await openDetail(next);
    return;
  }
  detailVisible.value = false;
  if (queue.value.paused.length) ElMessage.info("需处理的记录已单独列出，核对后再复核。");
}

/** docs/17 体验优化 B：生成前预期管理——会话内首次生成时说明「LLM 产出需人工复核」的机制 */
let genExpectationShown = false;

async function ensureGenerationExpectation() {
  if (genExpectationShown) return;
  try {
    await ElMessageBox.confirm(
      "普通粘贴的准备单按有效原文在本机起草功能用例，其他来源可调用已配置的模型。用例为测试设计，未执行。本机草稿需人工复核。",
      "生成前说明",
      { type: "info", confirmButtonText: "继续生成", cancelButtonText: "取消" },
    );
    genExpectationShown = true;
  } catch {
    throw new Error("cancelled");
  }
}

let pageActive = true;
const finishedCaseLink = ref<Record<string,string|number|undefined>>();
async function generateCases(ids?: number[], fromDetail = false, continueHere = false) {
  // 防重：生成任务可能持续数十秒，期间再次点击会重复提交（行内按钮原先无 loading，
  // 双击会起两个 job，test_case 无 (test_point_id, fingerprint) 唯一约束，存在重复落库风险）。
  if (generatingCases.value || caseJobRunning.value) return;
  // 防御：模板里若把方法名直接绑给事件（@click="generateCases"），Vue 会把
  // MouseEvent 当第一个参数传进来，请求体 test_point_ids 会变成对象 → 后端 422。
  // 只有真正的 id 数组才采信，否则回落到当前勾选行。
  const target = Array.isArray(ids) ? ids : selection.value.map((item) => item.id);
  if (target.length === 0) return;
  // docs/plans/51 §4.3：批量生成必须单一项目上下文；归属取所选行自身项目，不继承「全部项目」筛选器
  const origin = route.fullPath;
  const targetSet = new Set(target);
  const chosen = fromDetail && detail.value ? [detail.value] : points.value.filter(item => targetSet.has(item.id));
  if (target.length>200 || chosen.length!==target.length || chosen.some(item=>!targetSet.has(item.id))) {
    ElMessage.warning("当前选择有变化或超过 200 个，请重新勾选。");
    return;
  }
  const requirementSet = new Set(chosen.map(item => item.requirement_id));
  const single = requirementSet.size===1 ? chosen[0].requirement_id : undefined;
  const doc = designDocument.value;
  const targetProjects = [
    ...new Set(
      chosen.map((item) => item.project_id ?? 0),
    ),
  ];
  if (targetProjects.length > 1) {
    ElMessage.warning(
      `所选 ${target.length} 条测试点分属 ${targetProjects.length} 个项目（${targetProjects
        .map((id) => projectNameOf(id, projects.value))
        .join("、")}）：批量生成需要单一项目上下文，请先按具体项目筛选后再操作（本次未发出生成请求）`,
    );
    return;
  }
  const fromPoint = fromDetail ? target[0] : undefined;
  const targetProject = (fromPoint ? detail.value?.project_id : targetProjects[0]) ?? 0;
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown || generatingCases.value || caseJobRunning.value || route.fullPath!==origin || !pageActive) return;
  if (fromPoint && (!detailVisible.value || detail.value?.id!==fromPoint || detail.value.stale)) return;
  generatingCases.value = true;
  try {
    const result = await generateFunctionalCases(target);
    if (!result.job_id) {
      showCaseStats(result.stats || {});
      if (fromPoint && detailId.value===fromPoint) await designGuide.value?.refresh();
      return;
    }
    const query: Record<string, string | number | undefined> = {
      // 下游深链使用资产真实归属（全部项目下不把 0 当项目，也不猜当前筛选项目）
      project_id: String(targetProject),
      case_type: "functional",
    };
    if (target.length===1) query.test_point_id=target[0];
    else query.test_point_ids=target.join(",");
    if (single) query.requirement_id=single;
    else if (requirementSet.size>1 && !requirementSet.has(null)) query.requirement_ids=[...requirementSet].join(",");
    if (doc) query.design_doc=doc;
    query.status="all";
    finishedCaseLink.value=undefined;
    if (pageActive) await startCasePolling(result.job_id,query,targetProject,fromPoint,origin,continueHere);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    generatingCases.value = false;
  }
}

async function openDetail(row: TestPoint) {
  await readDetail(row.id);
}

let editRequest = 0;
async function openEdit(row: TestPoint) {
  const seq = ++editRequest;
  const fromDrawer = detailVisible.value;
  try {
    const point = await getTestpoint(row.id);
    if (seq !== editRequest || fromDrawer !== detailVisible.value || (fromDrawer && detail.value?.id !== row.id)) return;
    editForm.value = { ...point, preconditionsText: (point.preconditions || []).join("\n") };
    reasonText.value = reviewReasonInput(point.review_reason);
    editor.remember();
    editVisible.value = true;
  } catch { /* HTTP interceptor displays the failure. Do not edit a partial list row. */ }
}

const savingEdit = ref(false);
const editor = useDesignDraft(editVisible, "testpoint_id", () => [editForm.value,reasonText.value], savingEdit);

const { reviewNotice, batchNotice, recoverReview, recoverBatch } = useReviewRecovery({
  current: () => detailVisible.value ? detail.value : null,
  editing: () => editVisible.value || semanticVisible.value,
  rows: () => points.value, selection, reload: readDetail, refresh: loadPoints,
});

async function saveEdit() {
  if (savingEdit.value) return;
  savingEdit.value = true;
  try {
    // B3 仅「待复核」状态随保存提交复核原因；其他状态不传该字段，避免清空已有原因
    const expected_revision = revisionOf(editForm.value);
    if (!expected_revision) return;
    const payload: Record<string, unknown> = {
      expected_revision,
      title: editForm.value.title,
      module_name: editForm.value.module_name,
      description: editForm.value.description,
      expected_behavior: editForm.value.expected_behavior,
      preconditions: (editForm.value.preconditionsText || "").split("\n").filter((line: string) => line.trim()),
      category: editForm.value.category,
      priority: editForm.value.priority,
      review_status: editForm.value.review_status,
      reviewer: "ui",
      reason: "manual edit",
    };
    if (reviewReasonEditable.value) {
      const change = changedReviewReason(editForm.value.review_reason, reasonText.value);
      if (change !== undefined) payload.review_reason = change;
    }
    await patchTestpoint(editForm.value.id, payload);
    ElMessage.success("已保存");
    editor.remember();
    editVisible.value = false;
    await loadPoints();
    if (detailVisible.value && detail.value?.id === editForm.value.id) {
      await readDetail(editForm.value.id);
    }
  } catch (error) {
    editor.saveFailed(error);
  } finally {
    savingEdit.value = false;
  }
}

async function refreshPointGroup() {
  const id=detail.value?.id;
  await loadPoints();
  if(id && detailVisible.value && detail.value?.id===id)await readDetail(id);
}

async function bulk(action: "approve" | "reject") {
  const requested = selection.value;
  try {
    const origin = route.fullPath;
    const result = await reviewBatch(requested, action, bulkReviewTestpoints);
    if (!result || route.fullPath !== origin) return;
    selection.value = [];
    const next = pointsReqSeq + 1;
    await loadPoints();
    if (route.fullPath === origin && next === pointsReqSeq) reportBatch(result, !!loadError.value);
  } catch (error) {
    await recoverBatch(error, requested);
  }
}

async function bulkRemove() {
  const ids = selection.value.map(item=>item.id);
  if (!ids.length) return;
  const deleted = await confirmDesignDeletion(
    token => bulkDeleteTestpoints(ids, token),
    impact => `将删除 ${impact.testpoints_removed} 条测试点，影响用例 ${impact.cases_removed} 条`,
    true,
  );
  if (!deleted) return;
  selection.value = [];
  await loadPoints();
}

async function remove(row: TestPoint) {
  const deleted = await confirmDesignDeletion(
    token => deleteTestpoint(row.id, token),
    impact => `将删除测试点「${row.title}」，同时删除关联用例 ${impact.cases} 条`,
  );
  if (deleted) await loadPoints();
}

watch(projectId, async () => {
  if (!hydrated.value) return;
  detailVisible.value = false;
  page.value = 1;
  selection.value = [];
  await loadPoints();
});
watch(requirementIds, () => {
  if (!hydrated.value) return;
  page.value = 1;
  loadPoints();
});
watch(staleFilter, () => {
  if (!hydrated.value) return;
  page.value = 1;
  void loadPoints();
});
watch(sourceFilter, () => {
  if (!hydrated.value) return;
  page.value = 1;
  void loadPoints();
});
watch(reviewStatus, () => {
  if (!hydrated.value) return;
  page.value = 1;
  loadPoints();
});

// 状态 → URL：只 patch 本页管理的参数，保留其他 query（深链不丢参）
watch([projectId, requirementIds, reviewStatus, staleFilter, sourceFilter, detailVisible, detailId], () => {
  if (!hydrated.value || invalidSource.value) return;
  if (route.path !== "/testpoints") return;
  applyQueryPatch({
    ...sourcePatch(),
    ...(!detailVisible.value ? {design_for:null,design_case:null,design_point:null}:{}),
    testpoint_id: detailVisible.value && detailId.value ? String(detailId.value) : null,
    project_id: projectId.value === null ? null : String(projectId.value),
    // Normalize the single-id link too, so clearing the final tag cannot restore it.
    requirement_id: null,
    requirement_ids: requirementIds.value.length ? requirementIds.value.join(",") : null,
    // 方案 60 §5.3：内部空串（全部）显式写 all——patchQuery 会删空值，写 null 会导致刷新回退默认
    review_status: reviewStatus.value || "all",
    // 方案 63 §5：stale 规范写法 1（仅失效）/ 0（生效中）；全部（null）从 URL 移除
    stale: staleValue() === null ? null : staleValue() ? "1" : "0",
    source: sourceFilter.value || null,
  });
});

watch(
  () => route.query,
  () => {
    const q = route.query;
    const resolved = resolveProjectScope(q.project_id, projects.value, {allowUnassigned:true});
    if (resolved.value !== projectId.value) {
      projectId.value = resolved.value;
    }
    projectScopeInvalid.value = resolved.invalid;
    // all → 内部空串；缺省 → unreviewed（深链带需求过滤时保持全部）
    const nextReviewStatus = reviewStatusFromQuery(
      q.review_status,
      hasRequirementDeepLink(q) ? "" : "unreviewed",
    );
    if (nextReviewStatus !== reviewStatus.value) {
      reviewStatus.value = nextReviewStatus;
    }
    // 方案 63 §5：stale 路由同步（深链/前进后退）；all → null（全部）
    const nextStale = parseStaleQuery(q.stale);
    if (nextStale !== staleValue()) {
      staleFilter.value = nextStale;
    }
    // stale 归一：非法值回退「全部」并清理 URL；布尔别名 true/false 归一为 1/0，避免地址栏与实际筛选不一致
    if (q.stale !== undefined && hydrated.value) {
      if (nextStale === null) {
        applyQueryPatch({ stale: null });
      } else if (rawQueryString(q.stale).toLowerCase() !== (nextStale ? "1" : "0")) {
        applyQueryPatch({ stale: nextStale ? "1" : "0" });
      }
    }
    const nextSource = ALLOWED_SOURCES.includes(String(q.source || "")) ? String(q.source) : "";
    if (nextSource !== sourceFilter.value) {
      sourceFilter.value = nextSource;
    }
    const nextIds = sourceIds.value || [];
    const sameIds =
      nextIds.length === requirementIds.value.length && nextIds.every((id, index) => id === requirementIds.value[index]);
    if (!sameIds) {
      requirementIds.value = nextIds;
    }
  },
);

/** 方案 71：?testpoint_id= 对象深链（工作台最近处理/最近操作/全部记录）→ 打开测试点详情；不存在则提示并清理参数。 */
async function openTestpointFromQuery() {
  if (invalidSource.value) return;
  const raw = route.query.testpoint_id;
  if (raw === undefined) return;
  const id = assetIds(raw)?.[0];
  if (detailVisible.value && detailId.value === id) return;
  if (!id) {
    applyQueryPatch({ testpoint_id: null });
    return;
  }
  await readDetail(id);
}

watch(
  () => route.query.testpoint_id,
  (value, oldValue) => {
    if (value === oldValue) return;
    if (value !== undefined) void openTestpointFromQuery();
    else detailVisible.value = false;
  },
);

onMounted(initializePage);
async function initializePage() {
  requirementIds.value = sourceIds.value || [];
  if (!(await loadProjects())) return;
  await loadPoints();
  // hydration 完成后才允许 state→URL 回写，避免深链参数被默认值覆盖
  hydrated.value = true;
  const cleanup: Record<string, string | null> = {};
  // 方案 63 §5：stale 归一——非法值回退「全部」并清理 URL；布尔别名 true/false 归一为 1/0（兼容工作台 CTA）
  if (route.query.stale !== undefined) {
    const parsedStale = parseStaleQuery(route.query.stale);
    if (parsedStale === null) {
      cleanup.stale = null;
    } else if (rawQueryString(route.query.stale).toLowerCase() !== (parsedStale ? "1" : "0")) {
      cleanup.stale = parsedStale ? "1" : "0";
    }
  }
  if (Object.keys(cleanup).length > 0) applyQueryPatch(cleanup);
  await openTestpointFromQuery();
}

onUnmounted(() => {
  pageActive=false;
  stopCasePolling();
});
</script>

<style scoped>
.point-fields { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 12px 20px; padding: 14px 0; margin: 12px 0; border-top: 1px solid var(--app-border); }
.point-fields dt { color: var(--app-text-secondary); }
.point-fields dd { margin: 0; white-space: pre-wrap; }
.semantic-panel { background: var(--app-fill); padding: 16px; border: 1px solid var(--app-border); border-radius: var(--radius-lg); }
.semantic-panel h4 { margin: 0 0 12px; }
.semantic-check, .semantic-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.semantic-check + .semantic-check { border-top: 1px solid var(--app-border); padding-top: 10px; margin-top: 10px; }
.semantic-actions { margin-top: 12px; }
.semantic-blocker { color: var(--app-warning-text); margin: 8px 0 0; font-size: 13px; line-height: 1.6; }
.semantic-actions .el-button { margin: 0; }
@media (max-width: 550px) {
  .point-fields { gap: 12px; }
  .semantic-panel { padding: 12px; }
  .semantic-actions .el-button { flex: 1 0 auto; min-height: 34px; }
  .semantic-actions .el-button:nth-child(2) { order: -1; flex-basis: 100%; }
}

.semantic-quote {
  margin: 0 0 16px;
  padding: 12px;
  border-left: 3px solid var(--el-color-primary);
  background: var(--el-fill-color-light);
  overflow-wrap: anywhere;
}
.semantic-quote p { margin: 6px 0; line-height: 1.6; white-space: pre-wrap; }
</style>
