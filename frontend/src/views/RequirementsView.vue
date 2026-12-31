<template>
  <div class="page" v-if="projectLoadFailed">
    <el-alert title="尚未确认当前项目范围，请重新加载。" type="warning" show-icon :closable="false">
      <el-button type="primary" plain @click="initializePage">项目加载失败，重试</el-button>
    </el-alert>
  </div>
  <div v-else-if="projectListPending || !hydrated" class="page"><el-skeleton :rows="5" aria-label="正在核对项目和文档" animated /></div>
  <div v-else-if="invalidSource" class="page">
    <el-alert title="项目或来源编号不完整或超出范围，已暂停加载需求。" type="warning" show-icon :closable="false">
      <a :href="router.resolve({path:route.path, query:{project_id:String(projectScopeInvalid ? 0 : projectId ?? 0)}}).href">
        {{ projectScopeInvalid || !projectId ? "清除无效来源，查看全部项目" : "清除筛选，查看当前项目" }}
      </a>
    </el-alert>
  </div>
  <div v-else class="page asset-review-page">
    <EvaluationReturn v-if="!detailVisible" />
    <ReviewReturn v-if="!detailVisible" :pending="savingEdit || decisionPending || decidingQuestion" />
    <DesignFlow stage="requirements" :project-label="projectLabel" :scope="designScope" :advice="requirementAdvice"
      :context="activeRequirement?.title || currentDocument?.name || projectLabel" :loading="listBusy"
      :disabled="!!documentProblem || !retainedPoints" :queue="queue" :total="requirementTotal" :count="requirements.length"
      @inspect="openDetailById">
      <template v-if="!listBusy && !selection.length && !analyzing && !interruptedJob">
        <el-button v-if="focusReadFailed" type="primary" plain @click="loadRequirements">重新读取当前需求</el-button>
        <template v-else-if="approvedFocus">
          <el-button v-if="approvedFocus.testpoint_count" type="primary" @click="goTestpoints(approvedFocus)">继续核对测试点</el-button>
          <el-button v-else-if="canMakePoints(approvedFocus)" type="primary" :loading="!!generatingPointId"
            @click="generatePointsForRequirement(approvedFocus,true)">生成测试点</el-button>
          <el-button v-if="queue.ready.length" link type="primary" @click="openDetail(queue.ready[0])">继续下一条需求</el-button>
        </template>
        <el-button v-else-if="reviewTarget" type="primary" @click="openDetail(reviewTarget)">复核需求</el-button>
        <el-button v-else-if="nextPage" type="primary" @click="moreRequirements">继续下一页</el-button>
        <el-button v-else-if="queue.paused.length" type="primary" plain @click="openDetail(queue.paused[0])">核对第一条</el-button>
        <template v-else-if="showAnalyze">
          <el-button v-if="canReadLocal" :type="modelReady?'default':'primary'"
            :loading="readingLocal" @click="startFromFile">在本机起草</el-button>
          <el-button v-if="modelReady" type="primary" :disabled="readingLocal" @click="analyze(false)">AI 分析文档</el-button>
          <el-button v-else-if="!canReadLocal" type="primary" @click="prep?.startDraft()">粘贴需求</el-button>
        </template>
        <el-button v-else-if="scopeTotal===0" type="primary" @click="goDocuments">去文档中心</el-button>
        <el-button v-else-if="scopeTotal" type="primary" plain @click="showAllRequirements">看全部状态（{{ scopeTotal }} 条）</el-button>
        <el-button v-else-if="reviewStatus || staleFilter!==null || clarificationKind || clarificationOpen" type="primary" plain
          @click="showAllRequirements">查看全部状态</el-button>
        <el-button v-else-if="!documentId && !requirementTotal" type="primary" plain @click="goDocuments">去文档中心</el-button>
      </template>
    </DesignFlow>
    <el-alert v-if="localProblem" type="warning" :closable="false" :title="localProblem">
      <el-button type="primary" link @click="prep?.startDraft()">粘贴文字起草</el-button>
      <el-button type="primary" link @click="reloadDocument">重读文档</el-button>
    </el-alert>
    <el-alert v-if="batchNotice" class="review-conflict" :title="batchNotice" type="warning" show-icon :closable="false" />
    <el-alert v-if="documentProblem" type="warning" :closable="false" :title="documentProblem">
      <el-button link type="primary" @click="reloadDocument">重试</el-button>
      <el-button link @click="clearDocument">清除文档筛选</el-button>
    </el-alert>
    <div v-show="!documentId || moreFilters">
      <RequirementPreparation ref="prep" :project-id="projectId" :projects="projects" @created="includeProject" @modules="showSavedModules" @saved="refreshPrepared" @questions="openQuestions" @review="reviewPrepared" />
    </div>
    <div class="toolbar asset-filters" :class="{
      'scoped-filters': !!currentDocument && !documentProblem && !focusReadFailed && !!retainedPoints &&
        canFoldDesignScope(designScope, reviewStatus, loadError),
      'quick-scope': !moreFilters && canFoldFilters
    }">
      <el-select class="scope-select" v-model="projectId" filterable placeholder="选择项目" style="width: 248px" @change="onProjectScopeChange">
        <el-option label="全部项目" :value="0" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <!-- docs/plans/51：文档筛选保持单项目语义——全部项目时禁用并说明，选具体项目后恢复 -->
      <el-select
        class="scope-select" :class="{'document-filter':!isAllProjects}" v-model="documentId" @change="chooseDocument"
        placeholder="选择文档"
        clearable
        :disabled="isAllProjects"
        style="width: 240px"
      >
        <el-option v-for="item in documents" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <span v-if="isAllProjects" class="muted" style="font-size: 12px">按文档筛选请先选择具体项目</span>
      <DesignReviewFilter v-model="reviewStatus" :hide-shortcut="scopeTotal !== undefined" />
      <el-select v-model="staleFilter" :class="{'active-stale':staleFilter!==null}" aria-label="数据状态"
        placeholder="数据状态" clearable :value-on-clear="clearToNull" style="width: 120px">
        <el-option label="仅已失效" :value="1" />
        <el-option label="生效中" :value="0" />
      </el-select>
      <!-- 方案 60 §5.3：按质疑点类型筛选（与项目/复核状态/失效正交；服务端只算 open 质疑点） -->
      <el-select v-model="clarificationKind" placeholder="全部质疑类型" style="width: 170px">
        <el-option v-for="opt in clarificationKindOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <!-- 方案 71：工作台「已通过需求待回溯」精确落点（存在任一开放质疑点的需求；后端 clarification_status=open） -->
      <el-tooltip content="仅看存在开放质疑点的需求（任意类型，含信息不足/待确认）；用于已通过需求回溯确认" placement="top">
        <el-checkbox v-model="clarificationOpen" size="small">有开放质疑点</el-checkbox>
      </el-tooltip>
      <el-button v-if="!showAnalyze && canReadLocal && !analyzing && !interruptedJob" :loading="readingLocal"
        @click="startFromFile">在本机起草</el-button>
      <el-button
        type="primary"
        :loading="analyzing"
        :disabled="!documentId"
        v-if="!showAnalyze || analyzing || !!interruptedJob || listBusy"
        :title="documentId ? '分析当前文档' : isAllProjects ? '全部项目下请先选择具体项目，再选择要分析的文档' : '请先选择文档'"
        @click="analyze(false)"
        >AI 分析文档</el-button
      >
      <el-button
        :loading="analyzing"
        :disabled="!documentId"
        :title="documentId ? '重试失败分块' : isAllProjects ? '全部项目下请先选择具体项目，再选择文档' : '请先选择文档'"
        @click="analyze(true)"
        >重试失败分块</el-button
      >
      <el-tooltip placement="top">
        <template #content>
          <div style="max-width: 320px">
            忽略 LLM 缓存，强制重新调用模型抽取（正常命中缓存时结果与上次逐字相同，失效条目无法被重新判断）。
            重抽后标题可能变化：旧「已失效」条目不一定自动复活；只想复活单条请用行内「恢复」。
          </div>
        </template>
        <el-checkbox v-model="skipCache" size="small" style="margin-left: 4px">跳过缓存重抽</el-checkbox>
      </el-tooltip>
      <el-button class="refresh-list" @click="loadRequirements">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
      <el-button v-if="canFoldFilters"
        class="more-scope" :aria-expanded="moreFilters" title="切换项目、文档和复核状态，或展开分析工具" link type="primary" @click="moreFilters=!moreFilters">
        {{moreFilters?"收起文档分析与筛选":documentId?"更多分析与筛选":"文档分析与更多筛选"}}
      </el-button>
    </div>
    <div v-if="selection.length" class="toolbar asset-batch" aria-label="需求批量操作">
      <el-button size="small" type="primary" :disabled="selection.length === 0" :loading="bulkGeneratingPoints" @click="bulkGeneratePoints">批量生成测试点</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulkReview('approve')">批量通过</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulkReview('reject')">批量驳回</el-button>
      <!-- 方案 60 F1b/F2：stale 行保持可勾选，用于批量恢复（只恢复所选行中的已失效需求） -->
      <el-button
        size="small"
        type="warning"
        plain
        :disabled="staleSelectedCount === 0"
        :loading="bulkRestoring"
        :title="
          staleSelectedCount > 0
            ? `恢复所选行中已失效的 ${staleSelectedCount} 条需求（先预演，再填写人工核实说明）；批量恢复仅支持系统自动失效，人为失效/受保护/原因未记录需逐条恢复`
            : '请先勾选已失效（stale）的需求行'
        "
        @click="bulkRestoreStale"
      >
        批量恢复
      </el-button>
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <span class="muted">已选 {{ selection.length }} 条<template v-if="staleSelectedCount > 0">（其中已失效 {{ staleSelectedCount }} 条）</template></span>
    </div>
    <div v-if="isReviewInbox && scopeTotal===undefined" class="toolbar" style="margin: 4px 0">
      <template v-if="isAllProjects">
        <span class="muted">{{ reviewStatus === "needs_review" ? "待复核" : "未审" }} {{ requirementTotal }} 条</span>
        <el-radio-group class="pending-order" :model-value="pendingOrder" size="small" aria-label="待复核需求排序"
          @change="changePendingOrder">
          <el-radio-button value="recent" title="按录入时间从新到旧，编辑旧需求不置顶">最新录入</el-radio-button>
          <el-radio-button value="review" title="先看信息不足，其次看推断，再按优先级处理">复核优先</el-radio-button>
        </el-radio-group>
      </template>
      <!-- 分层复核队列（复核报告 R2 拍板）：推断产出独立队列，与「信息不足」分开，避免全部混为阻塞 -->
      <el-radio-group v-model="reasoningFilter" size="small" aria-label="按需求依据筛选" @change="resetPendingPage">
        <el-radio-button value="">{{ reviewStatus === "needs_review" ? "全部待复核" : "全部未审" }}</el-radio-button>
        <el-radio-button value="inferred">推断（AI 推测）</el-radio-button>
        <el-radio-button value="unknown">信息不足</el-radio-button>
      </el-radio-group>
    </div>
    <!-- 方案 60 §5.3：kind 筛选时展示当前口径与条数（口径=存在该 kind 的 open 质疑点） -->
    <div v-if="clarificationKind" class="toolbar" style="margin: 4px 0">
      <span class="muted">
        当前按质疑点类型筛选：仅显示存在「{{ clarificationKindLabel(clarificationKind) }}」开放质疑点的需求
        （已解决/已忽略不计入；与项目、复核状态、失效筛选叠加生效；同一需求可能含多条质疑点），共 {{ requirementTotal }} 条需求。
      </span>
    </div>

    <el-alert v-if="analyzeMessage" :title="analyzeMessage" type="info" show-icon :closable="true" style="margin-bottom: 12px" />

    <el-card v-if="interruptedJob" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin: 0">
        <span>
          检测到上次分析已中断（任务编号 {{ interruptedJob.id }}）：已完成
          {{ interruptedCheckpoints.succeeded }}/{{ interruptedCheckpoints.total }} 块，可从此断点继续。
        </span>
        <span>
          <el-button size="small" type="primary" :loading="analyzing" @click="resumeAnalysis">恢复分析</el-button>
          <el-button size="small" :loading="analyzing" @click="restartAnalysis">放弃并重新分析</el-button>
        </span>
      </div>
    </el-card>

    <el-card v-if="jobStatus && jobStatus!=='succeeded'" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin-bottom: 8px">
        <span>分析进度</span>
        <el-tag
          size="small"
          :type="interruptedJob || jobStatus === 'failed' ? 'danger' : jobStatus === 'succeeded' ? 'success' : 'info'"
        >
          {{ interruptedJob ? "已中断" : jobStatus === "running" ? "进行中" : jobStatus === "failed" ? "失败" : jobStatus === "cancelled" ? "已取消" : "部分完成" }}
        </el-tag>
      </div>
      <el-progress
        class="smooth-progress"
        :percentage="jobProgress"
        :status="jobStatus === 'failed' ? 'exception' : jobStatus === 'succeeded' ? 'success' : undefined"
      />
      <div class="muted" style="margin-top: 6px">
        阶段：{{ stageLabel }} · 分块 {{ jobDone }}/{{ jobTotal }} · 产出需求 {{ jobOutput }} · 错误 {{ jobErrors }}
      </div>
      <div v-if="jobStatus === 'running' && !interruptedJob" class="muted" style="margin-top: 4px">
        已用时 {{ formatDuration(liveElapsedMs) }} · 预计剩余 {{ etaText }}
      </div>
      <div v-else-if="interruptedJob" class="muted" style="margin-top: 4px">
        任务已中断，可从上方断点恢复，或放弃并重新分析。
      </div>
    </el-card>

    <el-table class="asset-table"
      :data="requirements"
      v-loading="loading"
      size="small"
      :max-height="narrow ? undefined : 'calc(100vh - 330px)'"
      @selection-change="(rows: any[]) => (selection = rows)"
    >
      <el-table-column type="selection" width="44" />
      <template v-if="!narrow">
      <el-table-column v-if="!inlineMetadata" prop="module_name" label="模块" width="110" show-overflow-tooltip />
      <el-table-column prop="title" label="需求标题" :min-width="tightTable ? 165 : 215">
        <template #default="{ row }">
          <button type="button" class="asset-name" @click="openDetail(row)">{{ row.title }}</button>
          <div class="asset-identity">编号 {{row.id}}
            <el-button v-if="row.preparation_mode" type="primary" link size="small" @click.stop="prep?.reopen(row)">准备单</el-button>
            <span v-if="row.pending_clarification_count" class="pending-note">待澄清 {{ row.pending_clarification_count }}</span>
          </div>
          <div v-if="inlineMetadata" class="asset-meta row-source">
            <button v-if="isAllProjects" type="button" class="row-project"
                :disabled="!row.project_id" title="只看这个项目的需求"
                @click="focusProject(row.project_id)">{{ projectNameOf(row.project_id, projects) }}</button>
            <span v-if="row.module_name">{{ row.module_name }}</span>
            <span v-if="tightTable && (row.source_section || row.document_name)">{{ row.source_section || row.document_name }}</span>
          </div>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
          <el-tag v-if="row.has_unresolved_conflict" size="small" type="warning">变更待核对</el-tag>

        </template>
      </el-table-column>
      <el-table-column v-if="!tightTable" prop="document_name" label="来源" width="130" show-overflow-tooltip>
        <template #default="{row}">
          <span v-if="row.source_section" class="source-section">{{row.source_section}}</span>
          <span v-else>{{row.document_name}}</span>
        </template>
      </el-table-column>
      <el-table-column label="复核与依据" :width="tightTable ? 106 : 120">
        <template #default="{ row }">
          <AssetReviewState :row="row" />
          <div v-if="inlineMetadata" class="muted">{{ row.priority }}</div>
        </template>
      </el-table-column>
      <el-table-column label="测试设计" :width="tightTable ? 100 : 140">
        <template #header>
          <el-tooltip content="下游资产计数；点击数量可跳转查看，生成不会改变需求的复核状态" placement="top">
            <span>测试设计</span>
          </el-tooltip>
        </template>
        <template #default="{ row }">
          <el-link
            class="downstream-link"
            type="primary"
            underline="never"
            :disabled="(row.testpoint_count ?? 0) === 0"
            :title="(row.testpoint_count ?? 0) > 0 ? '查看该需求的测试点' : '该需求尚未生成测试点'"
            @click="goTestpoints(row)"
          >
            测试点 {{ row.testpoint_count ?? 0 }}
          </el-link>
          <br v-if="tightTable" />
          <span v-else class="muted" aria-hidden="true"> · </span>
          <el-link
            class="downstream-link"
            type="primary"
            underline="never"
            :disabled="(row.case_count ?? 0) === 0"
            :title="(row.case_count ?? 0) > 0 ? '查看该需求的测试用例' : '该需求尚未生成测试用例'"
            @click="goTestcases(row)"
          >
            用例 {{ row.case_count ?? 0 }}
          </el-link>
        </template>
      </el-table-column>
      <el-table-column v-if="!inlineMetadata" prop="priority" label="优先级" width="80" />
      </template>
      <el-table-column :key="narrow ? 'summary' : 'actions'"
        :label="narrow ? `需求 · 共 ${requirementTotal} 条，勾选后可批量操作` : '操作'"
        :width="narrow ? undefined : tightTable ? 172 : 208">
        <template #default="{ row }">
          <div v-if="narrow" class="asset-summary">
            <button type="button" class="asset-name" @click="openDetail(row)">{{ row.title }}</button>
            <div class="asset-meta">编号 {{row.id}}
              <el-button v-if="row.preparation_mode" link type="primary" @click.stop="prep?.reopen(row)">打开准备单</el-button>
            </div>
            <div class="asset-meta">
              <el-tag v-if="row.stale" size="small" type="info">已失效</el-tag>
              <el-tag size="small" :type="reviewTagType(row.review_status)">{{ reviewLabel(row.review_status) }}</el-tag>
              <el-tag v-if="credibilityLevel(row).label !== reviewLabel(row.review_status)" size="small"
                :type="credibilityLevel(row).type" :title="credibilityLevel(row).hint">{{ credibilityLevel(row).label }}</el-tag>
              <span>{{ row.priority }}</span>
              <button v-if="isAllProjects" type="button" class="row-project"
                :disabled="!row.project_id" title="只看这个项目的需求"
                @click="focusProject(row.project_id)">{{ projectNameOf(row.project_id, projects) }}</button>
              <span v-if="row.module_name">{{ row.module_name }}</span>
              <span v-if="row.document_name">{{ row.source_section || row.document_name }}</span>
              <el-tag v-if="row.has_unresolved_conflict" size="small" type="warning">变更待核对</el-tag>
              <el-tag v-if="row.pending_clarification_count" size="small" type="warning">待澄清 {{ row.pending_clarification_count }}</el-tag>
            </div>
            <div class="asset-meta">
              <el-button link type="primary" :disabled="!row.testpoint_count" @click="goTestpoints(row)">测试点 {{ row.testpoint_count ?? 0 }}</el-button>
              <el-button link type="primary" :disabled="!row.case_count" @click="goTestcases(row)">用例 {{ row.case_count ?? 0 }}</el-button>
            </div>
          </div>
          <div class="asset-actions">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button v-if="canMakePoints(row) && !row.testpoint_count && row.review_status==='approved' && approvedFocus?.id!==row.id" link type="primary"
              :loading="generatingPointId===row.id" @click="generatePointsForRequirement(row)">生成测试点</el-button>
            <DesignActions :label="row.title" allow-delete @remove="remove(row)">
              <el-dropdown-item v-if="canMakePoints(row) && !row.testpoint_count && row.review_status!=='approved'"
                :disabled="!!generatingPointId" @click="generatePointsForRequirement(row)">从草稿生成测试点</el-dropdown-item>
              <el-dropdown-item v-if="canMakePoints(row) && row.testpoint_count" :disabled="!!generatingPointId"
                @click="generatePointsForRequirement(row)">重新生成测试点</el-dropdown-item>
              <el-dropdown-item v-if="!row.stale && row.review_status!=='approved'" :disabled="!!rowReviewingId"
                @click="review(row,'approve')">通过并锁定</el-dropdown-item>
              <el-dropdown-item v-if="!row.stale && row.review_status!=='rejected'" :disabled="!!rowReviewingId"
                @click="review(row,'reject')">驳回</el-dropdown-item>
              <el-dropdown-item v-if="row.stale" :disabled="!!restoringId" @click="restore(row)">恢复为有效</el-dropdown-item>
            </DesignActions>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <span v-if="loading">正在加载需求…</span>
        <el-empty v-else-if="loadError" :description="`需求加载失败：${loadError}`" :image-size="70">
          <el-button size="small" type="primary" @click="loadRequirements">重试</el-button>
        </el-empty>
        <el-empty v-else :description="requirementEmptyText" :image-size="70">
          <el-button v-if="hasRequirementFilters" size="small" :link="scopeTotal !== undefined" @click="clearRequirementFilters">清空筛选，查看全部项目</el-button>
        </el-empty>
      </template>
    </el-table>
    <el-pagination
      v-if="requirementTotal > requirementPageSize"
      v-model:current-page="requirementPage"
      v-model:page-size="requirementPageSize"
      :total="requirementTotal"
      :page-sizes="[20, 50, 100, 200]"
      layout="sizes, prev, pager, next, total"
      :pager-count="narrow ? 5 : 7" :size="narrow ? 'small' : 'default'"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="loadRequirements"
      @size-change="onSizeChange"
    />

    <el-drawer class="review-drawer" v-model="detailVisible" title="需求详情" size="min(100vw, max(780px, 60vw))" :before-close="beforeClose">
      <EvaluationReturn v-if="detailVisible" compact />
      <ReviewReturn :pending="savingEdit || decisionPending || decidingQuestion" />
      <el-alert v-if="detailError" type="error" :title="detailError" :closable="false" show-icon>
        <el-button @click="openDetailById(detailId)">重试加载详情</el-button>
      </el-alert>
      <el-skeleton v-else-if="!detail" :rows="5" animated />
      <template v-if="detail">
        <el-alert v-if="reviewNotice" class="review-conflict" :title="reviewNotice" type="warning" show-icon :closable="false" />
        <section class="record-header">
          <div class="record-label">{{ detail.requirement.source_section || detail.requirement.document_name || "未记录文档" }} · 需求编号 {{ detail.requirement.id }}</div>
          <ModuleNavigation v-if="retainedIds.length===1 && retainedIds[0]===detailId"
            :scope="designScope" :requirements="requirements" :disabled="dirty || decisionPending || savingEdit" />
          <h3>{{ detail.requirement.title }}</h3>
          <div v-if="detail.requirement.user_story" class="story-intent">
            <strong>用户故事 · 助手整理</strong>{{ detail.requirement.user_story }}
          </div>
          <div v-if="detail.requirement.project_id" class="asset-meta">
            <el-button v-if="detail.requirement.preparation_mode" :disabled="dirty" type="primary" plain @click="prep?.reopen(detail.requirement)">打开准备单</el-button>
            <el-button v-if="!detail.requirement.stale" :disabled="dirty" :type="designGuide?.needsClarification?'primary':'default'"
              @click="prep?.extend(detail.requirement)">补充或改版</el-button>
          </div>
          <div v-for="child in detail.requirement.preparation_children" :key="child.id" class="asset-meta">
            <el-button type="primary" link @click="prep?.reopen(child)">查看关联准备单</el-button>{{child.title}} · 编号 {{child.id}}
          </div>
          <div class="asset-meta">
            <el-tag size="small" :type="reviewTagType(detail.requirement.review_status)">{{ reviewLabel(detail.requirement.review_status) }}</el-tag>
            <span>{{ sourceKind }}</span>
            <span>{{ detail.requirement.priority }}</span>
            <span v-if="detail.requirement.locked">已锁定</span>
          </div>
        </section>
        <el-alert v-if="dirty" title="修改未保存，先保存或撤销修改，再复核或生成。" :closable="false" type="warning" />
        <DesignGuide v-if="detailVisible && detail.requirement.project_id" v-show="!dirty" ref="designGuide" stage="requirement"
          :project-id="detail.requirement.project_id" :projects="projects" :requirement-id="detail.requirement.id"
          :scope="designScope" :document-id="detail.requirement.document_id" />
        <RequirementQuestions v-if="questions" ref="questionPanel" :key="detail.requirement.id"
          :model="questions" :disabled="dirty || savingEdit || decidingQuestion || decisionPending"
          :target-title="targetRequirementTitle" @resolve="resolve" @merge="mergeDuplicate"
          @sheet="prep?.reopen(detail.requirement, true)" />
        <div class="toolbar review-actions" style="margin-bottom: 8px">
          <!-- B2 失效原因/时间：写列后按真实 stale_reason 展示，未知用「原因未记录」 -->
          <el-tag v-if="detail.requirement.stale" size="small" type="info">已失效 · {{ staleReasonLabel(detail.requirement.stale_reason) }}</el-tag>
          <span v-if="detail.requirement.stale && detail.requirement.stale_at" style="font-size: 12px; color: var(--app-text-secondary); margin-left: 6px">
            失效时间 {{ formatStaleAt(detail.requirement.stale_at) }}
          </span>
          <el-button
            v-if="detail.requirement.stale"
            size="small"
            type="primary"
            plain
            :loading="restoringId === detail.requirement.id"
            title="清除「已失效」标记，恢复为有效；不自动恢复下游测试点/用例"
            @click="restore(detail.requirement)"
          >
            恢复为有效
          </el-button>
          <el-button
            v-if="detail.requirement.superseded_by"
            link
            type="primary"
            @click="openDetailById(detail.requirement.superseded_by)"
          >
            跳转到现行需求编号 {{ detail.requirement.superseded_by }}
          </el-button>
          <!-- B1 拆分子需求入口：详情返回 split_into 时展示，点击打开子需求列表弹窗 -->
          <el-button
            v-if="(detail.requirement.split_into || []).length > 0"
            link
            type="primary"
            @click="childrenVisible = true"
          >
            查看子需求 {{ (detail.requirement.split_into || []).length }} 条
          </el-button>
          <el-button
            v-if="detail.requirement.review_status==='approved' && canMakePoints(detail.requirement) && !detail.requirement.testpoint_count && !designGuide?.offersLocal && !designGuide?.needsClarification"
            type="primary" size="small" :disabled="dirty" :loading="generatingPointId===detail.requirement.id"
            @click="generatePointsForRequirement(detail.requirement)">
            生成测试点
          </el-button>
          <!-- 方案 60 F0：详情抽屉复核改走 manual-review；stale 禁用（错误语义由后端 409 兜底） -->
          <el-button
            v-if="detail.requirement.review_status !== 'approved' && !designGuide?.needsClarification"
            size="small"
            type="success"
            :disabled="decisionPending || dirty || Boolean(detail.requirement.stale)"
            :title="dirty ? '请先保存修改' : detail.requirement.stale ? '已失效需求不能复核：请先「恢复为有效」' : '通过后锁定，重新分析不会覆盖'"
            @click="quickReview('approve')"
          >
            通过并锁定
          </el-button>
          <el-button
            v-if="detail.requirement.review_status !== 'rejected'"
            size="small"
            plain
            :disabled="decisionPending || dirty || Boolean(detail.requirement.stale)"
            :title="detail.requirement.stale ? '已失效需求不能复核：请先「恢复为有效」' : '驳回后不会被重新生成覆盖'"
            @click="quickReview('reject')"
          >
            驳回
          </el-button>
          <!-- §2 重新开放并拆分：受保护（已复核/已驳回/人工编辑/锁定）且未失效的需求可显式重新开放拆分 -->
          <DesignActions :label="detail.requirement.title">
            <el-dropdown-item v-if="designGuide?.needsClarification && detail.requirement.review_status!=='approved'"
              :disabled="decisionPending || dirty || !!detail.requirement.stale" @click="quickReview('approve')">仅通过需求，不起草</el-dropdown-item>
            <el-dropdown-item :disabled="dirty || reviewing" @click="reviewRequirementNow">AI 评审需求</el-dropdown-item>
            <el-dropdown-item v-if="detail.requirement.testpoint_count" @click="goTestpoints(detail.requirement)">
              查看测试点（{{ detail.requirement.testpoint_count }}）
            </el-dropdown-item>
            <el-dropdown-item v-if="detail.requirement.case_count" @click="goTestcases(detail.requirement)">
              查看用例（{{ detail.requirement.case_count }}）
            </el-dropdown-item>
            <el-dropdown-item v-if="detail.requirement.testpoint_count && canMakePoints(detail.requirement)"
              :disabled="dirty || !!generatingPointId" @click="generatePointsForRequirement(detail.requirement)">重新生成测试点</el-dropdown-item>
            <el-dropdown-item v-if="!detail.requirement.stale" divided :disabled="dirty || resplitting" @click="openResplit">
              {{ resplitProtected ? "重新开放并拆分" : "拆得更细" }}
            </el-dropdown-item>
          </DesignActions>
        </div>
        <el-alert v-if="!designGuide?.needsClarification" :type="credibilitySummary.type" :closable="false" show-icon style="margin-bottom: 12px">
          <template #title>{{ credibilitySummary.title }}</template>
          <div v-if="credibilitySummary.action" class="muted" style="line-height: 1.6">{{ credibilitySummary.action }}</div>
        </el-alert>
        <el-alert
          v-for="conflict in detail.requirement.pending_conflicts || []" :key="conflict.id"
          type="warning" :closable="false" show-icon style="margin-bottom: 12px"
          :title="sanitizeUserText(conflict.reason)"
        >
          <el-button link type="primary" @click="acknowledgeChange(detail.requirement, conflict.id)">记录核对结果</el-button>
        </el-alert>
        <h4>需求证据</h4>
        <p v-if="!detail.requirement.semantic_review" class="muted">历史原文未进行语义分类，可按需重新分析。</p>
        <el-empty v-if="detail.evidence.length === 0" description="无证据（AI 未给出原文引用）" :image-size="60" />
        <el-timeline v-else class="source-evidence">
          <el-timeline-item v-for="item in detail.evidence" :key="item.id">
            <div v-if="!detail.requirement.semantic_review?.source_classifications?.some(c => c.evidence_id === item.id && c.clauses?.length === 1 && c.clauses[0].quote === item.quote)">{{ item.quote }}</div>
            <div v-for="clause in (detail.requirement.semantic_review?.source_classifications || []).find(c=>c.evidence_id===item.id)?.clauses || []" :key="clause.start" class="evidence-line">
              <el-tag size="small">{{ designGuide?.needsClarification && clause.kind==="target" ? "待核对" :
                ({target:"目标要求",current:"现状问题",inferred:"推断",clarify:"待澄清"} as Record<string,string>)[clause.kind] || "待澄清" }}</el-tag>
              <span>{{ clause.quote }}</span>
              <el-tag v-if="detail.requirement.semantic_review?.manual_classifications?.[item.id+':'+clause.start]" size="small" type="warning">人工判定：{{ semanticKindLabel(detail.requirement.semantic_review.manual_classifications[item.id+':'+clause.start].kind) }}</el-tag>
              <el-button link size="small" type="primary" :disabled="dirty" @click="openClassification(item.id,clause)">改类</el-button>
            </div>
            <div class="muted">{{ item.section }}<template v-if="item.page != null"> · 第{{ item.page }}页</template></div>
          </el-timeline-item>
        </el-timeline>

        <template v-if="detail.requirement.review_notes?.length">
          <h4>评审补充 · 与原文分开保留</h4>
          <div v-for="note in detail.requirement.review_notes" :key="note.revision" class="story-intent">
            <strong>准备单第 {{note.revision}} 版 · 已处理 {{note.items.length}} 项设计</strong>
            <template v-if="note.current">
              <div v-if="note.rule">{{note.rule}}</div>
              <div v-if="note.check">开发自测　{{note.check}}</div>
            </template>
            <span v-else>依据已变化，请重新核对场景与用例预期。</span>
          </div>
        </template>
        <h4>业务规则</h4>
        <div v-if="narrow && detail.rules.length" class="compact-rules">
          <article v-for="rule in detail.rules" :key="rule.id">
            <strong>{{ rule.name }}</strong>
            <div class="asset-meta">
              <el-tag v-if="rule.stale" type="info" size="small">已失效</el-tag>
              <span>{{ ruleTypeLabel(rule.rule_type) }}</span>
              <span>{{ rule.is_explicit ? "明确" : "非明确" }}</span>
              <span v-if="rule.needs_confirmation">待确认</span>
              <span v-if="!rule.evidence?.length">未验证</span>
            </div>
            <details v-if="rule.evidence?.length" class="record-info">
              <summary>{{ rule.evidence.length }} 条原文引文</summary>
              <div v-for="quote in rule.evidence" :key="quote.id">{{ quote.quote }}</div>
            </details>
          </article>
        </div>
        <el-table v-else-if="!narrow" :data="detail.rules" size="small" max-height="240">
          <el-table-column prop="name" label="规则" min-width="200">
            <template #default="{ row }">
              {{ row.name }} <el-tag v-if="row.stale" size="small" type="info">已失效</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="100">
            <template #default="{ row }">{{ ruleTypeLabel(row.rule_type) }}</template>
          </el-table-column>
          <el-table-column prop="is_explicit" label="明确" width="80">
            <template #default="{ row }">{{ row.is_explicit ? "是" : "否" }}</template>
          </el-table-column>
          <el-table-column prop="needs_confirmation" label="待确认" width="90">
            <template #default="{ row }">{{ row.needs_confirmation ? "是" : "否" }}</template>
          </el-table-column>
          <el-table-column label="证据" width="130">
            <template #default="{ row }">
              <el-tooltip v-if="(row.evidence || []).length > 0" placement="top">
                <template #content>
                  <div style="max-width: 360px">
                    <div v-for="(item, index) in row.evidence" :key="index" style="margin-bottom: 4px">「{{ item.quote }}」</div>
                  </div>
                </template>
                <el-tag size="small" type="success">{{ row.evidence.length }} 条原文引文</el-tag>
              </el-tooltip>
              <el-tooltip v-else content="该规则无逐字原文引文（docs/17 阶段一后重新分析可补齐；当前视为未验证）" placement="top">
                <el-tag size="small" type="info">未验证</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
        </el-table>

        <span v-else class="muted">暂无业务规则</span>
        <details class="record-info">
          <summary>来源、下游与版本信息</summary>
        <el-descriptions :column="narrow ? 1 : 3" label-width="102px" size="small" border style="margin-bottom: 12px">
          <el-descriptions-item label="来源文档">{{ detail.requirement.document_name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="依据">
            <el-tooltip :content="reasoningHint(detail.requirement.reasoning_type)" placement="top">
              <span>{{ sourceKind }}</span>
            </el-tooltip>
          </el-descriptions-item>
          <el-descriptions-item label="复核">{{ reviewLabel(detail.requirement.review_status) }}</el-descriptions-item>
          <el-descriptions-item label="下游测试点">{{ detail.requirement.testpoint_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="下游用例">{{ detail.requirement.case_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="锁定">{{ detail.requirement.locked ? "是（重新分析不覆盖）" : "否" }}</el-descriptions-item>
          <el-descriptions-item label="Prompt 版本">{{ detail.requirement.prompt_version || "待回溯" }}</el-descriptions-item>
        </el-descriptions>
        </details>
        <h4>编辑需求</h4>
        <el-form :model="editForm" :disabled="savingEdit || decisionPending" :label-position="narrow ? 'top' : 'right'" label-width="90px">
          <el-form-item label="标题"><el-input v-model="editForm.title" /></el-form-item>
          <el-form-item label="模块"><el-input v-model="editForm.module_name" /></el-form-item>
          <el-form-item label="优先级">
            <el-select v-model="editForm.priority" style="width: 120px">
              <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
            </el-select>
          </el-form-item>
          <el-form-item label="描述">
            <el-input v-model="editForm.description" type="textarea" :rows="3" />
            <span v-if="detail.requirement.preparation_mode" class="muted">要换原文，请用「补充或改版」。直接改描述可能让已有规则失去原文依据。</span>
          </el-form-item>
          <DraftConflict v-if="saveConflict" field="requirement_id" :id="detail.requirement.id" />
          <el-form-item>
            <el-button type="primary" :loading="savingEdit" @click="saveEdit">保存修改</el-button>
            <el-button v-if="dirty" @click="undoEdit">撤销未保存的修改</el-button>
          </el-form-item>
        </el-form>

        <div style="display: flex; align-items: center; justify-content: space-between; margin: 4px 0">
          <h4 style="margin: 0">衍生 Web 场景 <span class="muted" style="font-weight: normal">（{{ webScenariosError || webScenariosLoading ? "—" : webScenariosTotal }}）</span></h4>
          <span>
            <el-button link type="primary" size="small" @click="goE2eScenarios(detail.requirement)">查看全部</el-button>
            <el-button link type="primary" size="small" @click="goCreateE2eScenario(detail.requirement)">去创建 Web 场景</el-button>
          </span>
        </div>
        <div v-loading="webScenariosLoading">
          <el-alert v-if="webScenariosError" type="error" title="关联场景加载失败，暂时无法确认关联数量" :closable="false">
            <el-button @click="loadWebScenarios(detail.requirement.id)">重新加载场景</el-button>
          </el-alert>
          <el-empty v-else-if="!webScenariosLoading && webScenarios.length === 0" description="尚无关联 Web 场景：在「自动化测试 · Web UI 自动化」里创建场景并关联本需求，即可在此追溯" :image-size="60">
            <el-button size="small" type="primary" @click="goCreateE2eScenario(detail.requirement)">去创建</el-button>
          </el-empty>
          <el-table v-else :data="webScenarios" size="small" max-height="240">
            <el-table-column label="场景" min-width="200">
              <template #default="{ row }">
                <el-button link type="primary" @click="goE2eScenarioEditor(row)">
                  {{ row.name }}<span v-if="row.requirement_deleted" class="muted">（需求已删除）</span>
                </el-button>
              </template>
            </el-table-column>
            <el-table-column label="来源用例" min-width="150" show-overflow-tooltip>
              <template #default="{ row }">
                <span v-if="row.source_test_case_id">编号 {{ row.source_test_case_id }} {{ (row as any).source_test_case_title || "" }}</span>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.review_status === 'approved' ? 'success' : 'info'">
                  {{ row.review_status === "approved" ? "已通过" : "草稿" }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="current_version" label="版本" width="70" />
            <el-table-column label="会修改数据" width="100">
              <template #default="{ row }">
                <el-tag v-if="row.requires_write" size="small" type="warning">是（需沙箱）</el-tag>
                <span v-else class="muted">否（只读）</span>
              </template>
            </el-table-column>
            <el-table-column label="启用" width="70">
              <template #default="{ row }">
                <el-tag :type="row.enabled ? 'success' : 'info'" size="small">{{ row.enabled ? "启用" : "停用" }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="更新时间" width="160">
              <template #default="{ row }">{{ formatDateTime(row.updated_at) }}</template>
            </el-table-column>
          </el-table>
        </div>

      </template>
    </el-drawer>

    <el-dialog
      v-model="resplitDialogVisible"
      :title="resplitReopen ? '重新开放并拆分（预览）' : '拆得更细（预览确认）'"
      width="min(780px, 94vw)"
      append-to-body
    >
      <template v-if="resplitPreview">
        <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px">
          <template #title>
            将基于原文块编号 {{ resplitPreview.source?.chunk_index ?? "-" }}（{{ resplitPreview.source?.section || "未分节" }}）重新拆解「{{ resplitPreview.source?.title }}」
          </template>
          <div class="muted">
            确认后：原需求标记「已失效」，其 {{ resplitPreview.downstream?.rules ?? 0 }} 条规则、
            {{ resplitPreview.downstream?.testpoints ?? 0 }} 条测试点、{{ resplitPreview.downstream?.cases ?? 0 }} 条用例
            将标记失效，需在子需求上重新生成。
          </div>
          <!-- §2 重新开放拆分预览：补充受保护需求重新开放的后果说明 -->
          <div v-if="resplitReopen" class="muted" style="margin-top: 6px">
            原需求已复核/人工编辑；确认后原需求与下游资产保留并标记失效，新子需求待复核，原复核记录保留。
          </div>
        </el-alert>
        <el-table :data="resplitPreview.candidates || []" size="small" max-height="420">
          <el-table-column prop="title" label="子需求" min-width="180" />
          <el-table-column prop="module_name" label="模块" width="100" />
          <el-table-column prop="priority" label="优先级" width="80" />
          <el-table-column label="依据" width="90">
            <template #default="{ row }">{{ reasoningLabel(row.reasoning_type) }}</template>
          </el-table-column>
          <el-table-column label="原文引文" width="100">
            <template #default="{ row }">
              <el-tag v-if="row.evidence_ok" size="small" type="success">{{ row.evidence.length }} 条</el-tag>
              <el-tag v-else size="small" type="warning">待降级</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="rules" label="规则数" width="80" />
          <el-table-column prop="description" label="描述" min-width="160" show-overflow-tooltip />
        </el-table>
      </template>
      <template #footer>
        <el-button @click="resplitDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="resplitConfirming" @click="confirmResplit">
          {{ resplitReopen ? "确认重新开放拆分（原需求将失效）" : "确认拆分（原需求将失效）" }}
        </el-button>
      </template>
    </el-dialog>

    <!-- B1 拆分子需求列表弹窗（用 el-dialog 避免与原详情抽屉冲突；点击行打开子需求详情） -->
    <el-dialog v-model="childrenVisible" title="拆分子需求" width="min(640px, 94vw)" append-to-body>
      <el-table
        :data="detail?.requirement.split_into || []"
        size="small"
        :row-style="{ cursor: 'pointer' }"
        @row-click="(row: any) => openChildDetail(row.id)"
      >
        <el-table-column prop="id" label="编号" width="105" />
        <el-table-column prop="title" label="子需求" min-width="220" show-overflow-tooltip />
        <el-table-column label="复核状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="reviewTagType(row.review_status)">{{ reviewLabel(row.review_status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag v-if="row.stale" size="small" type="info">已失效</el-tag>
            <span v-else class="muted">有效</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="primary" @click="openChildDetail(row.id)">查看详情</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <SampleReviewDialog v-model="sampleVisible" target-type="requirement" :project-id="projectId" @open="onSampleOpen" />

    <el-dialog v-model="classificationVisible" title="人工语义改类" width="min(600px,94vw)">
      <p>{{ classificationForm.quote }}</p>
      <el-alert title="人工改类保留原句和历史审批，不直接将历史推断变为自动覆盖。" type="info" :closable="false" />
      <el-form label-position="top">
        <el-form-item label="分类"><el-select v-model="classificationForm.kind"><el-option v-for="kind in ['target','current','inferred','clarify']" :key="kind" :value="kind" :label="semanticKindLabel(kind)" /></el-select></el-form-item>
        <el-form-item label="改类理由"><el-input v-model="classificationForm.reason" type="textarea" /></el-form-item>
        <el-form-item v-if="classificationForm.kind==='target' && classificationForm.source_kind!=='target'" label="业务审批依据"><el-input v-model="classificationForm.approval_basis" type="textarea" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="classificationVisible=false">取消</el-button><el-button type="primary" :loading="classificationBusy" :disabled="!classificationForm.reason.trim()" @click="saveClassification">保存</el-button></template>
    </el-dialog>
</div>
</template>

<script setup lang="ts">
import ReviewReturn from "@/components/ReviewReturn.vue";
import EvaluationReturn from "@/components/EvaluationReturn.vue";
import { showDesignResult } from "@/utils/designResult";
import DesignReviewFilter from "@/components/DesignReviewFilter.vue";
import DesignFlow from "@/components/DesignFlow.vue";
import ModuleNavigation from "@/components/ModuleNavigation.vue";
import { canFoldDesignScope, designPath, hasLaterReviews, invalidDesignQuery, offPageRequirement, retainedCaseType, readReviewList, soleApproved,
  reviewQueue, scopedIds, type DesignScope } from "@/utils/designFlow";
import { documentDraft, type SavedModules } from "@/api/preparation";
import { analysisConfigured, localDocument } from "@/utils/documentDraft";
import { takeConfirmedUpload } from "@/utils/uploadAnalysis";
import DesignActions from "@/components/DesignActions.vue";
import DesignGuide from "@/components/DesignGuide.vue";
import { confirmDesignDeletion, reportBatch, reviewBatch, revisionOf } from "@/utils/reviewBatch";
import DraftConflict from "@/components/DraftConflict.vue";
import { useReviewRecovery, isReviewConflict } from "@/composables/useReviewRecovery";
import { useDesignDraft } from "@/composables/useDesignDraft";
import RequirementPreparation from "@/components/RequirementPreparation.vue";
import RequirementQuestions from "@/components/RequirementQuestions.vue";
import { reviewQuestions } from "@/utils/reviewQuestions";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import "@/styles/asset-review.css";
import AssetReviewState from "@/components/AssetReviewState.vue";
import { assetIds, useReviewDetail } from "@/composables/useReviewDetail";
import { classifyRequirementEvidence } from "@/api/requirements";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { listProjectDocuments, type DocumentItem } from "@/api/documents";
import { listE2eScenarios, type E2EScenario } from "@/api/e2e";
import { getJob, retryJob } from "@/api/jobs";
import { runQualityCheck } from "@/api/quality";
import type { Project } from "@/api/projects";
import { useProjectList } from "@/composables/useProjectList";
import {
  analyzeDocument,
  bulkDeleteRequirements,
  bulkRestoreRequirements,
  bulkReviewRequirements,
  deleteRequirement,
  getAnalyzeStatus,
  acknowledgeRequirementConflict,
  getRequirement,
  listRequirements,
  manualReviewRequirement,
  mergeRequirement,
  resplitRequirement,
  type BulkRestoreResult,
  type BulkReviewResult,
  type ResplitPreview,
  previewAnalysis,
  restoreRequirement,
  reviewRequirement,
  updateClarification,
  updateRequirement,
  type Clarification,
  type Requirement,
} from "@/api/requirements";
import { formatDateTime } from "@/utils/datetime";
import {
  patchQuery,
  projectNameOf,
  queryEquals,
  resolveProjectScope,
} from "@/utils/projectScope";
import {
  credibilityLevel,
  reasoningHint,
  reasoningLabel,
  reviewLabel,
  reviewTagType,
  ruleTypeLabel,
  sanitizeUserText,
  staleReasonLabel,
} from "@/utils/labels";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";

import { generateBulkTestpoints, generateRequirementTestpoints } from "@/api/testpoints";

/** 方案 60 §5.3：质疑点类型白名单（非法值回退「全部」）；general 标签用「信息不足/待确认」。 */
const CLARIFICATION_KINDS = ["inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible", "general"] as const;
const clarificationKindOptions = [
  { value: "", label: "全部质疑类型" },
  { value: "inconsistency", label: "不一致" },
  { value: "duplicate", label: "疑似重复" },
  { value: "ambiguity", label: "歧义" },
  { value: "incomplete", label: "不完整" },
  { value: "infeasible", label: "不可行" },
  { value: "general", label: "信息不足/待确认" },
];

/** query 参数归一为字符串（数组取首项；缺省/非字符串 → 空串）。 */
function rawQueryString(raw: unknown): string {
  if (Array.isArray(raw)) return raw.length ? String(raw[0]) : "";
  return typeof raw === "string" ? raw : "";
}

/**
 * review_status=all ↔ 内部空串（空串不发 review_status 参数）；无范围时默认未审（含草稿）。
 * 显式 `?review_status=`（空串）视为「全部」，兼容旧深链。
 */
function reviewStatusFromQuery(raw: unknown): string {
  const fallback = route.query.document_id || route.query.requirement_id ? "" : "unreviewed";
  if (raw === undefined || raw === null) return fallback;
  const value = rawQueryString(raw);
  if (value === "all" || value === "") return "";
  return value;
}

/**
 * stale：规范写法 `stale=1`（仅失效）/ `stale=0`（未失效），缺省或非法 → null（全部）。
 * 兼容工作台 CTA 的布尔写法 `stale=true/false`（方案 60 §5.2 的「待复核需求 112」等链接），
 * 读入后统一归一并写回 1/0。
 */
function parseStaleQuery(raw: unknown): number | null {
  const value = rawQueryString(raw).toLowerCase();
  if (value === "1" || value === "true") return 1;
  if (value === "0" || value === "false") return 0;
  return null;
}

/** 白名单之外的 clarification_kind 回退「全部」。 */
function parseClarificationKind(raw: unknown): string {
  const value = rawQueryString(raw);
  return (CLARIFICATION_KINDS as readonly string[]).includes(value) ? value : "";
}

/** 下拉清空时显式回 null，避免 undefined 混入请求/URL 判断。 */
const clearToNull = () => null;

const route = useRoute();
const router = useRouter();
const designGuide = ref<InstanceType<typeof DesignGuide>>();
const projects = ref<Project[]>([]);
const documents = ref<DocumentItem[]>([]);
const prep = ref<InstanceType<typeof RequirementPreparation>>();
function includeProject(project:Project) {
  if (!projects.value.some(p=>p.id===project.id)) projects.value.push(project);
}
async function showSavedModules(batch:SavedModules) {
  const path=route.fullPath;
  if(projectId.value===batch.project_id)await loadDocuments();
  if(!activePage || path!==route.fullPath)return;
  const sameDocument=projectId.value===batch.project_id && documentId.value===batch.document_id;
  const ids=batch.requirement_ids;
  ElMessage({type:"success",duration:1400,grouping:true,message:batch.duplicate?"已打开原有需求，未重复保存":"已分开保存 "+ids.length+" 条，均待复核"});
  await router.push({path:"/requirements",query:{project_id:String(batch.project_id),document_id:String(batch.document_id),
    design_req:String(ids[0]),requirement_id:String(ids[0]),design_for:String(ids[0]),review_status:"all"}});
  if(sameDocument && activePage && documentId.value===batch.document_id)await loadRequirements();
}
async function refreshPrepared() {
  await Promise.all([loadDocuments(), loadRequirements()]);
  if(detailVisible.value && detailId.value) await openDetailById(detailId.value);
}
const projectId = ref<number | null>(null);
const documentId = ref<number | null>(null);
const reviewStatus = ref(reviewStatusFromQuery(route.query.review_status));
const isReviewInbox = computed(() => ["unreviewed", "needs_review"].includes(reviewStatus.value));
// 分层复核队列（复核报告 R2 拍板）：待复核视图内按依据类型分子队列
const reasoningFilter = ref<"" | "inferred" | "unknown">("");
// 方案 60 §5.3：stale 纳入 URL 读写（1 仅失效 / 0 生效中 / null 全部）
const staleFilter = ref<number | null>(parseStaleQuery(route.query.stale));
// 方案 60 §5.3：按质疑点类型筛选（"all"/空 = 全部；服务端只算 open 质疑点）
const clarificationKind = ref(parseClarificationKind(route.query.clarification_kind));
// 方案 71：有开放质疑点（任意类型；与 clarification_kind 正交）——工作台「已通过需求待回溯」精确落点
const clarificationOpen = ref(rawQueryString(route.query.clarification_status) === "open");
// docs/plans/51 §2：默认「全部项目」。测试设计页要求主动清除无效范围。
const projectScopeInvalid = ref(false);
const invalidSource = computed(()=>projectScopeInvalid.value || invalidDesignQuery(route.query)
  || (route.query.document_id !== undefined && (!Number(route.query.project_id) || !assetIds(route.query.document_id))));
const narrow = useNarrowLayout(900);
const moreFilters = ref(false);
const tightTable = useNarrowLayout(1250);
const smallDesktop = useNarrowLayout(1430);
const isAllProjects = computed(() => projectId.value === 0);
// Project and source stay next to the title when separate columns would hide the case links.
const inlineMetadata = computed(() => isAllProjects.value || smallDesktop.value);
// Only the general inbox defaults to arrival time. Project and targeted review links keep their existing priority.
const pendingOrder = computed(() => {
  if (!isAllProjects.value || !isReviewInbox.value) return "review";
  const choice = route.query.sort;
  if (choice === "recent" || choice === "review") return choice;
  const targeted = staleValue() !== null || clarificationOpen.value || clarificationKind.value || reasoningFilter.value;
  return targeted ? "review" : "recent";
});

function changePendingOrder(order: unknown) {
  if (order === "recent" || order === "review") applyQueryPatch({ sort: order });
}

function resetPendingPage() {
  requirementPage.value = 1;
  selection.value = [];
  void loadRequirements();
}

watch(() => route.query.sort, () => {
  if (isAllProjects.value && isReviewInbox.value) resetPendingPage();
});

const projectLabel = computed(() => projectNameOf(projectId.value, projects.value));
const loadError = ref("");

/** 归一 stale 过滤值：下拉清空可能产生 undefined，非 0/1 一律按「全部」处理。 */
function staleValue(): number | null {
  const raw: unknown = staleFilter.value;
  return raw === 0 || raw === 1 ? raw : null;
}

/** 质疑点类型中文标签（与工具栏筛选项、详情抽屉映射保持一致）。 */
function clarificationKindLabel(kind: string): string {
  return clarificationKindOptions.find((opt) => opt.value === kind)?.label || kind;
}

/** 只 patch 本页管理的 query 参数，保留 URL 上其他参数（深链不丢参）。 */
function applyQueryPatch(patch: Record<string, string | null>) {
  const next = patchQuery(route.query as Record<string, unknown>, patch);
  if (queryEquals(route.query, next)) return;
  router.replace({ query: next });
}

/** 用户手动切换项目范围：依赖项目的父级筛选（文档）失效，清空并重置分页/选择。 */
function onProjectScopeChange() {
  documentId.value = null;
  chooseDocument();
  requirementPage.value = 1;
}
function focusProject(id: number | null) {
  if (!id || !projects.value.some(project => project.id === id)) return;
  onProjectScopeChange();
  projectId.value = id;
}
const requirements = ref<Requirement[]>([]);
const requirementPage = ref(1);
const requirementPageSize = ref(20);
// docs/plans/51 §4.2：项目范围是「浏览范围」，不是筛选条件；只有状态/文档/失效/质疑点类型等才是「其他过滤」。
const hasOtherRequirementFilters = computed(
  () =>
    Boolean(
      documentId.value || reviewStatus.value || staleValue() !== null || clarificationKind.value || clarificationOpen.value,
    ),
);
const hasRequirementFilters = computed(
  () => hasOtherRequirementFilters.value || (projectId.value !== null && projectId.value !== 0),
);
const requirementEmptyText = computed(() => {
  const scope = projectLabel.value;
  if (scopeTotal.value===0) return documentId.value ? "这份文档还没有需求" : "「"+scope+"」下暂无需求";
  if (scopeTotal.value) return "没有未审需求，切换到全部状态可查看已有记录";
  if (hasOtherRequirementFilters.value) {
    return `当前范围没有符合筛选条件的需求`;
  }
  return `「${scope}」下暂无需求：先在「文档中心」上传 PRD 并做「AI 分析」`;
});
function clearRequirementFilters() {
  // 清空筛选取「全部项目」为范围，不回退第一个项目（docs/plans/51 §2.8）
  projectId.value = 0;
  documentId.value = null;
  chooseDocument();
  reviewStatus.value = "";
  reasoningFilter.value = "";
  staleFilter.value = null;
  clarificationKind.value = "";
  clarificationOpen.value = false;
  requirementPage.value = 1;
  selection.value = [];
}
const requirementTotal = ref(0);
const selection = ref<Requirement[]>([]);
// 方案 60 F1b/F2：仅所选行中的 stale 需求可批量恢复（非 stale 行不参与，避免误操作）
const staleSelected = computed(() => selection.value.filter((item) => item.stale === true));
const staleSelectedCount = computed(() => staleSelected.value.length);
const bulkRestoring = ref(false);
const loading = ref(false);
const analyzing = ref(false);
const analyzeMessage = ref("");
const skipCache = ref(false);
// 从工作台进入时保留生效状态。已限定文档时折叠会隐藏选择框，沿用展开视图。
const canFoldFilters = computed(() => (!documentId.value || staleFilter.value === null)
  && !clarificationOpen.value && !clarificationKind.value && !skipCache.value);
const restoringId = ref<number | null>(null);

const jobId = ref<number | null>(null);
const jobStatus = ref("");
const jobProgress = ref(0);
const jobStage = ref("");
const jobDone = ref(0);
const jobTotal = ref(0);
const jobOutput = ref(0);
const jobErrors = ref(0);
const jobElapsedMs = ref<number | null>(null);
const jobEtaMs = ref<number | null>(null);
const interruptedJob = ref<any>(null);
const interruptedCheckpoints = ref({ total: 0, succeeded: 0, failed: 0 });
let pollTimer: number | null = null;

const stageLabel = computed(() => {
  if (jobStage.value === "extracting") return "抽取分块";
  if (jobStage.value === "persisting") return "写入需求";
  if (jobStage.value === "done") return "完成";
  return jobStatus.value === "running" ? "准备中" : "-";
});

function formatDuration(ms: number | null): string {
  if (ms == null || ms <= 0) return "0s";
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const minutes = Math.floor(totalSec / 60);
  const seconds = totalSec % 60;
  return `${minutes} 分 ${seconds} 秒`;
}

const liveElapsedMs = ref<number | null>(null);
const liveEtaMs = ref<number | null>(null);
let elapsedBase = { ms: 0, at: 0 };
let etaBase = { ms: 0, at: 0 };
let clockTimer: number | null = null;
let lastElapsedSync = -1;
let lastEtaSync: number | null = null;

function syncClockBaseline(elapsedMs: number | null, etaMs: number | null) {
  // 只在后端快照数值推进/变化时校准基准，避免每次轮询都用同一个旧快照把秒表拽回造成抖动
  const now = Date.now();
  if (typeof elapsedMs === "number" && (lastElapsedSync < 0 || elapsedMs > lastElapsedSync)) {
    lastElapsedSync = elapsedMs;
    elapsedBase = { ms: elapsedMs, at: now };
    liveElapsedMs.value = elapsedMs;
  }
  if (typeof etaMs === "number" && etaMs !== lastEtaSync) {
    lastEtaSync = etaMs;
    etaBase = { ms: etaMs, at: now };
    liveEtaMs.value = etaMs;
  }
}

function tickClock() {
  if (elapsedBase.at) {
    liveElapsedMs.value = elapsedBase.ms + (Date.now() - elapsedBase.at);
  }
  if (jobStage.value === "extracting") {
    if (etaBase.at) liveEtaMs.value = Math.max(0, etaBase.ms - (Date.now() - etaBase.at));
  } else if (jobStage.value === "persisting") {
    liveEtaMs.value = 0;
  }
}

function startClock() {
  stopClock();
  clockTimer = window.setInterval(tickClock, 1000);
}

function stopClock() {
  if (clockTimer !== null) {
    clearInterval(clockTimer);
    clockTimer = null;
  }
}

const etaText = computed(() => {
  if (jobStage.value === "persisting") return "收尾中…";
  if (liveEtaMs.value == null) return "估算中…";
  return `约 ${formatDuration(liveEtaMs.value)}`;
});


// 路由状态初始化完成标记：首屏 hydration 期间禁止把「query 未读到的默认值」写回 URL，
// 否则深链（?project_id=4&document_id=10）会在 projectId 默认值先于 documentId 解析时被 replace 丢参（DEF-010）。
const hydrated = ref(false);

const { detail, detailVisible, detailError, detailId, readDetail } = useReviewDetail("需求", getRequirement, data => data.requirement?.id, id => {
  if (Number(route.query.requirement_id) === id) applyQueryPatch({ requirement_id: null });
}, data => (!projectId.value || data.requirement?.project_id === projectId.value) &&
  (!documentId.value || data.requirement?.document_id===documentId.value));
const sampleVisible = ref(false);

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}

const generatingPointId = ref<number | null>(null);
const retainedIds = ref(scopedIds(route.query.design_req) || []);
const retainedPoints = ref(scopedIds(route.query.design_points));
const documentProblem = ref("");
const confirmedUpload = takeConfirmedUpload();
let pendingAnalysis = confirmedUpload;
let activePage = true;
let analysisScope = 0;
const queue = computed(()=>reviewQueue(requirements.value));
const currentDocument = computed(()=>documents.value.find(d=>d.id===documentId.value));
const modelReady=ref<boolean|null>(null);
const localProblem=ref(""), readingLocal=ref(false);
const canReadLocal=computed(()=>!!projectId.value && localDocument(currentDocument.value?.doc_type));
async function startFromFile() {
  const project=projectId.value, doc=currentDocument.value, run=analysisScope;
  if(!project || !doc || !canReadLocal.value || readingLocal.value || analyzing.value || invalidSource.value)return;
  const current=()=>activePage && run===analysisScope && project===projectId.value &&
    currentDocument.value?.id===doc.id && currentDocument.value?.version===doc.version;
  readingLocal.value=true;
  localProblem.value="";
  try {
    const d=await documentDraft(project,{document_id:doc.id,version:doc.version});
    await nextTick();
    if(!current())return;
    if(d.project_id!==project || d.document_origin?.document_id!==doc.id || d.document_origin?.version!==doc.version ||
       !prep.value?.showDocument(d))throw Error();
  } catch(e:any) {
    if(!current())return;
    const reason=e?.response?.data?.detail;
    localProblem.value=typeof reason==="string" ? reason : "还没能核对文档正文。请重读文档或粘贴脱敏文字起草。";
  } finally {
    if(activePage && run===analysisScope)readingLocal.value=false;
  }
}
const listBusy = computed(()=>!hydrated.value || loading.value || !!loadError.value || !!documentProblem.value);
const nextPage = computed(() => hasLaterReviews(requirements.value, requirementPage.value, requirementPageSize.value,
  requirementTotal.value, pendingOrder.value === "review"));
const offPage = ref<Requirement>();
const failedFocus = ref<number>();
const focusReadFailed = computed(() => retainedIds.value.length === 1 && retainedIds.value[0] === failedFocus.value);
const activeRequirement = computed(()=>{
  if (retainedIds.value.length!==1) return;
  const id = retainedIds.value[0];
  const focus = offPage.value;
  return requirements.value.find(row => row.id === id) ||
    (focus?.id === id && focus.document_id === documentId.value && focus.project_id === projectId.value ? focus : undefined);
});
const activeQueue = computed(() => reviewQueue(activeRequirement.value ? [activeRequirement.value] : []));
const approvedFocus = computed(()=>{
  if (!documentId.value) return soleApproved({project:projectId.value,requirements:retainedIds.value,
    points:retainedPoints.value ?? []},requirementTotal.value,queue.value.approved);
  if (activeQueue.value.approved.length) return activeQueue.value.approved[0];
  if (!retainedIds.value.length && !queue.value.ready.length && queue.value.approved.length===1) return queue.value.approved[0];
});
const reviewTarget = computed(()=>activeQueue.value.ready[0] || queue.value.ready[0]);
const showAnalyze = computed(()=>!!documentId.value && !requirementTotal.value &&
  (!reviewStatus.value || scopeTotal.value===0) && staleFilter.value===null && !clarificationKind.value && !clarificationOpen.value);
const designScope = computed(()=>({
  project:projectId.value, document:documentId.value,
  requirements:retainedIds.value.length ? retainedIds.value : !retainedPoints.value?.length && approvedFocus.value ? [approvedFocus.value.id] : [],
  points:retainedPoints.value || [], caseType:retainedCaseType(route.query.design_type),
}));
const requirementAdvice = computed(()=>{
  if (documentProblem.value) return "核对来源文档，确认后继续";
  if (loadError.value) return "读取失败，刷新后再继续";
  if (analyzing.value) return "正在分析当前文档，完成后核对需求";
  if (interruptedJob.value) return "分析中断，核对进度后再继续";
  if (listBusy.value) return "正在读取需求";
  if (selection.value.length) return "已选 "+selection.value.length+" 条需求，请在批量栏选择操作";
  if (focusReadFailed.value) return "未能读取需求 "+failedFocus.value+"，请重新核对后继续";
  if (approvedFocus.value) return "需求 "+approvedFocus.value.id+" 已通过"+
    (offPage.value?.id === approvedFocus.value.id ? "（在其他页），" : "，")+
    (approvedFocus.value.testpoint_count ? "已有测试点，可以继续复核" : "可以起草测试点");
  if (reviewTarget.value) return "核对需求和原文是否一致，有疑问先记录或澄清";
  if (nextPage.value) return "本页没有可直接复核的需求，继续看下一页";
  if (queue.value.paused.length) return "先核对冲突或失效原因，再决定如何处理";
  if (showAnalyze.value && !modelReady.value) return canReadLocal.value
    ? "从当前文档直接起草需求和用例，无需配置模型" : "可粘贴脱敏文字，或配置模型后分析文档";
  if (showAnalyze.value) return "分析这份文档，生成待核对的需求";
  if (scopeTotal.value===0) return "有文件去文档中心上传，只有几句话可在下方粘贴";
  if (scopeTotal.value) return "没有未审需求，查看已处理的记录后继续设计";
  if (reviewStatus.value || staleFilter.value!==null || clarificationKind.value || clarificationOpen.value)
    return "当前筛选下没有可复核项，查看全部状态或选择文档";
  return requirementTotal.value ? "从列表选择一条已审需求继续设计" : "从文档中心选文件，或粘贴一段需求";
});
function moreRequirements() {
  requirementPage.value++;
  void loadRequirements();
}
function goDocuments() {
  void router.push(designPath("documents",designScope.value)!);
}
function showAllRequirements() {
  reviewStatus.value = "";
  reasoningFilter.value = "";
  staleFilter.value = null;
  clarificationOpen.value = false;
  clarificationKind.value = "";
}
function chooseDocument() {
  documentProblem.value="";
  retainedIds.value=[];
  retainedPoints.value=[];
  selection.value=[];
  if (documentId.value) showAllRequirements();
}
function clearDocument() {
  documentId.value=null;
  chooseDocument();
  applyQueryPatch({document_id:null,design_req:null,design_points:null,design_type:null});
  void loadRequirements();
}
async function reloadDocument() {
  await loadDocuments();
  await loadRequirements();
  if (!documentProblem.value) await openRequirementFromQuery();
}

/** 下游列表深链：带项目 + 需求，目标页按需求过滤；project_id 缺失时用 0（全部项目）。 */
function downstreamQuery(row: Requirement): Record<string, string> {
  return {
    project_id: String(row.project_id ?? 0),
    requirement_id: String(row.id),
    ...(row.document_id && row.project_id ? {design_doc:String(row.document_id)} : {}),
  };
}

function goDownstream(stage:"testpoints"|"testcases",row:Requirement) {
  const sameSource = (!documentId.value || row.document_id === documentId.value) &&
    (!retainedIds.value.length || retainedIds.value.includes(row.id));
  if (sameSource && (retainedPoints.value?.length || designScope.value.caseType)) {
    void router.push(designPath(stage,{...designScope.value,project:row.project_id ?? 0,
      document:row.project_id ? row.document_id : undefined,requirements:[row.id]})!);
  } else void router.push({path:"/"+stage,query:downstreamQuery(row)});
}
function goTestpoints(row: Requirement) {
  if (row.testpoint_count) goDownstream("testpoints",row);
}

function goTestcases(row: Requirement) {
  if (row.case_count) goDownstream("testcases",row);
}

/** docs/17 体验优化 B：生成前预期管理——会话内首次生成时说明「LLM 产出需人工复核」的机制 */
let genExpectationShown = false;

async function ensureGenerationExpectation() {
  if (genExpectationShown) return;
  try {
    await ElMessageBox.confirm(
      "普通粘贴的准备单在本机按已审原文生成测试点，其他来源可调用已配置的模型。生成不会更改需求审核状态。请核对每个测试点的规则与证据。",
      "生成前说明",
      { type: "info", confirmButtonText: "继续生成", cancelButtonText: "取消" },
    );
    genExpectationShown = true;
  } catch {
    throw new Error("cancelled");
  }
}

function canMakePoints(row:Requirement) {
  return !row.stale && !row.has_unresolved_conflict && !["needs_review","rejected"].includes(row.review_status)
    && (!row.preparation_mode || !!row.source_section || row.review_status==="approved");
}
async function generatePointsForRequirement(row: Requirement, continueHere = false) {
  const origin = route.fullPath;
  if (!canMakePoints(row) || generatingPointId.value !== null) return;
  const fromDetail = detailVisible.value && detailId.value===row.id;
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown || !activePage || route.fullPath!==origin || generatingPointId.value!==null) return;
  if ((row.testpoint_count ?? 0) > 0) {
    // 已有测试点时不再直接重跑：二次确认，避免重复点击无感覆盖/重复消耗 LLM
    try {
      await ElMessageBox.confirm(
        `该需求已有 ${row.testpoint_count} 条测试点。重新生成会更新未锁定、未人工编辑的测试点（已通过/已驳回/人工编辑的资产受保护），是否继续？`,
        "重新生成测试点",
        { type: "warning", confirmButtonText: "重新生成", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  generatingPointId.value = row.id;
  try {
    // 后台生成（wait:false）：单需求一次 LLM 调用，慢模型同样可能超前端 120s 超时
    const result = await generateRequirementTestpoints(row.id, false, false);
    let stats: Record<string, any> = result.stats || {};
    let jobStatus = "succeeded";
    let jobError = "";
    if (result.job_id) {
      const polled = await pollTestpointJob(result.job_id);
      jobStatus = polled.status;
      jobError = polled.error;
      stats = polled.stats;
      // P0 质量校验自动触发：测试点生成完成后执行一次测试点校验（幂等）
      runQualityCheck({
        // 归属取该行真实项目；未归属行传 null（不做全库口径推断）
        project_id: row.project_id ?? null,
        scope: "test_point",
        job_id: result.job_id,
        trigger: "auto",
      }).catch(() => {});
    }
    if (stats.origin && !stats.inserted && !stats.updated && stats.clarifications?.length) {
      ElMessage.warning(stats.clarifications[0]);
      return;
    }
    const showResult = continueHere && jobStatus==="succeeded" && !!(stats.inserted || stats.updated);
    const summary="新增 "+(stats.inserted || 0)+" 个测试点，更新 "+(stats.updated || 0)+" 个";
    if (jobStatus === "partial_succeeded") {
      // R1 降级可见：LLM 失败但模板点有产出 → 明确部分完成与重试入口
      ElMessage.warning(
        `测试点生成部分完成：${jobError || "LLM 不可用/生成失败"}（仅模板测试点，可重新生成重试）——新增 ${
          stats.inserted || 0
        }，更新 ${stats.updated || 0}`,
      );
    } else if (!showResult) {
      ElMessage.success(`已生成测试点：新增 ${stats.inserted || 0}，更新 ${stats.updated || 0}`);
    }
    // 生成只写下游测试点，需求复核状态不变；刷新列表让「下游：测试点 N」立即反映结果
    await loadRequirements();
    if (detailVisible.value && detailId.value===row.id) await openDetailById(row.id);
    const semantic=stats.semantic_coverage;
    const notes:string[]=[];
    if (semantic) {
      const target=semantic.target_total || 0;
      notes.push(target ? `设计已核验 ${semantic.verified_design}/${target}；待核验目标 ${semantic.unverified_targets}；历史未核验 ${semantic.historical_unverified}（并非执行验收）` : "暂无可核验目标；不代表需求已验收");
    }
    // B2 覆盖规划：生成前缺口清单的生成后对照（仍有未解决缺口时提示，不阻断）
    const plan = stats.coverage_plan || {};
    const unresolved = plan.unresolved || [];
    if (unresolved.length) {
      const detail = unresolved
        .slice(0, 5)
        .map((item: any) => `规则「${item.rule_name}」缺维度：${(item.missing_dimensions || []).join("、")}`)
        .join("；");
      notes.push("还需补充 "+unresolved.length+" 项覆盖。"+detail);
    }
    if (!showResult && notes.length) {
      if (unresolved.length) ElMessage.warning(notes.join("。"));
      else ElMessage.info(notes.join("。"));
    }
    if (!activePage || origin!==route.fullPath) return;
    if (fromDetail && (!detailVisible.value || detailId.value!==row.id || designGuide.value?.following || preparationReviewId.value===row.id)) return;
    if (showResult) {
      void showDesignResult(router,{path:"/testpoints",query:{...downstreamQuery(row),review_status:"all"}},{
        summary,notice:unresolved.length ? "待补覆盖 "+unresolved.length+" 项" : undefined,detail:notes.join("。"),
      });
      return;
    }
    try {
      const note=stats.origin
        ? "已按本机原文生成设计，尚未执行。是否查看测试点并起草功能用例？"
        : "测试点已生成，是否前往「测试点管理」查看？";
      await ElMessageBox.confirm(note, "生成完成", {
        type: "success",
        confirmButtonText: "查看测试点",
        cancelButtonText: "留在本页",
      });
      router.push({
        path: "/testpoints",
        query: {...downstreamQuery(row),review_status:"all"},
      });
    } catch {
      /* 留在本页 */
    }
  } catch (error: any) {
    if (error?.message) ElMessage.error(error.message);
  } finally {
    generatingPointId.value = null;
  }
}

const bulkGeneratingPoints = ref(false);
const BULK_POINTS_LIMIT = 5;

function pollTestpointJob(jobId: number): Promise<{ status: string; stats: Record<string, any>; error: string }> {
  return new Promise((resolve, reject) => {
    let failures = 0;
    const timer = window.setInterval(async () => {
      try {
        const job = await getJob(jobId);
        failures = 0;
        if (job.status === "running" && job.is_stalled) {
          clearInterval(timer);
          reject(new Error("任务已中断（后台进程可能已重启），请重新生成"));
          return;
        }
        if (job.status !== "running") {
          clearInterval(timer);
          if (job.status === "failed") {
            reject(new Error(`生成失败：${job.error || "未知错误"}`));
            return;
          }
          resolve({ status: job.status, stats: job.result || {}, error: job.error || "" });
        }
      } catch {
        failures += 1;
        if (failures >= 3) {
          clearInterval(timer);
          reject(new Error("任务状态获取失败，请刷新页面后重新查看"));
        }
      }
    }, 2000);
  });
}

async function handleBulkResult(result: Record<string, any>, scope: DesignScope, origin: string) {
  if (!activePage) return;
  if (route.fullPath !== origin) {
    ElMessage.info("原范围的测试点任务已结束，当前页面保持不变。");
    return;
  }
  const succeeded = result.succeeded ?? 0;
  const failed = result.failed ?? 0;
  const degraded = result.degraded ?? 0;
  const skipped = result.skipped ?? 0;
  if (result.status === "partial_succeeded") {
    ElMessage.warning(`批量生成部分完成：成功 ${succeeded}，降级（仅模板点）${degraded}，失败 ${failed}，跳过 ${skipped}——详见失败明细，可对降级项重新生成重试`);
  } else if (succeeded === 0 && skipped > 0) {
    ElMessage.warning(`未生成任何测试点：成功 0，跳过 ${skipped}，失败 ${failed}（待复核需求需先复核通过）`);
  } else if (failed > 0 || degraded > 0 || skipped > 0) {
    ElMessage.warning(`生成完成：成功 ${succeeded} 个需求，降级 ${degraded}，失败 ${failed}，跳过 ${skipped}`);
  } else {
    ElMessage.success(`生成完成：成功 ${succeeded} 个需求`);
  }
  const problems = (result.results || []).filter((item) => item.status !== "ok");
  if (problems.length) {
    const detail = problems
      .map((item) => {
        if (item.status === "stale") return `需求编号 ${item.requirement_id} 已失效，跳过`;
        if (item.status === "rejected") return `需求编号 ${item.requirement_id} 已驳回，已跳过`;
        if (item.status === "needs_review") return `需求编号 ${item.requirement_id} 待复核，已跳过`;
        if (item.status === "not_found") return `需求编号 ${item.requirement_id} 不存在`;
        if (item.status === "degraded") return `需求编号 ${item.requirement_id} LLM 降级（仅模板点，可重试）`;
        if (item.status === "llm_failed") return `需求编号 ${item.requirement_id} LLM 失败（无产出，可重试）`;
        return `需求编号 ${item.requirement_id} 失败：${item.message || "未知错误"}`;
      })
      .join("；");
    ElMessage.warning(detail);
  }
  selection.value = [];
  if (succeeded > 0) {
    // 生成只写下游测试点，需求复核状态不变；刷新列表让「下游：测试点 N」立即反映结果
    await loadRequirements();
    if (!activePage || route.fullPath !== origin) return;
    try {
      await ElMessageBox.confirm("测试点已生成，是否前往「测试点管理」查看？", "生成完成", {
        type: "success",
        confirmButtonText: "查看测试点",
        cancelButtonText: "留在本页",
      });
      if (activePage && route.fullPath===origin) void router.push(designPath("testpoints",scope)!);
    } catch {
      /* 留在本页 */
    }
  }
}

async function bulkGeneratePoints() {
  if (selection.value.length === 0 || bulkGeneratingPoints.value) return;
  const origin = route.fullPath;
  const ids = selection.value.map(item=>item.id);
  const sameSelection = () => activePage && route.fullPath===origin && !bulkGeneratingPoints.value &&
    ids.length===selection.value.length && selection.value.every(item=>ids.includes(item.id));
  // docs/plans/51 §4.3：批量生成需要单一项目上下文；跨项目时请求前拦截（不产生任何副作用请求）
  const projectIds = [...new Set(selection.value.map((item) => item.project_id ?? 0))];
  if (projectIds.length > 1) {
    ElMessage.warning(
      `所选 ${selection.value.length} 个需求分属 ${projectIds.length} 个项目（${projectIds
        .map((id) => projectNameOf(id, projects.value))
        .join("、")}）：批量生成需要单一项目上下文，请先按具体项目筛选后再操作（本次未发出生成请求）`,
    );
    return;
  }
  if (selection.value.length > BULK_POINTS_LIMIT) {
    ElMessage.warning(`一次最多生成 ${BULK_POINTS_LIMIT} 个需求的测试点，请减少选择（当前已选 ${selection.value.length} 条）`);
    return;
  }
  const pendingSelected = selection.value.filter((item) => ["needs_review", "rejected"].includes(item.review_status));
  if (pendingSelected.length > 0) {
    ElMessage.warning(
      `所选 ${pendingSelected.length} 个需求待复核或已驳回，生成时会跳过`,
    );
  }
  if (pendingSelected.length === selection.value.length) return;
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown || !sameSelection()) return;
  const withPoints = selection.value.filter((item) => (item.testpoint_count ?? 0) > 0);
  if (withPoints.length > 0) {
    // 与单条一致：已有测试点时二次确认，避免重复点击无感覆盖/重复消耗 LLM
    try {
      await ElMessageBox.confirm(
        `所选 ${selection.value.length} 个需求中 ${withPoints.length} 个已有测试点。重新生成会更新未锁定、未人工编辑的测试点（已通过/已驳回/人工编辑的资产受保护），是否继续？`,
        "重新生成测试点",
        { type: "warning", confirmButtonText: "重新生成", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  if (!sameSelection()) return;
  bulkGeneratingPoints.value = true;
  try {
    // 后台生成（wait:false）：批量最多 5 个需求、每需求一次 LLM 调用，同步会超前端超时
    // 归属取所选资产自身项目，不从「全部项目」全局筛选器推断
    const scopeProject = projectIds[0] ?? 0;
    const scope={project:scopeProject, document:documentId.value, requirements:ids};
    const fired = await generateBulkTestpoints(ids, false, false);
    if (!fired.job_id) {
      await handleBulkResult(fired, scope, origin);
      return;
    }
    const polled = await pollTestpointJob(fired.job_id);
    // P0 质量校验自动触发：批量测试点生成完成后执行一次测试点校验（幂等）
    runQualityCheck({
      project_id: scopeProject || null,
      scope: "test_point",
      job_id: fired.job_id,
      trigger: "auto",
    }).catch(() => {});
    await handleBulkResult({ ...(polled.stats || {}), status: polled.status, error: polled.error }, scope, origin);
  } catch (error: any) {
    ElMessage.error(error?.message || "批量生成失败");
  } finally {
    bulkGeneratingPoints.value = false;
  }
}

const editForm = ref({ title: "", module_name: "", priority: "P2", description: "" });
const savingEdit=ref(false);
const {dirty,remember,beforeClose,canDiscard,saveConflict,saveFailed}=useDesignDraft(
  detailVisible, "requirement_id", () => editForm.value, savingEdit,
);
async function undoEdit() {
  const id=detailId.value;
  if (await canDiscard() && detailVisible.value && detailId.value===id) await openDetailById(id);
}

const { projectLoadFailed, projectListPending, readProjects } = useProjectList();
async function loadProjects() {
  const rows = await readProjects();
  if (!rows) return false;
  projects.value = rows;
  // 无 query 默认全部项目。无效链接须主动清除，不能丢掉来源后继续复核。
  const resolved = resolveProjectScope(route.query.project_id, projects.value);
  projectId.value = resolved.value;
  projectScopeInvalid.value = resolved.invalid;
  return true;
}

let documentLoadVersion = 0;
async function loadDocuments() {
  documentProblem.value = "";
  const project = projectId.value;
  const version = ++documentLoadVersion;
  if (!project || invalidSource.value) {
    documents.value = [];
    documentId.value = null;
    return;
  }
  try {
    const rows = await listProjectDocuments(project);
    if (version !== documentLoadVersion || projectId.value !== project) return;
    documents.value = rows;
  } catch {
    if (version !== documentLoadVersion || projectId.value !== project) return;
    documents.value = [];
    if (route.query.document_id!==undefined) documentProblem.value="文档读取失败，已暂停加载需求。";
    documentId.value = null;
    return;
  }
  const queryDocumentId = route.query.document_id;
  const target = assetIds(queryDocumentId)?.[0];
  if (queryDocumentId!==undefined && (!target || !documents.value.some(item=>item.id===target))) {
    documentProblem.value="当前项目下没有这份文档，请核对来源或清除文档筛选。";
  }
  documentId.value = target && documents.value.some((item) => item.id === target) ? target : null;
}

// 列表请求序号：并发请求乱序返回时丢弃过期响应，避免旧结果覆盖新结果
const scopeTotal = ref<number>();
let requirementsReqSeq = 0;

async function loadRequirements() {
  const seq = ++requirementsReqSeq;
  scopeTotal.value = undefined;
  offPage.value = undefined;
  failedFocus.value = undefined;
  if (documentProblem.value || invalidSource.value) {
    loading.value=false;
    requirements.value=[];
    requirementTotal.value=0;
    selection.value=[];
    return;
  }
  loading.value = true;
  loadError.value = "";
  try {
    const filters = {
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      document_id: documentId.value || undefined,
      // 内部空串 = 全部视图：请求层不发 review_status；显式筛选保持原范围
      review_status: reviewStatus.value || undefined,
      reasoning_type: isReviewInbox.value ? reasoningFilter.value || undefined : undefined,
      stale: staleValue() === null ? undefined : staleValue() === 1,
      // 方案 60 §5.3：质疑点类型过滤（与项目/复核状态/失效正交；服务端默认只算 open）
      clarification_kind: clarificationKind.value || undefined,
      clarification_status: clarificationOpen.value ? "open" : undefined,
      sort: pendingOrder.value === "recent" ? "recent" : undefined,
    };
    const page = await readReviewList(requirementPage.value, requirementPageSize.value,
      filters, listRequirements, () => seq === requirementsReqSeq);
    if (!page || seq !== requirementsReqSeq) return;
    if (requirementPage.value !== page.page) selection.value = [];
    requirementPage.value = page.page;
    requirements.value = page.items;
    requirementTotal.value = page.total;
    scopeTotal.value = page.scopeTotal;
    const scope = { project:projectId.value, document:documentId.value, requirements:retainedIds.value };
    try {
      const focused = await offPageRequirement(scope, page, id => listRequirements({ ...filters, ids:String(id), page:1, size:1 }));
      if (seq === requirementsReqSeq) offPage.value = focused;
    } catch {
      // A failed optional lookup must not empty a valid list or advance past the user's record.
      if (seq === requirementsReqSeq) failedFocus.value = scope.requirements[0];
    }
  } catch (error: any) {
    // 请求失败≠没有数据：交给空态显示可重试的错误，不吞成「暂无需求」
    if (seq === requirementsReqSeq) {
      requirements.value = [];
      requirementTotal.value = 0;
      selection.value = [];
      loadError.value = error?.message || "网络错误";
    }
  } finally {
    if (seq === requirementsReqSeq) {
      loading.value = false;
    }
  }
}

function onSizeChange() {
  requirementPage.value = 1;
  loadRequirements();
}

function resetJob(running: boolean, totalHint = 0) {
  jobId.value = null;
  jobStatus.value = running ? "running" : "";
  jobProgress.value = 0;
  jobStage.value = "";
  jobDone.value = 0;
  jobTotal.value = totalHint;
  jobOutput.value = 0;
  jobErrors.value = 0;
  jobElapsedMs.value = null;
  jobEtaMs.value = null;
  liveElapsedMs.value = null;
  liveEtaMs.value = null;
  elapsedBase = { ms: 0, at: 0 };
  etaBase = { ms: 0, at: 0 };
  lastElapsedSync = -1;
  lastEtaSync = null;
  stopClock();
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  stopClock();
}

async function loadAnalyzeStatus() {
  const doc = documentId.value;
  const project = projectId.value;
  const run=analysisScope;
  if (!doc) {
    interruptedJob.value = null;
    return;
  }
  try {
    const status = await getAnalyzeStatus(doc);
    if (!activePage || run!==analysisScope || documentId.value !== doc || projectId.value !== project) return;
    if (status.is_stalled && status.job && status.job.status === "running") {
      interruptedJob.value = status.job;
      interruptedCheckpoints.value = status.checkpoints;
      return;
    }
    interruptedJob.value = null;
    // DEF-010：刷新/重进时运行中的分析任务仍在后台跑，恢复进度展示与轮询，
    // 避免用户只看到「暂无需求」误以为分析失败。
    if (status.job && status.job.status === "running") {
      const job = status.job;
      const result = job.result || {};
      jobId.value = job.id;
      jobStatus.value = "running";
      jobProgress.value = job.progress ?? 0;
      jobStage.value = result.stage || "";
      jobDone.value = result.chunks_done ?? 0;
      jobTotal.value = result.chunks_total ?? 0;
      jobOutput.value = result.requirements_inserted ?? 0;
      jobErrors.value = result.errors_count ?? 0;
      jobElapsedMs.value = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      jobEtaMs.value = typeof result.eta_ms === "number" ? result.eta_ms : null;
      syncClockBaseline(jobElapsedMs.value, jobEtaMs.value);
      analyzing.value = true;
      analyzeMessage.value = "检测到后台分析任务进行中，已恢复进度…";
      startPolling();
    }
    return true;
  } catch {
    if (run===analysisScope && documentId.value === doc && projectId.value === project) interruptedJob.value = null;
    return false;
  }
}

async function resumeAnalysis() {
  const doc=currentDocument.value, run=analysisScope;
  if (!doc) return;
  analyzing.value = true;
  try {
    const result = await analyzeDocument(doc, {resume:true});
    if (!activePage || run!==analysisScope) return;
    if (!result.job_id) {
      if (result.status === "document_changed") {
        ElMessage.warning("文档已更新版本，无法从断点恢复，请重新分析");
      } else {
        ElMessage.info("没有可恢复的分析任务");
      }
      interruptedJob.value = null;
      analyzing.value = false;
      return;
    }
    interruptedJob.value = null;
    jobId.value = result.job_id;
    jobStatus.value = "running";
    analyzeMessage.value = "已从断点继续分析…";
    startPolling();
  } catch {
    if (run===analysisScope) analyzing.value = false;
  }
}

async function restartAnalysis() {
  const doc=currentDocument.value, run=analysisScope;
  if (!doc) return;
  try {
    await ElMessageBox.confirm("将放弃已完成的断点结果并从头重新分析，继续吗？", "重新分析", {
      type: "warning",
      confirmButtonText: "重新分析",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  if (!activePage || run!==analysisScope) return;
  analyzing.value = true;
  try {
    const result = await analyzeDocument(doc, {restart:true, skipCache:skipCache.value});
    if (!activePage || run!==analysisScope) return;
    interruptedJob.value = null;
    if (!result.job_id) {
      ElMessage.warning("无法启动分析");
      analyzing.value = false;
      return;
    }
    jobId.value = result.job_id;
    jobStatus.value = "running";
    analyzeMessage.value = "已重新开始分析…";
    startPolling();
  } catch {
    if (run===analysisScope) analyzing.value = false;
  }
}

function finishWithStats(stats: Record<string, any>) {
  const errors = stats.errors || [];
  analyzeMessage.value = `分析完成：新增 ${stats.requirements_inserted || 0}，更新 ${
    stats.requirements_updated || 0
  }，待复核 ${stats.needs_review || 0}，错误 ${errors.length}`;
  if (errors.length) ElMessage.warning(errors[0]);
  analyzing.value = false;
  jobStatus.value = "succeeded";
  jobProgress.value = 100;
  loadRequirements();
}

function startPolling() {
  const run=analysisScope, requestedJob=jobId.value, owner=projectId.value;
  stopPolling();
  startClock();
  let consecutiveFailures = 0;
  let inFlight = false;
  pollTimer = window.setInterval(async () => {
    if (!jobId.value || inFlight) return;
    inFlight = true;
    try {
      const job = await getJob(jobId.value);
      if (!activePage || run!==analysisScope || requestedJob!==jobId.value) return;
      consecutiveFailures = 0;
      jobStatus.value = job.status;
      jobProgress.value = job.progress ?? 0;
      if (job.status === "running" && job.is_stalled) {
        stopPolling();
        analyzing.value = false;
        interruptedJob.value = job;
        analyzeMessage.value = "分析已中断（后台进程可能已重启或平台被关闭），可从断点恢复";
        void loadAnalyzeStatus();
        return;
      }
      const result = job.result || {};
      jobStage.value = result.stage || "";
      jobDone.value = result.chunks_done ?? 0;
      jobTotal.value = result.chunks_total ?? 0;
      jobOutput.value = result.requirements_inserted ?? 0;
      jobErrors.value = result.errors_count ?? 0;
      jobElapsedMs.value = typeof result.elapsed_ms === "number" ? result.elapsed_ms : null;
      jobEtaMs.value = typeof result.eta_ms === "number" ? result.eta_ms : null;
      syncClockBaseline(jobElapsedMs.value, jobEtaMs.value);
      if (job.status==="cancelled") {
        stopPolling();
        analyzing.value=false;
        analyzeMessage.value="已取消分析，已保存的内容仍可查看。";
        await loadRequirements();
        return;
      }
      if (job.status === "succeeded" || job.status === "partial_succeeded" || job.status === "failed") {
        stopPolling();
        analyzing.value = false;
        const failedChunks: any[] = result.failed_chunks || [];
        const qualityWarnings: any[] = result.quality_warnings || [];
        if (job.status === "failed") {
          const reason=String(job.error || result.last_error || "原因未知");
          const keyMissing=/API key not configured/i.test(reason);
          if(keyMissing)modelReady.value=false;
          const message=keyMissing ? "模型未配置，文档已保留。" : "文档分析未完成。"+reason;
          analyzeMessage.value=message+(canReadLocal.value ? "可改用「在本机起草」，不会调用模型。" : "");
          ElMessage.error(message);
        } else if (job.status === "partial_succeeded") {
          ElMessage.warning(
            `部分成功：${result.chunks_succeeded ?? 0}/${result.chunks_total ?? 0} 块成功，${
              result.chunks_failed ?? 0
            } 块失败`
          );
          const failedText = failedChunks.map((item) => `块${item.index}（${item.section || "未命名"}）：${item.error}`).join("；");
          analyzeMessage.value = `部分成功：新增 ${result.requirements_inserted || 0}，更新 ${
            result.requirements_updated || 0
          }，成功 ${result.chunks_succeeded ?? 0}/${result.chunks_total ?? 0} 块。失败块：${failedText || "无明细"}`;
        } else {
          const parts = [
            `本次分析新增 ${result.requirements_inserted || 0} 条，更新 ${result.requirements_updated || 0} 次`,
            `成功 ${result.chunks_succeeded ?? result.chunks_total ?? 0}/${result.chunks_total ?? 0} 块`,
          ];
          if (qualityWarnings.length) {
            parts.push(`质量提示 ${qualityWarnings.length} 条`);
            parts.push(qualityWarnings[0].message || "请核对拆解质量");
          }
          analyzeMessage.value = parts.join("，");
          if (result.errors_count) ElMessage.warning(result.last_error || "");
        }
        await loadRequirements();
        // P0 质量校验自动触发：需求分析任务完成后执行一次需求校验（幂等：同 job 只留一条记录）
        runQualityCheck({
          project_id: owner || null,
          scope: "requirement",
          job_id: requestedJob,
          trigger: "auto",
        }).catch(() => {});
      }
    } catch {
      if (!activePage || run!==analysisScope || requestedJob!==jobId.value) return;
      // 连续失败达到阈值才停止轮询并提示，避免任务状态永远卡在“进行中”
      consecutiveFailures += 1;
      if (consecutiveFailures >= 3) {
        stopPolling();
        analyzing.value = false;
        jobStatus.value = "failed";
        analyzeMessage.value = "任务状态获取失败，请刷新页面后重新查看";
        ElMessage.error("任务状态获取失败，请刷新页面后重新查看");
      }
    } finally {
      inFlight = false;
    }
  }, 2000);
}

async function analyze(retryFailed = false) {
  const run=analysisScope, doc=currentDocument.value;
  const current=()=>activePage && run===analysisScope && doc?.id===currentDocument.value?.id;
  // analyzing 前置：preview/confirm 的 await 之前就置位，双击不会发出两次请求
  if (analyzing.value) return;
  analyzing.value = true;
  let pollingStarted = false;
  try {
    if (!doc) {
      ElMessage.warning("请先选择文档");
      return;
    }
    if(!modelReady.value){
      const configured=await analysisConfigured();
      if(!current())return;
      modelReady.value=configured;
      if(!configured){
        analyzeMessage.value=canReadLocal.value?"模型尚未就绪，请选择「在本机起草」。":"模型尚未就绪，请粘贴文字起草或先完成 AI 配置。";
        return;
      }
    }
    let totalHint = 0;
    if (!retryFailed) {
      const preview = await previewAnalysis(doc.id);
      if (!current()) return;
      if (preview.supported === false) {
        ElMessage.warning(preview.message || "该文档不支持需求分析");
        return;
      }
      totalHint = preview.chunks || 0;
      if (preview.large) {
        try {
          await ElMessageBox.confirm(
            `该文档约 ${preview.chunks} 个分块（${preview.chars} 字符），预计耗时较长，建议按模块/故事点拆分后分别分析。仍要继续吗？`,
            "文档较大",
            { type: "warning", confirmButtonText: "继续分析", cancelButtonText: "取消" },
          );
        } catch {
          return;
        }
      }
    }
    if (!current()) return;
    analyzeMessage.value = "";
    resetJob(true, totalHint);
    const result = await analyzeDocument(doc, {retryFailed, skipCache:skipCache.value});
    if (!current()) return;
    if (!result.job_id) {
      if (result.status === "skipped") {
        ElMessage.warning((result.stats?.errors || [])[0] || "该文档不支持需求分析");
        resetJob(false);
        return;
      }
      if (result.status === "nothing_to_retry") {
        ElMessage.info("没有可重试的失败分块");
        resetJob(false);
        return;
      }
      if (result.status === "document_changed") {
        ElMessage.warning("文档已更新版本，检查点已失效，请重新分析");
        resetJob(false);
        return;
      }
      finishWithStats(result.stats || {});
      return;
    }
    interruptedJob.value = null;
    jobId.value = result.job_id;
    jobStatus.value = result.status || "running";
    startPolling();
    pollingStarted = true;
  } catch {
    if (current()) jobStatus.value = "failed";
  } finally {
    // 未进入轮询的所有路径（含确认框取消、预览失败）在此复位；
    // 进入轮询后由 startPolling 的回调负责复位 analyzing。
    // 注意：不能用 jobId 判断——jobId 在任务结束后仍保留，一旦提前退出会把 analyzing 永久锁死。
    if (current() && !pollingStarted) {
      analyzing.value = false;
    }
  }
}

async function acknowledgeChange(row: Requirement, conflictId: string) {
  let reason: string;
  try {
    const result = await ElMessageBox.prompt(
      "核对原文与已保留的需求后，请填写结论。确认会解除这条冲突对关联执行的限制，原需求和用例内容保持不变。",
      "记录变更核对结果",
      {
        confirmButtonText: "确认已核对", cancelButtonText: "取消", type: "warning",
        inputValidator: (value: string) => value?.trim() ? true : "请填写核对结论",
      },
    );
    reason = result.value.trim();
  } catch {
    return;
  }
  try {
    await acknowledgeRequirementConflict(row.id, conflictId, reason);
    ElMessage.success("核对结果已记录");
    await loadRequirements();
    if (detailVisible.value && detail.value?.requirement.id === row.id) await openDetail(row);
  } catch {
    /* 已由全局拦截器提示 */
  }
}

function focusRequirement(id:number) {
  if (retainedPoints.value?.length && retainedIds.value.length && !retainedIds.value.includes(id)) {
    retainedPoints.value = [];
  }
  retainedIds.value = [id];
}

async function openDetail(row: Requirement) {
  if (documentId.value && row.document_id===documentId.value) focusRequirement(row.id);
  await openDetailById(row.id);
}

const questionPanel = ref<InstanceType<typeof RequirementQuestions>>();
const decidingQuestion = ref(false);
const questions = computed(() => detail.value && reviewQuestions(detail.value.requirement, detail.value.clarifications));
// 从准备单进入时停留在当前需求，避免审核完自动切到另一条后生成错对象。
const preparationReviewId = ref<number | null>(null);
watch(detailVisible, visible=>{if(!visible)preparationReviewId.value=null;});
async function reviewPrepared(id:number) {
  preparationReviewId.value = id;
  await openDetailById(id);
}

async function openQuestions(id: number) {
  await openDetailById(id);
  await nextTick();
  if (detail.value?.requirement.id !== id || !detailVisible.value) return;
  questionPanel.value?.reveal();
}

async function openDetailById(requirementId: number) {
  const data = await readDetail(requirementId);
  if (!data || detailId.value !== requirementId || !detailVisible.value) return;
  editForm.value = {
    title: data.requirement.title,
    module_name: data.requirement.module_name,
    priority: data.requirement.priority,
    description: data.requirement.description,
  };
  remember();
  void loadWebScenarios(data.requirement.id);
}

/** 0032（45 号 P0-T1）：需求详情「衍生 Web 场景」反向追溯 */
const webScenarios = ref<E2EScenario[]>([]);
const webScenariosTotal = ref(0);
const webScenariosLoading = ref(false);

const webScenariosError = ref(false);
let webRequest = 0;
async function loadWebScenarios(requirementId: number) {
  const seq = ++webRequest;
  webScenariosLoading.value = true;
  webScenariosError.value = false;
  webScenarios.value = [];
  webScenariosTotal.value = 0;
  try {
    const data = await listE2eScenarios({ requirement_id: requirementId, page: 1, size: 100 });
    if (seq !== webRequest || detailId.value !== requirementId) return;
    webScenarios.value = data.items;
    webScenariosTotal.value = data.total;
  } catch {
    if (seq === webRequest && detailId.value === requirementId) webScenariosError.value = true;
  } finally {
    if (seq === webRequest) webScenariosLoading.value = false;
  }
}

/** 跳场景页：按需求筛选 + 项目上下文（场景页深链支持 requirement_id 筛选） */
function goE2eScenarios(requirement: Requirement) {
  router.push({
    path: "/e2e/scenarios",
    query: { requirement_id: String(requirement.id), project_id: String(requirement.project_id ?? 0) },
  });
}

/** 跳场景页并打开新建编辑器（编辑器默认带入当前项目，用户再选所测需求） */
function goCreateE2eScenario(requirement: Requirement) {
  router.push({
    path: "/e2e/scenarios",
    query: { requirement_id: String(requirement.id), project_id: String(requirement.project_id ?? 0), create: "1" },
  });
}

/** 直达某个场景的编辑器（场景页支持 ?scenario_id= 深链） */
function goE2eScenarioEditor(row: E2EScenario) {
  router.push({
    path: "/e2e/scenarios",
    query: {
      requirement_id: String(detail.value?.requirement.id ?? ""),
      project_id: String(row.project_id ?? 0),
      scenario_id: String(row.id),
    },
  });
}

const { reviewNotice, batchNotice, recoverReview, recoverBatch } = useReviewRecovery({
  current: () => detailVisible.value ? detail.value?.requirement : null,
  editing: () => dirty.value || savingEdit.value,
  rows: () => requirements.value, selection, reload: openDetailById, refresh: loadRequirements,
});

async function saveEdit() {
  if (!detail.value || savingEdit.value) return;
  const id=detail.value.requirement.id;
  savingEdit.value=true;
  try {
    const expected_revision = revisionOf(detail.value.requirement);
    if (!expected_revision) return;
    await updateRequirement(id, {
      ...editForm.value,
      expected_revision,
      reviewer: "ui",
      reason: "manual edit",
    });
    ElMessage.success("已保存");
    remember();
    if (detailVisible.value && detailId.value===id) await openDetailById(id);
    await loadRequirements();
  } catch (error) {
    saveFailed(error);
  } finally {
    savingEdit.value=false;
  }
}

/**
 * 方案 60 F0：行内单条复核继续走 bulk-review（后端跳过 stale 并返回 affected/skipped）；
 * stale 行按钮已禁用，若并发导致该行刚失效则如实提示「未执行复核」。
 */
async function review(row: Requirement, action: "approve" | "reject") {
  if (row.stale) {
    ElMessage.warning("该需求已失效，不能直接复核；请先「恢复」为有效");
    return;
  }
  const original = revisionOf(row);
  if (!original) return;
  const id = row.id;
  const label = action === "approve" ? "通过" : "驳回";
  const lockedNote = action === "approve" ? "通过后会被锁定，重新分析不会覆盖。" : "驳回后不会被重新生成覆盖。";
  try {
    await ElMessageBox.confirm(`确认${label}需求编号 ${row.id}「${row.title}」？${lockedNote}`, `复核需求编号 ${row.id}`, {
      type: action === "approve" ? "success" : "warning",
      confirmButtonText: `确认${label}`,
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  if (rowReviewingId.value !== null) return;
  rowReviewingId.value = row.id;
  try {
    const result: BulkReviewResult = await bulkReviewRequirements({
      ids: [id],
      expected_revisions: { [id]: original },
      action,
      reviewer: "ui",
      reason: action,
    });
    const affected = Number(result?.affected ?? 0);
    if (affected !== 1) {
      // 列表加载后该行刚被置为失效：后端已跳过，不谎报已复核
      ElMessage.warning(`需求编号 ${row.id} 已失效，未执行复核；请先恢复为有效后再复核`);
    } else {
      ElMessage.success(action === "approve" ? "已通过" : "已驳回");
    }
    await loadRequirements();
  } catch (error) {
    if (isReviewConflict(error)) await loadRequirements();
  } finally {
    rowReviewingId.value = null;
  }
}

// 单条恢复：只清 stale 三列（不恢复下游、不动复核状态），需人工填写核实说明
async function restore(row: Requirement) {
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt(
      `确认恢复需求编号 ${row.id}「${row.title}」？\n恢复只清除「已失效」标记，不会自动恢复其下游测试点/用例（需重新生成或另行恢复）。`,
      "恢复需求",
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
    await restoreRequirement(row.id, reason.trim());
    ElMessage.success("已恢复为有效");
    await loadRequirements();
    if (detailVisible.value && detail.value?.requirement.id === row.id) await openDetail(row);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    restoringId.value = null;
  }
}

/** 批量恢复跳过原因 → 中文（与后端 core/review.py restore_eligibility 的 skip 码一一对应）。 */
const RESTORE_SKIP_LABELS: Record<string, string> = {
  skipped_not_stale: "非失效",
  skipped_manual: "人为失效需逐条恢复",
  skipped_protected: "受保护需逐条恢复",
  skipped_unverified: "失效原因未记录需逐条恢复",
  skipped_unresolved_upstream: "上游仍失效",
  skipped_manual_upstream: "上游人为失效",
  skipped_conflict_upstream: "上游存在未解决冲突",
};

/** 汇总 bulk-restore 响应（restored + 各 skipped_* 分类 + not_found），供预演/结果如实提示。 */
function summarizeBulkRestore(result: BulkRestoreResult | null | undefined) {
  const restored = Number(result?.restored ?? result?.affected ?? 0);
  const raw = (result || {}) as Record<string, unknown>;
  let skipped = 0;
  const reasons: string[] = [];
  for (const [key, label] of Object.entries(RESTORE_SKIP_LABELS)) {
    const count = Number(raw[key] ?? 0);
    if (count > 0) {
      skipped += count;
      reasons.push(`${label} ${count} 条`);
    }
  }
  const notFound = Number(result?.not_found ?? 0);
  if (notFound > 0) {
    skipped += notFound;
    reasons.push(`不存在/已删除 ${notFound} 条`);
  }
  return { restored, skipped, notFound, reasonText: reasons.join("、") };
}

/**
 * 方案 60 F1b/F2：批量恢复所选 stale 行。
 * 先 dry_run=true 预演（批量恢复只支持系统自动失效：人为失效/受保护/原因未记录会被跳过）→
 * ElMessageBox.prompt 必填人工核实说明 → confirm=true + reason 正式提交 → 提示 restored/skipped → 刷新。
 */
async function bulkRestoreStale() {
  const targets = staleSelected.value;
  if (targets.length === 0 || bulkRestoring.value) return;
  const ids = targets.map((item) => item.id);
  bulkRestoring.value = true;
  try {
    const preview = await bulkRestoreRequirements({ ids, dry_run: true, reviewer: "ui" });
    const p = summarizeBulkRestore(preview);
    const previewDetail = p.reasonText ? `（${p.reasonText}）` : "";
    if (p.restored === 0) {
      ElMessage.warning(
        `预演结果：可恢复 0 条，跳过 ${p.skipped} 条${previewDetail}。批量恢复只支持系统自动失效，其余请逐条使用行内「恢复」并填写核实说明`,
      );
      return;
    }
    let reason = "";
    try {
      const { value } = await ElMessageBox.prompt(
        `将恢复 ${p.restored} 条，跳过 ${p.skipped} 条${previewDetail}。\n恢复只清除「已失效」标记，不会自动恢复其下游测试点/用例；无法批量恢复的条目需逐条使用行内「恢复」。`,
        "批量恢复失效需求",
        {
          type: "warning",
          confirmButtonText: "确认恢复",
          cancelButtonText: "取消",
          inputPlaceholder: "请填写人工核实说明（必填，写入恢复审计）",
          inputValidator: (value: string) => (value && value.trim() ? true : "请填写说明"),
        },
      );
      reason = value;
    } catch {
      return;
    }
    const result = await bulkRestoreRequirements({
      ids,
      dry_run: false,
      confirm: true,
      reason: reason.trim(),
      reviewer: "ui",
    });
    const r = summarizeBulkRestore(result);
    const resultDetail = r.reasonText ? `（${r.reasonText}）` : "";
    const text = `已恢复 ${r.restored} 条，跳过 ${r.skipped} 条${resultDetail}`;
    if (r.skipped > 0) ElMessage.warning(text);
    else ElMessage.success(text);
    selection.value = [];
    await loadRequirements();
    // 详情抽屉若正打开本次恢复的需求，刷新其 stale 状态，避免仍显示「已失效」
    if (detailVisible.value && detail.value && ids.includes(detail.value.requirement.id)) {
      await openDetail(detail.value.requirement);
    }
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    bulkRestoring.value = false;
  }
}

async function bulkReview(action: "approve" | "reject") {
  const requested = selection.value;
  try {
    const origin = route.fullPath;
    const result = await reviewBatch(requested, action, bulkReviewRequirements);
    if (!result || route.fullPath !== origin) return;
    selection.value = [];
    const next = requirementsReqSeq + 1;
    await loadRequirements();
    if (route.fullPath === origin && next === requirementsReqSeq) reportBatch(result, !!loadError.value);
  } catch (error) {
    await recoverBatch(error, requested);
  }
}

async function bulkRemove() {
  const ids = selection.value.map(item=>item.id);
  if (!ids.length) return;
  const deleted = await confirmDesignDeletion(
    token => bulkDeleteRequirements(ids, token),
    impact => `将删除 ${impact.requirements_removed} 条需求，影响测试点 ${impact.testpoints_removed} 条、用例 ${impact.cases_removed} 条`,
    true,
  );
  if (!deleted) return;
  selection.value = [];
  await loadRequirements();
}

async function remove(row: Requirement) {
  const deleted = await confirmDesignDeletion(
    token => deleteRequirement(row.id, token),
    impact => `将删除需求「${row.title}」，影响测试点 ${impact.testpoints} 条、用例 ${impact.cases} 条`,
  );
  if (deleted) await loadRequirements();
}

async function resolve(row: Clarification, status: "resolved" | "closed" | "open") {
  const id = detail.value?.requirement.id;
  if (!id || dirty.value || decidingQuestion.value || savingEdit.value || decisionPending.value) return;
  decidingQuestion.value = true;
  try {
    await updateClarification(row.id, status);
    ElMessage.success(status === "open" ? "已重新打开" : status === "closed" ? "已忽略" : "已标记为已解决");
    if (detailVisible.value && detailId.value === id && !dirty.value) await openQuestions(id);
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    decidingQuestion.value = false;
  }
}

/** 合并目标用标题而不是裸 ID，用户才能确认要合并到哪一条 */
function targetRequirementTitle(row: any): string {
  const raw = (row.reason || "").slice("duplicate_of=".length);
  const targetId = Number(raw);
  if (!targetId) return raw || "目标需求";
  const found = requirements.value.find((item) => item.id === targetId);
  return found ? `「${found.title}」` : `需求编号 ${targetId}`;
}

/** B2 失效时间：后端 datetime 序列化为 ISO 串，展示为「YYYY-MM-DD HH:mm」。 */
function formatStaleAt(value: string | null | undefined): string {
  if (!value) return "";
  const raw = value.replace("T", " ").replace("Z", "");
  return raw.length >= 16 ? raw.slice(0, 16) : raw;
}

// B1 拆分子需求弹窗：点击子需求行/按钮后关闭弹窗，并在原详情抽屉中打开该子需求详情
const childrenVisible = ref(false);

async function openChildDetail(id: number) {
  childrenVisible.value = false;
  await openDetailById(id);
}

const reviewing = ref(false);
const rowReviewingId = ref<number | null>(null);
let reviewPollSeq = 0;

/** 加固批次：AI 评审改为后台任务轮询（点击即响应，不再同步等 1~2 分钟） */
async function pollReviewJob(jobId: number, requirement: any) {
  const seq = ++reviewPollSeq;
  const startedAt = Date.now();
  const CAP_MS = 360_000;
  while (Date.now() - startedAt < CAP_MS) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    if (seq !== reviewPollSeq) return; // 已发起新评审/离开，放弃本轮刷新
    let job: any;
    try {
      job = await getJob(jobId);
    } catch {
      continue;
    }
    if (job.status === "running") {
      if (job.is_stalled) {
        try {
          await ElMessageBox.confirm("评审任务已中断（后台进程可能已重启或平台被关闭）。是否重试？", "任务已中断", {
            type: "warning",
            confirmButtonText: "重试",
            cancelButtonText: "关闭",
          });
        } catch {
          return;
        }
        try {
          const retried: any = await retryJob(jobId);
          jobId = retried.job_id;
        } catch {
          return;
        }
      }
      continue;
    }
    if (job.status === "failed") {
      try {
        await ElMessageBox.confirm(`AI 评审失败：${job.error || "未知错误"}。是否重试？`, "任务失败", {
          type: "warning",
          confirmButtonText: "重试",
          cancelButtonText: "关闭",
        });
      } catch {
        return;
      }
      try {
        const retried: any = await retryJob(jobId);
        jobId = retried.job_id;
        continue;
      } catch {
        return;
      }
    }
    if (seq !== reviewPollSeq) return;
    const result: any = job.result || {};
    if (result.degraded) {
      // 模型不可用时本次并没有真正评审过，必须说清楚，避免用户误以为「0 条 = 需求没问题」
      ElMessage.warning(result.degraded_message || "模型不可用，本次未完成 AI 质疑评审");
    } else {
      ElMessage.success(`评审完成：新增质疑点 ${result.inserted ?? 0} 条`);
    }
    if (seq !== reviewPollSeq) return;
    await openDetail(requirement);
    await loadRequirements();
    return;
  }
  if (seq === reviewPollSeq) {
    ElMessage.error("评审超过 6 分钟未完成，请稍后在任务列表查看结果");
  }
}

async function reviewRequirementNow() {
  if (!detail.value) return;
  reviewing.value = true;
  reviewPollSeq += 1;
  try {
    const started: any = await reviewRequirement(detail.value.requirement.id);
    if (!started?.job_id) {
      ElMessage.error("未获取到评审任务编号");
      return;
    }
    await pollReviewJob(started.job_id, detail.value.requirement);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    reviewing.value = false;
  }
}

async function mergeDuplicate(row: any) {
  if (!detail.value) return;
  const targetId = Number((row.reason || "").slice("duplicate_of=".length));
  if (!targetId) {
    ElMessage.warning("无法识别合并目标");
    return;
  }
  const targetTitle = targetRequirementTitle(row);
  try {
    await ElMessageBox.confirm(
      `将本需求标记为失效并合并到${targetTitle}？其下游测试点/用例将一并标记为「已失效」，不再参与执行与导出。`,
      "合并重复需求",
      { type: "warning", confirmButtonText: "合并", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    const result: any = await mergeRequirement(detail.value.requirement.id, targetId);
    if (!result.merged) {
      ElMessage.error(result.error || "合并失败");
      return;
    }
    ElMessage.success("已合并：源需求及其下游已标记为「已失效」（不再参与执行与导出）");
    await openDetail(detail.value.requirement);
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

/** 单条需求按需细拆：预览 → 确认（原「拆解粒度反馈」已移除，改为直接动作） */
const resplitting = ref(false);
const resplitConfirming = ref(false);
const resplitDialogVisible = ref(false);
const resplitPreview = ref<ResplitPreview | null>(null);
// §2 重新开放并拆分模式标记：受保护需求走 reopen=true 流程，预览/确认/成功文案随之切换
const resplitReopen = ref(false);

const resplitProtected = computed(() => {
  const req = detail.value?.requirement;
  if (!req) return true;
  return req.locked || req.manual_edited || ["approved", "rejected"].includes(req.review_status);
});

async function openResplit() {
  if (!detail.value) return;
  const id = detail.value.requirement.id;
  // §2 受保护需求以 reopen=true 先拿预览；普通需求维持原流程
  resplitReopen.value = resplitProtected.value;
  resplitting.value = true;
  try {
    const result = (await resplitRequirement(id, true, "", resplitReopen.value)) as ResplitPreview;
    if (!result.ok) {
      ElMessage.warning(result.error || "该需求无法再拆分");
      return;
    }
    resplitPreview.value = result;
    resplitDialogVisible.value = true;
  } catch (error: any) {
    if (error?.message) ElMessage.error(error.message);
  } finally {
    resplitting.value = false;
  }
}

function pollResplitJob(jobId: number): Promise<Record<string, any>> {
  return new Promise((resolve, reject) => {
    let failures = 0;
    const timer = window.setInterval(async () => {
      try {
        const job = await getJob(jobId);
        failures = 0;
        if (job.status === "running" && job.is_stalled) {
          clearInterval(timer);
          reject(new Error("拆分任务已中断（后台进程可能已重启），请重试"));
          return;
        }
        if (job.status !== "running") {
          clearInterval(timer);
          if (job.status === "failed") {
            reject(new Error(`拆分失败：${job.error || "未知错误"}`));
            return;
          }
          resolve(job.result || {});
        }
      } catch {
        failures += 1;
        if (failures >= 3) {
          clearInterval(timer);
          reject(new Error("任务状态获取失败，请刷新页面后重新查看"));
        }
      }
    }, 2000);
  });
}

async function confirmResplit() {
  if (!detail.value) return;
  const id = detail.value.requirement.id;
  // §2 重新开放拆分：预览确认后仍需二次确认（明确原需求将失效），通过后再以 reopen=true 提交
  if (resplitReopen.value) {
    try {
      await ElMessageBox.confirm("确认重新开放拆分？原需求将失效", "重新开放并拆分", {
        type: "warning",
        confirmButtonText: "确认重新开放拆分",
        cancelButtonText: "取消",
      });
    } catch {
      return;
    }
  }
  resplitConfirming.value = true;
  try {
    const note = resplitReopen.value ? "reopen_resplit" : "";
    const result = await resplitRequirement(id, false, note, resplitReopen.value);
    let payload: Record<string, any> = result as Record<string, any>;
    if ((result as any)?.job_id) {
      payload = await pollResplitJob((result as any).job_id);
    }
    if (!payload.ok) {
      ElMessage.warning(payload.error || "拆分未完成");
      return;
    }
    const createdCount = payload.created?.length ?? 0;
    // §2 成功提示区分重新开放拆分与普通拆分
    ElMessage.success(
      resplitReopen.value
        ? `已重新开放并拆分为 ${createdCount} 条子需求，原需求及下游已标记失效`
        : `已拆分为 ${createdCount} 条子需求；原需求及下游规则/测试点/用例已标记失效，请到子需求复核并重新生成`,
    );
    resplitDialogVisible.value = false;
    resplitPreview.value = null;
    resplitReopen.value = false;
    await openDetail(detail.value.requirement);
    await loadRequirements();
  } catch (error: any) {
    if (error?.message) ElMessage.error(error.message);
  } finally {
    resplitConfirming.value = false;
  }
}

/** docs/17 体验优化 C：详情顶部一句话可信度摘要 */
const sourceKind=computed(()=>{
  const row=detail.value;
  if(!row)return "";
  const req=row.requirement;
  if(req.preparation_mode && !req.stale && req.reasoning_type==="unknown" && row.evidence.length &&
      row.rules.length>1 && row.rules.every(r=>r.evidence?.length))
    return "多条规则，需逐项核对";
  return reasoningLabel(req.reasoning_type);
});

const credibilitySummary = computed(() => {
  const req = detail.value?.requirement;
  if (!req) return { type: "info", title: "", action: "" };
  const level = credibilityLevel(req);
  const rules = detail.value?.rules || [];
  const withEvidence = rules.filter((rule) => (rule.evidence || []).length > 0).length;
  const evidenceText = (detail.value?.evidence || []).length;
  const title = `可信度：${level.label} · 需求证据 ${evidenceText} 条 · 规则 ${withEvidence}/${rules.length} 有原文引文`;
  const action = req.review_status==="needs_review" && !req.stale ?
    "对照下方原文和业务规则，有疑问先记录，确认无误再通过。" : level.action;
  return { type: level.type, title, action };
});

/**
 * docs/17 体验优化 D + 方案 60 §5.4：详情快捷复核——通过并锁定 / 驳回。
 * 改调 manual-review（审计 action 记为 approve/reject，不再经 PATCH 误记 update 且误置 manual_edited）；
 * stale → 按钮已禁用 + 后端 409；错误统一走全局拦截器；保留连续复核流。
 */
const decisionPending = ref(false);
async function quickReview(action: "approve" | "reject") {
  if (decisionPending.value) return;
  decisionPending.value=true;
  try { await decide(action); }
  finally { decisionPending.value=false; }
}
async function decide(action: "approve" | "reject") {
  if (!detail.value || dirty.value || savingEdit.value) return;
  const req = detail.value.requirement;
  if (req.stale) {
    ElMessage.warning("该需求已失效，不能直接复核；请先「恢复为有效」");
    return;
  }
  const id = req.id;
  const expected_revision = revisionOf(req);
  if (!expected_revision) return;
  const follow = action==="approve" && designGuide.value?.following;
  const label = action === "approve" ? "通过" : "驳回";
  const lockedNote = action !== "approve" ? "" : designGuide.value?.needsClarification
    ? "当前没有可以起草的明确规则。通过仅会锁定原文，仍需补充或改版才能起草测试点。"
    : "通过后将锁定，重新分析不会覆盖该需求。";
  try {
    const notice = action === "approve" ? (designGuide.value?.sourceWarning || "") + (questions.value?.notice || "") : "";
    await ElMessageBox.confirm(`确认${label}该需求？${notice}${lockedNote}${follow ? designGuide.value?.confirmNote || "" : ""}`, `复核需求编号 ${id}`, {
      type: action === "approve" && !notice ? "success" : "warning",
      confirmButtonText: `确认${label}`,
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await manualReviewRequirement(id, { action, expected_revision, reason: action, reviewer: "ui" });
    ElMessage({type:"success",duration:1300,grouping:true,message:`已${label}需求编号 ${id}`});
    if (follow && detailVisible.value && detailId.value===id && !dirty.value && await designGuide.value?.advance()) return;
    if (follow || preparationReviewId.value===id || !detailVisible.value || detailId.value!==id) {
      await loadRequirements();
      if (detailVisible.value && detailId.value === id && !dirty.value) {
        preparationReviewId.value = id;
        await openDetailById(id);
      }
    } else await openNextPendingRequirement(id);
  } catch (error) {
    await recoverReview(error, req);
  }
}

/** docs/17 体验优化 D：连续复核流——审完自动跳本页下一条待复核（跳过已失效：须先恢复再复核） */
async function openNextPendingRequirement(currentId: number) {
  if (documentId.value) focusRequirement(currentId);
  await loadRequirements();
  if (!activePage || dirty.value || !detailVisible.value || detailId.value!==currentId) return;
  if (!documentId.value || (!approvedFocus.value && !focusReadFailed.value)) {
    const next=queue.value.ready.find(item=>item.id!==currentId);
    if (next) {
      await openDetail(next);
      return;
    }
  }
  detailVisible.value = false;
}

// 项目和文档同次跳转时，文档须由新项目的列表核实，不能把旧筛选或空值写回。
let resolvingProjectDocument=false;
// 换项目先关闭上一份详情。同一次导航若指定了新需求，随后打开的详情必须保留。
watch([projectId, invalidSource], () => {
  if (hydrated.value) detailVisible.value = false;
}, {flush:"sync"});
watch([projectId, invalidSource], async (_scope, _previous, onCleanup) => {
  if (!hydrated.value) return;
  let active = true;
  onCleanup(() => { active = false; resolvingProjectDocument=false; });
  resolvingProjectDocument=!!route.query.document_id && Number(route.query.project_id)===projectId.value;
  // 快速切换时，旧项目的文档和需求都不能覆盖当前范围。
  documents.value = [];
  loading.value = true;
  ++requirementsReqSeq;
  requirements.value = [];
  requirementTotal.value = 0;
  requirementPage.value = 1;
  selection.value = [];
  await loadDocuments();
  if (active) {
    resolvingProjectDocument=false;
    await loadRequirements();
  }
});
watch(documentId, () => {
  requirementPage.value = 1;
  if (hydrated.value) void loadRequirements();
});
watch([projectId,documentId], async ([project,doc]) => {
  const run=++analysisScope;
  stopPolling();
  resetJob(false);
  interruptedJob.value=null;
  analyzing.value=false;
  analyzeMessage.value="";
  localProblem.value="";
  readingLocal.value=false;
  modelReady.value=null;
  if (!doc || !project) return;
  const upload=pendingAnalysis;
  pendingAnalysis=undefined;
  const [checked,configured]=await Promise.all([loadAnalyzeStatus(),analysisConfigured()]);
  if (!activePage || run!==analysisScope) return;
  modelReady.value=configured;
  if (!upload || !checked || analyzing.value || interruptedJob.value) return;
  if (project!==upload.project || doc!==upload.document || currentDocument.value?.version!==upload.version) {
    ElMessage.warning("项目或文档版本已变化，请核对后再分析。");
    return;
  }
  if(upload.local)await startFromFile();
  else await analyze(false);
});
watch(reviewStatus, () => {
  if (!isReviewInbox.value) reasoningFilter.value = "";
  requirementPage.value = 1;
  loadRequirements();
});
watch(staleFilter, () => {
  requirementPage.value = 1;
  loadRequirements();
});
// 方案 60 §5.3：质疑点类型筛选变化重置页码并重查（URL 由下方状态→URL 同步）
watch(clarificationKind, () => {
  requirementPage.value = 1;
  loadRequirements();
});
watch(clarificationOpen, () => {
  requirementPage.value = 1;
  loadRequirements();
});

// 状态 → URL：只 patch 本页管理的参数，保留其他 query（深链不丢参）
watch([projectId, documentId, reviewStatus, staleFilter, clarificationKind, clarificationOpen, detailVisible, detailId], () => {
  if (!hydrated.value || invalidSource.value) return;
  if (route.path !== "/requirements") return;
  applyQueryPatch({
    ...(!detailVisible.value ? {design_for:null,design_case:null,design_point:null}:{}),
    requirement_id: detailVisible.value && detailId.value ? String(detailId.value) : null,
    project_id: projectId.value === null ? null : String(projectId.value),
    document_id: (resolvingProjectDocument || documentProblem.value) ? rawQueryString(route.query.document_id) || null : documentId.value ? String(documentId.value) : null,
    design_req: retainedIds.value.length ? retainedIds.value.join(",") : null,
    ...(retainedPoints.value?.length === 0 ? {design_points:null} : {}),
    // 方案 60 §5.3：内部空串（全部）显式写 all——patchQuery 会删空值，写 null 会导致刷新回退默认
    review_status: reviewStatus.value || "all",
    stale: staleValue() === null ? null : String(staleValue()),
    clarification_kind: clarificationKind.value || null,
    clarification_status: clarificationOpen.value ? "open" : null,
  });
});

watch(
  () => route.query,
  () => {
    const q = route.query;
    const resolved = resolveProjectScope(q.project_id, projects.value);
    projectScopeInvalid.value = resolved.invalid;
    const projectChanged = resolved.value !== projectId.value;
    if (projectChanged) projectId.value = resolved.value;
    if (invalidSource.value) {
      detailVisible.value = false;
      return;
    }
    // all → 内部空串；缺省 → unreviewed（包含草稿）
    const nextReviewStatus = reviewStatusFromQuery(q.review_status);
    if (nextReviewStatus !== reviewStatus.value) {
      reviewStatus.value = nextReviewStatus;
    }
    const nextStale = parseStaleQuery(q.stale);
    if (nextStale !== staleValue()) {
      staleFilter.value = nextStale;
    }
    // stale 归一：非法值回退「全部」并清理 URL；布尔别名 true/false 归一为 1/0，避免地址栏与实际筛选不一致
    if (q.stale !== undefined && hydrated.value) {
      if (nextStale === null) {
        applyQueryPatch({ stale: null });
      } else if (rawQueryString(q.stale).toLowerCase() !== String(nextStale)) {
        applyQueryPatch({ stale: String(nextStale) });
      }
    }
    const rawKind = rawQueryString(q.clarification_kind);
    const nextKind = parseClarificationKind(q.clarification_kind);
    if (nextKind !== clarificationKind.value) {
      clarificationKind.value = nextKind;
    }
    // 非法 clarification_kind 回退「全部」并清理 URL
    if (rawKind && !nextKind && hydrated.value) {
      applyQueryPatch({ clarification_kind: null });
    }
    const rawClarStatus = rawQueryString(q.clarification_status);
    const nextClarOpen = rawClarStatus === "open";
    if (nextClarOpen !== clarificationOpen.value) {
      clarificationOpen.value = nextClarOpen;
    }
    // 仅支持 open（有开放质疑点）；其它值清理，避免地址栏与实际筛选不一致
    if (rawClarStatus && rawClarStatus !== "open" && hydrated.value) {
      applyQueryPatch({ clarification_status: null });
    }
    retainedPoints.value=scopedIds(q.design_points);
    if (q.design_req !== retainedIds.value.join(",")) retainedIds.value=scopedIds(q.design_req) || [];
    const nextDocument = q.document_id !== undefined ? Number(q.document_id) : null;
    if (!projectChanged && hydrated.value && nextDocument !== null && !documents.value.some(item=>item.id===nextDocument)) {
      documentProblem.value="当前项目下没有这份文档，请核对来源或清除文档筛选。";
      detailVisible.value=false;
      documentId.value=null;
      void loadRequirements();
    } else if (!projectChanged && (nextDocument !== documentId.value || documentProblem.value)) {
      const retry = !!documentProblem.value && nextDocument === documentId.value;
      documentProblem.value="";
      documentId.value = nextDocument;
      if (retry && hydrated.value) void loadRequirements();
    }
  },
);

/** 方案 71：?requirement_id= 对象深链（工作台最近处理/最近操作/全部记录）→ 打开该需求详情；不存在则提示并清理参数。 */
async function openRequirementFromQuery() {
  if (!hydrated.value || documentProblem.value || invalidSource.value) return;
  const raw = route.query.requirement_id;
  if (raw === undefined) return;
  const id = assetIds(raw)?.[0];
  if (detailVisible.value && detailId.value === id) return;
  if (!id) {
    applyQueryPatch({ requirement_id: null });
    return;
  }
  if (route.query.clarification_status === "open") await openQuestions(id);
  else await openDetailById(id);
}

watch(
  () => route.query.requirement_id,
  (value, oldValue) => {
    if (value === oldValue) return;
    if (value !== undefined) void openRequirementFromQuery();
    else detailVisible.value = false;
  },
);

onMounted(initializePage);
async function initializePage() {
  // A direct link can carry both a document and a drawer. Resolve the document before
  // the drawer writes to the URL, even when the project request finishes first.
  hydrated.value = false;
  if (!(await loadProjects()) || !activePage) return;
  await loadDocuments();
  await nextTick();
  if (!activePage) return;
  hydrated.value = true;
  void loadRequirements();
  const cleanup: Record<string, string | null> = {};
  if (invalidSource.value) return;
  // 非法/过期 query 归一：clarification_kind 白名单外回退「全部」，非 1/0 的 stale 回退「全部」
  if (
    rawQueryString(route.query.clarification_kind) &&
    !parseClarificationKind(route.query.clarification_kind)
  ) {
    cleanup.clarification_kind = null;
  }
  if (route.query.stale !== undefined) {
    const parsedStale = parseStaleQuery(route.query.stale);
    if (parsedStale === null) {
      cleanup.stale = null;
    } else if (rawQueryString(route.query.stale).toLowerCase() !== String(parsedStale)) {
      // 兼容工作台 CTA 的 stale=true/false，统一归一为 1/0 规范写法
      cleanup.stale = String(parsedStale);
    }
  }
  if (route.query.clarification_status !== undefined) {
    const rawClarStatus = rawQueryString(route.query.clarification_status);
    if (rawClarStatus && rawClarStatus !== "open") cleanup.clarification_status = null;
  }
  // 仅在首次进入时处理快捷入口。已定位的文档、需求和在编草稿优先。
  const withSample = route.query.prepare === "example";
  const startDraft = (route.query.prepare === "new" || withSample) && route.query.project_id === "0"
    && !route.query.requirement_id && !route.query.document_id && !route.query.design_for;
  if (route.query.prepare !== undefined) cleanup.prepare = null;
  if (Object.keys(cleanup).length > 0) applyQueryPatch(cleanup);
  if (startDraft) {
    await nextTick();
    if (activePage && !detailVisible.value && !invalidSource.value) prep.value?.startDraft(withSample);
  }
  // 详情只依赖已核实的项目和文档，不必等整页列表。
  await openRequirementFromQuery();
}

onUnmounted(() => {
  activePage=false;
  analysisScope++;
  stopClock();
  stopPolling();
});

const classificationVisible=ref(false);
const classificationBusy=ref(false);
const classificationTarget=ref<{id:number;version:number}|null>(null);
const classificationForm=ref({evidence_id:0,clause_start:0,quote:"",source_kind:"clarify",kind:"clarify",reason:"",approval_basis:""});
function semanticKindLabel(kind:string) { return ({target:"目标要求",current:"现状问题",inferred:"推断",clarify:"待澄清"} as Record<string,string>)[kind]||"待澄清"; }
function openClassification(evidenceId:number,clause:{kind:string;quote:string;start:number}) {
  const req=detail.value?.requirement;
  const version=req?.semantic_review?.document_version_id;
  if (!req || !version) return;
  classificationTarget.value={id:req.id,version};
  classificationForm.value={evidence_id:evidenceId,clause_start:clause.start,quote:clause.quote,
    source_kind:clause.kind,kind:clause.kind,reason:"",approval_basis:""};
  classificationVisible.value=true;
}
async function saveClassification() {
  const target=classificationTarget.value,form=classificationForm.value;
  if (!target) return;
  classificationBusy.value=true;
  try {
    await classifyRequirementEvidence(target.id,{evidence_id:form.evidence_id,clause_start:form.clause_start,
      document_version_id:target.version,kind:form.kind,reason:form.reason,approval_basis:form.approval_basis});
    classificationVisible.value=false;
    if (detailVisible.value && detail.value?.requirement.id === target.id) await readDetail(target.id);
    ElMessage.success("人工判断已记录");
  } finally {classificationBusy.value=false;}
}
</script>

<style scoped>

.source-section { white-space: normal; overflow-wrap: anywhere; font-size: 12px; line-height: 1.5; }
.pending-note { color: var(--app-warning-text); }
.asset-review-page .row-source { font-size: 12px; overflow-wrap: anywhere; line-height: 1.4; }
.row-project {
  max-width: 100%; border: 0; background: none; padding: 0; text-align: left; overflow-wrap: anywhere;
  font: inherit; color: var(--el-color-primary); cursor: pointer;
}
.row-project:disabled { color: var(--app-text-secondary); cursor: default; }
.row-project:not(:disabled):hover, .row-project:focus-visible { text-decoration: underline; }
.asset-filters.quick-scope > :not(:first-child, .document-filter, .review-filter, .active-stale, .pending-toggle, .refresh-list, .more-scope) {display:none}
.asset-filters .more-scope { grid-column:1 / -1; justify-self:start; }
@media (max-width:900px) {
  .asset-filters.quick-scope .more-scope { grid-column:auto; justify-self:center; font-size:13px; }
  .asset-filters.quick-scope .refresh-list { margin-inline-start:0; }
}

.source-evidence { padding: 0 0 0 4px; margin: 0; }
.source-evidence :deep(.el-timeline-item) { padding-bottom: 12px; }
.evidence-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-bottom: 4px; }
.evidence-line > span:not(.el-tag) { min-width: 0; flex: 1 1 130px; white-space: pre-wrap; }
.compact-rules article { background: var(--app-fill); border-radius: var(--radius-md); padding: 12px 14px; margin-bottom: 8px; }
.record-info { margin-top: 6px; font-size: 13px; }
.record-info summary { cursor: pointer; width: fit-content; padding: 8px 0; color: var(--app-brand); }

.smooth-progress :deep(.el-progress-bar__inner) {
  transition: width 0.6s ease;
}

.downstream-link {
  font-size: 12px;
  vertical-align: baseline;
}
</style>
