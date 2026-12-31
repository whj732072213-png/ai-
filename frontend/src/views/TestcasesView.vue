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
  <div v-else class="page asset-review-page" ref="casePage">
    <EvaluationReturn v-if="!detailVisible" />
    <ReviewReturn v-if="!detailVisible" :pending="savingEdit || decisionPending || rollingBack" />
    <DesignFlow stage="testcases" :project-label="projectLabel" :result="generationResult" :scope="designScope" :context="scopeTitle" :advice="caseAdvice"
      :loading="listBusy" :queue="queue" :total="total" :count="cases.length" @inspect="id=>openDetail({id})">
      <template #note v-if="!exportOutdated && (attention || otherPoints || nextInDocument)">
        <details v-if="attention" :key="requirementId" class="next-source unfinished">
          <summary>整条需求还有 {{ attention.label }}</summary>
          <p>这里按整条需求统计，包括需要补依据的测试点。本次导出仍按当前范围核对。</p>
          <router-link v-if="attention.points" :to="attention.points" target="_blank" rel="noopener">
            另页查看未审测试点
          </router-link>
          <router-link v-if="attention.questions" :to="attention.questions" target="_blank" rel="noopener">
            另页核对澄清
          </router-link>
        </details>
        <div v-if="otherPoints" class="next-source">
          同需求其他点有 {{ otherPoints.count }} 条未审用例。
          <router-link :to="otherPoints.to">查看本需求全部用例</router-link>
        </div>
        <div v-if="nextInDocument" class="next-source">同文档下一条　{{ nextInDocument.label }}</div>
      </template>
      <el-button v-if="exportOutdated && !listBusy" type="primary" plain @click="loadCases">刷新后重新核对</el-button>
      <template v-else-if="!listBusy">
        <template v-if="!selection.length">
          <el-button v-if="upgrade" type="primary" @click="openConfirmedUpload(router,upgrade)">按第 {{upgrade.version}} 版在本机起草</el-button>
          <el-button v-else-if="queue.ready.length" type="primary" @click="openDetail(queue.ready[0])">复核用例</el-button>
          <template v-else-if="checkingSource || pendingSource">
            <el-button v-if="checkingSource" type="primary" loading disabled>核对来源中</el-button>
            <el-button v-else-if="pendingSource" type="primary" @click="router.push(pendingSource.to)">{{ pendingSource.label }}</el-button>
            <el-button v-if="nextPage" link type="primary" @click="moreCases">继续下一页</el-button>
          </template>
          <el-button v-else-if="nextPage" type="primary" @click="moreCases">继续下一页</el-button>
          <el-button v-else-if="queue.paused.length && !queue.approved.length" type="primary" plain
            @click="openDetail(queue.paused[0])">核对第一条</el-button>
          <el-button v-else-if="scopeTotal===0" type="primary" @click="backToDesign">去测试点起草</el-button>
          <el-button v-else-if="scopeTotal" type="primary" plain @click="showAllCases">看全部状态（{{ scopeTotal }} 条）</el-button>
          <el-button v-else-if="!queue.approved.length && (status || staleFilter!==null)" type="primary" plain
            @click="showAllCases">查看全部状态</el-button>
          <el-button v-else-if="!total" type="primary" plain @click="backToDesign">回到测试点</el-button>
        </template>
        <el-button v-if="scopeTotal!==0" :type="exportPrimary?'primary':'default'" :loading="exporting" :disabled="staleFilter===1"
          @click="exportExcel">{{ selection.length ? '导出所选（已通过）' : '导出 Excel（已通过）' }}</el-button>
        <el-button v-if="nextInDocument" link type="primary" @click="router.push(nextInDocument.to)">继续下一条需求</el-button>
      </template>
    </DesignFlow>
    <ModuleNavigation v-if="!invalidSource && !detailVisible" :scope="designScope"
      :requirements="requirements" :disabled="listBusy || !!selection.length" />
    <el-alert v-if="batchNotice" class="review-conflict" :title="batchNotice" type="warning" show-icon :closable="false" />
    <el-alert v-if="excelIssue" class="excel-issue" type="warning" show-icon :title="excelIssue.message" @close="excelIssue=null">
      <el-button type="primary" link @click="openDetail({id:excelIssue.id})">核对 TC-{{ excelIssue.id }}</el-button>
    </el-alert>
    <ApiDesignScope v-if="apiDocument" :id="apiDocument" :project-id="projectId" kind="用例"
      @clear="applyQueryPatch({api_document_id:null})" />
    <div v-if="apiExecutionReturnTarget(route.query.return_to, projectId)" class="toolbar">
      <el-button @click="router.push(apiExecutionReturnTarget(route.query.return_to, projectId)!)">← 返回接口回归</el-button>
      <span class="muted">返回原执行范围与查看位置；用例修改后仍需重新预演。</span>
    </div>
    <div class="toolbar asset-filters" :class="{
      'scoped-filters': scopedRequirements.length <= 1 && canFoldDesignScope(designScope, status, loadError),
      'short-filters': !moreFilters && staleFilter===null
    }">
      <div class="asset-source primary-filter" v-if="designDocument || scopedPoints.length || scopedRequirements.length">
        <el-tag v-if="designDocument" closable @close="applyQueryPatch({design_doc:null})">仅文档 {{ designDocument }}</el-tag>
        <el-tag v-if="scopedRequirements.length" closable @close="applyQueryPatch({requirement_ids:null})"
          :title="scopedRequirements.join('、')">仅所选 {{ scopedRequirements.length }} 条需求</el-tag>
        <el-tag v-if="scopedPoints.length" closable @close="applyQueryPatch({test_point_ids:null})"
          :title="scopedPoints.join('、')">仅所选 {{ scopedPoints.length }} 个测试点</el-tag>
      </div>
      <el-select class="scope-select primary-filter" v-model="projectId" filterable placeholder="选择项目" style="width: 248px" @change="onProjectScopeChange">
        <el-option label="全部项目" :value="0" />
        <el-option label="未归属" :value="-1" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select class="primary-filter" v-model="caseType" placeholder="类型" style="width: 150px">
        <el-option label="全部" value="" />
        <el-option label="功能用例" value="functional" />
        <el-option label="接口用例" value="api" />
      </el-select>
      <!-- docs/plans/51 §2.6：需求候选只能按单项目加载；全部项目下禁用并说明 -->
      <el-select
        class="scope-select" :class="{'primary-filter': requirementId}" v-model="requirementId" filterable
        placeholder="来源需求"
        clearable
        :disabled="isAllProjects"
        style="width: 200px"
      >
        <el-option v-for="item in requirements" :key="item.id" :label="item.title + ' · 编号 ' + item.id" :value="item.id" />
      </el-select>
      <span v-if="isAllProjects" class="muted" style="font-size: 12px">按需求筛选请先选择具体项目</span>
      <DesignReviewFilter v-model="status" :hide-shortcut="scopeTotal !== undefined" />
      <el-select v-model="staleFilter" placeholder="数据状态" clearable :value-on-clear="clearToNull" style="width: 120px">
        <el-option label="仅已失效" :value="1" />
        <el-option label="生效中" :value="0" />
      </el-select>
      <el-button class="primary-filter" @click="loadCases">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
      <el-tag v-if="isAllProjects && requirementId" closable size="small" type="info" @close="clearRequirementFilter">
        仅需求编号 {{ requirementId }}{{ requirementFilterTitle ? `（${requirementFilterTitle}）` : "" }} 的用例
      </el-tag>
      <el-tag v-if="testPointId" closable size="small" type="info" @close="clearTestPointFilter">
        {{ pointFilterTitle || "测试点" }} · 编号 {{ testPointId }}
      </el-tag>
      <el-button class="scope-toggle" link title="切换项目或来源，调整状态和抽样条件" type="primary" :aria-expanded="moreFilters"
        @click="moreFilters=!moreFilters" v-if="staleFilter===null">
        {{ moreFilters ? '收起筛选' : '更多筛选与抽样' }}
      </el-button>
    </div>

    <nav v-if="orderedPages && total>pageSize" class="source-pages" aria-label="按编号核对用例">
      <span>按编号核对 · 第 {{page}} / {{Math.ceil(total/pageSize)}} 页</span>
      <el-button v-if="page>1" link type="primary" :disabled="listBusy || !!selection.length" @click="turnPage(page-1)">上一页</el-button>
      <el-button v-if="nextPage && queue.ready.length" link type="primary" :disabled="listBusy || !!selection.length" @click="moreCases">核对下一页</el-button>
    </nav>
    <div v-if="showLocalChoices" class="direct-choices" role="region" aria-label="本页用例判定">
      <span>本页有明确判定 {{selectableOutcomes.length}} 条<template v-if="exploreCount"> · 待确认探索 {{exploreCount}} 条</template></span>
      <el-button v-if="selectableOutcomes.length" link type="primary" :disabled="listBusy || !!selection.length"
        @click="pickOutcomes">只勾选有明确判定的 {{selectableOutcomes.length}} 条</el-button>
      <el-button v-if="selection.length" link type="primary" @click="reviewTable?.clearSelection()">清除勾选</el-button>
    </div>

    <div v-if="selection.length || originalApiSelection.record" class="toolbar asset-batch" aria-label="用例批量操作">
      <el-button size="small" :disabled="selection.length === 0" @click="bulk('approve')">批量通过</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulk('reject')">批量驳回</el-button>
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <el-button v-if="selection.length && selection.every(item=>item.case_type==='functional')" size="small" type="primary" plain :title="selection.length ? '按所选功能用例生成待审核草稿' : '先勾选已通过的功能用例'" :loading="e2eBatchLoading" @click="batchE2eDrafts">生成浏览器场景草稿</el-button>
      <el-button v-if="selection.length && selection.every(item=>item.case_type==='api')" size="small" type="primary" :title="selection.length ? '带入接口回归，预演后确认执行' : '先勾选同项目已通过的接口用例'" @click="handoffApiSelection">执行选中接口用例</el-button>
      <el-button v-if="originalApiSelection.record" size="small" plain @click="resumeApiSelection">恢复原接口选择（{{ originalApiSelection.record.caseIds.length }} 条）</el-button>
      <span class="muted">已选 {{ selection.length }} 条（当前勾选；执行前仍需预演）</span>
    </div>

    <el-table ref="reviewTable" class="asset-table" :data="cases" v-loading="loading || !hydrated" size="small" @selection-change="(rows: any[]) => (selection = rows)">
      <!-- 方案 60 F0：stale 行不可勾选（先恢复再复核；对齐测试点先例）；批量复核仍由后端跳过并返回 skipped -->
      <el-table-column type="selection" width="44" :selectable="(row: TestCase) => !row.stale" />
      <template v-if="!narrow">
      <!-- docs/plans/51 §2.4：全部项目视图必须能辨认每行归属；单项目视图隐藏 -->
      <el-table-column v-if="isAllProjects && !compactTable" label="项目" width="110" show-overflow-tooltip>
        <template #default="{ row }">{{ projectNameOf(row.project_id, projects) }}</template>
      </el-table-column>
      <el-table-column prop="name" label="用例标题" min-width="215">
        <template #default="{ row }">
          <button type="button" class="asset-name" @click="openDetail(row)">{{ row.name }}</button>
          <div v-if="row.local_check" class="local-result" :class="{exploration:row.local_check.exploratory}">
            <b>{{row.local_check.exploratory?"待确认探索":"本项判定"}}</b>{{row.local_check.outcome || row.local_check.question}}
            <div v-if="row.local_check.outcome && row.local_check.question" class="pending">另需确认 · {{row.local_check.question}}</div>
          </div>
          <div v-if="row.approval_blocker && !row.stale" class="asset-blocked" :title="row.approval_blocker">{{row.newer_document ? "文档第 "+row.newer_document.previous+" 版已被替换" : "需处理 · 核对依据"}}</div>
          <div class="asset-identity">编号 {{ row.id }} · v{{row.version}}</div>
          <div v-if="compactTable" class="asset-meta">
            <span v-if="isAllProjects">{{ projectNameOf(row.project_id, projects) }}</span>
            <span v-if="row.module_name">{{ row.module_name }}</span>
            <span>{{ caseTypeLabel(row.case_type) }}</span>
            <span v-if="row.scenario_type">{{ scenarioTypeLabel(row.scenario_type) }}</span>
            <span>{{ row.level }}</span>
          </div>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="!compactTable" label="用例类型" width="100">
        <template #default="{ row }">{{ caseTypeLabel(row.case_type) }}</template>
      </el-table-column>
      <el-table-column v-if="!compactTable" prop="module_name" label="模块" width="110" />
      <el-table-column v-if="!compactTable" prop="level" label="优先级" width="70" />
      <el-table-column label="复核与依据" width="120">
        <template #default="{ row }"><AssetReviewState :row="row" /></template>
      </el-table-column>
      <el-table-column v-if="!compactTable" label="测试场景" width="100">
        <template #default="{ row }">{{ scenarioTypeLabel(row.scenario_type) }}</template>
      </el-table-column>
      </template>
      <el-table-column :key="narrow ? 'summary' : 'actions'"
        :label="narrow ? `用例 · 共 ${total} 条，勾选后可批量操作` : '操作'"
        :width="narrow ? undefined : 126">
        <template #default="{ row }">
          <div v-if="narrow" class="asset-summary">
            <button type="button" class="asset-name" @click="openDetail(row)">{{ row.name }}</button>
            <div v-if="row.local_check" class="local-result" :class="{exploration:row.local_check.exploratory}">
              <b>{{row.local_check.exploratory?"待确认探索":"本项判定"}}</b>{{row.local_check.outcome || row.local_check.question}}
              <div v-if="row.local_check.outcome && row.local_check.question" class="pending">另需确认 · {{row.local_check.question}}</div>
            </div>
            <div v-if="row.approval_blocker && !row.stale" class="asset-blocked" :title="row.approval_blocker">{{row.newer_document ? "文档第 "+row.newer_document.previous+" 版已被替换" : "需处理 · 核对依据"}}</div>
            <div class="asset-identity">编号 {{ row.id }}</div>
            <div class="asset-meta">
              <el-tag v-if="row.stale" size="small" type="info">已失效</el-tag>
              <el-tag v-if="row.newer_document" type="info" size="small">旧版 · {{reviewLabel(row.status)}}</el-tag>
              <el-tag v-else size="small" :type="reviewTagType(row.status)">{{ reviewLabel(row.status) }}</el-tag>
              <el-tag v-if="!row.newer_document && credibilityLevel(row).label !== reviewLabel(row.status)" size="small"
                :type="credibilityLevel(row).type" :title="credibilityLevel(row).hint">{{ credibilityLevel(row).label }}</el-tag>
              <span>{{ row.level }}</span>
              <span v-if="isAllProjects">{{ projectNameOf(row.project_id, projects) }}</span>
              <span v-if="row.module_name">{{ row.module_name }}</span>
              <el-tag v-if="row.locked" size="small" type="success" effect="plain">已锁定</el-tag>
              <span>{{ caseTypeLabel(row.case_type) }}</span>
              <span v-if="row.scenario_type">{{ scenarioTypeLabel(row.scenario_type) }}</span>
              <span>v{{ row.version }}</span>
              <span v-if="row.review_reason && !reviewDecided(row.status)">{{ awaitingAnswer(row) ? "需要补充预期" : reviewReasonLabel(row.review_reason) }}</span>
            </div>
          </div>
          <div class="asset-actions">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <DesignActions :label="row.name" allow-delete @remove="remove(row)">
              <el-dropdown-item @click="editFromList(row)">编辑用例</el-dropdown-item>
              <el-dropdown-item v-if="row.case_type==='functional' && row.status==='approved' && !row.stale"
                @click="openE2ePreview(row)">生成浏览器场景草稿</el-dropdown-item>
              <el-dropdown-item v-if="row.stale" :disabled="!!restoringId" @click="restore(row)">恢复为有效</el-dropdown-item>
            </DesignActions>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <!-- A8 列表空态加「清空筛选」（参考 TestpointsView 空态实现） -->
        <span v-if="loading || !hydrated">正在加载用例…</span>
        <el-empty v-else-if="loadError" :description="`用例加载失败：${loadError}`" :image-size="70">
          <el-button size="small" type="primary" @click="loadCases">重试</el-button>
        </el-empty>
        <el-empty v-else :description="emptyText" :image-size="70">
          <el-button v-if="hasFilters" size="small" :link="scopeTotal !== undefined" @click="clearFilters">清空筛选，查看全部项目</el-button>
          <router-link v-if="caseType === 'api'" :to="{path:'/documents',query:{project_id:String(projectId ?? 0)}}">从 OpenAPI 文档生成接口测试点和用例</router-link>
        </el-empty>
      </template>
    </el-table>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      layout="prev, pager, next, total"
      :pager-count="narrow ? 5 : 7" :size="narrow ? 'small' : 'default'"
      style="margin-top: 12px; justify-content: flex-end"
      :disabled="orderedPages && (listBusy || !!selection.length)"
      @current-change="turnPage"
    />

    <el-dialog v-model="e2ePreviewVisible" title="生成浏览器场景草稿（需人工审核）" width="min(760px, 94vw)">
      <div v-loading="e2ePreviewLoading">
        <template v-if="e2ePreview">
          <el-alert
            v-if="e2ePreview.degraded"
            type="warning"
            :closable="false"
            show-icon
            title="AI 不可用或输出非法，已使用规则降级；草稿仍需人工修改"
            style="margin-bottom: 10px"
          />
          <el-alert
            v-if="e2ePreview.risk_notes.length"
            type="info"
            :closable="false"
            show-icon
            title="风险与待确认项"
            style="margin-bottom: 10px"
          >
            <div v-for="note in e2ePreview.risk_notes" :key="note" style="font-size: 12px; line-height: 1.8">· {{ note }}</div>
          </el-alert>
          <el-descriptions :column="narrow ? 1 : 2" label-width="102px" border size="small" style="margin-bottom: 10px">
            <el-descriptions-item label="来源需求">编号 {{ e2ePreview.source.requirement_id ?? "-" }}</el-descriptions-item>
            <el-descriptions-item label="来源测试点">编号 {{ e2ePreview.source.test_point_id ?? "-" }}</el-descriptions-item>
            <el-descriptions-item label="来源用例">编号 {{ e2ePreview.source.test_case_id }} {{ e2ePreview.source.test_case_title }}</el-descriptions-item>
            <el-descriptions-item label="来源版本">v{{ e2ePreview.source.test_case_version }}</el-descriptions-item>
            <el-descriptions-item label="场景名">{{ e2ePreview.name }}</el-descriptions-item>
            <el-descriptions-item label="写操作">{{ e2ePreview.requires_write ? "是（必须配置清理）" : "否" }}</el-descriptions-item>
            <el-descriptions-item label="断言状态">{{ verificationLabel(e2ePreview.verification.assertion?.state) }}</el-descriptions-item>
            <el-descriptions-item label="清理状态">{{ verificationLabel(e2ePreview.verification.cleanup?.state) }}</el-descriptions-item>
            <el-descriptions-item label="定位器">{{ verificationLabel(e2ePreview.verification.locator?.state) }}</el-descriptions-item>
            <el-descriptions-item label="导航">{{ verificationLabel(e2ePreview.verification.navigation?.state) }}</el-descriptions-item>
          </el-descriptions>
          <el-alert
            v-if="e2ePreview.existing_scenario_id"
            type="info"
            :closable="false"
            show-icon
            :title="`该用例已生成场景编号 ${e2ePreview.existing_scenario_id}，导入会被跳过；请直接打开已生成场景`"
            style="margin-bottom: 10px"
          />
          <h4>步骤（{{ e2ePreview.steps.length }}）</h4>
          <el-table :data="e2ePreview.steps" size="small" max-height="260">
            <el-table-column prop="action" label="动作" width="110" />
            <el-table-column label="目标/地址" min-width="220">
              <template #default="{ row }">{{ stepSummary(row) }}</template>
            </el-table-column>
            <el-table-column label="预期" width="160">
              <template #default="{ row }">{{ row.expected ?? "-" }}</template>
            </el-table-column>
          </el-table>
          <div v-if="e2ePreview.uncertainties.length" style="margin-top: 8px">
            <h4>不确定项（{{ e2ePreview.uncertainties.length }}）</h4>
            <div v-for="item in e2ePreview.uncertainties" :key="item" style="font-size: 12px; line-height: 1.8">· {{ item }}</div>
          </div>
          <div style="margin-top: 8px" class="muted">
            导入后是草稿：不会自动审核、不会自动执行；需到「Web UI 自动化 → 测试场景」校对定位器/断言并人工审核。
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="e2ePreviewVisible = false">取消</el-button>
        <el-button
          v-if="e2ePreview && e2ePreview.existing_scenario_id"
          type="primary"
          @click="openScenario(e2ePreview.existing_scenario_id)"
        >
          打开已有场景
        </el-button>
        <el-button
          v-else
          type="primary"
          :disabled="!e2ePreview || e2ePreviewLoading || e2eImporting"
          :loading="e2eImporting"
          @click="importE2ePreview"
        >
          导入为草稿
        </el-button>
      </template>
    </el-dialog>

    <el-drawer class="review-drawer" v-model="detailVisible" title="用例详情与编辑" size="min(960px, 100vw)" :before-close="beforeClose">
      <EvaluationReturn v-if="detailVisible" compact />
      <ReviewReturn :pending="savingEdit || decisionPending || rollingBack" />
      <el-skeleton v-if="detailLoading" :rows="5" animated />
      <el-alert v-if="detailError" :title="detailError" type="error" :closable="false"><el-button @click="openDetail({id:detailRequestedId})">重试加载详情</el-button></el-alert>
      <template v-if="detail">
        <el-alert v-if="reviewNotice" class="review-conflict" :title="reviewNotice" type="warning" show-icon :closable="false" />
        <header class="record-header">
          <span class="record-label">{{ caseTypeLabel(detail.case_type) }}编号 {{ detail.id }} · 当前版本 v{{ detail.version }}</span>
          <h3>{{ detail.name }}</h3>
          <div class="asset-meta">
            <el-tag size="small" :type="reviewTagType(detail.status)">{{ reviewLabel(detail.status) }}</el-tag>
            <el-tag v-if="detail.stale" size="small" type="warning">已失效</el-tag>
            <span v-if="detail.level">{{ detail.level }}</span>
            <span v-if="detail.locked">已锁定，重新生成不覆盖</span>
            <span v-else-if="detail.manual_edited">人工编辑</span>
            <span v-else>未锁定</span>
          </div>
          <p v-if="!dirty && pendingQuestion" class="case-question"><strong>复核前先确认</strong> {{ pendingQuestion }}</p>
          <p v-if="apiExecutionReturnTarget(route.query.return_to, projectId)" class="muted">
            这里是当前可编辑的用例。历史预期和实际值请在执行详情中核对。
          </p>
        </header>
        <DesignGuide v-if="detailVisible && detail.project_id && detail.requirement_id && detail.case_type==='functional'" v-show="!dirty"
          ref="designGuide" stage="case" :project-id="detail.project_id" :projects="projects"
          :requirement-id="detail.requirement_id" :point-id="detail.test_point_id" :case-id="detail.id"
          :scope="designScope" :document-id="detail.requirement_document_id" />
        <el-descriptions :column="narrow ? 1 : 2" label-width="96px" border size="small" style="margin-bottom: 16px">
          <el-descriptions-item label="来源需求">
            <AssetOrigin kind="requirement" :id="detail.source_requirement_id ?? detail.requirement_id" :title="detail.requirement_title"
              :project-id="detail.project_id" :scope="designScope" :point-id="detail.test_point_id" />
          </el-descriptions-item>
          <el-descriptions-item label="来源测试点">
            <AssetOrigin kind="testpoint" :id="detail.test_point_id" :title="detail.testpoint_title" :project-id="detail.project_id"
              :scope="designScope" :requirement-id="detail.source_requirement_id ?? detail.requirement_id" />
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.scenario_type" label="场景类型">{{ scenarioTypeLabel(detail.scenario_type) }}</el-descriptions-item>
          <el-descriptions-item v-if="detail.reasoning_type" label="依据类型">
            <el-tooltip :content="reasoningHint(detail.reasoning_type)" placement="top">
              <el-tag size="small" :type="reasoningTagType(detail.reasoning_type)">{{ reasoningLabel(detail.reasoning_type) }}</el-tag>
            </el-tooltip>
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.review_reason" :label="reviewDecided(detail.status) ? '原复核原因' : '待复核原因'">
            {{ reviewReasonLabel(detail.review_reason, detail.status) }}
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.module_name" label="模块">{{ detail.module_name }}</el-descriptions-item>
        </el-descriptions>

        <el-alert v-if="detail.approval_blocker" :title="detail.approval_blocker" type="warning"
          :closable="false" show-icon style="margin-bottom: 12px" />
        <template v-if="detail.case_type === 'functional'">
          <FunctionalCaseRead :item="detail" />
          <h4 v-if="detail.e2e_scenarios?.length">浏览器场景</h4>
          <div v-if="(detail.e2e_scenarios || []).length">
            <el-table :data="detail.e2e_scenarios || []" size="small" style="margin-bottom: 12px">
              <template v-if="!narrow">
              <el-table-column prop="code" label="编号" width="150" />
              <el-table-column prop="name" label="场景" min-width="180" />
              <el-table-column label="审核" width="90">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.review_status === 'approved' ? 'success' : 'info'">
                    {{ row.review_status === "approved" ? "已通过" : "草稿" }}
                  </el-tag>
                </template>
              </el-table-column>
              </template>
              <el-table-column :label="narrow ? '场景与审核状态' : '操作'" :width="narrow ? undefined : 90">
                <template #default="{ row }">
                  <div v-if="narrow"><strong>{{ row.name }}</strong><div class="asset-meta">{{ row.code }} · {{ reviewLabel(row.review_status) }}</div></div>
                  <el-button link type="primary" @click="openScenario(row.id)">打开</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
          <div v-else class="muted" style="margin-bottom: 12px">
            浏览器场景尚未生成。功能用例审核通过后可从列表生成草稿。
          </div>
        </template>

        <template v-if="(detail.rule_refs || []).length">
          <h4>依据业务规则</h4>
          <el-tag v-for="ref in detail.rule_refs" :key="ref.rule_id" size="small" class="case-rule">
            {{ ref.name }}{{ ref.explicit ? "" : "（推断）" }}
          </el-tag>
        </template>

        <template v-if="(detail.evidence || []).length">
          <h4>来源证据</h4>
          <el-timeline>
            <el-timeline-item v-for="(item, index) in detail.evidence" :key="index">
              <div>{{ item.quote }}</div>
              <div class="muted">{{ item.section || "未标注章节" }}</div>
            </el-timeline-item>
          </el-timeline>
        </template>

        <template v-if="otherIssues.length">
          <h4>质量提示</h4>
          <el-alert
            v-for="(issue, index) in otherIssues"
            :key="index"
            :title="issue"
            type="warning"
            show-icon
            :closable="false"
            style="margin-bottom: 6px"
          />
        </template>

        <div v-if="detail.case_type === 'api'" :inert="savingEdit || decisionPending">
          <ApiCaseEditor :key="detail.id" ref="apiEditor" :case-id="detail.id" :request="detail.request" :assertions="detail.assertions" />
        </div>
      </template>
      <h4 v-if="detail?.case_type==='functional'">修改用例</h4>
      <el-form v-if="detail" ref="editPanel" class="case-editor" :disabled="savingEdit || decisionPending" :model="editForm" :label-position="narrow ? 'top' : 'right'" label-width="100px">
        <el-form-item label="标题"><el-input v-model="editForm.name" /></el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="editForm.level" style="width: 120px">
            <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
          </el-select>
        </el-form-item>
        <template v-if="detail.case_type !== 'api'">
        <el-form-item label="前置条件">
          <el-input v-model="editForm.preconditionsText" type="textarea" :autosize="{ minRows: 2, maxRows: 10 }" placeholder="每行一条" />
        </el-form-item>
        <el-form-item label="测试步骤">
          <el-input v-model="editForm.stepsText" type="textarea" :autosize="{ minRows: 4, maxRows: 16 }" placeholder="每行一步" />
        </el-form-item>
        <el-form-item label="测试数据">
          <el-input v-model="editForm.testDataText" type="textarea" :autosize="{ minRows: 3, maxRows: 16 }" placeholder='JSON，例如 {"name":"张三"}' />
        </el-form-item>
        <el-form-item label="预期结果">
          <el-input v-model="editForm.expected_result" type="textarea" :autosize="{ minRows: 3, maxRows: 10 }" />
        </el-form-item>
        </template>
        <DraftConflict v-if="saveConflict" field="case_id" :id="detail.id" />
        <el-form-item>
          <el-button type="primary" :disabled="rollingBack" :loading="savingEdit" @click="saveEdit">保存修改</el-button>
        </el-form-item>
      </el-form>

      <template v-if="detail">
      <h4>版本历史{{ versionsError || versionsLoading ? "" : `（${versions.length}）` }}</h4>
      <el-skeleton v-if="versionsLoading" :rows="2" animated />
      <el-alert v-else-if="versionsError" :title="versionsError" type="warning" :closable="false"><el-button @click="loadVersions(detailRequestedId, detailSeq)">重试版本历史</el-button></el-alert>
      <el-table v-else :data="versions" size="small" max-height="320">
        <template v-if="!narrow">
        <el-table-column prop="version" label="版本" width="60" />
        <el-table-column label="来源" width="100">
          <template #default="{ row }">{{ changeSourceLabel(row.change_source) }}</template>
        </el-table-column>
        <el-table-column label="原因" min-width="160">
          <template #default="{ row }">{{ versionReasonLabel(row.reason) }}</template>
        </el-table-column>
        </template>
        <el-table-column :label="narrow ? '版本与变更记录' : '操作'" :width="narrow ? undefined : 90">
          <template #default="{ row }">
            <div v-if="narrow">
              <strong>v{{ row.version }} · {{ changeSourceLabel(row.change_source) }}</strong>
              <div class="asset-meta">{{ versionReasonLabel(row.reason) }}</div>
            </div>
            <el-button
              link
              type="warning"
              :disabled="dirty || !detail || rollingBack || savingEdit || row.version === (detail as any).version"
              :title="row.version === (detail as any)?.version ? '当前版本无需回滚' : `回滚到 v${row.version}`"
              @click="rollbackTo(row.version)"
            >
              回滚
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      </template>

      <template #footer>
      <div v-if="detail" class="toolbar case-actions">
        <template v-if="dirty">
          <span class="muted" role="status">修改未保存，保存后再复核。</span>
          <el-button type="primary" link :disabled="savingEdit" @click="undoEdit">撤销未保存的修改</el-button>
        </template>
        <!-- F2 恢复入口：stale 用例先在详情恢复为有效，再复核（与「先恢复再复核」门禁一致） -->
        <el-button
          v-if="detail.stale"
          type="primary"
          plain
          :disabled="dirty"
          :loading="restoringId === detail.id"
          title="清除「已失效」标记，恢复为有效；不自动恢复上游测试点/需求（上游失效需先恢复上游）"
          @click="restore(detail)"
        >
          恢复为有效
        </el-button>
        <el-button
          type="success"
          :disabled="decisionPending || dirty || detail.status === 'approved' || Boolean(detail.stale) || Boolean(detail.approval_blocker)"
          :title="
            dirty ? '先保存或撤销修改' : detail.stale
              ? '已失效用例不能复核：请先恢复为有效'
              : detail.status === 'approved'
                ? '已通过（已锁定，重新生成不覆盖）'
                : detail.approval_blocker || '通过后锁定，重新生成不会覆盖'
          "
          @click="reviewDetail('approve')"
        >
          {{ detail.status === "approved" ? "已通过" : "通过并锁定" }}
        </el-button>
        <el-button
          type="warning"
          :disabled="decisionPending || dirty || detail.status === 'rejected' || Boolean(detail.stale)"
          :title="
            detail.stale
              ? '已失效用例不能复核：请先恢复为有效'
              : detail.status === 'rejected'
                ? '已驳回'
                : '驳回后不会被重新生成覆盖'
          "
          @click="reviewDetail('reject')"
        >
          {{ detail.status === "rejected" ? "已驳回" : "驳回" }}
        </el-button>
        <span v-if="!dirty" class="muted">修改后需重新复核</span>
      </div>
      </template>
    </el-drawer>

    <SampleReviewDialog v-model="sampleVisible" target-type="testcase" :project-id="projectId" @open="onSampleOpen" />
  </div>
</template>

<script setup lang="ts">
import ReviewReturn from "@/components/ReviewReturn.vue";
import EvaluationReturn from "@/components/EvaluationReturn.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import "@/styles/asset-review.css";
import AssetReviewState from "@/components/AssetReviewState.vue";
import { confirmDesignDeletion, reportBatch, reviewBatch, revisionOf } from "@/utils/reviewBatch";
import AssetOrigin from "@/components/AssetOrigin.vue";
import ApiCaseEditor from "@/components/ApiCaseEditor.vue";
import ApiDesignScope from "@/components/ApiDesignScope.vue";
import { takeDesignResult } from "@/utils/designResult";
import DesignReviewFilter from "@/components/DesignReviewFilter.vue";
import DesignExportSummary from "@/components/DesignExportSummary.vue";
import { exportRanges } from "@/utils/caseExport";
import DesignFlow from "@/components/DesignFlow.vue";
import ModuleNavigation from "@/components/ModuleNavigation.vue";
import { openConfirmedUpload } from "@/utils/uploadAnalysis";
import { afterDecision, documentUpgrade, canFoldDesignScope, designPath, hasLaterReviews, inDesignScope, documentWork, otherPointWork, pageReviewSource, readReviewList,
  awaitingAnswer, sourceCasePages, canPickOutcome, reviewQueue, reviewFirst, reviewSourceIds, sourceAttention, type DocumentQueue } from "@/utils/designFlow";
import { useDesignFilters } from "@/composables/useDesignFilters";
import DesignActions from "@/components/DesignActions.vue";
import DesignGuide from "@/components/DesignGuide.vue";
import DraftConflict from "@/components/DraftConflict.vue";
import { useReviewRecovery } from "@/composables/useReviewRecovery";
import { useDesignDraft } from "@/composables/useDesignDraft";
import { assetIds, useReviewDetail } from "@/composables/useReviewDetail";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, h, nextTick, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import type { Project } from "@/api/projects";
import { useProjectList } from "@/composables/useProjectList";
import { listRequirements } from "@/api/requirements";
import { useDesignRequirements } from "@/composables/useDesignRequirements";
import { pendingCaseQuestion } from "@/utils/reviewQuestions";
import {
  bulkDeleteTestcases,
  bulkReviewTestcases,
  listCaseVersions,
  restoreTestcase,
  rollbackCase,
  deleteTestcase,
  exportTestcasesExcelStream,
  previewTestcasesExcel,
  getTestcase,
  listTestcases,
  patchTestcase,
  type BulkReviewResult,
  type TestCase,
} from "@/api/testcases";
import {
  caseTypeLabel,
  changeSourceLabel,
  credibilityLevel,
  reasoningHint,
  reasoningLabel,
  reasoningTagType,
  reviewLabel,
  reviewDecided, reviewReasonLabel,
  reviewTagType,
  scenarioTypeLabel,
  versionReasonLabel,
} from "@/utils/labels";
import {
  patchQuery,
  projectNameOf,
  queryEquals,
  resolveProjectScope,
} from "@/utils/projectScope";
import { apiExecutionReturnTarget, readApiSelection, saveApiSelection } from "@/utils/apiSelection";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";

import { getTestpoint } from "@/api/testpoints";
import FunctionalCaseRead from "@/components/FunctionalCaseRead.vue";
import { importCaseDrafts, previewCaseDraft, type CaseDraftPreview } from "@/api/e2e";

const route = useRoute();
const generationResult = ref(takeDesignResult(route.fullPath));
const router = useRouter();
const designGuide = ref<InstanceType<typeof DesignGuide>>();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
// docs/plans/51 §2：默认「全部项目」。测试设计页要求主动清除无效范围。
const projectScopeInvalid = ref(false);
const narrow = useNarrowLayout(900);
const compactTable = useNarrowLayout(1430);
const isAllProjects = computed(() => projectId.value === 0);
const projectLabel = computed(() => projectNameOf(projectId.value, projects.value));
const loadError = ref("");

/** 只 patch 本页管理的 query 参数，保留 URL 上其他参数（深链不丢参）。 */
function applyQueryPatch(patch: Record<string, string | null>) {
  const next = patchQuery(route.query as Record<string, unknown>, patch);
  // queryEquals 把「空串参数」与「缺省」视为等价；显式空值（如 ?stale=）仍须从地址栏移除
  const staleEmpty = patch.stale === null && route.query.stale === "";
  if (queryEquals(route.query, next) && !staleEmpty) return;
  router.replace({ query: next });
}

/** 用户手动切换项目范围：依赖项目的需求/测试点过滤不再适用，清空并重置分页/选择。 */
function onProjectScopeChange() {
  clearSources();
  requirementId.value = null;
  testPointId.value = null;
  selection.value = [];
  page.value = 1;
}

function clearRequirementFilter() {
  requirementId.value = null;
}

function resolveCaseType(query: Record<string, unknown>): string {
  // 深链带 case_type 时按 URL 取值；否则默认为空 = 显示全部（含接口用例）
  if (query.case_type !== undefined && query.case_type !== "all") {
    return typeof query.case_type === "string" ? query.case_type : "";
  }
  return "";
}

const caseType = ref(resolveCaseType(route.query as Record<string, unknown>));

/** query 参数归一为字符串（数组取首项；缺省/非字符串 → 空串）。 */
function rawQueryString(raw: unknown): string {
  if (Array.isArray(raw)) return raw.length ? String(raw[0]) : "";
  return typeof raw === "string" ? raw : "";
}

/** 深链带测试点/需求过滤时默认展示全部，保留已审记录与草稿。 */
function hasCaseDeepLink(query: Record<string, unknown>): boolean {
  return typeof query.test_point_ids === "string" || typeof query.requirement_ids === "string" ||
    typeof query.design_doc === "string" || typeof query.test_point_id === "string" || typeof query.requirement_id === "string";
}

/**
 * 方案 60 §5.3：status=all ↔ 内部空串（空串不发 status 参数）；无范围时默认未审（含草稿）。
 * 旧实现 `(route.query.status as string) || "needs_review"` 会把 "all" 当筛选值，这里改为 typeof 判断 + all 映射。
 */
function statusFromQuery(raw: unknown, fallback: string): string {
  if (raw === undefined || raw === null) return fallback;
  const value = rawQueryString(raw);
  if (value === "all" || value === "") return "";
  return value;
}

/**
 * 方案 63 §5：stale 规范写法 `stale=1`（仅已失效）/ `stale=0`（生效中），缺省或非法 → null（全部）。
 * 兼容工作台 CTA 的布尔写法 `stale=true/false`，读入后统一归一并写回 1/0。
 * 注意本页 staleFilter 为 number | null（下拉选项值即 1/0）。
 */
function parseStaleQuery(raw: unknown): number | null {
  const value = rawQueryString(raw).toLowerCase();
  if (value === "1" || value === "true") return 1;
  if (value === "0" || value === "false") return 0;
  return null;
}

/** 下拉清空时显式回 null，避免 undefined 混入请求/URL 判断。 */
const clearToNull = () => null;

// 深链（test_point_id/requirement_id）时展示全部，保留已审记录与草稿
const hasDeepLink = hasCaseDeepLink(route.query as Record<string, unknown>);
const status = ref(statusFromQuery(route.query.status, hasDeepLink ? "" : "unreviewed"));
// 方案 63 §5：初始化读取 URL 的 stale（深链 /testcases?status=...&stale=0 精确筛选）
const staleFilter = ref<number | null>(parseStaleQuery(route.query.stale));

/** 归一 stale 过滤值：下拉清空可能产生 undefined，非 0/1 一律按「全部」处理。 */
function staleValue(): number | null {
  const raw: unknown = staleFilter.value;
  return raw === 0 || raw === 1 ? raw : null;
}

const moreFilters = ref(false);
const { apiDocument, designDocument, scopedPoints, scopedRequirements, badScope, sourceKey, sourceParams, clearSources, sourcePatch } = useDesignFilters(true);
const invalidSource = computed(() => projectScopeInvalid.value || badScope.value || assetIds(route.query.requirement_id) === null || assetIds(route.query.test_point_id) === null);
const requirementId = ref<number | null>(assetIds(route.query.requirement_id)?.[0] ?? null);
const testPointId = ref<number | null>(assetIds(route.query.test_point_id)?.[0] ?? null);
const cases = ref<TestCase[]>([]);
const selection = ref<TestCase[]>([]);
const reviewTable=ref<{clearSelection:()=>void;toggleRowSelection:(row:TestCase,value:boolean)=>void}>();
const selectableOutcomes=computed(()=>cases.value.filter(canPickOutcome));
const exploreCount=computed(()=>queue.value.ready.filter(item=>item.local_check?.exploratory).length);
const showLocalChoices=computed(()=>!listBusy.value && !!projectId.value && projectId.value>0 &&
  designScope.value.requirements.length===1 && (selectableOutcomes.value.length || exploreCount.value));
function pickOutcomes(){
  if(!showLocalChoices.value || selection.value.length || !reviewTable.value)return;
  const scope=designScope.value;
  if(selectableOutcomes.value.some(row=>!inDesignScope(row,scope)))return;
  for(const row of selectableOutcomes.value)reviewTable.value.toggleRowSelection(row,true);
}
const loading = ref(false);
const exporting = ref(false);
const exportOutdated = ref(false);
const excelIssue = ref<{id:number;message:string} | null>(null);
watch(selection, () => { excelIssue.value = null; });
const page = ref(1);
const pageSize = ref(route.query.design_for && route.query.design_for===route.query.requirement_id
  && route.query.case_type==="functional" && !route.query.case_id && !route.query.test_point_id ? 50 : 20);
const total = ref(0);
const {
  detail, detailVisible, detailError, detailLoading,
  detailId: detailRequestedId, readDetail,
} = useReviewDetail("用例", getTestcase, data => data.id, undefined,
      data => inDesignScope(data, designScope.value));
const restoringId = ref<number | null>(null);
const e2ePreviewVisible = ref(false);
const e2ePreviewLoading = ref(false);
const e2eImporting = ref(false);
const e2eBatchLoading = ref(false);
const e2ePreview = ref<CaseDraftPreview | null>(null);
const sampleVisible = ref(false);
// 路由状态初始化完成标记：hydration 期间禁止把默认项目写回 URL，避免覆盖深链
const hydrated = ref(false);

const queue = computed(() => reviewQueue(cases.value));
const listBusy = computed(() => !hydrated.value || loading.value || !!loadError.value);
const casePage=ref<HTMLElement>();
const orderedPages=computed(()=>sourceCasePages(designScope.value,requirementId.value,status.value,staleValue()));
const nextPage = computed(() => hasLaterReviews(cases.value, page.value, pageSize.value, total.value,!orderedPages.value));
const exportPrimary = computed(() => {
  if (selection.value.length) return selection.value.some(item=>item.status==="approved" && !item.approval_blocker);
  return !queue.value.ready.length && !nextPage.value && !!queue.value.approved.length;
});
const designScope = computed(() => ({
  project:projectId.value, document:designDocument.value, apiDocument:apiDocument.value,
  requirements:requirementId.value ? [requirementId.value] : scopedRequirements.value,
  points:testPointId.value ? [testPointId.value] : scopedPoints.value,
  caseType:caseType.value,
}));
const {options:requirements, sources:reviewSources, checking:checkingSource} = useDesignRequirements(
  projectId, designDocument, invalidSource, () => designScope.value.requirements, listRequirements,
  () => listBusy.value || invalidSource.value ? [] : reviewSourceIds(designScope.value,cases.value));
const requirementFilterTitle = computed(() => requirements.value.find(row => row.id === requirementId.value)?.title);
const scopeTitle = computed(() => requirementFilterTitle.value || projectLabel.value);
const upgrade=computed(()=>!listBusy.value && !selection.value.length ? documentUpgrade(designScope.value,cases.value) : undefined);
const pendingSource = computed(() => pageReviewSource(designScope.value, cases.value, reviewSources.value));
const caseAdvice = computed(() => {
  if (loadError.value) return "读取失败，刷新后再继续";
  if (listBusy.value) return "正在核对用例";
  if (exportOutdated.value) return "用例或来源发生变化，未导出。请刷新列表，核对后重新选择。";
  if (excelIssue.value) return "核对标出的字段，或勾选其他用例单独导出";
  if (selection.value.length) return "已选 "+selection.value.length+" 条，导出时只检查勾选项";
  if (exploreCount.value && queue.value.ready.length===exploreCount.value && showLocalChoices.value)
    return nextPage.value ? "本页只剩待确认探索，可保留待审并继续下一页" : "本页只剩待确认探索，已通过的用例可单独导出";
  if (upgrade.value) return "当前依据是文档第 "+upgrade.value.previous+" 版。旧版审核记录保留，不能再按这版导出。";
  if (queue.value.ready.length) return "核对步骤和预期，逐条确认后再导出";
  if (checkingSource.value) return "正在核对本页用例的来源需求";
  if (pendingSource.value) return pendingSource.value.advice;
  if (nextPage.value) return "本页没有可直接复核的用例，继续看下一页";
  if (queue.value.approved.length) return total.value > cases.value.length
    ? "可跨页导出当前范围的已通过用例，勾选后只导出所选"
    : "可导出当前范围的已通过用例，勾选后只导出所选";
  if (queue.value.paused.length) return "先核对依据或失效原因，再决定如何处理";
  if (scopeTotal.value===0) return "从测试点起草用例，核对步骤和预期后再导出";
  if (scopeTotal.value) return "没有未审用例，可查看所有状态或核对已通过的导出范围";
  if (status.value || staleFilter.value!==null) return "当前筛选下没有可复核项，切到全部状态看草稿和已审用例";
  return total.value ? "查看已处理的用例，或调整筛选范围" : "当前范围还没有用例，回到测试点查看生成情况";
});
function showAllCases() {
  status.value = "";
  staleFilter.value = null;
}
async function turnPage(value:number) {
  page.value=value;
  await loadCases();
  if (orderedPages.value && !listBusy.value && page.value===value) {
    await nextTick();
    casePage.value?.scrollIntoView({block:"start"});
  }
}
async function moreCases() {
  await turnPage(page.value+1);
}
function backToDesign() {
  void router.push(designPath("testpoints",designScope.value)!);
}
const documentQueue = ref<DocumentQueue>();
const attention = computed(() => !listBusy.value && sourceAttention(designScope.value, documentQueue.value));
const otherPoints = computed(() => {
  if (listBusy.value || selection.value.length || queue.value.ready.length || nextPage.value) return;
  return otherPointWork(designScope.value, documentQueue.value);
});
const nextInDocument = computed(() => {
  if (listBusy.value || queue.value.ready.length || nextPage.value || selection.value.length || pendingSource.value) return;
  return documentWork(designScope.value, documentQueue.value);
});

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}
const editForm = ref<any>({
  id: 0,
  name: "",
  level: "P1",
  preconditionsText: "",
  stepsText: "",
  testDataText: "{}",
  expected_result: "",
});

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

// 列表请求序号：并发请求乱序返回时，丢弃过期响应，避免旧结果覆盖新结果
const scopeTotal = ref<number>();
let casesReqSeq = 0;

watch([sourceKey,projectId,testPointId,requirementId,caseType],() => {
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
  void loadCases();
});

watch(invalidSource, () => {
  detailVisible.value = false;
  selection.value = [];
  if (hydrated.value) void loadCases();
});

async function loadCases() {
  excelIssue.value = null;
  const seq = ++casesReqSeq;
  scopeTotal.value = undefined;
  documentQueue.value = undefined;
  if (invalidSource.value) {
    cases.value = [];
    total.value = 0;
    loading.value = false;
    return;
  }
  loading.value = true;
  loadError.value = "";
  try {
    const ordered=orderedPages.value;
    const result = await readReviewList(page.value, pageSize.value, {
      source_order:ordered || undefined,
      ...sourceParams.value,
      include_document_queue: designDocument.value && projectId.value > 0 && caseType.value !== "api" ? true : undefined,
      include_reviewability: true,
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      test_point_id: testPointId.value || undefined,
      requirement_id: requirementId.value || undefined,
      case_type: caseType.value || undefined,
      status: status.value || undefined,
      stale: staleValue() === null ? undefined : staleValue() === 1,
    }, listTestcases, () => seq === casesReqSeq);
    if (!result || seq !== casesReqSeq) return;
    if (page.value !== result.page || exportOutdated.value) selection.value = [];
    exportOutdated.value = false;
    page.value = result.page;
    documentQueue.value = result.document_queue;
    const scoped=designDocument.value || requirementId.value || testPointId.value || scopedPoints.value.length;
    cases.value = scoped && !ordered ? reviewFirst(result.items) : result.items;
    total.value = result.total;
    scopeTotal.value = result.scopeTotal;
  } catch (error: any) {
    // 请求失败≠没有数据：空态改为可重试错误，不吞成「暂无用例」
    if (seq === casesReqSeq) {
      loadError.value = error?.message || "网络错误";
      cases.value = [];
      selection.value = [];
      total.value = 0;
    }
  } finally {
    if (seq === casesReqSeq) {
      loading.value = false;
    }
  }
}

// Title enrichment is optional. Never widen a deep link if its point is beyond page one.
const pointFilterTitle = ref("");
watch([projectId, testPointId], async ([owner, id], _, onCleanup) => {
  let current = true;
  onCleanup(() => { current = false; });
  pointFilterTitle.value = "";
  if (owner === null || !id || id <= 0 || !Number.isSafeInteger(id)) return;
  try {
    const point = await getTestpoint(id, {silent:true});
    if (!current) return;
    pointFilterTitle.value = point.id === id && (owner === 0 || owner === (point.project_id ?? -1))
      ? point.title : "当前项目无此测试点";
  } catch (error) {
    if (!current) return;
    const status = (error as { response?: { status?: number } })?.response?.status;
    pointFilterTitle.value = status === 404 ? "来源不可用" : "暂时无法读取来源";
  }
}, {immediate:true});

function clearTestPointFilter() {
  testPointId.value = null;
}

// A8 空态「清空筛选」：任一筛选条件生效时显示入口；清空后回到全部
// docs/plans/51 §2.8：项目范围是浏览范围，不算「其他过滤」；但项目范围本身也是可清除的筛选条件
const hasOtherFilters = computed(() =>
  Boolean(designDocument.value || scopedPoints.value.length || scopedRequirements.value.length || apiDocument.value || caseType.value || status.value || requirementId.value || testPointId.value || staleValue() !== null),
);
const hasFilters = computed(
  () => hasOtherFilters.value || (projectId.value !== null && projectId.value !== 0),
);
const emptyText = computed(() => {
  const scope = projectLabel.value;
  if (scopeTotal.value===0) return "「"+scope+"」当前范围暂无用例";
  if (scopeTotal.value) return "没有未审用例，切换到全部状态可查看已有记录";
  if (hasOtherFilters.value) {
    return `当前范围没有符合筛选条件的用例`;
  }
  return `「${scope}」下暂无用例：在「测试点管理」选择测试点生成功能用例`;
});
function clearFilters() {
  clearSources();
  applyQueryPatch({ ...sourcePatch(), project_id:"0", requirement_ids:null, requirement_id:null, test_point_ids:null,test_point_id:null,case_type:null,status:"all", stale:null });
  // 清空筛选取「全部项目」为范围，不回退第一个项目（docs/plans/51 §2.8）
  projectId.value = 0;
  caseType.value = "";
  status.value = "";
  requirementId.value = null;
  testPointId.value = null;
  staleFilter.value = null;
  page.value = 1;
  selection.value = [];
  loadCases();
}

const apiEditor = ref<InstanceType<typeof ApiCaseEditor> | null>(null);
const versionsError = ref("");
const versionsLoading = ref(false);
const pendingQuestion = computed(() => pendingCaseQuestion(detail.value));
const otherIssues = computed(() => (detail.value?.quality_issues || []).filter(
  note => note !== detail.value?.approval_blocker && note !== detail.value?.review_question
));
let detailSeq = 0;
async function loadVersions(id:number,seq:number) {
  versionsError.value="";
  versionsLoading.value=true;
  try {const rows=await listCaseVersions(id,false);if(seq===detailSeq) versions.value=rows;}
  catch {if(seq===detailSeq) versionsError.value="版本历史暂时加载失败，仍可查看和编辑当前用例。";}
  finally {if(seq===detailSeq) versionsLoading.value=false;}
}

const versions = ref<any[]>([]);

const rollingBack=ref(false);
async function rollbackTo(version: number) {
  const original=detail.value;
  if (!original || dirty.value || savingEdit.value || rollingBack.value || version===original.version) return;
  const revision=revisionOf(original);
  if (!revision) return;
  const {id}=original;
  const opened=detailSeq;
  const stillHere=()=>detailVisible.value && detailSeq===opened && detail.value===original && !dirty.value;
  try {
    await ElMessageBox.confirm(
      `用例 #${id} 当前为 v${original.version}。回滚到 v${version} 会按快照恢复内容及复核状态，并新增一条版本记录。`,
      "回滚确认",
      { type: "warning", confirmButtonText: "回滚", cancelButtonText: "取消" },
    );
  } catch { return; }
  if (!stillHere() || savingEdit.value || rollingBack.value) return;
  rollingBack.value=true;
  try {
    await rollbackCase(id,version,revision);
    ElMessage.success(`用例 #${id} 已恢复 v${version} 的记录`);
    if (stillHere()) await openDetail({id});
    await loadCases();
  } catch (error:any) {
    // 冲突已有全局提示。只重读仍停留的原件，绝不替换另一条或覆盖新输入。
    if (error?.response?.status===409 && stillHere()) {
      await openDetail({id});
      await loadCases();
    }
  } finally { rollingBack.value=false; }
}

const editPanel = ref<{ $el:HTMLElement }>();
async function editFromList(row:TestCase) {
  await openDetail(row);
  await nextTick();
  if (detailVisible.value && detail.value?.id===row.id) {
    const panel=editPanel.value?.$el;
    panel?.scrollIntoView({block:"start"});
    panel?.querySelector("input")?.focus({preventScroll:true});
  }
}

async function openDetail(row: Pick<TestCase, "id">) {
  const seq = ++detailSeq;
  versions.value = [];
  versionsError.value = "";
  const data = await readDetail(row.id);
  if (!data || seq !== detailSeq) return;
  editForm.value = {
    id:data.id, review_revision:data.review_revision, name:data.name, level:data.level,
    preconditionsText:(data.preconditions || []).join("\n"),
    stepsText:(data.steps || []).join("\n"),
    testDataText:JSON.stringify(data.test_data || {},null,2),
    expected_result:data.expected_result || "",
  };
  remember();
  void loadVersions(row.id, seq);
}

// 从回归预演直达的断言修正只复核这一条，避免续到其它待审用例。
const reviewingAssertion = computed(() => detail.value?.case_type === "api"
  && route.query.assertions_for === String(detail.value.id)
  && route.query.case_id === String(detail.value.id)
  && (detail.value.project_id ?? -1) === projectId.value
  && !!apiExecutionReturnTarget(route.query.return_to, projectId.value));
const savingEdit = ref(false);
const {dirty,remember,beforeClose,canDiscard,saveConflict,saveFailed} = useDesignDraft(
  detailVisible, "case_id", () => editForm.value, savingEdit, () => !!apiEditor.value?.dirty,
);
async function undoEdit() {
  const id = detailRequestedId.value;
  if (await canDiscard() && detailVisible.value && detailRequestedId.value===id) await openDetail({id});
}

const { reviewNotice, batchNotice, recoverReview, recoverBatch } = useReviewRecovery({
  current: () => detailVisible.value ? detail.value : null,
  editing: () => dirty.value || savingEdit.value,
  rows: () => cases.value, selection, reload: id => openDetail({ id }), refresh: loadCases,
});

async function saveEdit() {
  if (savingEdit.value) return;
  const form = editForm.value;
  const expected_revision = revisionOf(form);
  if (!expected_revision) return;
  if (detail.value?.case_type === "api") {
    if (!apiEditor.value) {
      ElMessage.info("接口用例正在加载，请稍后再保存。");
      return;
    }
    if (!apiEditor.value.validateBody()) return;
  }
  // A7 已通过用例编辑保存前提示：保存后回到草稿、锁定保留、需重新复核；取消则不保存
  if (detail.value?.status === "approved") {
    try {
      await ElMessageBox.confirm(
        "该用例已通过复核：保存后将回到草稿，锁定保留，需重新复核。确认保存？",
        "保存修改确认",
        { type: "warning", confirmButtonText: "继续保存", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  if (form !== editForm.value || detail.value?.id !== form.id) return;
  let apiPatch: Record<string,unknown> = {};
  try {if(detail.value?.case_type==='api') apiPatch=apiEditor.value?.getPatch() || {};} catch(error:any) {ElMessage.error(error.message || "请检查接口配置");return;}
  let testData: any = {};
  try {
    testData = JSON.parse(editForm.value.testDataText || "{}");
  } catch {
    ElMessage.error("测试数据不是合法 JSON");
    return;
  }
  savingEdit.value = true;
  try {
    await patchTestcase(editForm.value.id, {
      expected_revision,
      name: editForm.value.name,
      level: editForm.value.level,
      ...(detail.value?.case_type==='api'?apiPatch:{
      preconditions: editForm.value.preconditionsText.split("\n").filter((line: string) => line.trim()),
      steps: editForm.value.stepsText.split("\n").filter((line: string) => line.trim()),
      test_data: testData,
      expected_result: editForm.value.expected_result,
      }),
      reviewer: "ui",
      reason: "manual edit",
    });
    ElMessage.success("已保存");
    if (editForm.value !== form || !detailVisible.value || detailRequestedId.value !== form.id) {
      await loadCases();
      return;
    }
    remember();
    const current=form.id;
    if (designGuide.value?.following && detailVisible.value && detailRequestedId.value===current) {
      await openDetail({id:current});
    } else if (reviewingAssertion.value && detailVisible.value && detailRequestedId.value===current) {
      // 修改已通过的断言会生成草稿。留在同一编号，让用户核对版本并单独复核。
      await openDetail({id:current});
    } else detailVisible.value = false;
    await loadCases();
  } catch (error) {
    saveFailed(error);
  } finally {
    savingEdit.value = false;
  }
}

/** F2 恢复入口：stale 行/详情的「恢复」——清除失效标记（不自动恢复上游/下游、不动复核状态）；prompt 必填说明。 */
async function restore(row: TestCase) {
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt(
      `确认恢复用例编号 ${row.id}「${row.name}」？\n恢复只清除「已失效」标记，不会自动恢复其上游测试点/需求；若失效由上游引起，请先恢复上游。`,
      "恢复用例",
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
    await restoreTestcase(row.id, reason.trim());
    ElMessage.success("已恢复为有效");
    await loadCases();
    if (detailVisible.value && detail.value?.id === row.id) {
      await openDetail(row);
    }
  } catch {
    /* 已由全局拦截器提示（含上游失效 409） */
  } finally {
    restoringId.value = null;
  }
}

const decisionPending = ref(false);
async function reviewDetail(action: "approve" | "reject") {
  if (decisionPending.value) return;
  decisionPending.value=true;
  try { await decide(action); }
  finally { decisionPending.value=false; }
}
async function decide(action: "approve" | "reject") {
  if (!detail.value || dirty.value || savingEdit.value) return;
  // 「先恢复再复核」：stale 用例不可直接复核（按钮已禁用，此处兜底）
  if (detail.value.stale) {
    ElMessage.warning("该用例已失效，不能直接复核；请先恢复为有效");
    return;
  }
  const current = detail.value;
  const id = current.id;
  const original = revisionOf(current);
  if (!original) return;
  const follow = action==="approve" && designGuide.value?.following;
  // A7 单条复核确认：通过/驳回的后果文案区分说明（行内无复核入口，仅详情抽屉两按钮适用）
  try {
    await ElMessageBox.confirm(
      action === "approve"
        ? "通过将锁定该用例，重新生成不会覆盖。"+(follow ? designGuide.value?.confirmNote || "" : "")+"确认通过？"
        : "驳回不锁定，但该用例仍受保护（重新生成不会覆盖）。确认驳回？",
      `复核用例编号 ${id}`,
      {
        type: action === "approve" ? "success" : "warning",
        confirmButtonText: action === "approve" ? "确认通过" : "确认驳回",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }
  try {
    // 方案 60 F0：单条也走 bulk-review（后端跳过 stale 并返回 affected/skipped）；并发失效时不谎报已复核
    const result: BulkReviewResult = await bulkReviewTestcases({ ids: [id], expected_revisions: { [id]: original }, action, reviewer: "ui", reason: action });
    const affected = Number(result?.affected ?? 0);
    if (affected === 0) {
      ElMessage.warning(result.skipped_semantic
        ? "来源或预期需重新核对，未执行复核。请查看最新详情。"
        : "用例已失效或不可用，未执行复核。请核对最新状态。");
      await loadCases();
      if (detailVisible.value && detail.value?.id === id) {
        await openDetail({ id } as TestCase);
      }
      return;
    }
    if (detail.value?.id===id) detail.value.status = action === "approve" ? "approved" : "rejected";
    ElMessage({type:"success",duration:1200,grouping:true,message:action==="approve"?"用例已通过":"用例已驳回"});
    await loadCases();
    if (!detailVisible.value || detailRequestedId.value!==id) return;
    if (follow) {
      if (dirty.value || await designGuide.value?.advance()) return;
      if (!detailVisible.value || detailRequestedId.value!==id || dirty.value) return;
      await openDetail({id});
      return;
    }
    if (dirty.value || !detail.value) return;
    if (reviewingAssertion.value) {
      detailVisible.value = false;
      return;
    }
    const next = afterDecision(queue.value.ready,detail.value);
    if (next) {
      await openDetail(next);
      return;
    }
    detailVisible.value = false;
    if (queue.value.paused.length) ElMessage.info("需处理的记录已单独列出，核对后再复核。");
  } catch (error) {
    await recoverReview(error, current);
  }
}

async function bulk(action: "approve" | "reject") {
  const requested = selection.value;
  try {
    const origin = route.fullPath;
    const result = await reviewBatch(requested, action, bulkReviewTestcases);
    if (!result || route.fullPath !== origin) return;
    selection.value = [];
    const next = casesReqSeq + 1;
    await loadCases();
    if (route.fullPath === origin && next === casesReqSeq) reportBatch(result, !!loadError.value);
  } catch (error) {
    await recoverBatch(error, requested);
  }
}

async function bulkRemove() {
  const ids = selection.value.map(item=>item.id);
  if (!ids.length) return;
  const deleted = await confirmDesignDeletion(
    token => bulkDeleteTestcases(ids, token),
    impact => `将删除 ${impact.cases_removed} 条用例`,
    true,
  );
  if (!deleted) return;
  selection.value = [];
  await loadCases();
}

async function remove(row: TestCase) {
  const deleted = await confirmDesignDeletion(
    token => deleteTestcase(row.id, token),
    () => `将删除用例「${row.name}」`,
  );
  if (deleted) await loadCases();
}

// B4 导出范围确认 + 附件流下载：确认后把当前列表筛选作为参数传给导出，
// 始终排除已失效与已删除用例；文件名从 Content-Disposition 解析，计数取自响应头
async function exportExcel() {
  if (projectId.value === null || invalidSource.value || exporting.value || exportOutdated.value || listBusy.value || staleFilter.value===1) return;
  const selected = selection.value.map(row=>row.id);
  if (selected.some(id=>!cases.value.some(row=>row.id===id))) {
    ElMessage.warning("选择范围有变化，请重新勾选。");
    return;
  }
  // Freeze what is described by the confirmation, even if Back changes filters mid-dialog.
  const origin = route.fullPath, latest = casesReqSeq;
  function stillSelected() {
    if (route.fullPath !== origin || invalidSource.value) return false;
    if (casesReqSeq === latest && selected.length===selection.value.length &&
        selected.every((id, i) => selection.value[i]?.id === id)) return true;
    ElMessage.warning("列表或勾选项已变化，请重新确认导出范围。");
    return false;
  }
  const expected: Record<number,string> = {};
  for (const row of selection.value) {
    const revision = revisionOf(row);
    if (!revision) return;
    expected[row.id] = revision;
  }
  const payload = {
    api_document_id:apiDocument.value,
    requirement_document_id:designDocument.value,
    requirement_ids:scopedRequirements.value.length ? [...scopedRequirements.value] : undefined,
    test_point_ids:scopedPoints.value.length ? [...scopedPoints.value] : undefined,
    case_ids:selected.length ? selected : undefined,
    expected_revisions:selected.length ? expected : undefined,
    project_id:projectId.value || undefined,
    requirement_id:requirementId.value || undefined,
    test_point_id:testPointId.value || undefined,
    case_type:caseType.value || "all",
  };
  const projectName =
    projectId.value === 0
      ? "全部项目"
      : projectId.value === -1 ? "未归属项目"
      : projects.value.find((item) => item.id === projectId.value)?.name || `#${projectId.value}`;
  const confirmation = {
    project:projectName, kind:caseType.value ? caseTypeLabel(caseType.value) : "全部",
    selected:selected.length, filtered:!!status.value && status.value!=="approved",
    rows:exportRanges(payload, requirementFilterTitle.value),
  };
  excelIssue.value = null;
  exporting.value = true;
  try {
    const preview = await previewTestcasesExcel(payload);
    if (!stillSelected()) return;
    if (!preview?.preview_token || !Number.isSafeInteger(preview.count) || preview.count < 0) {
      ElMessage.error("未能核实可导出的用例数量，请刷新后重试。");
      return;
    }
    const message = h(DesignExportSummary, { ...confirmation, preview });
    if (!preview.count) {
      await ElMessageBox.alert(message, "导出范围确认", {confirmButtonText:"取消"});
      return;
    }
    await ElMessageBox.confirm(message, "导出范围确认", {confirmButtonText:"导出", cancelButtonText:"取消"});
    if (!stillSelected()) return;
    const result = await exportTestcasesExcelStream({...payload, preview_token:preview.preview_token});
    if (result.count !== preview.count || !result.blob?.size) {
      ElMessage.error("文件与确认范围不一致，已停止下载。请刷新后重试。");
      return;
    }
    const filename = result.filename || `testcases-${Date.now()}.xlsx`;
    const url = URL.createObjectURL(result.blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    const skippedText = result.skipped ? `，跳过失效 ${result.skipped} 条` : "";
    const unavailable = result.unverified ? `，跳过冲突或待核对 ${result.unverified} 条` : "";
    ElMessage.success(`导出 ${result.count} 条${skippedText}${unavailable}`);
  } catch (error:any) {
    // The global error toast is transient. Keep the recovery action until the list is refreshed.
    if (error?.response?.status===409 && route.fullPath===origin && latest===casesReqSeq) exportOutdated.value=true;
    const issue = error?.response?.data?.detail;
    if (issue?.code==="EXCEL_CELL_INVALID" && Number.isSafeInteger(issue.case_id) && issue.case_id>0 &&
        typeof issue.message==="string" && stillSelected()) {
      excelIssue.value = {id:issue.case_id,message:issue.message};
    }
  } finally {
    exporting.value = false;
  }
}

watch([projectId, caseType, status, requirementId, testPointId], () => {
  page.value = 1;
  loadCases();
});
// A8 失效筛选切换时重置页码到 1，避免停留在空页
watch(staleFilter, () => {
  page.value = 1;
  loadCases();
});
watch(projectId, () => {
  if (hydrated.value) detailVisible.value = false;
});

// 状态 → URL：只 patch 本页管理的参数，保留其他 query（深链不丢参）
watch([projectId, caseType, status, requirementId, testPointId, staleFilter, detailVisible, detailRequestedId], () => {
  if (!hydrated.value || invalidSource.value) return;
  if (route.path !== "/testcases") return;
  applyQueryPatch({
    ...sourcePatch(),
    ...(!detailVisible.value ? {design_for:null,design_case:null,design_point:null}:{}),
    case_id: detailVisible.value && detailRequestedId.value ? String(detailRequestedId.value) : null,
    project_id: projectId.value === null ? null : String(projectId.value),
    case_type: caseType.value || null,
    // 方案 60 §5.3：内部空串（全部）显式写 all——patchQuery 会删空值，写 null 会导致刷新回退默认
    status: status.value || "all",
    requirement_id: requirementId.value ? String(requirementId.value) : null,
    test_point_id: testPointId.value ? String(testPointId.value) : null,
    // 方案 63 §5：stale 规范写法 1（仅失效）/ 0（生效中）；全部（null）从 URL 移除
    stale: staleValue() === null ? null : String(staleValue()),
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
    const nextCaseType = resolveCaseType(q as Record<string, unknown>);
    if (nextCaseType !== caseType.value) {
      caseType.value = nextCaseType;
    }
    // all → 内部空串；缺省 → unreviewed（深链带测试点/需求过滤时保持全部）
    const nextStatus = statusFromQuery(q.status, hasCaseDeepLink(q) ? "" : "unreviewed");
    if (nextStatus !== status.value) {
      status.value = nextStatus;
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
      } else if (rawQueryString(q.stale).toLowerCase() !== String(nextStale)) {
        applyQueryPatch({ stale: String(nextStale) });
      }
    }
    // 查询和筛选标签同步，深链来源不可用时也不放宽范围。
    const nextRequirement = assetIds(q.requirement_id)?.[0] ?? null;
    if (nextRequirement !== requirementId.value) {
      requirementId.value = nextRequirement;
    }
    const nextTestPoint = assetIds(q.test_point_id)?.[0] ?? null;
    if (nextTestPoint !== testPointId.value) {
      testPointId.value = nextTestPoint;
    }
  },
);


function verificationLabel(state?: string) {
  const map: Record<string, string> = {
    incomplete: "缺信息（不可审核）",
    unverified: "未验证（AI）",
    acknowledged: "已人工确认（未验证）",
    verified: "已验证（浏览器）",
    not_applicable: "不适用",
  };
  return map[state || ""] || "未验证";
}

function stepSummary(step: Record<string, unknown>) {
  const action = String(step.action || "");
  if (action === "navigate") return `打开 ${step.url || "/"}`;
  if (action === "assert_url") return `URL 应为 ${step.expected || "?"}`;
  const target = (step.target || {}) as Record<string, unknown>;
  const name = target.name || target.value || target.role || "-";
  if (action === "fill" || action === "select_option") return `${name} → ${step.value ?? ""}`;
  if (action?.startsWith("assert_")) return `${name}（预期 ${step.expected ?? "-"}）`;
  return `${action} ${name}`;
}

function openScenario(id: number | null | undefined) {
  if (!id) return;
  router.push({ path: "/e2e/scenarios", query: { scenario_id: String(id) } });
}

async function openE2ePreview(row: TestCase) {
  if (row.case_type !== "functional" || row.status !== "approved" || row.stale) return;
  e2ePreview.value = null;
  e2ePreviewVisible.value = true;
  e2ePreviewLoading.value = true;
  try {
    e2ePreview.value = await previewCaseDraft(row.id);
  } catch {
    e2ePreviewVisible.value = false;
  } finally {
    e2ePreviewLoading.value = false;
  }
}

async function importE2ePreview() {
  if (!e2ePreview.value) return;
  e2eImporting.value = true;
  try {
    const result = await importCaseDrafts(
      [{
        test_case_id: e2ePreview.value.source.test_case_id,
        expected_version: e2ePreview.value.source.test_case_version,
        expected_content_hash: e2ePreview.value.source.test_case_hash,
      }],
      true,
    );
    if (!("result" in result)) {
      ElMessage.info("导入任务已提交，请在任务中心查看处理进度");
      return;
    }
    const created = (result.result?.created_items as { scenario_id: number }[] | undefined) || [];
    const skipped = (result.result?.skipped_items as { reason?: string }[] | undefined) || [];
    if (created.length) {
      ElMessage.success("已导入为草稿；请到 Web UI 自动化 → 测试场景校对定位器/断言并审核");
      e2ePreviewVisible.value = false;
      openScenario(created[0].scenario_id);
    } else if (skipped.length) {
      ElMessage.info("该用例已有活跃场景，未重复创建");
    } else {
      ElMessage.warning("未生成场景，请查看任务结果");
    }
    await loadCases();
  } finally {
    e2eImporting.value = false;
  }
}

const originalApiSelection = computed(() => readApiSelection(route.query.selection_ref, projectId.value));

function resumeApiSelection() {
  if (!originalApiSelection.value.record) return;
  router.push({ path: "/executions", query: { project_id: String(projectId.value), selection_ref: String(route.query.selection_ref) } });
}

async function handoffApiSelection() {
  const rows = selection.value;
  if (rows.some(row => row.case_type !== "api" || row.status !== "approved" || row.stale)) {
    ElMessage.warning("请只选择已通过且生效的接口用例；功能或未审核用例不能混入"); return;
  }
  const owners = new Set(rows.map(row => row.project_id ?? -1));
  if (owners.size !== 1) { ElMessage.warning("请只选择同一项目的接口用例"); return; }
  try {
    const owner = [...owners][0];
    const reference = saveApiSelection(owner, rows.map(row => row.id));
    // Keep a recovery link in browser history; returning never silently reduces the original set.
    await router.replace({ query: { ...route.query, project_id: String(owner), selection_ref: reference } });
    await router.push({ path: "/executions", query: { project_id: String(owner), selection_ref: reference } });
  } catch (error: any) { ElMessage.warning(error.message || "选例交接失败，未执行"); }
}

async function batchE2eDrafts() {
  const rows = selection.value as TestCase[];
  if (!rows.length) return;
  const invalid = rows.filter((row) => row.case_type !== "functional" || row.status !== "approved" || row.stale);
  if (invalid.length) {
    ElMessage.warning(`所选 ${invalid.length} 条不是已通过的功能用例（或已失效），请只选择已通过功能用例`);
    return;
  }
  const projectIds = new Set(rows.map((row) => row.project_id ?? null));
  if (projectIds.size > 1) {
    ElMessage.warning("批量生成只支持同一项目的功能用例");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `将为所选 ${rows.length} 条功能用例生成浏览器场景草稿（全部为未审核状态），需要逐条人工校对定位器/断言并审核。是否继续？`,
      "生成浏览器场景草稿",
      { type: "warning", confirmButtonText: "生成草稿", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  e2eBatchLoading.value = true;
  try {
    const items = [];
    for (const row of rows) {
      const detail = await getTestcase(row.id);
      if (!detail.content_hash || !detail.version) {
        ElMessage.warning(`用例编号 ${row.id} 缺少版本信息，请刷新后重试`);
        continue;
      }
      items.push({
        test_case_id: row.id,
        expected_version: detail.version,
        expected_content_hash: detail.content_hash,
      });
    }
    if (!items.length) return;
    await importCaseDrafts(items, false);
    ElMessage.success(`已提交 ${items.length} 条草稿生成任务，请稍后到「Web UI 自动化 → 测试场景」核对`);
    selection.value = [];
    await loadCases();
  } finally {
    e2eBatchLoading.value = false;
  }
}

watch(detailVisible, visible => {
  if (!visible) { ++detailSeq; detailRequestedId.value=0; detailLoading.value=false; }
});

/** 对象深链：加载失败在抽屉内保留重试入口。 */
async function openCaseFromQuery() {
  if (invalidSource.value) return;
  const raw = route.query.case_id;
  if (raw === undefined) return;
  const id = assetIds(raw)?.[0];
  if (detailVisible.value && detailRequestedId.value === id) return;
  if (!id) {
    applyQueryPatch({ case_id: null });
    return;
  }
  await openDetail({ id });
}

watch(
  () => route.query.case_id,
  (value, oldValue) => {
    if (value === oldValue) return;
    if (value !== undefined) void openCaseFromQuery();
    else detailVisible.value = false;
  },
);

onMounted(initializePage);
async function initializePage() {
  // projectId 由 loadProjects 赋值会触发 watch(projectId) → loadCases；
  // 只在 projectId 未变化（无项目）时兜底加载，避免首屏双请求
  const before = projectId.value;
  if (!(await loadProjects())) return;
  if (projectId.value === before) {
    await loadCases();
  }
  // hydration 完成后才允许 state→URL 回写，避免深链参数被默认值覆盖
  hydrated.value = true;
  const cleanup: Record<string, string | null> = {};
  // 方案 63 §5：stale 归一——非法值回退「全部」并清理 URL；布尔别名 true/false 归一为 1/0（兼容工作台 CTA）
  if (route.query.stale !== undefined) {
    const parsedStale = parseStaleQuery(route.query.stale);
    if (parsedStale === null) {
      cleanup.stale = null;
    } else if (rawQueryString(route.query.stale).toLowerCase() !== String(parsedStale)) {
      // 兼容工作台 CTA 的 stale=true/false，统一归一为 1/0 规范写法
      cleanup.stale = String(parsedStale);
    }
  }
  if (Object.keys(cleanup).length > 0) applyQueryPatch(cleanup);
  await openCaseFromQuery();
}
</script>

<style scoped>
.source-pages{display:flex;align-items:center;gap:6px 14px;flex-wrap:wrap;font-size:13px;color:var(--el-text-color-regular);margin-bottom:8px}
.source-pages .el-button+.el-button{margin-left:0}
.direct-choices {display:flex;flex-wrap:wrap;gap:4px 12px;align-items:center;padding:8px 12px;
  background:var(--app-fill);font-size:13px;border-radius:8px;margin:6px 0}
.direct-choices :deep(.el-button){margin:0;min-height:34px;white-space:normal;text-align:left}
.local-result {font-size:13px;color:var(--app-text-primary);line-height:1.6;white-space:normal;margin:4px 0;overflow-wrap:anywhere}
.local-result b {font-weight:550;color:var(--app-brand);margin-right:6px}
.local-result.exploration b,.local-result .pending {color:var(--app-warning-text)}

.case-question {
  margin: 10px 0 0;
  padding: 8px 12px;
  background: var(--el-color-warning-light-9);
  color: var(--app-warning-text);
  border-radius: 6px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.case-question strong { margin-right: .4em; }
.case-rule {
  max-width:100%;
  height:auto;
  margin:0 6px 6px 0;
  padding-block:3px;
  white-space:normal;
}
.case-rule :deep(.el-tag__content) {
  min-width:0;
  white-space:normal;
  overflow-wrap:anywhere;
  line-height:1.55;
}
.next-source { color:#455d7b; font-size:13px; margin-top:5px; overflow-wrap:anywhere; }
.next-source a { display:inline-block; color:var(--el-color-primary); text-underline-offset:3px; }
.unfinished summary { cursor:pointer; color:var(--app-warning-text); }
.unfinished p { margin:6px 0 2px; }
.unfinished a { line-height:2.25; margin-right:12px; }
.excel-issue { margin-bottom: 12px; }
/* 屏宽变化会改变换行，但不会触发 ElInput 的输入事件。长文仍保留可滚动的高度上限。 */
@supports (field-sizing: content) {
  .case-editor :deep(.el-textarea__inner) {
    field-sizing: content;
    height: auto !important;
    max-height: 55vh;
  }
}
</style>
